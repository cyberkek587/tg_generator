import os
import io
import re
import base64
import logging
import tempfile
import threading
import datetime
import requests
from typing import List, Dict, Any
from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse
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


def get_safe_filename(caption: str) -> str:
    current_date = datetime.datetime.now().strftime("%d.%m.%Y")
    safe_caption = re.sub(r'[^\w\s\-\.\(\)]', '', caption, flags=re.UNICODE).strip()
    safe_caption = re.sub(r'\s+', '_', safe_caption)
    if not safe_caption:
        safe_caption = "отчет"
    return f"{current_date}_{safe_caption}.pdf"


def image_to_data_uri(input_path: str, convert_to_grayscale: bool = False, target_format: str = 'JPEG', quality: int = 85) -> str:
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


def compile_and_send_pdf_from_upload(chat_id: int, caption: str, is_color: bool, uploaded_files: List[UploadFile]) -> bool:
    """Ядро сборщика. Работает напрямую с файлами, загруженными через Mini App."""
    processed_photos_data_uris = []
    
    with tempfile.TemporaryDirectory() as temp_dir:
        for idx, upload_file in enumerate(uploaded_files):
            try:
                local_temp_photo_path = os.path.join(temp_dir, f"photo_{idx}.jpg")
                
                # Записываем байты загруженного файла во временный файл
                contents = upload_file.file.read()
                with open(local_temp_photo_path, "wb") as f:
                    f.write(contents)
                
                convert_to_grayscale = not is_color
                data_uri = image_to_data_uri(local_temp_photo_path, convert_to_grayscale=convert_to_grayscale)
                processed_photos_data_uris.append({"photo_path_for_pdf": data_uri})
            except Exception as e:
                logger.error(f"Error processing uploaded image: {e}")
                processed_photos_data_uris.append({"photo_path_for_pdf": None, "id": f"Failed_ID_{idx}"})

        # Рендеринг HTML
        env = Environment(loader=FileSystemLoader("."))
        template = env.get_template('pdf_template.html')
        job_data = {"address_for_pdf_header": caption}
        html_content = template.render(job=job_data, photos=processed_photos_data_uris)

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

        # Красивое имя файла
        custom_filename = get_safe_filename(caption)

        # Отправка файла в Telegram
        telegram_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
        files = {'document': (custom_filename, pdf_bytes, 'application/pdf')}
        data = {'chat_id': chat_id, 'caption': '✅ Ваш PDF документ успешно создан!'}
        tg_res = requests.post(telegram_url, data=data, files=files)
        
        return tg_res.status_code == 200


# =====================================================================
# СЛОЙ 1: ФРОНТЕНД И API ДЛЯ MINI APP (Текстовый веб-интерфейс)
# =====================================================================

