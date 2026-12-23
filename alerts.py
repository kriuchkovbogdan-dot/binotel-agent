"""Сповіщення про збої в Telegram.

Група: та, в назві якої є «Помилки» (або «Ошибки»); якщо такої немає — група «Звіт».
Ловить усі попередження й помилки агента, пояснює їх простими словами, що робити,
і не повторює ту саму проблему частіше, ніж раз на REPEAT годин.
Також помічає: зависання (і перезапускає агента), падіння, та що агент був вимкнений.
"""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

STATE = Path("data/alerts.json")
BEAT = Path("data/heartbeat.json")
REPEAT = 3 * 3600
HUNG_EXIT = 75
APP = str(Path(__file__).resolve().parent)

# вид проблеми -> (що сталося, що робити)
INFO = {
    "login": ("Binotel попросив увійти заново. Нові дзвінки зараз не перевіряються.",
              "На комп'ютері: 1) 2_login_binotel — увійти; 2) 21_export_railway; "
              "3) у Railway → Variables замінити BINOTEL_SESSION_B64 значенням із railway_variables.txt."),
    "openai_money": ("Закінчились гроші на OpenAI. Дзвінки не розшифровуються.",
                     "Поповнити баланс: platform.openai.com → Billing."),
    "claude_money": ("Закінчились гроші на Claude API. Дзвінки не аналізуються.",
                     "Поповнити баланс: console.anthropic.com → Billing."),
    "openai_key": ("OpenAI не приймає ключ.", "Перевірити ключ OpenAI в налаштуваннях агента."),
    "claude_key": ("Claude не приймає ключ.", "Перевірити ключ Claude в налаштуваннях агента."),
    "calendar": ("Зустрічі не записуються в Google Календар.",
                 "Перевірити, що для email агента в календарі стоїть право «Вносити зміни в заходи»."),
    "sheets": ("Не вдалося записати в Google Таблицю.", "Перевірити, що агент має доступ редактора до таблиці."),
    "card": ("Не вдалося оновити картку клієнта в Binotel.", "Перевірити картку вручну."),
    "telegram": ("Не вдалося надіслати повідомлення в групу менеджера.",
                 "Перевірити, що бот є в групі й він адміністратор."),
    "limit": ("За день у Binotel більше дзвінків, ніж він віддає за раз. Частина могла не потрапити в розбір.", ""),
    "call": ("Не вдалося розібрати дзвінок.", "Нічого: агент спробує ще раз під час наступної перевірки."),
    "binotel": ("Не вдалося отримати дзвінки з Binotel.", "Нічого: агент спробує ще раз під час наступної перевірки."),
    "other": ("Сталася помилка.", ""),
}
RECOVER = {"login": "Binotel знову працює, дзвінки перевіряються.",
           "binotel": "Binotel знову працює, дзвінки перевіряються.",
           "calendar": "Google Календар знову працює."}

_lock = threading.Lock()
_pending = {}      # вид -> [кількість, приклад]
_seen = {}         # вид -> коли бачили востаннє
_last_log = time.time()
_started = False


def classify(text):
    """Вид проблеми за текстом запису; None — не сповіщати (є запасний шлях)."""
    t = text.lower()
    if "пробую через картку" in t:
        return None
    if "not authorized" in t or "сессия истекла" in t or "сесія закінчилась" in t or "токена сесії" in t:
        return "login"
    if "insufficient_quota" in t:
        return "openai_money"
    if "credit balance" in t:
        return "claude_money"
    if "authenticationerror" in t:
        return "claude_key" if "anthropic" in t else "openai_key"
    if "календар" in t:
        return "calendar"
    if "gspread" in t or "статус не записано" in t:
        return "sheets"
    if "примітк" in t or "поля картки" in t or "поля карток" in t:
        return "card"
    if "предел" in t:
        return "limit"
    if "ошибка на звонке" in t or t.startswith("звонок "):
        return "call"
    if "telegram" in t:
        return "telegram"
    if "binotel" in t or "журнал" in t or "сбой запуска" in t:
        return "binotel"
    return "other"


def clean(s):
    """Прибирає ключі й токени з тексту помилки."""
    s = re.sub(r"bot\d+:[\w-]+", "bot***", str(s))
    s = re.sub(r"\b\d{8,10}:[\w-]{30,}", "***", s)
    s = re.sub(r"sk-[\w*-]{6,}", "sk-***", s)
    return " ".join(s.split())


