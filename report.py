"""Звіт за день у Telegram-групу, в назві якої є «Звіт» (або «Отчёт»).

Надсилається сам щовечора о REPORT_HOUR (типово 20, час Києва), один раз на день.
У цій групі працює і команда: /report — за сьогодні, /report вчора, /report 22.12.2026.
"""
import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("report")
STATE = Path("data/report_sent.json")
CALLS = Path("data/calls")
HOT = ("VIP ПОТЕНЦІАЛ", "ГОТОВИЙ РОЗБИРАТИСЬ")
GROUPS = [("VIP ПОТЕНЦІАЛ", "⭐ VIP"), ("ГОТОВИЙ РОЗБИРАТИСЬ", "🔥 Готові розбиратись"),
          ("ПРОІНФОРМОВАНИЙ", "ℹ️ Проінформовані"), ("НЕ ГОТОВИЙ ПРАЦЮВАТИ", "➖ Не готові"),
          ("НЕГАТИВ", "⛔ Негатив")]


def day_calls(day):
    """Розібрані розмови за день (ДД.ММ.РРРР), за часом дзвінка."""
    from analyzer import NO_TALK
    out = []
    for f in CALLS.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            call, res = d["call"], d["result"]
        except Exception:
            continue
        if str(call.get("datetime", "")).startswith(day) and res.get("category") != NO_TALK:
            out.append((call, res))
    return sorted(out, key=lambda x: x[0]["datetime"])


def _dur(sec):
    m = round(sec / 60)
    return f"{m // 60} год {m % 60} хв" if m >= 60 else f"{m} хв"


def _counts(items):
    n = {}
    for _, r in items:
        n[r["category"]] = n.get(r["category"], 0) + 1
    return [f"{label} — {n[g]}" for g, label in GROUPS if n.get(g)]


def _who(call):
    phone = call.get("phone_number") or call.get("phone") or ""
    name = call.get("name") or ""
    return ", ".join(x for x in (name, phone) if x) or "Без імені"


def build(day):
    """Текст звіту як список блоків."""
    from telegram_out import NAMES, CARD
    items = day_calls(day)
    if not items:
        return [f"📊 Звіт за {day}\n\nРозмов за цей день немає."]
    total = sum(int(c.get("duration_sec") or 0) for c, _ in items)
    blocks = [f"📊 Звіт за {day}\n\nРозмов — {len(items)}, разом {_dur(total)}\n" + "\n".join(_counts(items))]
    by = {}
    for c, r in items:
        by.setdefault(c.get("profile", "partners"), []).append((c, r))
    for prof, lst in sorted(by.items(), key=lambda x: -len(x[1])):
        sec = sum(int(c.get("duration_sec") or 0) for c, _ in lst)
        blocks.append(f"👤 {NAMES.get(prof, prof)}: розмов — {len(lst)}, {_dur(sec)}\n" + "\n".join(_counts(lst)))
    meet = [(c, r) for c, r in items if r.get("meeting_date")]
    if meet:
        blocks.append("📅 Призначені зустрічі — " + str(len(meet)))
        for c, r in meet:
            when = f"{r['meeting_date']} {r.get('meeting_time') or ''}".strip()
            blocks.append(f"• {when} — {_who(c)} ({NAMES.get(c.get('profile'), '')})")
    hot = sorted(((c, r) for c, r in items if r["category"] in HOT), key=lambda x: HOT.index(x[1]["category"]))
    if hot:
        blocks.append("🔥 Кому приділити увагу — " + str(len(hot)))
        for c, r in hot:
            mark = "⭐" if r["category"] == HOT[0] else "•"
            s = f"{mark} {_who(c)} ({NAMES.get(c.get('profile'), '')})"
            if r.get("next_step"):
                s += "\n" + r["next_step"][:300]
            if c.get("client_id"):
                s += "\n" + CARD.format(id=c["client_id"])
            blocks.append(s)
    return blocks


def messages(blocks, limit=4000):
    """Склеює блоки в повідомлення, не довші за ліміт Telegram."""
    out, cur = [], ""
    for b in blocks:
        b = b[:limit]
        if cur and len(cur) + len(b) + 2 > limit:
            out.append(cur)
            cur = b
        else:
            cur = f"{cur}\n\n{b}" if cur else b
    return out + [cur] if cur else out


def send(cfg, chat, day):
    from telegram_out import reply
    for text in messages(build(day)):
        reply(cfg, chat, text)


def parse_day(text):
    """'/report вчора' | '/report 22.12.2026' | '/report' -> ДД.ММ.РРРР або None."""
    arg = " ".join(text.split()[1:]).strip().lower()
    now = datetime.now()
    if not arg or arg in ("сьогодні", "сегодня"):
        return now.strftime("%d.%m.%Y")
    if arg in ("вчора", "вчера"):
        return (now - timedelta(days=1)).strftime("%d.%m.%Y")
    try:
        return datetime.strptime(arg, "%d.%m.%Y").strftime("%d.%m.%Y")
    except ValueError:
        return None


def daily(cfg):
    """Викликається щохвилини: надсилає звіт за сьогодні, коли настав час."""
    now = datetime.now()
    if now.hour < int(os.environ.get("REPORT_HOUR", "20")):
        return
    day = now.strftime("%d.%m.%Y")
    if STATE.exists() and json.loads(STATE.read_text(encoding="utf-8")).get("day") == day:
        return
    from telegram_out import report_chat
    chat = report_chat(cfg)
    if not chat:
        return
    send(cfg, chat, day)
    STATE.write_text(json.dumps({"day": day}), encoding="utf-8")
    log.info("Звіт за %s надіслано", day)
