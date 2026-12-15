"""Работа с личным кабинетом Binotel через браузер (Playwright).

Сессия хранится в папке browser_profile/, поэтому пароль в коде не нужен:
вы один раз входите вручную (python main.py --login), дальше агент
пользуется сохранённой сессией.
"""
import hashlib
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright

from profiles import choose

log = logging.getLogger("scraper")

PROFILE_DIR = Path("browser_profile")
AUDIO_EXT = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/webm": ".webm",
}


def _open(p, headless):
    PROFILE_DIR.mkdir(exist_ok=True)
    ctx = p.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        headless=headless,
        accept_downloads=True,
        locale="ru-RU",
        viewport={"width": 1400, "height": 900},
    )
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page


def parse_duration(text):
    """'00:02:15' / '2:15' / '135' / '2 мин 15 с' -> секунды."""
    if not text:
        return None
    text = text.strip()
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", text):
        sec = 0
        for part in text.split(":"):
            sec = sec * 60 + int(part)
        return sec
    if re.fullmatch(r"\d+", text):
        return int(text)
    m = re.search(r"(\d+)\s*мин", text)
    s = re.search(r"(\d+)\s*(с|сек)", text)
    if m or s:
        return (int(m.group(1)) * 60 if m else 0) + (int(s.group(1)) if s else 0)
    return None


def _cell(row, selector):
    if not selector:
        return ""
    loc = row.locator(selector)
    if loc.count() == 0:
        return ""
    return " ".join(loc.first.inner_text().split())


def login(cfg):
    with sync_playwright() as p:
        ctx, page = _open(p, headless=False)
        page.goto(cfg["binotel"]["start_url"])
        input("\nВойдите в кабинет Binotel в открывшемся окне браузера,\n"
              "затем вернитесь сюда и нажмите Enter... ")
        ctx.close()
    print("Сессия сохранена в папке browser_profile/.")


def discover(cfg):
    """Сохраняет скриншот, HTML и сетевые ответы страницы журнала звонков —
    по ним настраиваются селекторы в config.yaml."""
    out = Path("debug")
    out.mkdir(exist_ok=True)
    with sync_playwright() as p:
        ctx, page = _open(p, headless=False)
        responses = []
        page.on("response", lambda r: responses.append(r))
        url = cfg["binotel"].get("calls_url") or ""
        page.goto(url if url.startswith("http") else cfg["binotel"]["start_url"])
        input("\nОткройте журнал/историю звонков, при необходимости выберите дату,\n"
              "нажмите воспроизведение одной записи. Затем нажмите Enter здесь... ")
        page.screenshot(path=str(out / "calls.png"), full_page=True)
        (out / "calls.html").write_text(page.content(), encoding="utf-8")
        (out / "calls_url.txt").write_text(page.url, encoding="utf-8")
        audio, n = [], 0
        for r in responses:
            ct = r.headers.get("content-type", "")
            if ct.startswith("audio/"):
                audio.append(r.url)
            elif "json" in ct:
                try:
                    body = r.text()
                except Exception:
                    continue
                (out / f"net_{n:03}.json").write_text(r.url + "\n" + body[:300000], encoding="utf-8")
                n += 1
        (out / "audio_urls.txt").write_text("\n".join(audio), encoding="utf-8")
        ctx.close()
    print(f"Готово: папка debug/ (скриншот, HTML, {n} JSON-ответов, {len(audio)} ссылок на аудио).")
    print(f"Адрес страницы журнала: {(out / 'calls_url.txt').read_text(encoding='utf-8')}")


def _download(ctx, page, rec, mode, dest_base):
    if mode == "href":
        href = rec.get_attribute("href") or rec.get_attribute("data-src") or rec.get_attribute("src")
        if not href:
            raise RuntimeError("у элемента записи нет href/src")
        resp = ctx.request.get(urljoin(page.url, href))
        if not resp.ok:
            raise RuntimeError(f"не удалось скачать запись: HTTP {resp.status}")
        ct = resp.headers.get("content-type", "").split(";")[0].strip()
        path = dest_base.with_suffix(AUDIO_EXT.get(ct, ".mp3"))
        path.write_bytes(resp.body())
        return path
    with page.expect_download(timeout=60000) as dl:
        rec.click()
    d = dl.value
    path = dest_base.with_suffix(Path(d.suggested_filename).suffix or ".mp3")
    d.save_as(str(path))
    return path


API_URL = ("https://my.binotel.ua/b/main/?module=cdrs&mbav=1&callType={ctype}"
           "&startDate={d1}&stopDate={d2}&showWithoutFilters=")
