# binotel-agent

**AI call analyst for sales teams on Binotel.** It listens to every call, tells you which leads are hot, and puts the results where your team already works: Google Sheets, the CRM card, Telegram and Google Calendar.

[Українською ↓](#українською)

![Python](https://img.shields.io/badge/python-3.12-blue) ![Claude](https://img.shields.io/badge/AI-Claude-orange) ![Deploy](https://img.shields.io/badge/deploy-Railway-purple) ![License](https://img.shields.io/badge/license-MIT-green)

---

## Why

Small sales teams make hundreds of calls a day, and nobody has time to listen to them. Follow-ups get forgotten, booked meetings get lost, and the owner can't see which leads are worth the effort.

[Binotel](https://www.binotel.ua/) is one of the most popular business phone systems in Ukraine, but it has no simple API for call recordings, and commercial call-analytics tools are expensive and handle mixed Ukrainian/Russian speech poorly. **binotel-agent** fills that gap: it is self-hosted and costs about **$10 per 1,000 calls** in AI usage.

## What it does

Every 30 minutes the agent:

1. **Collects new calls** from the Binotel cabinet (incoming and outgoing, with a recording, longer than 15 seconds).
2. **Transcribes** each recording (OpenAI speech-to-text).
3. **Analyzes** the conversation with **Claude**:
   - sorts the lead into one of 5 groups: `VIP ПОТЕНЦІАЛ`, `ГОТОВИЙ РОЗБИРАТИСЬ`, `ПРОІНФОРМОВАНИЙ`, `НЕ ГОТОВИЙ ПРАЦЮВАТИ`, `НЕГАТИВ`;
   - gives a readiness score, a summary, the next step, buying signals and objections;
   - finds the agreed **meeting date and time**.
4. **Delivers the results:**
   - 📊 a row in **Google Sheets** (a separate sheet per manager);
   - 📝 a **note in the client's CRM card** (Binotel SmartCRM) and sets the `Дзвінок` / `Потенціал` fields;
   - 💬 **hot leads with the audio** go to each manager's **Telegram group**;
   - 📅 booked meetings go to a shared **Google Calendar**, with a color per manager.

```mermaid
flowchart LR
    B[Binotel calls] --> T[Transcription]
    T --> C[Claude analysis]
    C --> S[Google Sheets]
    C --> R[CRM note + fields]
    C --> G[Telegram: hot leads]
    C --> K[Google Calendar: meetings]
```

## Example of a Telegram message

```
3. Іваненко Олена Петрівна
0501234567
https://my.binotel.ua/f/smartcrm/#/clients/123456

Група - ГОТОВИЙ РОЗБИРАТИСЬ
Готовність, % - 60
Резюме - ...
Наступний крок - ...
```

## Tech

Python 3.12 · Playwright (Binotel web cabinet) · Claude API (analysis) · OpenAI speech-to-text · gspread (Google Sheets) · Google Calendar API · Telegram Bot API · Docker · Railway

## Quick start (Railway)

1. **Fork** this repository and create a project on [Railway](https://railway.com) from it.
2. Attach a **Volume** at `/data`. The agent keeps its state there (which calls are done, Telegram groups, sign-in).
3. Add the **variables**:

| Variable | What it is |
|---|---|
| `CONFIG_YAML_B64` | your `config.yaml` (see `config.example.yaml`), base64 |
| `GOOGLE_SA_B64` | Google service-account key, base64 |
| `BINOTEL_SESSION_B64` | Binotel sign-in, exported from your PC with `export_for_railway.py` |
| `TELEGRAM_BOT_TOKEN` | *optional* — bot from @BotFather, added to groups named after managers |
| `GOOGLE_CALENDAR_ID` | *optional* — calendar shared with the service account ("make changes to events") |
| `REPORT_HOUR` | *optional* — hour (Kyiv time) of the daily report, sent to the Telegram group with «Звіт» in its name (default 20) |
| `HEALTHCHECK_URL` | *optional* — ping URL of an outside monitor (e.g. healthchecks.io) that alerts you if the whole server goes down |
| `LOOP_MIN` | *optional* — how often to check, minutes (default 30) |

Railway builds the Docker image and starts the agent. Progress and errors show in the logs and on the `Статус агента` sheet.

## Run locally

```bash
pip install -r requirements.txt
python -m playwright install chromium
cp config.example.yaml config.yaml   # fill in keys and spreadsheet id
python main.py --login               # sign in to Binotel once
python main.py --loop 30             # work continuously
```

Other modes: `--date 15.12.2026`, `--period 01.12.2026 10.12.2026 --only mazur`, `--last 10`.

## Managers and rules

Each manager is a profile in `profiles.py`: whose calls to take, which sheet to write to, and which analysis rules (`prompt*.md`) to use. Adding a new manager takes one line.

## Cost

Real numbers from production: **~1,300 calls for ~$12** (transcription + Claude together). Calls shorter than 15 seconds and calls already analyzed are skipped.

## Roadmap

- More phone systems besides Binotel
- Other CRMs and messengers
- Reports for team leads
- Setup guide in Ukrainian and English

## Security

No keys are stored in the code. Everything secret lives in environment variables. `config.yaml`, `service_account.json` and the browser profile are in `.gitignore`.

---

## Українською

**AI-аналітик дзвінків для команд продажів на Binotel.** Агент сам слухає кожну розмову, визначає «гарячих» клієнтів і передає результат туди, де вже працює команда: у Google Таблицю, картку клієнта в CRM, Telegram і Google Календар.

**Що робить кожні 30 хвилин:**
- бере нові дзвінки з кабінету Binotel;
- розшифровує запис і аналізує його за допомогою Claude: група клієнта, готовність, резюме, наступний крок, дата й час зустрічі;
- записує рядок у Google Таблицю (окремий лист для кожного менеджера);
- додає примітку в картку клієнта й ставить поля «Дзвінок» і «Потенціал»;
- надсилає гарячі дзвінки (VIP і «Готовий розбиратись») із записом у Telegram-групу менеджера;
- додає призначені зустрічі в спільний Google Календар, кожен менеджер своїм кольором.

**Вартість:** близько $10 за 1000 дзвінків.

**Запуск:** див. розділ [Quick start](#quick-start-railway) вище.

## License

MIT
