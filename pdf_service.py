import os
import io
import base64
import logging
import tempfile
import threading
import requests
from typing import List, Dict, Any
from fastapi import FastAPI, Request, HTTPException
from pydantic import BaseModel
from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML, CSS
from weasyprint.text.fonts import FontConfiguration
from PIL import Image, ImageOps
import telebot
from telebot import types
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("unified_pdf_service")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL")

if not BOT_TOKEN:
    raise ValueError("TELEGRAM_BOT_TOKEN environment variable is missing!")

bot = telebot.TeleBot(BOT_TOKEN, threaded=False)
app = FastAPI()

# Хранилище сессий в оперативной памяти (для работы в режиме веб-хука/polling)
user_sessions: Dict[int, Dict[str, Any]] = {}

class PDFRequest(BaseModel):
    chat_id: int
    caption: str
    is_color: bool
    photos: List[str]  # Список путей файлов Telegram (например, photos/file_0.jpg)


def get_session(chat_id: int) -> Dict[str, Any]:
    if chat_id not in user_sessions:
        user_sessions[chat_id] = {
            "state": "idle",
            "caption": None,
            "is_color": True,
            "photos": []
        }
    return user_sessions[chat_id]


def image_to_data_uri(input_path: str, convert_to_grayscale: bool = False, target_format: str = 'JPEG', quality: int = 85) -> str:
    """Конвертирует изображение во временный base64 data URI."""
    with Image.open(input_path) as img:
        img_oriented = ImageOps.exif_transpose(img)
        if convert_to_grayscale:
            processed_img = img_oriented.convert('L')
        else:
            processed_img = img_oriented

        if target_format == 'JPEG' and processed_img.mode in ('RGBA', 'LA', 'P'):
            if processed_img.mode == 'RGBA':
                bg = Image.new("RGB", processed_img.size, (255, 255, 255))
                bg.paste(processed_img, mask=processed_img.split()[3])
                processed_img = bg
            elif processed_img.mode == 'LA':
                processed_img = processed_img.convert('L')
            elif processed_img.mode == 'P':
                if 'transparency' in processed_img.info:
                    processed_img = processed_img.convert('RGBA')
                    bg = Image.new("RGB", processed_img.size, (255, 255, 255))
                    bg.paste(processed_img, mask=processed_img.split()[3])
                    processed_img = bg
                else:
                    processed_img = processed_img.convert('RGB')

        byte_io = io.BytesIO()
        save_params = {'format': target_format}
        if target_format == 'JPEG':
            save_params['quality'] = quality

        processed_img.save(byte_io, **save_params)
        byte_io.seek(0)

        base64_string = base64.b64encode(byte_io.getvalue()).decode('utf-8')
        return f"data:image/{target_format.lower()};base64,{base64_string}"


def download_file_from_telegram(file_path: str) -> bytes:
    url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    response = requests.get(url)
    if response.status_code != 200:
        raise Exception(f"Failed to download image from Telegram: {response.status_code}")
    return response.content


def compile_and_send_pdf(chat_id: int, caption: str, is_color: bool, photos: List[str]) -> bool:
    """Ядро генератора. Этот метод остается неизменным при переходе на Serverless."""
    processed_photos = []
    with tempfile.TemporaryDirectory() as temp_dir:
        for idx, file_path in enumerate(photos):
            try:
                file_bytes = download_file_from_telegram(file_path)
                temp_file_path = os.path.join(temp_dir, f"photo_{idx}.jpg")
                with open(temp_file_path, "wb") as f:
                    f.write(file_bytes)

                convert_to_grayscale = not is_color
                data_uri = image_to_data_uri(temp_file_path, convert_to_grayscale=convert_to_grayscale)
                processed_photos.append({"photo_path_for_pdf": data_uri})
            except Exception as e:
                logger.error(f"Error processing image {file_path}: {e}")
                processed_photos.append({"photo_path_for_pdf": None, "id": f"Failed_ID_{idx}"})

        # Рендеринг HTML
        env = Environment(loader=FileSystemLoader("."))
        template = env.get_template('pdf_template.html')
        job_data = {"address_for_pdf_header": caption}
        html_content = template.render(job=job_data, photos=processed_photos)

        # Компиляция PDF
        font_config = FontConfiguration()
        css_string = 'body { font-family: "DejaVu Sans", sans-serif; }'

        pdf_io = io.BytesIO()
        HTML(string=html_content).write_pdf(
            pdf_io,
            stylesheets=[CSS(string=css_string, font_config=font_config)],
            font_config=font_config
        )
        pdf_bytes = pdf_io.getvalue()

        # Отправка файла в Telegram
        telegram_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
        files = {'document': ('report.pdf', pdf_bytes, 'application/pdf')}
        data = {'chat_id': chat_id, 'caption': '✅ Ваш PDF документ успешно создан!'}
        tg_res = requests.post(telegram_url, data=data, files=files)

        return tg_res.status_code == 200


# =====================================================================
# СЛОЙ 1. API ЭНДПОИНТ (Для будущего деплоя Telegram Serverless)
# =====================================================================

