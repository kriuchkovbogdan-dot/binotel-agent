"""Кого аналізуємо: умови -> лист таблиці, критерії аналізу, колонки.
Перевіряються по черзі, береться перший профіль, що підійшов.
  employee           — частина імені менеджера, який дзвонив (лінія в журналі Binotel);
  card_type          — «Тип клієнта» в картці SmartCRM;
  card_responsible   — «Відповідальний» у картці SmartCRM.
"""

DEFAULT_PROFILES = [
    {"key": "clients", "employee": "Деркач", "sheet": "Клієнти_Деркач",
     "prompt": "prompt_clients.md", "insurance_cols": False},
    {"key": "partners", "employee": "Катунін", "sheet": "Потенційні партнери",
     "prompt": "prompt.md", "insurance_cols": True},
    {"key": "mazur", "employee": "Мазур", "sheet": "Мазур",
     "prompt": "prompt_script.md", "insurance_cols": True},
    {"key": "kozak", "employee": "Козак", "sheet": "Козак",
     "prompt": "prompt_script.md", "insurance_cols": True},
    {"key": "grubelyas", "employee": "Грубеляс", "sheet": "Грубеляс",
     "prompt": "prompt.md", "insurance_cols": True},
    {"key": "kryuchkov", "employee": "Крючков", "sheet": "Крючков",
     "prompt": "prompt.md", "insurance_cols": True},
    {"key": "dombrovska", "employee": "Домбровс", "sheet": "Домбровська",
     "prompt": "prompt_script.md", "insurance_cols": True},
    {"key": "gorohov", "employee": "Горохов", "sheet": "Горохов",
     "prompt": "prompt_script.md", "insurance_cols": True},
]


def get_profiles(cfg):
    return cfg.get("profiles") or DEFAULT_PROFILES


def choose(cfg, call, cards):
    """cards — об'єкт із методом card(client_id) -> {"type": str, "responsible": str}."""
    name = str(call.get("employee_name") or "").lower()
    for p in get_profiles(cfg):
        if p.get("employee") and p["employee"].lower() not in name:
            continue
        if p.get("card_type") or p.get("card_responsible"):
            c = cards.card(call.get("client_id"))
            if p.get("card_type") and p["card_type"].lower() not in c["type"].lower():
                continue
            if p.get("card_responsible") and p["card_responsible"].lower() not in c["responsible"].lower():
                continue
        return p
    return None


def by_key(cfg, key):
    for p in get_profiles(cfg):
        if p["key"] == key:
            return p
    return get_profiles(cfg)[0]
