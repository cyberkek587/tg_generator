# --- stage 1: сборка Mini App ---
FROM node:20-alpine AS web
WORKDIR /build
COPY web/package.json web/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# --- stage 2: runtime ---
FROM python:3.12-slim

# Шрифты для кириллицы в PDF и таймзоны для имени файла
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-dejavu-core \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
COPY pdf_service.py ./
# web/dist исключён в .dockerignore: берём бандл из стадии web, а не из контекста (FIX-2)
COPY --from=web /build/dist web/dist

# /tmp/tg_generator создаётся в образе с владельцем appuser: новый именованный volume
# docker копирует вместе с правами, иначе точка монтирования принадлежит root (v3.2)
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /tmp/tg_generator/jobs \
    && chown -R appuser:appuser /app /tmp/tg_generator
USER appuser

ENV PORT=10000
EXPOSE 10000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["sh", "-c", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT:-10000}/healthz', timeout=4)\""]

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
