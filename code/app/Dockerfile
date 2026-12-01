# Ab1emoney (Абли Мани) — образ для сервера. Сборка: docker compose build (deploy/docker-compose.yml).
# Код лежит по пути /srv/ab1emoney/code/app, как в проекте: config.py считает корень проекта на два уровня выше.
# Данные — только в томе /data (BUDGET_DATA_DIR): база, фото, копии, выгрузки, personal.json.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/ab1emoney/code/app

COPY requirements.txt .
RUN grep -v '^pytest' requirements.txt > /tmp/requirements.txt \
    && pip install -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY budget ./budget
COPY web ./web

RUN useradd --system --uid 10001 --home-dir /data --no-create-home ab1emoney \
    && mkdir -p /data && chown ab1emoney /data

ENV BUDGET_DATA_DIR=/data \
    BUDGET_PERSONAL_FILE=/data/personal.json \
    BUDGET_HOST=0.0.0.0 \
    BUDGET_PORT=8077

USER ab1emoney
EXPOSE 8077

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:8077' + os.environ.get('BUDGET_BASE_PATH', '') + '/api/v1/health', timeout=4)"]

CMD ["python", "-m", "budget", "serve"]
