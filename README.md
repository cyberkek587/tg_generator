# 📄 Telegram PDF Generator

Узкий рабочий Telegram-бот: сотрудники присылают рабочие фото, бот собирает
из них PDF-отчёт A4 (заголовок, цвет или ч/Б) и присылает документ в чат.

Два входа:

1. **Чат** — единая «панель отчёта»: фото добавляются в любом порядке,
   любой текст становится заголовком, кнопки меняют режим и раскладку.
2. **Mini App («Конструктор»)** — загрузка пачкой, кадрирование, порядок
   фото, предпросмотр страниц, черновик в IndexedDB.

## Возможности

- **PDF на reportlab**: A4, поля 20 мм, заголовок 16 pt, 1/2/4 фото на
  странице, номера страниц, дата в колонтитуле, ч/Б или цвет.
- **Потоковая обработка фото**: JPEG встраивается без перекодирования,
  пиковая память при 50 фото — около 195 МБ.
- **Одна очередь сборки** на процесс: сборки не конкурируют за память,
  повторный запуск для чата не даёт дублей.
- **Пересборка без повторной загрузки**: кнопки «🔁 В цвете» / «▦ 2 на стр.»
  под готовым документом собирают его заново из уже подготовленных фото.
- **Редактор входящих PDF**: кнопка «Редактор» открывает миниатюры страниц,
  позволяет менять их порядок и удалять страницы; «Готово» отправляет новый PDF
  в исходный личный чат, сохраняя содержимое и ориентацию выбранных страниц.
  Подписанный токен позволяет восстановить исходник из Telegram после холодного
  старта Render. Ограничения: до 20 МБ и 300 страниц; срок ссылки — 24 часа.
- **Альбомы**: фото группы накапливаются и добавляются одним обновлением
  панели через 1,2 с после последнего фото.
- **HEIC/PNG/WebP** — через Pillow + pillow-heif, прозрачность кладётся на
  белый фон, EXIF-поворот учитывается.
- **Черновик Mini App** — фото и настройки сохраняются в IndexedDB и
  восстанавливаются после закрытия приложения.
- **Доступ** — белый список `ALLOWED_USERS` (пустой = все).

## Архитектура

```
tg_generator/
├── app/
│   ├── main.py              # FastAPI, lifespan (webhook/polling), /healthz
│   ├── config.py            # env, лимиты, таймзона
│   ├── api/webapp.py        # статика Mini App, /api/me, /api/generate_webapp, мост чат → конструктор
│   ├── bot/
│   │   ├── handlers.py      # панель, альбомы, документы, сборка, пересборка
│   │   ├── keyboards.py     # inline-клавиатуры
│   │   ├── panel.py         # рендер панели + троттлинг правок
│   │   ├── sessions.py      # in-memory сессии, блокировка на чат, TTL
│   │   └── texts.py         # все строки на русском
│   ├── services/
│   │   ├── images.py        # EXIF → ресайз → JPEG (HEIC, прозрачность)
│   │   ├── pdf.py           # reportlab: раскладки, ч/Б, колонтитулы
│   │   ├── tg_files.py      # скачивание по file_id, параллельно, ретраи
│   │   ├── jobs.py          # очередь сборки, реестр задач, пересборка
│   │   ├── pdf_editor.py    # временные PDF-сессии, миниатюры и порядок страниц
│   │   └── naming.py        # ДД.ММ.ГГГГ_подпись.pdf (Europe/Kyiv)
│   └── storage.py           # /tmp/tg_generator/jobs/<id>/ + очистка по TTL
├── web/                     # Vite + React 18 + TS + Tailwind v4
├── tests/
├── scripts/bench_pdf.py
├── pdf_service.py           # шим: from app.main import app
├── Dockerfile               # multi-stage: node build → python runtime
├── docker-compose.yml
└── requirements.txt
```

## Локальный запуск

```bash
cp .env.sample .env          # TELEGRAM_BOT_TOKEN=..., USE_POLLING=True
pip install -r requirements.txt
uvicorn app.main:app --port 10000 --reload

# фронт (Vite dev-сервер, проксирует /api на бэкенд)
cd web && npm install && npm run dev
```

