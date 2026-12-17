#!/usr/bin/env sh
# Проверка перед деплоем без установки Python/Node на хост: всё в контейнерах.
# Исходники монтируются только на чтение и копируются внутрь — хост не засоряется.
set -e
cd "$(dirname "$0")/.."

echo "== 1/3 ruff + pytest (python:3.12-slim)"
docker run --rm -v "$PWD":/src:ro -e TELEGRAM_BOT_TOKEN=123:abc -e USE_POLLING=True \
  -e PYTHONDONTWRITEBYTECODE=1 python:3.12-slim sh -c '
    set -e
    apt-get update -qq && apt-get install -y -qq --no-install-recommends fonts-dejavu-core tzdata >/dev/null
    cp -r /src /work && cd /work
    pip install -q --no-cache-dir -r requirements-dev.txt
    ruff check .
    python -m pytest -q -p no:cacheprovider'

echo "== 2/3 vitest (node:20-alpine)"
docker run --rm -v "$PWD/web":/src:ro node:20-alpine sh -c '
    set -e
    mkdir /work && cd /src && tar cf - --exclude=node_modules --exclude=dist . | tar xf - -C /work
    cd /work && npm ci --no-audit --no-fund --loglevel=error && npm test'

echo "== 3/3 docker build (внутри: tsc + vite build)"
docker build -t tg_generator:test .

echo "OK: всё зелёное"
