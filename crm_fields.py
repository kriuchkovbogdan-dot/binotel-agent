"""Поля картки клієнта SmartCRM: «Дзвінок» і «Потенціал».
Ставимо через саму картку (як людина: клік по полю -> вибір значення)."""
import json
import logging
from pathlib import Path

log = logging.getLogger("crm_fields")
CARD = "https://my.binotel.ua/f/smartcrm/#/clients/{id}"

# група з аналізу -> значення поля «Потенціал» у Binotel
POTENTIAL = {
    "VIP ПОТЕНЦІАЛ": "VIP потенціал",
    "ГОТОВИЙ РОЗБИРАТИСЬ": "ГОТОВИЙ РОЗБИРАТИСЬ",
    "ПРОІНФОРМОВАНИЙ": "ПРОІНФОРМОВАНИЙ",
    "НЕГАТИВ": "НЕГАТИВ",
    "НЕ ГОТОВИЙ ПРАЦЮВАТИ": "НЕ ГОТОВИЙ ПРАЦЮВАТИ",
}


def _norm(s):
    return " ".join(str(s or "").upper().split())


def potential_for(category):
    c = _norm(category)
    for k, v in POTENTIAL.items():
        if _norm(k) == c:
            return v
    return None


def _row_value(page, label):
    """Елемент зі значенням поля праворуч від підпису (наприклад «Дзвінок»)."""
    lab = page.get_by_text(label, exact=True)
    for i in range(lab.count()):
        el = lab.nth(i)
        if not el.is_visible():
            continue
        # піднімаємось до рядка поля, де є і підпис, і значення
        for depth in range(1, 6):
            row = el.locator("xpath=" + "/".join([".."] * depth))
            try:
                box = row.bounding_box()
            except Exception:
                box = None
            if box and box["width"] > 250:
                return row, el
    return None, None


def _set_one(page, label, value, net, shots=None):
    row, lab = _row_value(page, label)
    if row is None:
        raise RuntimeError(f"не знайшов поле «{label}» у картці")
    current = row.inner_text()
    if _norm(value) in _norm(current.replace(label, "")):
        log.info("  %s уже = %s", label, value)
        return False
    lb = lab.bounding_box()
    rb = row.bounding_box()
    # клік у праву частину рядка — там значення/стрілка списку
    page.mouse.click(rb["x"] + rb["width"] - 60, lb["y"] + lb["height"] / 2)
    page.wait_for_timeout(1200)
    if shots:
        page.screenshot(path=f"{shots}_{label}_open.png")
    opt = None
    for cand in (page.get_by_role("option", name=value, exact=True),
                 page.locator("li", has_text=value),
                 page.get_by_text(value, exact=True)):
        try:
            for i in range(cand.count() - 1, -1, -1):
                el = cand.nth(i)
                if el.is_visible():
                    b = el.bounding_box()
                    if b and abs(b["y"] - lb["y"]) > 5:  # не сам рядок, а пункт списку
                        opt = el
                        break
        except Exception:
            pass
        if opt:
            break
    if not opt:
        page.keyboard.press("Escape")
        raise RuntimeError(f"не знайшов значення «{value}» у списку поля «{label}»")
    n0 = len(net)
    opt.click()
    page.wait_for_timeout(2000)
    saves = [x for x in net[n0:] if x["method"] != "GET"]
    if not saves:  # деякі форми зберігають лише після кнопки
        btn = page.get_by_role("button", name="Зберегти")
        if btn.count() and btn.first.is_visible():
            btn.first.click()
            page.wait_for_timeout(2000)
    if shots:
        page.screenshot(path=f"{shots}_{label}_done.png")
    return True


