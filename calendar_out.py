"""Зустрічі з таблиці -> Google Календар.

Кожні 30 хвилин агент переглядає листи Катуніна (Потенційні партнери), Грубеляса і Крючкова
і для кожного дзвінка за останні 3 дні (CALENDAR_CALL_DAYS), де призначили зустріч, створює подію в календарі. Один раз на дзвінок.

Налаштування:
  GOOGLE_CALENDAR_ID — id календаря (Налаштування календаря -> «Інтегрувати календар» -> Ідентифікатор календаря).
  Календар треба відкрити для email сервісного акаунта (той самий, якому відкрита таблиця) з правом
  «Вносити зміни в події».
  Можна окремий календар на менеджера: CALENDAR_PARTNERS, CALENDAR_MAZUR, CALENDAR_KOZAK, CALENDAR_GRUBELYAS, CALENDAR_CLIENTS.
"""
import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger("calendar")
SENT = Path("data/calendar_sent.json")
TZ = "Europe/Kyiv"
API = "https://www.googleapis.com/calendar/v3/calendars/{cal}/events"
NAMES = {"partners": "Катунін", "mazur": "Мазур", "kozak": "Козак", "clients": "Деркач",
         "grubelyas": "Грубеляс", "kryuchkov": "Крючков"}
# у спільний календар — лише ці менеджери, кожен своїм кольором (colorId подій Google Calendar)
CAL_PROFILES = {"partners", "grubelyas", "kryuchkov"}
COLORS = {"partners": "9", "grubelyas": "10", "kryuchkov": "11"}  # синій, зелений, червоний


def _cal_for(cfg, key):
    only = os.environ.get("CALENDAR_PROFILES", "").strip()
    allowed = {x.strip() for x in only.split(",") if x.strip()} if only else CAL_PROFILES
    if key not in allowed:
        return ""
    return (os.environ.get(f"CALENDAR_{key.upper()}", "").strip()
            or os.environ.get("GOOGLE_CALENDAR_ID", "").strip()
            or (cfg.get("google") or {}).get("calendar_id", ""))


def _parse(date_s, time_s):
    d = None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            d = datetime.strptime(str(date_s).strip(), fmt)
            break
        except ValueError:
            pass
    if not d:
        return None, False
    t = str(time_s or "").strip().replace(".", ":")
    for fmt in ("%H:%M", "%H:%M:%S", "%H"):
        try:
            tt = datetime.strptime(t, fmt)
            return d.replace(hour=tt.hour, minute=tt.minute), True
        except ValueError:
            pass
    return d, False