@app.get("/app", response_class=HTMLResponse)
async def get_mini_app():
    """Отдает красивый интерфейс Mini App нативного вида (под цвет темы Telegram)"""
    html_content = """
    <!DOCTYPE html>
    <html lang="ru">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
        <title>Конструктор PDF</title>
        <script src="https://telegram.org/js/telegram-web-app.js"></script>
        <script src="https://cdn.tailwindcss.com"></script>
        <style>
            body {
                background-color: var(--tg-theme-bg-color, #efeff4);
                color: var(--tg-theme-text-color, #000000);
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            }
            .card {
                background-color: var(--tg-theme-secondary-bg-color, #ffffff);
            }
            .tg-button {
                background-color: var(--tg-theme-button-color, #2481cc);
                color: var(--tg-theme-button-text-color, #ffffff);
            }
        </style>
    </head>
    <body class="p-4">
        <div class="max-w-md mx-auto">
            <h1 class="text-xl font-bold mb-4 text-center">📄 Конструктор PDF</h1>

            <!-- Заголовок отчета -->
            <div class="card p-4 rounded-xl shadow-sm mb-4">
                <label class="block text-xs font-semibold uppercase tracking-wider text-gray-500 mb-1">Заголовок (Подпись PDF)</label>
                <input type="text" id="caption" placeholder="Например: Такса парк" class="w-full px-3 py-2 border rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 bg-transparent">
            </div>

            <!-- Выбор цветности -->
            <div class="card p-4 rounded-xl shadow-sm mb-4 flex justify-between items-center">
                <span class="text-sm font-semibold">Режим отображения:</span>
                <div class="flex space-x-2">
                    <button id="color_yes" onclick="setColorMode(true)" class="tg-button px-3 py-1.5 rounded-lg text-sm font-medium shadow-sm">🌈 Цветной</button>
                    <button id="color_no" onclick="setColorMode(false)" class="bg-gray-200 text-gray-700 px-3 py-1.5 rounded-lg text-sm font-medium">🔲 Ч/Б</button>
                </div>
            </div>

            <!-- Загрузка фото -->
            <div class="card p-4 rounded-xl shadow-sm mb-4">
                <label class="block text-xs font-semibold uppercase tracking-wider text-gray-500 mb-2">Фотографии для отчета</label>
                <input type="file" id="file_input" multiple accept="image/*" class="hidden" onchange="handleFileSelect(event)">
                <button onclick="document.getElementById('file_input').click()" class="w-full border-2 border-dashed border-blue-400 py-4 rounded-xl text-center cursor-pointer hover:bg-blue-50 transition-colors">
                    <span class="text-blue-500 font-medium">➕ Выбрать фотографии</span>
                    <p class="text-xs text-gray-400 mt-1">Можно выбрать сразу несколько</p>
                </button>
            </div>

            <!-- Сортировка и предпросмотр -->
            <div id="preview_container" class="space-y-2 mb-20"></div>

            <!-- Нижняя нативная кнопка отправки (всегда закреплена снизу) -->
            <div class="fixed bottom-0 left-0 right-0 p-4 bg-transparent">
                <button id="submit_btn" onclick="submitData()" class="tg-button w-full py-3.5 rounded-xl font-bold shadow-lg flex justify-center items-center space-x-2">
                    <span>🚀 Сгенерировать и отправить</span>
                </button>
            </div>
        </div>

        <!-- Оверлей загрузки -->
        <div id="loading_overlay" class="fixed inset-0 bg-black/60 backdrop-blur-sm hidden z-50 flex flex-col justify-center items-center text-white">
            <div class="animate-spin rounded-full h-12 w-12 border-t-2 border-b-2 border-white mb-4"></div>
            <p class="font-bold text-lg">Сборка PDF...</p>
            <p class="text-sm text-gray-300 mt-1">Обычно это занимает 3-5 секунд</p>
        </div>

        <script>
            const tg = window.Telegram.WebApp;
            tg.expand(); // Разворачиваем окно во весь экран

            let selectedFiles = [];
            let isColor = true;

            function setColorMode(mode) {
                isColor = mode;
                document.getElementById('color_yes').className = mode ? 'tg-button px-3 py-1.5 rounded-lg text-sm font-medium shadow-sm' : 'bg-gray-200 text-gray-700 px-3 py-1.5 rounded-lg text-sm font-medium';
                document.getElementById('color_no').className = !mode ? 'tg-button px-3 py-1.5 rounded-lg text-sm font-medium shadow-sm' : 'bg-gray-200 text-gray-700 px-3 py-1.5 rounded-lg text-sm font-medium';
            }

            function handleFileSelect(event) {
                const files = Array.from(event.target.files);
                selectedFiles = selectedFiles.concat(files);
                renderPreviews();
                event.target.value = ''; // Сброс для возможности повторного выбора
            }

            function renderPreviews() {
                const container = document.getElementById('preview_container');
                container.innerHTML = '';

                if (selectedFiles.length === 0) {
                    container.innerHTML = '<p class="text-center text-gray-400 text-sm py-4">Снимки не выбраны</p>';
                    return;
                }

                selectedFiles.forEach((file, index) => {
                    const objectUrl = URL.createObjectURL(file);
                    const div = document.createElement('div');
                    div.className = 'card p-3 rounded-xl shadow-sm flex items-center justify-between border border-gray-100';
                    div.innerHTML = `
                        <div class="flex items-center space-x-3">
                            <img src="${objectUrl}" class="w-12 h-12 object-cover rounded-lg">
                            <span class="text-sm font-medium truncate max-w-[120px]">${file.name}</span>
                        </div>
                        <div class="flex items-center space-x-2">
                            <button onclick="moveUp(${index})" class="p-1 px-2.5 bg-gray-100 rounded-lg text-sm hover:bg-gray-200">↑</button>
                            <button onclick="moveDown(${index})" class="p-1 px-2.5 bg-gray-100 rounded-lg text-sm hover:bg-gray-200">↓</button>
                            <button onclick="deleteFile(${index})" class="p-1 px-2.5 bg-red-100 text-red-500 rounded-lg text-sm hover:bg-red-200">❌</button>
                        </div>
                    `;
                    container.appendChild(div);
                });
            }

            function moveUp(index) {
                if (index > 0) {
                    const temp = selectedFiles[index];
                    selectedFiles[index] = selectedFiles[index - 1];
                    selectedFiles[index - 1] = temp;
                    renderPreviews();
                }
            }

            function moveDown(index) {
                if (index < selectedFiles.length - 1) {
                    const temp = selectedFiles[index];
                    selectedFiles[index] = selectedFiles[index + 1];
                    selectedFiles[index + 1] = temp;
                    renderPreviews();
                }
            }

            function deleteFile(index) {
                selectedFiles.splice(index, 1);
                renderPreviews();
            }

            async function submitData() {
                if (selectedFiles.length === 0) {
                    alert("Пожалуйста, выберите хотя бы одну фотографию.");
                    return;
                }

                const user = tg.initDataUnsafe.user;
                if (!user) {
                    alert("Ошибка: Не удалось определить ваш ID в Telegram.");
                    return;
                }

                const caption = document.getElementById('caption').value || "Без названия";
                
                // Включаем лоадер
                document.getElementById('loading_overlay').classList.remove('hidden');

                const formData = new FormData();
                formData.append('chat_id', user.id);
                formData.append('caption', caption);
                formData.append('is_color', isColor);
                
                selectedFiles.forEach((file) => {
                    formData.append('files', file);
                });

                try {
                    const response = await fetch('/api/generate_webapp', {
                        method: 'POST',
                        body: formData
                    });

                    const result = await response.json();
                    
                    document.getElementById('loading_overlay').classList.add('hidden');

                    if (result.success) {
                        tg.showAlert("✅ Отчет успешно создан и отправлен вам в чат!");
                        tg.close(); // Нативно закрываем Mini App
                    } else {
                        alert("Ошибка генерации: " + (result.error || "Неизвестная ошибка"));
                    }
                } catch (error) {
                    document.getElementById('loading_overlay').classList.add('hidden');
                    alert("Ошибка связи с сервером: " + error.message);
                }
            }
        </script>
    </body>
    </html>
    """
    return html_content


