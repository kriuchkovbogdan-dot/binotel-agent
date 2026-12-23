"""Відправка розібраних дзвінків у Telegram-канали менеджерів.

Для кожного дзвінка в канал менеджера йде:
  1) запис розмови (аудіо) з підписом: «12. Ім'я / телефон / посилання на картку»
  2) повідомлення: той самий заголовок + примітка (як у картці клієнта)

Налаштування:
  TELEGRAM_BOT_TOKEN — токен бота від @BotFather (змінна Railway або telegram.bot_token у config.yaml)
  Канали знаходяться самі: додайте бота адміністратором у канали, в назві яких є прізвище
  менеджера (Мазур, Козак, Катунін). Або вкажіть id вручну: TG_CHAT_MAZUR, TG_CHAT_KOZAK, TG_CHAT_PARTNERS.
"""
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

import httpx

log = logging.getLogger("telegram")
CARD = "https://my.binotel.ua/f/smartcrm/#/clients/{id}"
SENT = Path("data/telegram_sent.json")
COUNTER = Path("data/telegram_counter.json")
CHATS = Path("data/telegram_chats.json")

# профіль -> слова, за якими шукаємо канал у назві
MATCH = {
    "partners": ["катунін", "катунин", "katunin"],
    "mazur": ["мазур", "mazur"],
    "kozak": ["козак", "kozak"],
    "clients": ["деркач", "derkach"],
    "grubelyas": ["грубеляс", "grubelyas", "grubelias"],
    "kryuchkov": ["крючков", "kryuchkov", "kriuchkov"],
    "dombrovska": ["домбровс", "dombrovs"],
    "gorohov": ["горохов", "gorohov", "gorokhov", "horokhov"],
    "report": ["звіт", "звит", "отчет", "отчёт"],  # група для щоденного звіту
    "errors": ["помилк", "ошибк", "error"],  # група для сповіщень про збої
}


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _token(cfg):
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip() or (cfg.get("telegram") or {}).get("bot_token", "")


class Migrated(Exception):
    def __init__(self, new_id):
        super().__init__(f"група стала супергрупою: {new_id}")
        self.new_id = str(new_id)


class Bot:
    def __init__(self, token):
        self.url = f"https://api.telegram.org/bot{token}/"
        self.http = httpx.Client(timeout=120)

    def call(self, method, data=None, files=None):
        for attempt in range(4):
            r = self.http.post(self.url + method, data=data, files=files)
            j = r.json()
            if j.get("ok"):
                return j["result"]
            params = j.get("parameters") or {}
            if params.get("migrate_to_chat_id"):  # звичайна група стала супергрупою — новий id
                raise Migrated(params["migrate_to_chat_id"])
            wait = params.get("retry_after")
            if wait and attempt < 3:  # Telegram просить почекати
                time.sleep(int(wait) + 1)
                continue
            raise RuntimeError(f"Telegram {method}: {j.get('description')}")


OFFSET = Path("data/telegram_offset.json")
COMMANDS = Path("data/telegram_commands.json")


def poll(bot):
    """Забирає нові оновлення бота: запам'ятовує групи і складає команди /scan у чергу."""
    known = _load(CHATS, {})
    queue = _load(COMMANDS, [])
    offset = _load(OFFSET, {}).get("offset")
    try:
        data = {"allowed_updates": json.dumps(
            ["message", "my_chat_member", "channel_post", "chat_member", "edited_message"]), "timeout": 0}
        if offset:
            data["offset"] = offset
        ups = bot.call("getUpdates", data)
    except Exception as e:
        print("Telegram getUpdates ошибка:", e, flush=True)
        return
    for u in ups:
        offset = u["update_id"] + 1
        for k in ("my_chat_member", "chat_member", "message", "edited_message", "channel_post"):
            chat = (u.get(k) or {}).get("chat")
            if chat and chat.get("type") in ("channel", "supergroup", "group") \
                    and known.get(str(chat["id"])) != "__migrated__":
                known[str(chat["id"])] = chat.get("title", "")
        msg = u.get("message") or u.get("channel_post") or {}
        text = (msg.get("text") or "").strip()
        if text.lower().startswith(("/scan", "/report", "/status")):
            queue.append({"chat": str(msg["chat"]["id"]), "msg": msg.get("message_id"), "text": text,
                          "date": msg.get("date", 0)})
    _save(CHATS, known)
    _save(COMMANDS, queue)
    if offset:
        _save(OFFSET, {"offset": offset})


