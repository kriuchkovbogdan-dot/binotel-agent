FROM python:3.12-slim-bookworm
ENV PYTHONUTF8=1 PYTHONUNBUFFERED=1 TZ=Europe/Kyiv DATA_DIR=/data
RUN apt-get update && apt-get install -y --no-install-recommends tzdata libatomic1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install --with-deps chromium
COPY . .
CMD ["python", "bootstrap.py"]