@app.post("/api/generate_webapp")
async def generate_webapp_endpoint(
    chat_id: int = Form(...),
    caption: str = Form(...),
    is_color: bool = Form(...),
    files: List[UploadFile] = File(...)
):
    """Принимает файлы и параметры из Mini App и сразу запускает сборку PDF."""
    logger.info(f"Mini App /api/generate_webapp called for chat {chat_id} with {len(files)} files")
    success = compile_and_send_pdf_from_upload(
        chat_id=chat_id,
        caption=caption,
        is_color=is_color,
        uploaded_files=files
    )
    if success:
        return {"success": True}
    else:
        return {"success": False, "error": "Не удалось скомпилировать или отправить PDF."}


# =====================================================================
# СЛОЙ 2: ЛОГИКА СТАРТА БОТА (Присылает кнопку открытия Mini App)
# =====================================================================

@bot.message_handler(commands=['start', 'reset'])
def cmd_start(message):
    chat_id = message.chat.id
    
    markup = types.InlineKeyboardMarkup()
    
    # Ссылка на Mini App, хостящийся на вашем Render-домене
    web_app_url = f"{RENDER_EXTERNAL_URL.rstrip('/')}/app" if RENDER_EXTERNAL_URL else "https://your-render-url.onrender.com/app"
    
    markup.add(types.InlineKeyboardButton("📱 Открыть Конструктор", web_app=types.WebAppInfo(url=web_app_url)))
    
    bot.send_message(
        chat_id, 
        "👋 Добро пожаловать!\n\n"
        "Теперь вы можете собирать PDF-отчеты в удобном визуальном конструкторе.\n\n"
        "Нажмите на кнопку ниже, чтобы открыть приложение, загрузить фото и упорядочить их.",
        reply_markup=markup
    )


# =====================================================================
# НАСТРОЙКА СЕРВЕРА И ВЕБ-ХУКОВ
# =====================================================================

@app.post("/webhook")
async def telegram_webhook(request: Request):
    if request.headers.get('Content-Type') == 'application/json':
        json_str = await request.body()
        update = types.Update.de_json(json_str.decode('utf-8'))
        bot.process_new_updates([update])
        return {"status": "ok"}
    raise HTTPException(status_code=403, detail="Invalid Content-Type")


@app.get("/")
def read_root():
    return {"status": "running", "message": "Bot is active."}


@app.on_event("startup")
def startup_event():
    if USE_POLLING_LOCAL:
        logger.info("Starting bot in local polling mode (no ports exposed)...")
        bot.remove_webhook()
        threading.Thread(target=bot.infinity_polling, daemon=True).start()
    elif RENDER_EXTERNAL_URL:
        webhook_url = f"{RENDER_EXTERNAL_URL.rstrip('/')}/webhook"
        logger.info(f"Setting Telegram webhook to: {webhook_url}")
        bot.remove_webhook()
        bot.set_webhook(url=webhook_url)
    else:
        logger.warning("Neither USE_POLLING nor RENDER_EXTERNAL_URL is set.")
