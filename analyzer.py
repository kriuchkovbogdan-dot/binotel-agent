"""Расшифровка записи и классификация клиента через Claude."""
import datetime
import json
import logging
import re
from pathlib import Path

log = logging.getLogger("analyzer")
_local_model = None
_forced_ok = True

CATEGORIES = ["VIP ПОТЕНЦІАЛ", "ГОТОВИЙ РОЗБИРАТИСЬ", "ПРОІНФОРМОВАНИЙ",
              "НЕ ГОТОВИЙ ПРАЦЮВАТИ", "НЕГАТИВ"]
NO_TALK = "НЕМАЄ РОЗМОВИ"

TOOL = {
    "name": "save_call_analysis",
    "description": "Сохранить результат анализа звонка страхового агентства.",
    "input_schema": {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": CATEGORIES,
                         "description": "Группа клиента по критериям из инструкции"},
            "readiness": {"type": "integer", "minimum": 0, "maximum": 100,
                          "description": "Готовность купить страховку, 0-100"},
            "in_insurance": {"type": "string", "enum": ["Так", "Ні", "Невідомо"],
                             "description": "Чи займається співрозмовник страхуванням (працює агентом/брокером/в страховій)"},
            "insurance_kinds": {"type": "array",
                                "items": {"type": "string", "enum": ["Ризикове", "Накопичувальне", "Life"]},
                                "description": "Яким саме страхуванням займається; порожній список, якщо не займається або невідомо"},
            "client_name": {"type": "string", "description": "Ім'я співрозмовника, якщо прозвучало, інакше ''"},
            "summary": {"type": "string", "description": "Суть разговора в 1-3 предложениях"},
            "buying_signals": {"type": "array", "items": {"type": "string"},
                               "description": "Признаки готовности купить"},
            "objections": {"type": "array", "items": {"type": "string"},
                           "description": "Возражения и сомнения клиента"},
            "next_step": {"type": "string", "description": "О чём договорились / что сделать менеджеру"},
            "meeting_ready": {"type": "string", "enum": ["Так", "Ні", "Не обговорювали"],
                              "description": "Готов ли собеседник на встречу"},
            "meeting_date": {"type": "string",
                             "description": "Дата назначенной встречи ДД.ММ.ГГГГ, иначе ''"},
            "meeting_time": {"type": "string",
                             "description": "Время назначенной встречи ЧЧ:ММ, иначе ''"},
            "reason": {"type": "string", "description": "Почему выбрана эта категория (1-2 предложения)"},
        },
        "required": ["category", "readiness", "in_insurance", "insurance_kinds", "client_name", "summary",
                     "buying_signals", "objections", "next_step", "meeting_ready",
                     "meeting_date", "meeting_time", "reason"],
    },
}


def transcribe(path, cfg):
    t = cfg["transcription"]
    lang = t.get("language") or None
    if t.get("engine", "local") == "local":
        global _local_model
        from faster_whisper import WhisperModel
        if _local_model is None:
            _local_model = WhisperModel(t.get("local_model", "small"), device=t.get("local_device", "cpu"), compute_type="int8")
        segments, _ = _local_model.transcribe(str(path), language=lang, vad_filter=True)
        return " ".join(seg.text.strip() for seg in segments).strip()

    from openai import OpenAI
    client = OpenAI(api_key=t.get("openai_api_key") or None)
    kwargs = {"model": t.get("model", "gpt-transcribe")}
    if lang:
        kwargs["language"] = lang
    with open(path, "rb") as f:
        r = client.audio.transcriptions.create(file=f, **kwargs)
    return (r.text or "").strip()


def skip_result(reason):
    return {"category": NO_TALK, "readiness": 0, "in_insurance": "", "insurance_kinds": [], "client_name": "",
            "summary": "", "buying_signals": [], "objections": [], "next_step": "",
            "meeting_ready": "", "meeting_date": "", "meeting_time": "", "meeting_weekday": "", "reason": reason}


def _fix(res):
    if res.get("category") not in CATEGORIES:
        res["category"] = "ПРОІНФОРМОВАНИЙ"
    for k in TOOL["input_schema"]["required"]:
        res.setdefault(k, [] if k in ("buying_signals", "objections", "insurance_kinds") else "")
    res["meeting_weekday"] = weekday_ua(res.get("meeting_date", ""))
    return res


WEEKDAYS_UA = ["Понеділок", "Вівторок", "Середа", "Четвер", "П'ятниця", "Субота", "Неділя"]


def weekday_ua(date_text):
    try:
        return WEEKDAYS_UA[datetime.datetime.strptime(date_text.strip(), "%d.%m.%Y").weekday()]
    except Exception:
        return ""


def classify(transcript, meta, cfg):
    import anthropic
    a = cfg["anthropic"]
    client = anthropic.Anthropic(api_key=a.get("api_key") or None)
    from profiles import by_key
    system = Path(by_key(cfg, meta.get("profile", "partners"))["prompt"]).read_text(encoding="utf-8")
    user = (
        "Данные звонка:\n"
        f"- Дата и время звонка: {meta.get('datetime', '')} "
        f"(сегодня {datetime.date.today():%d.%m.%Y}; по ним считай даты вроде «завтра», «в пятницу»)\n"
        f"- Телефон клиента: {meta.get('phone', '')}\n"
        f"- Менеджер: {meta.get('employee', '')}\n"
        f"- Длительность: {meta.get('duration', '')}\n\n"
        "Расшифровка (автоматическая, без разделения на роли, возможны ошибки распознавания):\n"
        f"<transcript>\n{transcript}\n</transcript>\n\n"
        "Проанализируй звонок и обязательно вызови инструмент save_call_analysis с результатом."
    )
    kwargs = dict(
        model=a.get("model", "claude-sonnet-5-5"),
        max_tokens=2000,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        tools=[TOOL],
        messages=[{"role": "user", "content": user}],
    )
    global _forced_ok
    msg = None
    if _forced_ok:
        try:
            msg = client.messages.create(tool_choice={"type": "tool", "name": TOOL["name"]}, **kwargs)
        except anthropic.BadRequestError as e:
            if "tool_choice" not in str(e):
                raise
            _forced_ok = False  # модель не поддерживает принудительный вызов
    if msg is None:
        msg = client.messages.create(tool_choice={"type": "auto"}, **kwargs)
    for block in msg.content:
        if block.type == "tool_use":
            return _fix(dict(block.input))
    # запасной вариант: модель ответила текстом с JSON
    text = "".join(getattr(b, "text", "") for b in msg.content)
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return _fix(json.loads(m.group(0)))
        except Exception:
            pass
    raise RuntimeError("Claude не вернул результат анализа")


def analyze_call(call, cfg):
    """Возвращает (transcript, result)."""
    if call.get("short"):
        return "", skip_result("Короткий звонок, разговора не было")
    cache = Path(f"data/calls/{call['id']}.transcript.txt")
    if cache.exists():
        transcript = cache.read_text(encoding="utf-8")
    else:
        transcript = transcribe(call["file"], cfg)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(transcript, encoding="utf-8")
    if len(transcript) < cfg.get("min_transcript_chars", 40):
        return transcript, skip_result("В записи нет разговора (тишина, автоответчик, сброс)")
    return transcript, classify(transcript, call, cfg)