PAGE_URL = "https://my.binotel.ua/f/pbx/#/calls/{page}?callType={ctype}&showWithoutFilters=&startDate={d1}&stopDate={d2}"


DEFAULT_CALL_TYPES = [
    {"type": "internal", "page": "internal", "label": "вхідний"},
    {"type": "external", "page": "external", "label": "вихідний"},
]


def _fmt_dur(sec):
    return f"{sec // 60}:{sec % 60:02d}"


def _api_calls(ctx, ctype, d1, d2):
    """Список звонков через внутренний API кабинета (с вашей сессией)."""
    calls, seen_ids, last_id = [], set(), None
    for _ in range(50):  # защита от бесконечного цикла
        url = API_URL.format(ctype=ctype, d1=d1, d2=d2)
        if last_id:
            url += f"&lastCallIdForPagination={last_id}"
        resp = ctx.request.get(url)
        try:
            data = resp.json()
        except Exception:
            raise RuntimeError("Binotel не отдал список звонков — похоже, сессия истекла. "
                               "Запустите 2_login_binotel")
        if data.get("status") != "success":
            raise RuntimeError(f"Binotel вернул ошибку: {str(data)[:200]}")
        batch = data.get("pageData", {}).get("listOfCalls", []) or []
        fresh = [c for c in batch if c.get("generalCallID") not in seen_ids]
        if not fresh:
            break
        for c in fresh:
            seen_ids.add(c.get("generalCallID"))
        calls += fresh
        last_id = data.get("pageData", {}).get("lastCallIdForPagination")
        if not last_id or len(batch) < 20:
            break
    return calls


CRM = "https://my.binotel.ua/b/smartcrm"


class ClientTypes:
    """Дані картки клієнта SmartCRM: «Тип клієнта» і «Відповідальний»."""

    def __init__(self, ctx):
        self.ctx, self.field_id, self.options, self.cache, self.emps = ctx, None, {}, {}, {}
        h = {"X-Requested-With": "XMLHttpRequest"}
        try:
            for f in ctx.request.get(CRM + "/field/customer", headers=h).json():
                if str(f.get("name", "")).strip().lower() == "тип клієнта":
                    self.field_id = f["id"]
                    self.options = {str(o["id"]): o["listValue"] for o in (f.get("option") or {}).get("list", [])}
        except Exception as e:
            log.warning("Не вдалося прочитати поля карток CRM: %s", e)
        try:
            self.emps = {str(e["id"]): e.get("name", "") for e in ctx.request.get(CRM + "/employee", headers=h).json()}
        except Exception as e:
            log.warning("Не вдалося прочитати список співробітників CRM: %s", e)

    def card(self, client_id):
        if not client_id:
            return {"type": "", "responsible": ""}
        if client_id not in self.cache:
            res = {"type": "", "responsible": ""}
            try:
                data = self.ctx.request.get(f"{CRM}/client/{client_id}", headers={"X-Requested-With": "XMLHttpRequest"}).json()
                res["responsible"] = self.emps.get(str(data.get("assignedToEmployeeID")), "")
                for f in data.get("fields") or []:
                    if f.get("id") == self.field_id:
                        res["type"] = ", ".join(self.options.get(str(v), str(v)) for v in (f.get("value") or []))
            except Exception as e:
                log.warning("Картка %s: не вдалося прочитати: %s", client_id, e)
            self.cache[client_id] = res
        return self.cache[client_id]


def _to_call(c, ctype_label):
    ts = int(c.get("startTime") or 0)
    sec = int(c.get("billsec") or 0)
    cust = (c.get("customerData") or {}).get("name") or ""
    emp = (c.get("employeeData") or {}).get("name") or c.get("internalNumber", "")
    phone = c.get("externalNumber", "")
    return {
        "id": str(c.get("generalCallID")),
        "datetime": datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M") if ts else "",
        "phone": f"{phone} {cust}".strip() if cust else phone,
        "employee": f"{emp} ({ctype_label})",
        "employee_name": emp,
        "name": cust,
        "phone_number": phone,
        "client_id": str((c.get("customerData") or {}).get("id") or ""),
        "duration": _fmt_dur(sec),
        "duration_sec": sec,
        "file": None,
        "short": False,
        "_has_record": c.get("recordingStatus") == "uploaded",
        "_disposition": c.get("disposition", ""),
    }


def _is_audio(r):
    return (".mp3" in r.url.split("?")[0]
            or r.headers.get("content-type", "").startswith("audio/"))


def _first_visible(page, selectors):
    for sel in selectors:
        loc = page.locator(sel)
        for i in range(min(loc.count(), 10)):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    return el
            except Exception:
                pass
    return None