Mini App в режиме разработки: `http://localhost:5173/app` (Vite) или
`http://localhost:10000/app` (собранный бандл).

### Переменные окружения

| Переменная | Обязательно | По умолчанию | Назначение |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | да | — | Токен бота от [@BotFather](https://t.me/BotFather) |
| `RENDER_EXTERNAL_URL` | нет | — | Публичный URL: вебхук и ссылка на Mini App |
| `USE_POLLING` | нет | `False` | `True` — long polling вместо вебхука |
| `ALLOWED_USERS` | нет | — | ID через запятую; пусто = все |
| `PORT` | нет | `10000` | Порт сервера |
| `TZ_NAME` | нет | `Europe/Kyiv` | Таймзона даты в имени файла |
| `STORAGE_ROOT` | нет | `/tmp/tg_generator` | Каталог задач |

## Docker

```bash
docker compose up -d --build
# или
docker build -t pdf-generator .
docker run -p 10000:10000 --env-file .env pdf-generator
```

Образ multi-stage: `node:20-alpine` собирает `web/dist`, `python:3.12-slim`
работает непривилегированным пользователем. `HEALTHCHECK` — `GET /healthz`.

## Использование

### Чат

1. Пришлите фото (можно альбомом или файлом JPEG/PNG/HEIC/WebP).
2. Любой текст становится заголовком отчёта.
3. Кнопки под панелью: `🎨 Цвет ⇄ Ч/Б`, `▦ 1/2/4`, `↩️ Убрать последнее`,
   `🗑 Сбросить`, `📱 Открыть в конструкторе`, `✅ Создать PDF`.
4. Готовый документ приходит с подписью `✅ Заголовок · N фото · M стр. · X МБ`
   и кнопками пересборки.

Команды: `/new` — новый отчёт, `/cancel` — сбросить, `/help` — справка.

### Конструктор

1. `/start` → «📱 Открыть Конструктор».
2. Добавьте фото, при необходимости кадрируйте (пропорции, поворот).
3. Проверьте раскладку в предпросмотре и нажмите «Отправить».

## Бенчмарк

```bash
python scripts/bench_pdf.py          # 20 и 50 фото, цвет и ч/Б
python scripts/bench_pdf.py 30 5     # свои N
```

Синтетика 4032×3024 JPEG, полный путь «подготовка → сборка»:

| фото | режим | время | пик RSS | PDF |
|---|---|---|---|---|
| 20 | цвет | 4,65 с | 188 МБ | 3,28 МБ |
| 50 | ч/Б | 11,22 с | 195 МБ | 5,19 МБ |

## Тесты и линтер

```bash
ruff check .
pytest -q
cd web && npm run build     # проверка TS и размера бандла
```

## Проверка перед деплоем (локально в Docker)

```bash
./scripts/local_check.sh                       # ruff + pytest + vitest + docker build
cp .env.sample .env.test                       # токен ТЕСТОВОГО бота, ALLOWED_USERS, RENDER_EXTERNAL_URL=<https-туннель>
docker compose -p tg_test -f docker-compose.test.yml up -d --build
curl -s localhost:10001/healthz                # {"ok":true}
docker compose -p tg_test -f docker-compose.test.yml down -v
```
Mini App в Telegram открывается только по HTTPS — для локального стенда нужен туннель
(`cloudflared tunnel --url http://localhost:10001`). Используйте отдельного тестового бота:
при старте сервис перенастраивает вебхук и кнопку меню бота на свой URL.

## Деплой (Render)

1. Создайте Web Service, подключите репозиторий — Render соберёт Dockerfile.
2. Задайте `TELEGRAM_BOT_TOKEN`, `RENDER_EXTERNAL_URL`, при необходимости
   `ALLOWED_USERS`.
3. При старте бот ставит вебхук на `<RENDER_EXTERNAL_URL>/webhook`.

> Free-план засыпает без трафика; первый запрос после сна дольше.
