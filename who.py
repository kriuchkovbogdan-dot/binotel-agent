"""Хто дзвонив за 14 днів: менеджери, лінії й кількість розмов. Результат: logs/employees.txt"""
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
import yaml
from playwright.sync_api import sync_playwright
from scraper import _open, _api_calls, DEFAULT_CALL_TYPES

cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
d2 = datetime.now(); d1 = d2 - timedelta(days=14)
cnt, talk = Counter(), Counter()
with sync_playwright() as p:
    ctx, page = _open(p, headless=False)
    try:
        page.goto("https://my.binotel.ua/f/pbx/", wait_until="domcontentloaded", timeout=60000)
        for t in DEFAULT_CALL_TYPES:
            for c in _api_calls(ctx, t["type"], d1.strftime("%d.%m.%Y"), d2.strftime("%d.%m.%Y")):
                e = c.get("employeeData") or {}
                key = f'{e.get("name") or "-"} | лінія {c.get("internalNumber") or "-"} | {json.dumps(c.get("internalAdditionalData"), ensure_ascii=False)[:80]}'
                cnt[key] += 1
                if int(c.get("billsec") or 0) >= 15:
                    talk[key] += 1
    finally:
        ctx.close()
lines = [f"{k}  — дзвінків {v}, розмов {talk[k]}" for k, v in cnt.most_common()]
Path("logs").mkdir(exist_ok=True)
Path("logs/employees.txt").write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