PLAY_SELECTORS = ["bnt-figma-icon[name*='play']", "[class*='play-button']", "[class*='play']:not(tr):not(td)",
                  "button[aria-label*='lay']"]
MORE_SELECTORS = ["bnt-figma-icon[name*='more']", "bnt-figma-icon[name*='dots']", "bnt-figma-icon[name*='menu']",
                  "[class*='more']", "[class*='dots']", "[class*='kebab']"]


def _save_debug(page, call_id, net):
    try:
        page.screenshot(path=f"logs/fail_{call_id}.png")
        Path(f"logs/fail_{call_id}.html").write_text(page.content(), encoding="utf-8")
        Path(f"logs/fail_{call_id}_net.txt").write_text("\n".join(net), encoding="utf-8")
    except Exception:
        pass


def _download_record(ctx, page, call_id, dest_base):
    row = page.locator(f'tr[data-general-call-id="{call_id}"]')
    for _ in range(6):  # строка может быть ниже — подгружаем прокруткой
        if row.count():
            break
        page.mouse.wheel(0, 5000)
        page.wait_for_timeout(1500)
    if not row.count():
        raise RuntimeError("строка звонка не найдена на странице")
    row.first.scroll_into_view_if_needed()

    net, audio = [], []

    def on_resp(r):
        if not any(x in r.url for x in ("sentry", "/assets/", ".svg", ".woff", ".png")):
            net.append(f"{r.status} {r.headers.get('content-type', '')} {r.url[:300]}")
        if _is_audio(r) and not r.url.startswith("blob:"):
            audio.append(r.url)

    page.on("response", on_resp)
    path = dest_base.with_suffix(".mp3")
    try:
        # 1) открыть плеер кликом по 🔊
        row.first.locator(".vats-volume").first.click()
        page.wait_for_timeout(5000)
        # 2) если аудио ещё не загрузилось — нажать ▶ в плеере
        if not audio:
            btn = _first_visible(page, PLAY_SELECTORS)
            if btn:
                btn.click()
                for _ in range(10):
                    if audio:
                        break
                    page.wait_for_timeout(1000)
        if audio:
            resp = ctx.request.get(audio[-1])
            if not resp.ok:
                raise RuntimeError(f"не удалось скачать запись: HTTP {resp.status}")
            path.write_bytes(resp.body())
            return path
        # 3) запасной путь: меню ⋮ → «Завантажити запис»
        more = _first_visible(page, MORE_SELECTORS)
        if more:
            more.click()
            page.wait_for_timeout(800)
            item = page.get_by_text("Завантажити запис")
            if item.count():
                with page.expect_download(timeout=30000) as dl:
                    item.first.click()
                dl.value.save_as(str(path))
                return path
        _save_debug(page, call_id, net)
        raise RuntimeError("не удалось получить запись — снимок сохранён в logs/")
    finally:
        page.remove_listener("response", on_resp)
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)


def _ts(call):
    try:
        return datetime.strptime(call["datetime"], "%d.%m.%Y %H:%M")
    except Exception:
        return datetime.min


