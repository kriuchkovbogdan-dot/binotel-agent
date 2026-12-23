"""AI-агент анализа звонков Binotel.

  python main.py --login          войти в кабинет Binotel (один раз)
  python main.py --discover       сохранить страницу журнала для настройки
  python main.py --test FILE      проанализировать один аудиофайл и вывести результат
  python main.py                  обработать новые звонки один раз
  python main.py --loop 30        работать постоянно, проверять каждые 30 минут
"""
import argparse
import json
import logging
import os
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from notes import note_text

BASE = Path(__file__).resolve().parent
os.chdir(BASE)
for d in ("logs", "data/calls", "recordings/inbox", "recordings/done"):
    Path(d).mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.FileHandler("logs/agent.log", encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("main")
STATE = Path("data/state.json")
TG_GROUPS = {"VIP ПОТЕНЦІАЛ", "ГОТОВИЙ РОЗБИРАТИСЬ"}
AUDIO = {".mp3", ".wav", ".ogg", ".m4a", ".webm", ".flac"}


def load_cfg():
    if not Path("config.yaml").exists():
        sys.exit("Нет config.yaml — скопируйте config.example.yaml в config.yaml и заполните.")
    return yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))


def load_seen():
    if STATE.exists():
        return set(json.loads(STATE.read_text(encoding="utf-8")).get("seen", []))
    return set()


def save_seen(seen):
    STATE.write_text(json.dumps({"seen": sorted(seen)}, ensure_ascii=False), encoding="utf-8")


def inbox_calls():
    """Файлы, которые вы положили вручную в recordings/inbox/ — тоже обрабатываются."""
    calls = []
    for f in sorted(Path("recordings/inbox").iterdir()):
        if f.suffix.lower() in AUDIO:
            calls.append({"id": "file-" + f.stem, "datetime": "", "phone": "", "employee": "",
                          "duration": "", "file": str(f), "short": False, "inbox": True})
    return calls


def run_once(cfg, day=None, only=None, limit=None, days=None, period=None, skip_seen=False, client=None, send_tg=True):
    from analyzer import analyze_call, NO_TALK
    seen = load_seen()
    calls = []
    if cfg["binotel"].get("enabled", True):
        from scraper import fetch_new_calls
        calls += fetch_new_calls(cfg, seen, Path("recordings"), day=day, ignore_seen=bool(day or days or period) and not skip_seen, only=only, limit=limit, days=days, period=period, client=client)
    calls += inbox_calls()
    if not calls:
        log.info("Новых звонков нет.")
        return []
    done = []

    from sheets import Sheet
    from profiles import by_key
    sheets = {}

    def sheet_for(key):
        if key not in sheets:
            sheets[key] = Sheet(cfg, by_key(cfg, key))
        return sheets[key]
    stats = {}
    notes = []
    fields = []
    tg = []
    for call in calls:
        try:
            transcript, result = analyze_call(call, cfg)
            Path(f"data/calls/{call['id']}.json").write_text(
                json.dumps({"call": call, "transcript": transcript, "result": result},
                           ensure_ascii=False, indent=2), encoding="utf-8")
            if result["category"] != NO_TALK or cfg.get("write_short_calls", False):
                sheet_for(call.get("profile", "partners")).append(call, transcript, result)
            if result["category"] != NO_TALK and call.get("client_id"):
                ins = by_key(cfg, call.get("profile", "partners")).get("insurance_cols", True)
                notes.append((str(call["id"]), call["client_id"], note_text(result, ins),
                              f"{call.get('datetime')} {call.get('name') or call.get('phone')}"))
            if result["category"] in TG_GROUPS:  # у Telegram — лише гарячі контакти
                ins = by_key(cfg, call.get("profile", "partners")).get("insurance_cols", True)
                try:
                    tts = datetime.strptime(call.get("datetime") or "", "%d.%m.%Y %H:%M")
                except ValueError:
                    tts = datetime.min
                tg.append({"call_id": str(call["id"]), "profile": call.get("profile", "partners"),
                           "name": call.get("name") or "", "phone": call.get("phone_number") or call.get("phone") or "",
                           "client_id": call.get("client_id"), "note": note_text(result, ins),
                           "file": call.get("file"), "ts": tts})
            if call.get("client_id") and int(call.get("duration_sec") or 0) > 15:
                from crm_fields import potential_for
                vals = {"Дзвінок": "Так"}
                pot = potential_for(result["category"])
                if pot:
                    vals["Потенціал"] = pot
                try:
                    ts = datetime.strptime(call.get("datetime") or "", "%d.%m.%Y %H:%M")
                except ValueError:
                    ts = datetime.min
                fields.append((call["client_id"], vals, f"{call.get('datetime')} {call.get('name') or call.get('phone')}", ts))
            stats[result["category"]] = stats.get(result["category"], 0) + 1
            done.append((call, result))
            seen.add(call["id"])
            save_seen(seen)
            if call.get("inbox"):
                shutil.move(call["file"], Path("recordings/done") / Path(call["file"]).name)
            log.info("%s %s -> %s", call.get("datetime"), call.get("phone"), result["category"])
        except Exception as e:
            stats["ошибки"] = stats.get("ошибки", 0) + 1
            log.exception("Ошибка на звонке %s %s: %s", call.get("datetime"), call.get("phone"), e)
    log.info("Итог: %s", stats)
    if notes and cfg.get("crm_notes", True):
        from crm_note import push_notes
        log.info("Приміток у картки клієнтів додано: %d", push_notes(cfg, notes))
    if tg and send_tg:
        from telegram_out import push as tg_push
        log.info("Telegram: відправлено %d", tg_push(cfg, tg))
    if fields and cfg.get("crm_fields", True):
        from crm_fields import push_fields
        log.info("Поля «Дзвінок»/«Потенціал» оброблено в картках: %d", push_fields(cfg, fields))
    return done