class Handler(logging.Handler):
    def emit(self, rec):
        global _last_log
        _last_log = time.time()
        if rec.levelno < logging.WARNING or not str(rec.pathname).startswith(APP):
            return
        try:
            msg = rec.getMessage()
            kind_text = msg
            if rec.exc_info and rec.exc_info[0]:
                e = rec.exc_info[0]
                kind_text += f" {e.__module__}.{e.__name__} {rec.exc_info[1]}"
            kind = classify(kind_text)
            if not kind:
                return
            with _lock:
                _seen[kind] = time.time()
                n = _pending.get(kind, [0, clean(msg)[:300]])
                n[0] += 1
                _pending[kind] = n
        except Exception:
            pass


def _state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def notify(cfg, text):
    """Надсилає в групу «Помилки» (або «Звіт»). True — надіслано."""
    import telegram_out as tg
    try:
        token = tg._token(cfg)
        if not token:
            return False
        chats = tg.find_chats(cfg, tg.Bot(token))
        chat = chats.get("errors") or chats.get("report")
        if not chat:
            return False
        tg.reply(cfg, chat, text)
        return True
    except Exception as e:
        print("Сповіщення не надіслано:", clean(e), flush=True)
        return False


def flush(cfg):
    with _lock:
        items = dict(_pending)
        _pending.clear()
    st = _state()
    for kind, (n, example) in items.items():
        if time.time() - st.get(kind, {}).get("sent", 0) < REPEAT:
            continue
        what, fix = INFO[kind]
        text = f"⚠️ {what}"
        if n > 1:
            text += f" (разів: {n})"
        if fix:
            text += f"\n\nЩо робити: {fix}"
        text += f"\n\nДеталі: {example}"
        if notify(cfg, text):
            st[kind] = {"sent": time.time()}
            STATE.write_text(json.dumps(st), encoding="utf-8")
        else:
            with _lock:  # спробуємо ще раз за хвилину
                _pending.setdefault(kind, [n, example])


def ok(cfg, kinds, since):
    """Перевірка з моменту since пройшла без цих проблем — повідомляємо, що все відновилось."""
    st = _state()
    texts = []
    for k in kinds:
        if k in st and _seen.get(k, 0) < since:
            texts.append(RECOVER[k])
            st.pop(k)
    if texts and notify(cfg, "✅ " + "\n".join(dict.fromkeys(texts))):
        STATE.write_text(json.dumps(st), encoding="utf-8")


def _beat():
    BEAT.write_text(json.dumps({"t": time.time()}), encoding="utf-8")


def _ping():
    """Необов'язково: зовнішній сторож (HEALTHCHECK_URL) — помітить, якщо вимкнеться весь сервер."""
    url = os.environ.get("HEALTHCHECK_URL", "").strip()
    if url:
        try:
            import httpx
            httpx.get(url, timeout=20)
        except Exception as e:
            print("Healthcheck:", clean(e), flush=True)


def _watch(cfg, loop_min):
    tick = 0
    while True:
        time.sleep(60)
        try:
            flush(cfg)
            if loop_min:
                # жодного запису в лозі довше, ніж дві паузи + година — агент завис
                if time.time() - _last_log > loop_min * 120 + 3600:
                    notify(cfg, "⚠️ Агент завис. Перезапускаю його сам.")
                    os._exit(HUNG_EXIT)
                _beat()
                if tick % 5 == 0:
                    _ping()
            tick += 1
        except Exception as e:
            print("Сторож:", clean(e), flush=True)


def start(cfg, loop_min=0):
    """Вмикає сповіщення. На комп'ютері без токена бота нічого не робить."""
    global _started
    import telegram_out as tg
    if _started or not tg._token(cfg):
        return
    _started = True
    logging.getLogger().addHandler(Handler())
    if loop_min and BEAT.exists():
        try:
            t = json.loads(BEAT.read_text(encoding="utf-8"))["t"]
            if time.time() - t > 20 * 60:
                notify(cfg, f"✅ Агент знову працює. Був вимкнений з {datetime.fromtimestamp(t):%d.%m %H:%M} "
                            f"до {datetime.now():%d.%m %H:%M}. Пропущені дзвінки за останні дні зараз розберу.")
        except Exception as e:
            print("Сторож:", clean(e), flush=True)
    import atexit
    atexit.register(lambda: flush(cfg))
    threading.Thread(target=_watch, args=(cfg, loop_min), daemon=True).start()


def status(cfg):
    st = _state()
    bad = [INFO[k][0] for k, v in st.items() if k in INFO and time.time() - v.get("sent", 0) < 86400]
    head = f"🟢 Агент працює ({datetime.now():%d.%m %H:%M}, час Києва)."
    return head + ("\n\nПроблеми за останню добу:\n" + "\n".join("• " + b for b in bad) if bad else "\nПроблем за останню добу не було.")
