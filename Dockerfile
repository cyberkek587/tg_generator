FROM python:3.10-slim

# Установка системных зависимостей для WeasyPrint, Pillow и поддержка кириллических шрифтов
# Здесь исправлено libgdk-pixbuf2.0-0 на libgdk-pixbuf-2.0-0 для поддержки Debian Trixie
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    python3-dev \
    python3-pip \
    libcairo2 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    shared-mime-info \
    libffi-dev \
    fonts-dejavu \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PORT=10000
EXPOSE 10000

CMD ["sh", "-c", "uvicorn pdf_service:app --host 0.0.0.0 --port ${PORT}"]