def set_fields(ctx, page, client_id, values, shots=None):
    """values: {"Дзвінок": "Так", "Потенціал": "НЕГАТИВ"}. Повертає список змінених полів."""
    net = []

    def on_resp(r):
        try:
            if r.request.resource_type in ("xhr", "fetch"):
                item = {"method": r.request.method, "url": r.url, "status": r.status}
                if r.request.method != "GET":
                    item["post"] = (r.request.post_data or "")[:3000]
                    item["resp"] = r.text()[:3000]
                net.append(item)
        except Exception:
            pass

    page.on("response", on_resp)
    changed = []
    try:
        page.goto("about:blank")
        page.goto(CARD.format(id=client_id), wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("text=Потенціал", timeout=60000)
        page.wait_for_timeout(1500)
        for label, value in values.items():
            if value and _set_one(page, label, value, net, shots):
                changed.append(label)
    finally:
        page.remove_listener("response", on_resp)
        Path("logs").mkdir(exist_ok=True)
        Path("logs/fields_api.json").write_text(json.dumps(net, ensure_ascii=False, indent=1), encoding="utf-8")
    return changed


API = "https://my.binotel.ua/b/smartcrm"


def _headers(ctx, client_id):
    from urllib.parse import unquote
    xsrf = next((c["value"] for c in ctx.cookies("https://my.binotel.ua") if c["name"] == "XSRF-TOKEN"), None)
    if not xsrf:
        raise RuntimeError("немає токена сесії Binotel — запустіть 2_login_binotel")
    return {"X-XSRF-TOKEN": unquote(xsrf), "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/plain, */*", "Content-Type": "application/json",
            "Referer": CARD.format(id=client_id)}


class FieldDefs:
    """Поля карток: назва -> id, і значення списку -> id варіанту."""

    def __init__(self, ctx):
        r = ctx.request.get(API + "/field/customer", headers={"X-Requested-With": "XMLHttpRequest"})
        self.all = r.json()
        self.by_name = {_norm(f["name"]): f for f in self.all}

    def ids(self, label, value):
        f = self.by_name.get(_norm(label))
        if not f:
            raise RuntimeError(f"у картках немає поля «{label}»")
        for o in (f.get("option") or {}).get("list", []):
            if _norm(o["listValue"]) == _norm(value):
                return f["id"], str(o["id"])
        raise RuntimeError(f"у полі «{label}» немає значення «{value}»")


def api_set(ctx, defs, client_id, values):
    """Той самий запит, що робить картка при зміні поля. Повертає змінені поля."""
    h = _headers(ctx, client_id)
    cur = ctx.request.get(f"{API}/client/{client_id}", headers=h).json()
    if not isinstance(cur, dict) or str(cur.get("id")) != str(client_id):
        raise RuntimeError("не вдалося прочитати картку")
    if cur.get("tags"):
        raise RuntimeError("у картки є мітки — змінюю через саму картку, щоб їх не зачепити")
    have = {f["id"]: (f.get("value") or [None])[0] for f in cur.get("fields") or []}
    want, changed = {}, []
    for label, value in values.items():
        if not value:
            continue
        fid, oid = defs.ids(label, value)
        if str(have.get(fid)) != oid:
            want[fid] = oid
            changed.append(label)
    if not want:
        return []
    fields = []
    for f in defs.all:
        v = want.get(f["id"], have.get(f["id"]))
        fields.append({"fieldId": f["id"], "value": None if v is None else str(v)})
    body = {"id": cur["id"], "gender": cur.get("gender", "none"),
            "assignedToEmployeeID": cur.get("assignedToEmployeeID"), "name": cur.get("name", ""),
            "tags": [], "numbers": [{"id": n["id"], "value": n["value"]} for n in cur.get("numbers") or []],
            "fields": fields}
    r = ctx.request.post(f"{API}/client/{client_id}?_method=PUT", data=json.dumps(body, ensure_ascii=False), headers=h)
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status}: {r.text()[:200]}")
    got = {f["id"]: (f.get("value") or [None])[0] for f in (r.json().get("fields") or [])}
    for fid, oid in want.items():
        if str(got.get(fid)) != oid:
            raise RuntimeError("Binotel не зберіг значення")
    return changed


def push_fields(cfg, items):
    """items: [(client_id, {"Дзвінок": "Так", "Потенціал": ...}, label, ts)].
    На одного клієнта береться найсвіжіший дзвінок."""
    latest = {}
    for client_id, values, label, ts in items:
        if client_id and (client_id not in latest or ts >= latest[client_id][2]):
            latest[client_id] = (values, label, ts)
    if not latest:
        return 0
    from playwright.sync_api import sync_playwright
    from scraper import _open
    done = 0
    with sync_playwright() as p:
        ctx, page = _open(p, headless=cfg["binotel"].get("headless", False))
        try:
            page.goto("https://my.binotel.ua/f/smartcrm/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            defs = FieldDefs(ctx)
            for client_id, (values, label, ts) in latest.items():
                try:
                    try:
                        ch = api_set(ctx, defs, client_id, values)
                    except Exception as e:
                        log.info("Поля через запит не вийшло (%s), ставлю через картку", e)
                        ch = set_fields(ctx, page, client_id, values)
                    log.info("Поля картки %s: %s", label, ", ".join(f"{k}={values[k]}" for k in ch) or "вже стояли")
                    done += 1
                except Exception as e:
                    log.warning("Поля картки %s не змінено: %s", label, e)
        finally:
            ctx.close()
    return done