@app.post("/generate")
async def generate_pdf_endpoint(req: PDFRequest):
    """Этот эндпоинт будет вызывать Serverless JS-бот в будущем."""
    success = compile_and_send_pdf(
        chat_id=req.chat_id,
        caption=req.caption,
        is_color=req.is_color,
        photos=req.photos
    )
    if success:
        return {"success": True}
    else:
        return {"success": False, "error": "Failed to generate or send PDF"}


# =====================================================================
# СЛОЙ 2. ЛОКАЛЬНАЯ ЛОГИКА ДИАЛОГА БОТА (Временная замена Serverless)
# =====================================================================

@bot.message_handler(commands=['start', 'reset'])
def cmd_start(message):
    chat_id = message.chat.id
    session = get_session(chat_id)
    session["state"] = "idle"
    session["photos"] = []
    session["caption"] = None

    bot.send_message(
        chat_id,
        "👋 Привет! Я помогу собрать ваши фотографии в один PDF-отчет.\n\n"
        "Просто отправьте или перешлите мне одну или несколько фотографий."
    )


@bot.message_handler(content_types=['photo'])
def handle_photo(message):
    chat_id = message.chat.id
    session = get_session(chat_id)

    if session["state"] != "collecting":
        session["state"] = "collecting"
        session["photos"] = []
        session["caption"] = None

    # Получаем filePath изображения от Telegram
    file_info = bot.get_file(message.photo[-1].file_id)
    session["photos"].append(file_info.file_path)

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("➡️ Перейти к подписи", callback_data="step_caption"))

    bot.send_message(
        chat_id,
        f"📸 Фотография #{len(session['photos'])} сохранена! Отправьте еще фото или продолжите.",
        reply_markup=markup
    )


@bot.callback_query_handler(func=lambda call: call.data == "step_caption")
def callback_step_caption(call):
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    bot.answer_callback_query(call.id)

    session["state"] = "awaiting_caption"
    bot.send_message(chat_id, "✍️ Пожалуйста, введите текст заголовка для верха вашего PDF-документа:")


@bot.message_handler(func=lambda msg: get_session(msg.chat.id)["state"] == "awaiting_caption")
def handle_caption_text(message):
    chat_id = message.chat.id
    session = get_session(chat_id)

    session["caption"] = message.text
    session["state"] = "awaiting_color"

    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("🌈 Цветной", callback_data="color_yes"),
        types.InlineKeyboardButton("🔲 Черно-белый", callback_data="color_no")
    )

    bot.send_message(
        chat_id,
        f"✍️ Подпись сохранена: \"{message.text}\"\n\nТеперь выберите режим цвета:",
        reply_markup=markup
    )


@bot.callback_query_handler(func=lambda call: call.data in ["color_yes", "color_no"])
def callback_color(call):
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    bot.answer_callback_query(call.id)

    session["is_color"] = (call.data == "color_yes")
    session["state"] = "ready"

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📄 Сгенерировать PDF", callback_data="generate_pdf"))

    mode_text = "🌈 Цветной" if session["is_color"] else "🔲 Черно-белый"
    bot.send_message(
        chat_id,
        f"🎨 Выбран режим: {mode_text}.\n\nВсё готово для генерации!",
        reply_markup=markup
    )


@bot.callback_query_handler(func=lambda call: call.data == "generate_pdf")
def callback_generate_pdf(call):
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    bot.answer_callback_query(call.id)

    if not session["photos"]:
        bot.send_message(chat_id, "❌ Нет фотографий для генерации.")
        return

    bot.send_message(chat_id, "⏳ Генерирую PDF... Пожалуйста, подождите.")

    # Вызываем наше ядро сборки локально
    success = compile_and_send_pdf(
        chat_id=chat_id,
        caption=session["caption"] or "Без названия",
        is_color=session["is_color"],
        photos=session["photos"]
    )

    if success:
        # Очищаем сессию
        session["photos"] = []
        session["state"] = "idle"
        session["caption"] = None
    else:
        bot.send_message(chat_id, "❌ Произошла ошибка генерации PDF.")


# =====================================================================
# НАСТРОЙКА СЕРВЕРА И ВЕБ-ХУКОВ
# =====================================================================

@app.post("/webhook")
async def telegram_webhook(request: Request):
    """Эндпоинт для приема веб-хуков от Telegram на Render.com"""
    json_str = await request.body()
    update = types.Update.de_json(json_str.decode('utf-8'))
    bot.process_new_updates([update])
    return {"status": "ok"}


@app.get("/")
def read_root():
    return {"status": "running"}


@app.on_event("startup")
def startup_event():
    # Если запущен локально и передан флаг USE_POLLING
    if os.getenv("USE_POLLING", "False").lower() == "true":
        logger.info("Starting bot in local polling mode (no ports exposed)...")
        bot.remove_webhook()
        # Запускаем в фоновом потоке, чтобы не блокировать FastAPI
        threading.Thread(target=bot.infinity_polling, daemon=True).start()

    # Если запущен в облаке Render
    elif RENDER_EXTERNAL_URL:
        webhook_url = f"{RENDER_EXTERNAL_URL.rstrip('/')}/webhook"
        logger.info(f"Setting Telegram webhook to: {webhook_url}")
        bot.remove_webhook()
        bot.set_webhook(url=webhook_url)
