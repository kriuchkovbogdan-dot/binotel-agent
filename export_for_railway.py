"""Готовит переменные для Railway: вход в Binotel, настройки, ключ Google и список уже разобранных звонков.
Запуск: 21_export_railway.bat. Результат: файл railway_variables.txt (В НЁМ ВАШИ КЛЮЧИ — никому не пересылайте)."""
import base64
import gzip
import json
import time
from pathlib import Path
from playwright.sync_api import sync_playwright


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


print("Открываю Binotel, чтобы взять свежий вход...")
with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context("browser_profile", headless=False, locale="uk-UA",
                                               viewport={"width": 1400, "height": 900})
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://my.binotel.ua/f/smartcrm/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(5000)
    if "login" in page.url.lower() or "auth" in page.url.lower():
        ctx.close()
        raise SystemExit("Вход в Binotel истёк. Сначала запустите 2_login_binotel, потом эту кнопку снова.")
    state = ctx.storage_state()
    ctx.close()

# что уже разобрано — чтобы сервер не делал это второй раз
seen = set(json.loads(Path("data/state.json").read_text(encoding="utf-8")).get("seen", [])) if Path("data/state.json").exists() else set()
noted = set(json.loads(Path("data/noted.json").read_text(encoding="utf-8"))) if Path("data/noted.json").exists() else set()
seed = gzip.compress(json.dumps({"seen": sorted(seen), "noted": sorted(noted)}).encode())
if len(seed) > 20000:  # слишком большой список — берём только звонки последних 5 дней
    fresh = {f.stem for f in Path("data/calls").glob("*.json") if time.time() - f.stat().st_mtime < 5 * 86400}
    seed = gzip.compress(json.dumps({"seen": sorted(seen & fresh), "noted": sorted(noted & fresh)}).encode())

lines = [
    "BINOTEL_SESSION_B64=" + b64(json.dumps(state).encode()),
    "CONFIG_YAML_B64=" + b64(Path("config.yaml").read_bytes()),
    "GOOGLE_SA_B64=" + b64(Path("service_account.json").read_bytes()),
    "DATA_SEED_B64=" + b64(seed),
    "LOOP_MIN=30",
]
Path("railway_variables.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\nГОТОВО: файл railway_variables.txt создан.")
print("Откройте его Блокнотом, скопируйте ВСЁ и вставьте в Railway -> Variables -> Raw Editor.")
print("Никому этот файл не пересылайте: в нём ваши ключи.")
