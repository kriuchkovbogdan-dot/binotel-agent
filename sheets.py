"""Запись результатов в Google Таблицу (через сервисный аккаунт Google)."""
import gspread

HEADERS = [
    # параметры «Потенційні партнери»
    "Дата і час дзвінка", "Ім'я", "Телефон",
    "Чи займається страхуванням", "Яким саме", "Готовий на зустріч",
    "День зустрічі", "Дата зустрічі", "Час зустрічі",
    # общий анализ разговора
    "Група", "Готовність, %", "Тривалість", "Резюме", "Наступний крок",
    "Чому така група", "Сигнали інтересу", "Заперечення",
    "ID дзвінка", "Розшифровка",
]
DEFAULT_SHEET = "Потенційні партнери"
INS = ("Чи займається страхуванням", "Яким саме")
MEET_COLORS = {
    "Так": {"red": 0.72, "green": 0.88, "blue": 0.72},
    "Ні": {"red": 0.96, "green": 0.80, "blue": 0.80},
}
GROUP_COLORS = {
    "VIP ПОТЕНЦІАЛ": {"red": 0.55, "green": 0.82, "blue": 0.55},
    "ГОТОВИЙ РОЗБИРАТИСЬ": {"red": 0.80, "green": 0.92, "blue": 0.75},
    "ПРОІНФОРМОВАНИЙ": {"red": 1.0, "green": 0.93, "blue": 0.70},
    "НЕ ГОТОВИЙ ПРАЦЮВАТИ": {"red": 0.90, "green": 0.90, "blue": 0.90},
    "НЕГАТИВ": {"red": 0.96, "green": 0.74, "blue": 0.74},
}


def _col_letter(i):
    s, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


class Sheet:
    def __init__(self, cfg, profile=None):
        g = cfg["google"]
        profile = profile or {"sheet": g.get("worksheet") or DEFAULT_SHEET, "insurance_cols": True}
        self.ins = profile.get("insurance_cols", True)
        self.headers = HEADERS if self.ins else [h for h in HEADERS if h not in INS]
        self.meet_col = self.headers.index("Готовий на зустріч")
        self.group_col = self.headers.index("Група")
        self.id_col = self.headers.index("ID дзвінка")
        gc = gspread.service_account(filename=g["service_account_json"])
        self.sh = gc.open_by_key(g["spreadsheet_id"])
        self.ws = self._open(profile["sheet"])
        first = self.ws.row_values(1)
        if first and first != self.headers:
            self.ws.clear()  # на листі старий формат колонок — починаємо лист заново
            self._clear_formats()
            first = []
        if not first:
            self._init_sheet()

    def _open(self, name):
        try:
            return self.sh.worksheet(name)
        except gspread.WorksheetNotFound:
            return self.sh.add_worksheet(title=name, rows=1000, cols=len(HEADERS))

    def _clear_formats(self):
        try:
            meta = self.sh.fetch_sheet_metadata()
            for sh in meta.get("sheets", []):
                if sh["properties"]["sheetId"] == self.ws.id:
                    n = len(sh.get("conditionalFormats", []))
                    reqs = [{"deleteConditionalFormatRule": {"sheetId": self.ws.id, "index": 0}} for _ in range(n)]
                    if reqs:
                        self.sh.batch_update({"requests": reqs})
        except Exception:
            pass

    def _rule(self, col, value, color):
        return {"addConditionalFormatRule": {"index": 0, "rule": {
            "ranges": [{"sheetId": self.ws.id, "startRowIndex": 1,
                        "startColumnIndex": col, "endColumnIndex": col + 1}],
            "booleanRule": {
                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": value}]},
                "format": {"backgroundColor": color},
            },
        }}}

    def _init_sheet(self):
        if self.ws.col_count < len(self.headers):
            self.ws.add_cols(len(self.headers) - self.ws.col_count)
        self.ws.update(range_name="A1", values=[self.headers])
        self.ws.freeze(rows=1)
        requests = [self._rule(self.meet_col, v, c) for v, c in MEET_COLORS.items()]
        requests += [self._rule(self.group_col, v, c) for v, c in GROUP_COLORS.items()]
        requests.append({"repeatCell": {
            "range": {"sheetId": self.ws.id, "startRowIndex": 0, "endRowIndex": 1},
            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
            "fields": "userEnteredFormat.textFormat.bold"}})
        try:
            self.sh.batch_update({"requests": requests})
        except Exception:
            pass  # оформление — не критично

    def append(self, call, transcript, r):
        row = [
            call.get("datetime", ""),
            call.get("name") or r.get("client_name", ""),
            call.get("phone_number") or call.get("phone", ""),
        ] + ([r.get("in_insurance", ""), ", ".join(r.get("insurance_kinds", []) or [])] if self.ins else []) + [
            r.get("meeting_ready", ""), r.get("meeting_weekday", ""),
            r.get("meeting_date", ""), r.get("meeting_time", ""),
            r.get("category", ""), r.get("readiness", ""), call.get("duration", ""),
            r.get("summary", ""), r.get("next_step", ""), r.get("reason", ""),
            "; ".join(r.get("buying_signals", []) or []), "; ".join(r.get("objections", []) or []),
            str(call["id"]), (transcript or "")[:45000],  # лимит ячейки — 50 000 символов
        ]
        # если этот звонок уже есть в таблице — обновляем строку, а не дублируем
        try:
            ids = self.ws.col_values(self.id_col + 1)
        except Exception:
            ids = []
        if str(call["id"]) in ids:
            n = ids.index(str(call["id"])) + 1
            self.ws.update(range_name=f"A{n}:{_col_letter(len(self.headers) - 1)}{n}", values=[row],
                           value_input_option="RAW")
        else:
            self.ws.append_row(row, value_input_option="RAW")
