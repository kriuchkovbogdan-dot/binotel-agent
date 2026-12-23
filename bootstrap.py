"""Старт агента на Railway.
Берёт настройки из переменных Railway, сохраняет всё постоянное на диск /data и запускает агента."""
import base64
import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

DATA = Path(os.environ.get("DATA_DIR", "/data"))
APP = Path(__file__).resolve().parent


def need(name):
    v = os.environ.get(name, "").strip()
    if not v:
        sys.exit(f"Не задана переменная {name} в Railway (Variables).")
    return v


def b64(name):
    return base64.b64decode(need(name)).decode("utf-8")


# 1) постоянные папки на диске Railway (Volume, смонтированный в /data)
DATA.mkdir(parents=True, exist_ok=True)
for name in ("data", "browser_profile", "logs"):
    target = DATA / name
    target.mkdir(exist_ok=True)
    link = APP / name
    if not link.is_symlink() and not link.exists():
        link.symlink_to(target, target_is_directory=True)

# 2) настройки и ключ Google
import yaml
cfg = yaml.safe_load(b64("CONFIG_YAML_B64"))
cfg.setdefault("binotel", {})["headless"] = True
cfg.setdefault("google", {})["service_account_json"] = "service_account.json"
(APP / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
(APP / "service_account.json").write_text(b64("GOOGLE_SA_B64"), encoding="utf-8")

# 2б) список уже разобранных звонков (только при первом запуске)
seed = os.environ.get("DATA_SEED_B64", "").strip()
if seed and not (DATA / "data" / "state.json").exists():
    import gzip
    d = json.loads(gzip.decompress(base64.b64decode(seed)))
    (DATA / "data" / "state.json").write_text(json.dumps({"seen": d.get("seen", [])}), encoding="utf-8")
    (DATA / "data" / "noted.json").write_text(json.dumps(d.get("noted", [])), encoding="utf-8")
    print("Список разобранных звонков перенесён:", len(d.get("seen", [])))

# 3) вход в Binotel: куки из BINOTEL_SESSION_B64 (переносятся с вашего ПК кнопкой 21_export_railway)
raw = need("BINOTEL_SESSION_B64")
mark = DATA / "session.sha"
sha = hashlib.sha256(raw.encode()).hexdigest()
if not mark.exists() or mark.read_text() != sha:
    state = json.loads(base64.b64decode(raw).decode("utf-8"))
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(APP / "browser_profile"), headless=True, locale="uk-UA")
        ctx.clear_cookies()
        ctx.add_cookies(state.get("cookies", []))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for o in state.get("origins", []):
            if not o.get("localStorage"):
                continue
            try:
                page.goto(o["origin"], wait_until="domcontentloaded", timeout=60000)
                page.evaluate("items => { for (const i of items) localStorage.setItem(i.name, i.value) }", o["localStorage"])
            except Exception as e:
                print("localStorage не перенесено для", o.get("origin"), e)
        ctx.close()
    mark.write_text(sha)
    print("Вход в Binotel перенесён на сервер.")

# 3а) проверка Telegram: какие группы видит бот, и одно приветствие в каждую
os.chdir(APP)
try:
    import telegram_out
    telegram_out.hello(cfg)
except Exception as e:
    print("Проверка Telegram не прошла:", e, flush=True)

# 3б) разово дослать в Telegram звонки за прошлые дни: BACKFILL_DATES=14.12.2026,13.12.2026
os.chdir(APP)
done_f = DATA / "backfill_done_tg.json"  # новое имя: дослать дни ещё раз, теперь группы найдены
done = set(json.loads(done_f.read_text())) if done_f.exists() else set()
for d in [x.strip() for x in os.environ.get("BACKFILL_DATES", "").split(",") if x.strip()]:
    if d in done:
        continue
    print("Разовый разбор и отправка в Telegram за", d, flush=True)
    if subprocess.call([sys.executable, "main.py", "--date", d]) == 0:
        done.add(d)
        done_f.write_text(json.dumps(sorted(done)))

# 3в) разовые проверки клиентов: переменная Railway SCAN_CLIENTS — номера через запятую.
#     Каждый номер проверяется один раз: его звонки за последние 30 дней разбираются заново.
scan_done_f = DATA / "scan_done.json"
scan_done = set(json.loads(scan_done_f.read_text())) if scan_done_f.exists() else set()
for item in os.environ.get("SCAN_CLIENTS", "").split(","):
    num = "".join(ch for ch in item if ch.isdigit())[-9:]
    if len(num) < 9 or num in scan_done:
        continue
    from datetime import datetime, timedelta
    today = datetime.now()
    print("Разовая проверка клиента …" + num[-4:], flush=True)
    rc = subprocess.call([sys.executable, "main.py", "--period",
                          (today - timedelta(days=30)).strftime("%d.%m.%Y"), today.strftime("%d.%m.%Y"),
                          "--client", num, "--force"])
    if rc == 0:
        scan_done.add(num)
        scan_done_f.write_text(json.dumps(sorted(scan_done)))

# 4) запуск агента. По умолчанию — постоянная работа, проверка каждые LOOP_MIN минут.
args = os.environ.get("AGENT_ARGS", "").strip() or f"--loop {int(os.environ.get('LOOP_MIN', '30'))}"
print("Запуск: python main.py", args, flush=True)
os.chdir(APP)
rc = subprocess.call([sys.executable, "main.py", *shlex.split(args)])
if rc not in (0, 75, -15):  # 75 — завис і вже повідомив сам; -15 — звичайна зупинка під час оновлення
    import alerts
    alerts.notify(cfg, f"🛑 Агент зупинився через збій (код {rc}). Railway спробує запустити його знову. "
                       "Якщо повідомлення повторюється — потрібно дивитись логи Railway.")
sys.exit(rc)