def fetch_new_calls(cfg, seen, rec_dir, day=None, ignore_seen=False, only=None, limit=None, days=None, period=None, client=None):
    """Возвращает список новых звонков с записями (уже скачанными).
    limit — взять не больше N самых свежих подходящих разговоров."""
    b = cfg["binotel"]
    rec_dir.mkdir(parents=True, exist_ok=True)
    min_sec = cfg.get("min_duration_sec", 15)
    if period:  # период: (с, по), например ("24.02.2026", "11.11.2026")
        d1, d2 = period
    elif day:  # конкретная дата, например 13.11.2026
        d1 = d2 = datetime.strptime(day, "%d.%m.%Y").strftime("%d.%m.%Y")
    else:
        days = int(days or b.get("lookback_days", 1))
        today = datetime.now()
        d1 = (today - timedelta(days=days)).strftime("%d.%m.%Y")
        d2 = today.strftime("%d.%m.%Y")
    log.info("Период: %s – %s", d1, d2)
    result = []
    with sync_playwright() as p:
        ctx, page = _open(p, headless=b.get("headless", False))
        try:
            page.goto("https://my.binotel.ua/f/pbx/", wait_until="domcontentloaded", timeout=60000)
            types = ClientTypes(ctx)
            ctypes = b.get("call_types") or DEFAULT_CALL_TYPES
            # Дні для перегляду: при --last ідемо по одному дню назад, поки не набереться N
            # Binotel отдаёт не больше 150 звонков на один запрос, поэтому период режем по дням
            if limit and not day and not period:
                today = datetime.now()
                windows = [((today - timedelta(days=i)).strftime("%d.%m.%Y"),) * 2 for i in range(int(days or 30))]
            elif period:
                start, end = datetime.strptime(d1, "%d.%m.%Y"), datetime.strptime(d2, "%d.%m.%Y")
                windows, a = [], start
                while a <= end:
                    windows.append((a.strftime("%d.%m.%Y"),) * 2)
                    a += timedelta(days=1)
            elif not day:  # обычная проверка: вчера и сегодня — каждый день отдельным запросом
                a, end = datetime.strptime(d1, "%d.%m.%Y"), datetime.strptime(d2, "%d.%m.%Y")
                windows = []
                while a <= end:
                    windows.append((a.strftime("%d.%m.%Y"),) * 2)
                    a += timedelta(days=1)
            else:
                windows = [None]
            todo, taken = {}, 0
            from collections import Counter
            who = Counter()
            for win in windows:
                if limit and taken >= limit:
                    break
                q1, q2 = win if win else (d1, d2)
                cands = []
                for t in ctypes:
                    raw = _api_calls(ctx, t["type"], q1, q2)
                    log.info("%s – %s %s: всего записей в журнале %d", q1, q2, t["label"], len(raw))
                    if len(raw) >= 150:
                        log.warning("ВНИМАНИЕ: за %s Binotel отдал %d записей — это его предел, часть звонков могла не попасть", q1, len(raw))
                    for c in raw:
                        call = _to_call(c, t["label"])
                        if call["_disposition"].startswith("SMS"):
                            continue
                        who[call["employee_name"] or "—"] += 1
                        if call["id"] in seen and not ignore_seen:
                            continue
                        if call["duration_sec"] < min_sec or not call["_has_record"]:
                            continue  # пропущенный/короткий/без записи — анализировать нечего
                        cands.append((t, call))
                cands.sort(key=lambda x: _ts(x[1]), reverse=True)  # найсвіжіші спочатку
                for t, call in cands:
                    if limit and taken >= limit:
                        break
                    prof = choose(cfg, call, types)
                    if client and client.lower() not in f'{call.get("name", "")} {call.get("phone", "")}'.lower():
                        continue  # нужен конкретный клиент
                    if not prof or (only and prof["key"] != only):
                        continue  # не наш менеджер
                    call["profile"] = prof["key"]
                    log.info("Беремо %s %s -> %s", call["datetime"], call.get("name") or call["phone"], prof["sheet"])
                    todo.setdefault((t["type"], q1, q2), (t, []))[1].append(call)
                    taken += 1
            if not taken:  # нічого не підійшло — показуємо, хто взагалі дзвонив
                lines = [f"{e} — {n}" for e, n in who.most_common()]
                Path("logs").mkdir(exist_ok=True)
                Path("logs/cards.txt").write_text("\n".join(lines), encoding="utf-8")
                log.info("Жодна розмова не підійшла. Хто дзвонив за період:\n  %s", "\n  ".join(lines))
            log.info("Разговоров для анализа: %d", taken)
            for (ctype, q1, q2), (t, lst) in todo.items():
                try:
                    page.goto("about:blank")
                    page.goto(PAGE_URL.format(page=t["page"], ctype=t["type"], d1=q1, d2=q2),
                              wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_selector("tr[data-general-call-id]", timeout=60000)
                    page.wait_for_timeout(2000)
                except Exception as e:
                    log.warning("%s: не удалось открыть журнал: %s", t["label"], e)
                    continue
                for call in lst:
                    try:
                        call["file"] = str(_download_record(ctx, page, call["id"], rec_dir / call["id"]))
                        result.append(call)
                    except Exception as e:
                        log.warning("Звонок %s (%s): %s", call["datetime"], call["phone"], e)
        finally:
            ctx.close()
    log.info("Новых звонков с записью: %d", len(result))
    return result


def list_calls(ctx, cfg, day):
    """Дзвінки за день без завантаження записів (для приміток за вже розібраними дзвінками)."""
    b = cfg["binotel"]
    d = datetime.strptime(day, "%d.%m.%Y").strftime("%d.%m.%Y")
    out, types = [], ClientTypes(ctx)
    for t in b.get("call_types") or DEFAULT_CALL_TYPES:
        for c in _api_calls(ctx, t["type"], d, d):
            call = _to_call(c, t["label"])
            if call["_disposition"].startswith("SMS"):
                continue
            prof = choose(cfg, call, types)
            if not prof:
                continue
            call["profile"] = prof["key"]
            out.append(call)
    return out