def _sync(cfg, status):
    from profiles import get_profiles
    profiles = [p for p in get_profiles(cfg) if _cal_for(cfg, p["key"])]
    if not profiles:
        log.info("Календар: GOOGLE_CALENDAR_ID не задано — пропускаю")
        status.append("Календар: GOOGLE_CALENDAR_ID не задано в Railway")
        return 0
    import gspread
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession

    g = cfg["google"]
    creds = Credentials.from_service_account_file(
        g["service_account_json"], scopes=["https://www.googleapis.com/auth/calendar.events"])
    http = AuthorizedSession(creds)
    sh = gspread.service_account(filename=g["service_account_json"]).open_by_key(g["spreadsheet_id"])
    try:
        sent = json.loads(SENT.read_text(encoding="utf-8"))
    except Exception:
        sent = {}
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=int(os.environ.get("CALENDAR_CALL_DAYS", "3")) - 1)  # 3 = сьогодні і 2 дні до
    made = 0
    for p in profiles:
        try:
            rows = sh.worksheet(p["sheet"]).get_all_records()
        except Exception as e:
            log.info("Календар: лист «%s» не прочитано: %s", p["sheet"], e)
            status.append(f"Лист «{p['sheet']}» не прочитано: {e}")
            continue
        cal = _cal_for(cfg, p["key"])
        found = 0
        for r in rows:
            start, has_time = _parse(r.get("Дата зустрічі"), r.get("Час зустрічі"))
            if not start:
                continue
            call_dt, _ = _parse(str(r.get("Дата і час дзвінка") or "")[:10], "")
            if not call_dt or call_dt < since:
                continue  # беремо лише зустрічі, призначені в дзвінках за останні N днів
            name = str(r.get("Ім'я") or "").strip() or "Без імені"
            phone = str(r.get("Телефон") or "").strip()
            found += 1
            key = str(r.get("ID дзвінка") or "") or f"{phone}|{start}"
            same = f"{p['key']}|{phone}|{start:%Y-%m-%d %H:%M}"  # та сама зустріч з іншого дзвінка
            if key in sent or same in sent.values():
                continue
            desc = "\n".join(x for x in [
                f"Менеджер: {NAMES.get(p['key'], p['key'])}",
                f"Телефон: {phone}" if phone else "",
                f"Група: {r.get('Група', '')}",
                f"Резюме: {r.get('Резюме', '')}",
                f"Наступний крок: {r.get('Наступний крок', '')}",
                f"Дзвінок: {r.get('Дата і час дзвінка', '')}",
            ] if x and not x.endswith(": "))
            body = {"summary": f"Зустріч: {name} ({NAMES.get(p['key'], p['key'])})", "description": desc}
            if COLORS.get(p["key"]):
                body["colorId"] = COLORS[p["key"]]
            if has_time:
                body["start"] = {"dateTime": start.strftime("%Y-%m-%dT%H:%M:00"), "timeZone": TZ}
                body["end"] = {"dateTime": (start + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:00"), "timeZone": TZ}
            else:
                body["start"] = {"date": start.strftime("%Y-%m-%d")}
                body["end"] = {"date": (start + timedelta(days=1)).strftime("%Y-%m-%d")}
            r2 = http.post(API.format(cal=quote(cal, safe="")), json=body)
            if r2.status_code >= 300:
                status.append(f"Подію «{body['summary']}» не створено: {r2.status_code} {r2.text[:300]}")
                status.append(f"Email агента: {creds.service_account_email}; календар: {cal}")
                log.warning("Календар: подію «%s» не створено: %s %s", body["summary"], r2.status_code, r2.text[:200])
                if "has not been used" in r2.text or "is disabled" in r2.text or "SERVICE_DISABLED" in r2.text:
                    log.warning("Календар: у Google Cloud не ввімкнено Google Calendar API для проєкту сервісного акаунта")
                    return made
                if r2.status_code in (403, 404):
                    log.warning("Календар: немає доступу — відкрийте календар для %s з правом «Вносити зміни в події» "
                                "і перевірте GOOGLE_CALENDAR_ID", creds.service_account_email)
                    return made
                continue
            sent[key] = same
            SENT.parent.mkdir(parents=True, exist_ok=True)
            SENT.write_text(json.dumps(sent, ensure_ascii=False), encoding="utf-8")
            made += 1
            status.append(f"Створено: {body['summary']} {start:%d.%m.%Y %H:%M}")
            log.info("Календар: %s, %s", body["summary"], start.strftime("%d.%m.%Y %H:%M" if has_time else "%d.%m.%Y"))
        log.info("Календар: лист «%s» — зустрічей з дзвінків за останні дні: %d", p["sheet"], found)
        status.append(f"Лист «{p['sheet']}»: зустрічей з дзвінків за останні дні — {found}")
    return made


def sync(cfg):
    status = []
    try:
        return _sync(cfg, status)
    except Exception as e:
        status.append(f"Помилка: {e}")
        raise
    finally:
        try:  # короткий звіт у таблицю, лист «Статус агента»
            import gspread
            g = cfg["google"]
            sh = gspread.service_account(filename=g["service_account_json"]).open_by_key(g["spreadsheet_id"])
            try:
                ws = sh.worksheet("Статус агента")
            except Exception:
                ws = sh.add_worksheet(title="Статус агента", rows=100, cols=2)
            ws.clear()
            rows = [[datetime.now().strftime("%d.%m.%Y %H:%M"), "Календар"]] + [["", s[:1000]] for s in status]
            ws.update(range_name="A1", values=rows)
        except Exception as e:
            log.warning("Статус не записано: %s", e)