def scan_commands(cfg):
    """Команда в Telegram-групі: /scan 0671234567 — розібрати дзвінки цього клієнта за 30 днів."""
    from telegram_out import take_commands, reply, send_result
    from profiles import by_key
    from analyzer import NO_TALK
    for chat, msg, num, text in take_commands(cfg):
        if text.lower().startswith("/report"):
            import report
            day = report.parse_day(text)
            if day:
                report.send(cfg, chat, day)
            else:
                reply(cfg, chat, "Напишіть дату так: /report 22.12.2026", msg)
            continue
        if text.lower().startswith("/status"):
            import alerts
            reply(cfg, chat, alerts.status(cfg), msg)
            continue
        if not num:
            reply(cfg, chat, "Напишіть номер: /scan 0671234567", msg)
            continue
        log.info("Telegram /scan …%s", num[-4:])
        reply(cfg, chat, f"🔎 Перевіряю дзвінки з номером …{num[-7:]} за останні 30 днів. Це займе кілька хвилин.", msg)
        found = []
        today = datetime.now()
        for i in range(30, -1, -1):
            d = (today - timedelta(days=i)).strftime("%d.%m.%Y")
            try:
                found += run_once(cfg, day=d, client=num, skip_seen=False, send_tg=False) or []
            except Exception as e:
                log.exception("/scan %s: %s", d, e)
        talks = [(c, r) for c, r in found if r["category"] != NO_TALK]
        for call, result in talks:
            ins = by_key(cfg, call.get("profile", "partners")).get("insurance_cols", True)
            try:
                send_result(cfg, chat, call, note_text(result, ins))
            except Exception as e:
                log.warning("/scan відповідь не надіслано: %s", e)
        if talks:
            reply(cfg, chat, f"✅ Готово: розібрано розмов — {len(talks)}. Таблиця, примітки й поля в картці оновлені.")
        else:
            reply(cfg, chat, "Розмов із цим номером за 30 днів не знайдено (або вони коротші за 15 секунд).")


def notes_for_day(cfg, day):
    """Примітки за вже розібраними дзвінками дня — без повторного аналізу."""
    from playwright.sync_api import sync_playwright
    from scraper import _open, list_calls
    from crm_note import push_notes
    with sync_playwright() as p:
        ctx, page = _open(p, headless=cfg["binotel"].get("headless", False))
        try:
            page.goto("https://my.binotel.ua/f/pbx/", wait_until="domcontentloaded", timeout=60000)
            calls = list_calls(ctx, cfg, day)
        finally:
            ctx.close()
    items = []
    for c in calls:
        f = Path(f"data/calls/{c['id']}.json")
        if not f.exists() or not c.get("client_id"):
            continue
        r = json.loads(f.read_text(encoding="utf-8")).get("result") or {}
        if r.get("category") and r.get("category") != "НЕМАЄ РОЗМОВИ":
            from profiles import by_key
            ins = by_key(cfg, c.get("profile", "partners")).get("insurance_cols", True)
            items.append((str(c["id"]), c["client_id"], note_text(r, ins), f"{c['datetime']} {c.get('name') or c['phone']}"))
    log.info("За %s розібраних дзвінків із карткою клієнта: %d", day, len(items))
    log.info("Приміток додано: %d", push_notes(cfg, items))


