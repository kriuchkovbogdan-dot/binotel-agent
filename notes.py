"""Текст примітки для картки клієнта (без даних дзвінка: дата, ім'я, телефон, тривалість, ID, розшифровка)."""

FIELDS = [
    ("Чи займається страхуванням", lambda r: r.get("in_insurance", "")),
    ("Яким саме", lambda r: ", ".join(r.get("insurance_kinds", []) or [])),
    ("Готовий на зустріч", lambda r: r.get("meeting_ready", "")),
    None,
    ("День зустрічі", lambda r: r.get("meeting_weekday", "")),
    ("Дата зустрічі", lambda r: r.get("meeting_date", "")),
    ("Час зустрічі", lambda r: r.get("meeting_time", "")),
    None,
    ("Група", lambda r: r.get("category", "")),
    ("Готовність, %", lambda r: r.get("readiness", "")),
    None,
    ("Резюме", lambda r: r.get("summary", "")),
    ("Наступний крок", lambda r: r.get("next_step", "")),
    None,
    ("Чому така група", lambda r: r.get("reason", "")),
    None,
    ("Сигнали інтересу", lambda r: "; ".join(r.get("buying_signals", []) or [])),
    None,
    ("Заперечення", lambda r: "; ".join(r.get("objections", []) or [])),
]


def note_text(r, insurance=True):
    lines = []
    for f in FIELDS:
        if not insurance and f is not None and f[0] in ("Чи займається страхуванням", "Яким саме"):
            continue
        if f is None:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        label, get = f
        v = str(get(r) or "").strip()
        if not v and label in ("День зустрічі", "Дата зустрічі", "Час зустрічі"):
            continue  # зустріч не призначена — не пишемо порожні рядки
        lines.append(f"{label} - {v or '—'}")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)