def find_chats(cfg, bot):
    """Профіль -> chat_id. Беремо з налаштувань, інакше шукаємо канали, куди додали бота."""
    poll(bot)
    known = _load(CHATS, {})
    result = {}
    tg = cfg.get("telegram") or {}
    for prof, words in MATCH.items():
        manual = os.environ.get(f"TG_CHAT_{prof.upper()}", "").strip() or str((tg.get("chats") or {}).get(prof, "") or "")
        if manual:
            result[prof] = manual
            continue
        for cid, title in known.items():
            if prof not in ("report", "errors") and any(w in title.lower() for w in MATCH["report"] + MATCH["errors"]):
                continue  # «Звіт Мазур» — це група звіту, а не менеджера
            if title != "__migrated__" and any(w in title.lower() for w in words):
                result[prof] = cid
    return result


def _send(bot, chat, head, it):
    f = it.get("file")
    if f and Path(f).exists():
        with open(f, "rb") as fh:
            bot.call("sendAudio", {"chat_id": chat, "caption": head[:1024]}, files={"audio": (Path(f).name, fh)})
    text = (head + "\n\n" + (it["note"] or "")).strip()
    bot.call("sendMessage", {"chat_id": chat, "text": text[:4096], "disable_web_page_preview": "true"})


def push(cfg, items):
    """items: [dict(call_id, profile, name, phone, client_id, note, file, ts)]"""
    token = _token(cfg)
    if not token or not items:
        return 0
    bot = Bot(token)
    chats = find_chats(cfg, bot)
    sent = set(_load(SENT, []))
    counter = _load(COUNTER, {})
    ok = 0
    for it in sorted(items, key=lambda x: x["ts"]):
        if it["call_id"] in sent:
            continue
        chat = chats.get(it["profile"])
        if not chat:
            continue
        day = it["ts"].strftime("%d.%m.%Y") if it["ts"] != datetime.min else ""
        key = f"{chat}|{day}"
        n = counter.get(key, 0) + 1
        head = [f"{n}. {it['name'] or 'Без імені'}", it["phone"] or ""]
        if it.get("client_id"):
            head.append(CARD.format(id=it["client_id"]))
        head = "\n".join(x for x in head if x)
        try:
            _send(bot, chat, head, it)
        except Migrated as m:
            known = _load(CHATS, {})
            known[m.new_id] = known.get(str(chat), "") or it["profile"]
            known[str(chat)] = "__migrated__"
            _save(CHATS, known)
            chats = {p: (m.new_id if c == chat else c) for p, c in chats.items()}
            chat = m.new_id
            try:
                _send(bot, chat, head, it)
            except Exception as e:
                log.warning("Telegram не відправлено (%s): %s", head.splitlines()[0], e)
                continue
        except Exception as e:
            log.warning("Telegram не відправлено (%s): %s", head.splitlines()[0], e)
            continue
        counter[key] = n
        sent.add(it["call_id"])
        _save(COUNTER, counter)
        _save(SENT, sorted(sent))
        ok += 1
        log.info("Telegram: %s -> %s", head.splitlines()[0], it["profile"])
    missing = {it["profile"] for it in items} - set(chats)
    if missing:
        log.info("Немає Telegram-каналу для: %s (додайте бота адміністратором у канал з прізвищем менеджера)",
                 ", ".join(sorted(missing)))
    return ok


NAMES = {"partners": "Катунін", "mazur": "Мазур", "kozak": "Козак", "clients": "Деркач", "grubelyas": "Грубеляс", "kryuchkov": "Крючков",
         "dombrovska": "Домбровська", "gorohov": "Горохов", "report": "Звіт", "errors": "Помилки"}
HELLO = Path("data/telegram_hello.json")