def test_file(cfg, path):
    from analyzer import analyze_call
    call = {"id": "test", "file": path, "short": False}
    transcript, result = analyze_call(call, cfg)
    print("\n=== РАСШИФРОВКА ===\n" + transcript)
    print("\n=== РЕЗУЛЬТАТ ===\n" + json.dumps(result, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description="AI-агент анализа звонков Binotel")
    ap.add_argument("--login", action="store_true")
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--test", metavar="FILE")
    ap.add_argument("--loop", type=int, metavar="MIN")
    ap.add_argument("--date", metavar="ДД.ММ.ГГГГ", help="обработать звонки за конкретный день")
    ap.add_argument("--period", nargs=2, metavar=("С", "ПО"), help="звонки за период, например --period 24.02.2026 11.11.2026")
    ap.add_argument("--force", action="store_true", help="разобрать заново даже уже разобранные звонки")
    ap.add_argument("--client", help="только звонки с этим клиентом (часть имени или телефона)")
    ap.add_argument("--only", metavar="PROFILE", help="partners, clients, mazur или kozak")
    ap.add_argument("--limit", type=int, help="не больше N звонков (для проверки)")
    ap.add_argument("--last", type=int, metavar="N", help="N последних разговоров (до 30 дней назад) (с --only)")
    ap.add_argument("--notes", metavar="ДД.ММ.ГГГГ", help="добавить примечания по уже разобранным звонкам дня")
    args = ap.parse_args()
    cfg = load_cfg()
    import alerts
    alerts.start(cfg, args.loop or 0)

    if args.login:
        from scraper import login
        return login(cfg)
    if args.discover:
        from scraper import discover
        return discover(cfg)
    if args.test:
        return test_file(cfg, args.test)
    if args.notes:
        return notes_for_day(cfg, args.notes.strip())
    if args.last:
        log.info("Проверка: %d последних разговоров (%s)", args.last, args.only or "все")
        return run_once(cfg, only=args.only, limit=args.last, days=30)
    if args.period:
        try:
            p = [datetime.strptime(x.strip(), "%d.%m.%Y").strftime("%d.%m.%Y") for x in args.period]
        except ValueError:
            sys.exit("Даты должны быть в формате ДД.ММ.ГГГГ, например 24.02.2026")
        a, b = (datetime.strptime(x, "%d.%m.%Y") for x in p)
        if a > b:
            a, b = b, a
        log.info("Обработка звонков за период %s – %s (по одному дню)", a.strftime("%d.%m.%Y"), b.strftime("%d.%m.%Y"))
        while a <= b:
            d = a.strftime("%d.%m.%Y")
            log.info("===== День %s =====", d)
            try:
                run_once(cfg, day=d, only=args.only, skip_seen=not args.force, client=args.client)
            except Exception as e:
                log.exception("День %s пропущен из-за ошибки: %s", d, e)
            a += timedelta(days=1)
        log.info("Период готов.")
        return
    if args.date:
        try:
            datetime.strptime(args.date.strip(), "%d.%m.%Y")
        except ValueError:
            sys.exit("Дата должна быть в формате ДД.ММ.ГГГГ, например 13.11.2026")
        log.info("Разовая обработка звонков за %s", args.date.strip())
        return run_once(cfg, day=args.date.strip(), only=args.only, limit=args.limit, client=args.client)
    if args.loop:
        log.info("Режим постоянной работы: проверка каждые %d мин. Остановить — Ctrl+C.", args.loop)
        while True:
            try:
                from telegram_out import hello
                hello(cfg)  # підхоплює нові групи, якщо бота додали пізніше
            except Exception as e:
                log.warning("Telegram: %s", e)
            t0 = time.time()
            try:
                run_once(cfg)
                alerts.ok(cfg, ("login", "binotel"), t0)
            except Exception as e:
                log.exception("Сбой запуска: %s", e)
            try:
                from calendar_out import sync as cal_sync
                n = cal_sync(cfg)
                alerts.ok(cfg, ("calendar",), t0)
                if n:
                    log.info("Календар: нових зустрічей %d", n)
            except Exception as e:
                log.warning("Календар: %s", e)
            end = time.time() + args.loop * 60
            while time.time() < end:  # поки чекаємо — щохвилини перевіряємо команди /scan у Telegram
                try:
                    hello(cfg, quiet=True)  # нову групу підключаємо за хвилину, а не через пів години
                    scan_commands(cfg)
                except Exception as e:
                    log.warning("Telegram /scan: %s", e)
                try:
                    import report
                    report.daily(cfg)
                except Exception as e:
                    log.warning("Звіт: %s", e)
                time.sleep(60)
    run_once(cfg)


if __name__ == "__main__":
    main()
