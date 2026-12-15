"""Додавання примітки в картку клієнта Binotel (SmartCRM) через браузер."""
import json
import logging
from pathlib import Path
from urllib.parse import unquote

log = logging.getLogger("crm_note")
CARD = "https://my.binotel.ua/f/smartcrm/#/clients/{id}"
LIMIT = 2000  # обмеження поля «Примітка»


def fit(text):
    if len(text) <= LIMIT:
        return text
    return text[:LIMIT - 1].rstrip() + "…"


def _first(page, getters):
    for g in getters:
        try:
            loc = g()
            if loc.count():
                for i in range(loc.count() - 1, -1, -1):
                    if loc.nth(i).is_visible():
                        return loc.nth(i)
        except Exception:
            pass
    return None


def add_note(ctx, page, client_id, text, shots=None):
    """Повертає id нової примітки або кидає помилку."""
    text = fit(text)
    page.goto("about:blank")
    page.goto(CARD.format(id=client_id), wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector("text=Завдання та примітки", timeout=60000)
    page.wait_for_timeout(1500)
    tab = _first(page, [lambda: page.get_by_role("tab", name="Примітка", exact=True),
                        lambda: page.get_by_text("Примітка", exact=True)])
    if not tab:
        raise RuntimeError("не знайшов вкладку «Примітка» в картці")
    tab.click()
    page.wait_for_timeout(600)
    box = _first(page, [lambda: page.get_by_placeholder("Введення тексту"),
                        lambda: page.locator("textarea"),
                        lambda: page.locator("[contenteditable=true]")])
    if not box:
        raise RuntimeError("не знайшов поле для тексту примітки")
    box.click()
    box.fill(text)
    page.wait_for_timeout(400)
    if shots:
        page.screenshot(path=f"{shots}_before.png")
    btn = _first(page, [lambda: page.get_by_role("button", name="Додати", exact=True),
                        lambda: page.get_by_text("Додати", exact=True)])
    if not btn:
        raise RuntimeError("не знайшов кнопку «Додати»")

    def is_save(r):
        return r.request.method in ("POST", "PUT") and "/b/smartcrm/" in r.url and "note" in r.url.lower()

    with page.expect_response(is_save, timeout=30000) as info:
        btn.click()
    resp = info.value
    req = resp.request
    try:
        body = resp.text()
    except Exception:
        body = ""
    # запам'ятовуємо формат запиту — знадобиться, щоб пізніше писати примітки без кліків
    Path("logs").mkdir(exist_ok=True)
    Path("logs/note_api.json").write_text(json.dumps({
        "method": req.method, "url": req.url, "post": req.post_data,
        "status": resp.status, "resp": body[:3000]}, ensure_ascii=False, indent=1), encoding="utf-8")
    if resp.status >= 400:
        raise RuntimeError(f"Binotel не зберіг примітку: HTTP {resp.status} {body[:200]}")
    page.wait_for_timeout(1500)
    if shots:
        page.screenshot(path=f"{shots}_after.png")
    return body


NOTE_API = "https://my.binotel.ua/b/smartcrm/note"
NOTED = Path("data/noted.json")


def load_noted():
    if NOTED.exists():
        return set(json.loads(NOTED.read_text(encoding="utf-8")))
    noted = set()
    if Path("logs/test_note_after.png").exists():
        noted.add("6991104291")  # тестова примітка Шерегію вже додана вручну
    return noted


def save_noted(noted):
    NOTED.parent.mkdir(parents=True, exist_ok=True)
    NOTED.write_text(json.dumps(sorted(noted)), encoding="utf-8")


def post_note(ctx, client_id, text):
    """Додає примітку тим самим запитом, що й кнопка «Додати» в картці."""
    text = fit(text).replace("\r\n", "\n").replace("\n", "\r\n")
    xsrf = next((c["value"] for c in ctx.cookies("https://my.binotel.ua") if c["name"] == "XSRF-TOKEN"), None)
    if not xsrf:
        raise RuntimeError("немає токена сесії Binotel — запустіть 2_login_binotel")
    resp = ctx.request.post(NOTE_API, multipart={"id": "0", "objectId": str(client_id), "type": "client", "comment": text},
                            headers={"X-XSRF-TOKEN": unquote(xsrf), "X-Requested-With": "XMLHttpRequest",
                                     "Accept": "application/json, text/plain, */*",
                                     "Referer": CARD.format(id=client_id)})
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status}: {resp.text()[:200]}")
    try:
        data = resp.json()
    except Exception:
        raise RuntimeError("Binotel відповів не JSON — можливо, сесія закінчилась")
    if not data.get("comment"):
        raise RuntimeError(f"неочікувана відповідь: {str(data)[:200]}")
    return data


def push_notes(cfg, items):
    """items: [(call_id, client_id, text, label)]. Повертає кількість доданих приміток."""
    from playwright.sync_api import sync_playwright
    noted = load_noted()
    items = [it for it in items if it[0] not in noted and it[1]]
    if not items:
        return 0
    ok = 0
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context("browser_profile", headless=cfg["binotel"].get("headless", False),
                                                   locale="uk-UA", viewport={"width": 1400, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto("https://my.binotel.ua/f/smartcrm/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            for call_id, client_id, text, label in items:
                try:
                    try:
                        post_note(ctx, client_id, text)
                    except Exception as e:
                        log.warning("Примітка через запит не пройшла (%s), пробую через картку", e)
                        add_note(ctx, page, client_id, text)
                    noted.add(call_id); save_noted(noted); ok += 1
                    log.info("Примітку додано: %s", label)
                except Exception as e:
                    log.warning("Не вдалося додати примітку (%s): %s", label, e)
        finally:
            ctx.close()
    return ok