def hello(cfg):
    """Знаходить групи і один раз пише в кожну «✅ Агент підключено». Пише в лог, що знайшов."""
    token = _token(cfg)
    if not token:
        return
    try:
        bot = Bot(token)
        me = bot.call("getMe")
        chats = find_chats(cfg, bot)
        known = _load(CHATS, {})
        print(f"Telegram-бот @{me.get('username', '?')}. Группы, которые видит бот: {known or 'НИ ОДНОЙ'}", flush=True)
        done = set(_load(HELLO, []))
        for prof, cid in chats.items():
            if f"{prof}|{cid}" in done:
                continue
            try:
                what = (f"Щодня о {os.environ.get('REPORT_HOUR', '20')}:00 (час Києва) сюди приходитиме звіт за день. "
                        "Отримати зараз: /report" if prof == "report" else
                        "Сюди одразу приходитимуть повідомлення, якщо щось зламається. Перевірити: /status"
                        if prof == "errors" else
                        "Сюди надходитимуть дзвінки з групами VIP ПОТЕНЦІАЛ і ГОТОВИЙ РОЗБИРАТИСЬ.")
                bot.call("sendMessage", {"chat_id": cid, "text": f"✅ Агент підключено ({NAMES.get(prof, prof)}). {what}"})
                done.add(f"{prof}|{cid}")
                _save(HELLO, sorted(done))
                print(f"Группа {NAMES.get(prof, prof)} найдена, приветствие отправлено", flush=True)
            except Exception as e:
                print(f"Группа {NAMES.get(prof, prof)}: не удалось написать: {e}", flush=True)
        for prof in ("partners", "mazur", "kozak", "grubelyas", "dombrovska", "gorohov"):
            if prof not in chats:
                print(f"Группа для {NAMES[prof]} НЕ найдена — напишите в этой группе /start", flush=True)
    except Exception as e:
        print("Проверка Telegram не прошла:", e, flush=True)


def take_commands(cfg):
    """Команди /scan, /report і /status з наших груп (не старші за добу). Повертає [(chat_id, msg_id, номер, текст)]."""
    token = _token(cfg)
    if not token:
        return []
    bot = Bot(token)
    poll(bot)
    chats = find_chats(cfg, bot)
    allowed = {str(c) for c in chats.values()}
    queue = _load(COMMANDS, [])
    _save(COMMANDS, [])
    out = []
    for c in queue:
        if c["chat"] not in allowed or time.time() - c.get("date", 0) > 86400:
            continue
        if c["text"].lower().startswith("/report") and c["chat"] != str(chats.get("report")):
            continue  # звіт по всіх менеджерах — лише в групі звіту
        if c["text"].lower().startswith("/status") and c["chat"] not in (str(chats.get("report")), str(chats.get("errors"))):
            continue
        digits = "".join(ch for ch in c["text"] if ch.isdigit())
        out.append((c["chat"], c["msg"], digits[-9:] if len(digits) >= 9 else "", c["text"]))
    return out


def report_chat(cfg):
    """id групи для щоденного звіту або None."""
    token = _token(cfg)
    return find_chats(cfg, Bot(token)).get("report") if token else None


def reply(cfg, chat, text, reply_to=None):
    bot = Bot(_token(cfg))
    data = {"chat_id": chat, "text": text[:4096], "disable_web_page_preview": "true"}
    if reply_to:
        data["reply_to_message_id"] = reply_to
        data["allow_sending_without_reply"] = "true"
    try:
        bot.call("sendMessage", data)
    except Migrated as m:  # група стала супергрупою — запам'ятовуємо новий id
        known = _load(CHATS, {})
        known[m.new_id] = known.get(str(chat), "")
        known[str(chat)] = "__migrated__"
        _save(CHATS, known)
        data["chat_id"] = m.new_id
        bot.call("sendMessage", data)


def send_result(cfg, chat, call, note):
    """Результат розбору одного дзвінка в указаний чат: аудіо + текст (як у групах)."""
    head = [call.get("datetime") or "", call.get("name") or "Без імені",
            call.get("phone_number") or call.get("phone") or ""]
    if call.get("client_id"):
        head.append(CARD.format(id=call["client_id"]))
    head = "\n".join(x for x in head if x)
    _send(Bot(_token(cfg)), chat, head, {"file": call.get("file"), "note": note})
