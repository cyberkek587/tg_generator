import os
import io
import re
import uuid
import base64
import logging
import tempfile
import threading
import datetime
import requests
from typing import List, Dict, Any
from functools import wraps
from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form, BackgroundTasks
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

# --- Переменные окружения ---
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL")
USE_POLLING_LOCAL = os.getenv("USE_POLLING", "False").lower() == "true"
ALLOWED_USERS_RAW = os.getenv("ALLOWED_USERS", "")

if not BOT_TOKEN:
    raise ValueError("TELEGRAM_BOT_TOKEN environment variable is missing!")

# Инициализация списка разрешенных пользователей
ALLOWED_USERS = set()
if ALLOWED_USERS_RAW:
    try:
        ALLOWED_USERS = {int(uid.strip()) for uid in ALLOWED_USERS_RAW.split(",") if uid.strip().isdigit()}
        logger.info(f"Authorized users loaded: {ALLOWED_USERS}")
    except Exception as e:
        logger.error(f"Error parsing ALLOWED_USERS environment variable: {e}")
else:
    logger.warning("WARNING: ALLOWED_USERS environment variable is empty. Access is currently open to everyone!")

bot = telebot.TeleBot(BOT_TOKEN, threaded=False)
app = FastAPI()

# --- Хранилище сессий пользователей (в оперативной памяти) ---
user_sessions: Dict[int, Dict[str, Any]] = {}


def get_session(chat_id: int) -> Dict[str, Any]:
    if chat_id not in user_sessions:
        user_sessions[chat_id] = {
            "state": "idle",
            "caption": None,
            "is_color": True,
            "photos": [],
            "last_message_id": None
        }
    return user_sessions[chat_id]


# --- Декоратор для проверки авторизации в Telegram ---
def check_authorization(func):
    @wraps(func)
    def wrapper(message_or_call, *args, **kwargs):
        if isinstance(message_or_call, types.CallbackQuery):
            chat_id = message_or_call.message.chat.id
            user_id = message_or_call.from_user.id
            is_callback = True
        else:
            chat_id = message_or_call.chat.id
            user_id = message_or_call.from_user.id
            is_callback = False

        # Проверяем ТОЛЬКО если белый список был явно настроен
        if ALLOWED_USERS and user_id not in ALLOWED_USERS:
            logger.warning(f"Unauthorized access attempt by user {user_id} in chat {chat_id}")
            if is_callback:
                bot.answer_callback_query(message_or_call.id, text="🚫 Доступ ограничен. Вы отсутствуете в белом списке.", show_alert=True)
            else:
                bot.send_message(chat_id, "🚫 Доступ ограничен. Вы отсутствуете в белом списке разрешенных пользователей.")
            return
        return func(message_or_call, *args, **kwargs)
    return wrapper


def get_safe_filename(caption: str) -> str:
    """Генерирует имя файла в формате дд.мм.гггг_подпись.pdf"""
    current_date = datetime.datetime.now().strftime("%d.%m.%Y")
    safe_caption = re.sub(r'[^\w\s\-\.\(\)]', '', caption, flags=re.UNICODE).strip()
    safe_caption = re.sub(r'\s+', '_', safe_caption)
    if not safe_caption:
        safe_caption = "отчет"
    return f"{current_date}_{safe_caption}.pdf"


def image_to_data_uri(input_path: str, convert_to_grayscale: bool = False, target_format: str = 'JPEG', quality: int = 75) -> str:
    """Сжимает изображение и кодирует в Base64 для экономии памяти сервера."""
    with Image.open(input_path) as img:
        img_oriented = ImageOps.exif_transpose(img)

        # --- ОПТИМИЗАЦИЯ И РЕЗАЙС ---
        MAX_SIZE = 1200  # Максимальный размер стороны для PDF
        if img_oriented.width > MAX_SIZE or img_oriented.height > MAX_SIZE:
            img_oriented.thumbnail((MAX_SIZE, MAX_SIZE), Image.Resampling.LANCZOS)
            logger.info(f"Image resized to {img_oriented.width}x{img_oriented.height} for RAM saving.")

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


# =====================================================================
# ЯДРО ГЕНЕРАЦИИ (1. Из локальных файлов / 2. Из путей Telegram)
# =====================================================================

def background_pdf_generation(chat_id: int, caption: str, is_color: bool, temp_paths: List[str], placeholder_id: int = None):
    """Фоновая задача сборки PDF. Выполняется после закрытия Mini App."""
    try:
        processed_photos_data_uris = []
        for idx, path in enumerate(temp_paths):
            try:
                convert_to_grayscale = not is_color
                data_uri = image_to_data_uri(path, convert_to_grayscale=convert_to_grayscale)
                processed_photos_data_uris.append({"photo_path_for_pdf": data_uri})
            except Exception as e:
                logger.error(f"Error processing temp image: {e}")
                processed_photos_data_uris.append({"photo_path_for_pdf": None, "id": f"Failed_ID_{idx}"})

        # Рендеринг и отправка PDF
        success = generate_pdf_and_send_to_tg(chat_id, caption, processed_photos_data_uris)

        # Если PDF успешно отправлен, нативно удаляем временное сообщение-плейсхолдер
        if success and placeholder_id:
            try:
                bot.delete_message(chat_id, placeholder_id)
            except Exception:
                pass
        # Если сборка сломалась, информируем пользователя, редактируя плейсхолдер
        elif not success and placeholder_id:
            try:
                bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=placeholder_id,
                    text=f"❌ Произошла ошибка при генерации документа *«{caption}»*.",
                    parse_mode="Markdown"
                )
            except Exception:
                pass

    finally:
        # Всегда очищаем временные файлы
        for path in temp_paths:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except Exception:
                pass


def compile_and_send_pdf(chat_id: int, caption: str, is_color: bool, telegram_file_paths: List[str]) -> bool:
    """Генерация PDF для файлов, присланных поштучно прямо в чат."""
    processed_photos_data_uris = []
    with tempfile.TemporaryDirectory() as temp_dir:
        for idx, file_path_telegram in enumerate(telegram_file_paths):
            try:
                file_bytes = download_file_from_telegram(file_path_telegram)
                local_temp_photo_path = os.path.join(temp_dir, f"photo_{idx}.jpg")
                with open(local_temp_photo_path, "wb") as f:
                    f.write(file_bytes)

                convert_to_grayscale = not is_color
                data_uri = image_to_data_uri(local_temp_photo_path, convert_to_grayscale=convert_to_grayscale)
                processed_photos_data_uris.append({"photo_path_for_pdf": data_uri})
            except Exception as e:
                logger.error(f"Error processing image {file_path_telegram}: {e}")
                processed_photos_data_uris.append({"photo_path_for_pdf": None, "id": f"Failed_ID_{idx}"})

        return generate_pdf_and_send_to_tg(chat_id, caption, processed_photos_data_uris)


def generate_pdf_and_send_to_tg(chat_id: int, caption: str, processed_photos: List[Dict[str, Any]]) -> bool:
    """Общий финальный метод рендеринга, сборки и отправки PDF."""
    try:
        env = Environment(loader=FileSystemLoader("."))
        template = env.get_template('pdf_template.html')
        job_data = {"address_for_pdf_header": caption}
        html_content = template.render(job=job_data, photos=processed_photos)

        font_config = FontConfiguration()
        css_string = 'body { font-family: "DejaVu Sans", sans-serif; }'

        pdf_io = io.BytesIO()
        HTML(string=html_content).write_pdf(
            pdf_io,
            stylesheets=[CSS(string=css_string, font_config=font_config)],
            font_config=font_config
        )
        pdf_bytes = pdf_io.getvalue()

        custom_filename = get_safe_filename(caption)

        telegram_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
        files = {'document': (custom_filename, pdf_bytes, 'application/pdf')}
        data = {'chat_id': chat_id, 'caption': '✅ Ваш PDF документ успешно создан!'}
        tg_res = requests.post(telegram_url, data=data, files=files)

        return tg_res.status_code == 200
    except Exception as e:
        logger.exception("Failed to compile or send PDF")
        return False


# =====================================================================
# РЕЖИМ 1: ИНТЕРФЕЙС И API ДЛЯ MINI APP
# =====================================================================

@app.get("/app", response_class=HTMLResponse)
async def get_mini_app():
    """Отдает красивый интерфейс Mini App нативного вида с редактором Cropper.js и выбором пропорций"""
    html_content = """
    <!DOCTYPE html>
    <html lang="ru">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
        <title>Конструктор PDF</title>
        <script src="https://telegram.org/js/telegram-web-app.js"></script>
        <script src="https://cdn.tailwindcss.com"></script>
        
        <!-- Подключение Cropper.js для обрезки и поворота изображений -->
        <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/cropperjs/1.5.13/cropper.min.css">
        <script src="https://cdnjs.cloudflare.com/ajax/libs/cropperjs/1.5.13/cropper.min.js"></script>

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
            /* Стилизация Cropper под темную тему редактора */
            .cropper-view-box, .cropper-face {
                border-radius: 4px;
            }
        </style>
    </head>
    <body class="p-4">
        <div class="max-w-md mx-auto">
            <h1 class="text-xl font-bold mb-4 text-center">📄 Конструктор PDF</h1>

            <div class="card p-4 rounded-xl shadow-sm mb-4">
                <label class="block text-xs font-semibold uppercase tracking-wider text-gray-500 mb-1">Заголовок (Подпись PDF)</label>
                <input type="text" id="caption" placeholder="Например: Такса парк" class="w-full px-3 py-2 border rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 bg-transparent">
            </div>

            <div class="card p-4 rounded-xl shadow-sm mb-4 flex justify-between items-center">
                <span class="text-sm font-semibold">Режим отображения:</span>
                <div class="flex space-x-2">
                    <button id="color_yes" onclick="setColorMode(true)" class="bg-gray-200 text-gray-700 px-3 py-1.5 rounded-lg text-sm font-medium">🌈 Цветной</button>
                    <button id="color_no" onclick="setColorMode(false)" class="tg-button px-3 py-1.5 rounded-lg text-sm font-medium shadow-sm">🔲 Ч/Б</button>
                </div>
            </div>

            <div class="card p-4 rounded-xl shadow-sm mb-4">
                <label class="block text-xs font-semibold uppercase tracking-wider text-gray-500 mb-2">Фотографии для отчета</label>
                <input type="file" id="file_input" multiple accept="image/*" class="hidden" onchange="handleFileSelect(event)">
                <button onclick="document.getElementById('file_input').click()" class="w-full border-2 border-dashed border-blue-400 py-4 rounded-xl text-center cursor-pointer hover:bg-blue-50 transition-colors">
                    <span class="text-blue-500 font-medium">➕ Выбрать фотографии</span>
                    <p class="text-xs text-gray-400 mt-1">Можно выбрать сразу несколько</p>
                </button>
            </div>

            <div id="preview_container" class="space-y-2 mb-20"></div>

            <div class="fixed bottom-0 left-0 right-0 p-4 bg-transparent">
                <button id="submit_btn" onclick="submitData()" class="tg-button w-full py-3.5 rounded-xl font-bold shadow-lg flex justify-center items-center space-x-2">
                    <span>🚀 Сгенерировать и отправить</span>
                </button>
            </div>
        </div>

        <!-- Экран ожидания отправки на бэкенд -->
        <div id="loading_overlay" class="fixed inset-0 bg-black/60 backdrop-blur-sm hidden z-50 flex flex-col justify-center items-center text-white text-center p-6">
            <div class="animate-spin rounded-full h-12 w-12 border-t-2 border-b-2 border-white mb-4"></div>
            <p class="font-bold text-lg">Загрузка файлов...</p>
            <p class="text-sm text-gray-300 mt-1">Обычно это занимает 1-3 секунды.</p>
            <p class="text-xs text-gray-400 mt-3 max-w-xs">После загрузки приложение закроется, а отчет придет прямо в чат через 30-50 секунд.</p>
        </div>

        <!-- Модальное окно встроенного фоторедактора (Cropper.js) -->
        <div id="editor_modal" class="fixed inset-0 bg-black/90 backdrop-blur-sm hidden z-50 flex flex-col justify-between p-4">
            <div class="flex justify-between items-center text-white mb-2">
                <span class="font-semibold text-lg">Редактирование фото</span>
                <button onclick="closeEditor()" class="p-2 text-gray-400 hover:text-white text-xl">✕</button>
            </div>
            
            <!-- Контейнер для отображения Cropper -->
            <div class="flex-1 flex items-center justify-center overflow-hidden bg-neutral-900 rounded-xl relative">
                <img id="editor_image" class="max-w-full max-h-[55vh] block">
            </div>

            <!-- Панель управления встроенного редактора -->
            <div class="mt-4 space-y-4">
                <!-- Кнопки выбора формата кадрирования (Aspect Ratio) -->
                <div>
                    <span class="block text-center text-xs font-semibold text-gray-400 mb-2 uppercase tracking-wider">Формат кадра</span>
                    <div class="flex justify-center space-x-2 overflow-x-auto py-1">
                        <button id="ratio_free" onclick="setRatio(NaN, this)" class="ratio-btn bg-blue-600 text-white px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors">Свободно</button>
                        <button id="ratio_1_1" onclick="setRatio(1, this)" class="ratio-btn bg-neutral-800 text-gray-300 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors">1:1</button>
                        <button id="ratio_4_3" onclick="setRatio(4/3, this)" class="ratio-btn bg-neutral-800 text-gray-300 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors">4:3</button>
                        <button id="ratio_16_9" onclick="setRatio(16/9, this)" class="ratio-btn bg-neutral-800 text-gray-300 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors">16:9</button>
                    </div>
                </div>

                <div class="grid grid-cols-2 gap-3">
                    <button onclick="cropper.rotate(-90)" class="bg-gray-800 text-white py-3 rounded-xl text-sm font-semibold hover:bg-gray-700 transition-colors">↺ Повернуть</button>
                    <button onclick="cropper.rotate(90)" class="bg-gray-800 text-white py-3 rounded-xl text-sm font-semibold hover:bg-gray-700 transition-colors">Повернуть ↻</button>
                </div>
                <button onclick="saveCroppedImage()" class="tg-button w-full py-3.5 rounded-xl font-bold shadow-lg">
                    💾 Применить изменения
                </button>
            </div>
        </div>

        <script>
            const tg = window.Telegram.WebApp;
            tg.expand();

            let selectedFiles = [];
            let isColor = false; // Ч/Б по умолчанию
            let cropper = null;
            let currentEditingIndex = null;
            let currentRatio = NaN;

            // Хранилище ссылок превью для очистки памяти
            let previewObjectURLs = [];
            let editorObjectURL = null;

            function setColorMode(mode) {
                isColor = mode;
                document.getElementById('color_yes').className = mode ? 'tg-button px-3 py-1.5 rounded-lg text-sm font-medium shadow-sm' : 'bg-gray-200 text-gray-700 px-3 py-1.5 rounded-lg text-sm font-medium';
                document.getElementById('color_no').className = !mode ? 'tg-button px-3 py-1.5 rounded-lg text-sm font-medium shadow-sm' : 'bg-gray-200 text-gray-700 px-3 py-1.5 rounded-lg text-sm font-medium';
            }

            function handleFileSelect(event) {
                const files = Array.from(event.target.files);
                selectedFiles = selectedFiles.concat(files);
                renderPreviews();
                event.target.value = '';
            }

            // Метод очистки старых Blob-ссылок из памяти
            function revokePreviewURLs() {
                previewObjectURLs.forEach(url => URL.revokeObjectURL(url));
                previewObjectURLs = [];
            }

            function renderPreviews() {
                // Перед генерацией новых превью удаляем старые Blob во избежание утечки RAM
                revokePreviewURLs();

                const container = document.getElementById('preview_container');
                container.innerHTML = '';

                if (selectedFiles.length === 0) {
                    container.innerHTML = '<p class="text-center text-gray-400 text-sm py-4">Снимки не выбраны</p>';
                    return;
                }

                selectedFiles.forEach((file, index) => {
                    const objectUrl = URL.createObjectURL(file);
                    previewObjectURLs.push(objectUrl); // Запоминаем для очистки
                    
                    const div = document.createElement('div');
                    div.className = 'card p-3 rounded-xl shadow-sm flex items-center justify-between border border-gray-100';
                    div.innerHTML = `
                        <div class="flex items-center space-x-3">
                            <img src="${objectUrl}" class="w-12 h-12 object-cover rounded-lg">
                            <span class="text-sm font-medium truncate max-w-[120px]">${file.name}</span>
                        </div>
                        <div class="flex items-center space-x-2">
                            <button onclick="openEditor(${index})" class="p-1 px-2 bg-blue-50 text-blue-500 rounded-lg text-xs font-semibold hover:bg-blue-100">✏️ Правка</button>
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

            // --- ФУНКЦИИ ВСТРОЕННОГО ФОТОРЕДАКТОРА ---
            function openEditor(index) {
                currentEditingIndex = index;
                const file = selectedFiles[index];
                const imageElement = document.getElementById('editor_image');
                
                if (editorObjectURL) {
                    URL.revokeObjectURL(editorObjectURL);
                }
                
                editorObjectURL = URL.createObjectURL(file);
                imageElement.src = editorObjectURL;
                
                document.getElementById('editor_modal').classList.remove('hidden');
                
                // Сбрасываем выбранные пропорции при открытии кадра
                resetRatioUI();

                if (cropper) {
                    cropper.destroy();
                }
                
                cropper = new Cropper(imageElement, {
                    viewMode: 1,
                    autoCropArea: 0.8, // Оптимизация под экраны смартфонов
                    responsive: true,
                    background: false,
                    rotatable: true,
                    aspectRatio: NaN // По умолчанию кадрирование свободное
                });
            }

            function closeEditor() {
                document.getElementById('editor_modal').classList.add('hidden');
                if (cropper) {
                    cropper.destroy();
                    cropper = null;
                }
                // Полная очистка Blob-ссылки редактора
                if (editorObjectURL) {
                    URL.revokeObjectURL(editorObjectURL);
                    editorObjectURL = null;
                }
            }

            // Изменение пропорций кадра
            function setRatio(ratio, buttonElement) {
                currentRatio = ratio;
                if (cropper) {
                    cropper.setAspectRatio(ratio);
                }
                // Сброс и подсвечивание кнопок
                document.querySelectorAll('.ratio-btn').forEach(btn => {
                    btn.classList.remove('bg-blue-600', 'text-white');
                    btn.classList.add('bg-neutral-800', 'text-gray-300');
                });
                buttonElement.classList.remove('bg-neutral-800', 'text-gray-300');
                buttonElement.classList.add('bg-blue-600', 'text-white');
            }

            function resetRatioUI() {
                currentRatio = NaN;
                document.querySelectorAll('.ratio-btn').forEach(btn => {
                    btn.classList.remove('bg-blue-600', 'text-white');
                    btn.classList.add('bg-neutral-800', 'text-gray-300');
                });
                // По умолчанию активна кнопка "Свободно"
                const defaultBtn = document.getElementById('ratio_free');
                if (defaultBtn) {
                    defaultBtn.classList.remove('bg-neutral-800', 'text-gray-300');
                    defaultBtn.classList.add('bg-blue-600', 'text-white');
                }
            }

            function saveCroppedImage() {
                if (!cropper) return;
                
                // Ограничиваем максимальное разрешение извлеченного фрагмента до 1600px для экономии ОЗУ
                cropper.getCroppedCanvas({
                    maxWidth: 1600,
                    maxHeight: 1600,
                    imageSmoothingEnabled: true,
                    imageSmoothingQuality: 'high',
                }).toBlob((blob) => {
                    const originalFile = selectedFiles[currentEditingIndex];
                    const updatedFile = new File([blob], originalFile.name, { type: 'image/jpeg' });
                    
                    selectedFiles[currentEditingIndex] = updatedFile;
                    renderPreviews();
                    closeEditor();
                }, 'image/jpeg', 0.85); // Сжатие до 85% качества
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

                    if (!response.ok) {
                        const errorMsg = await response.text().catch(() => "Неизвестная ошибка сервера");
                        throw new Error(`Статус ${response.status}: ${errorMsg}`);
                    }

                    const result = await response.json();
                    document.getElementById('loading_overlay').classList.add('hidden');

                    if (result.success) {
                        // Чистим перед закрытием
                        revokePreviewURLs();
                        tg.close();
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
    background_tasks: BackgroundTasks,
    chat_id: int = Form(...),
    caption: str = Form(...),
    is_color: bool = Form(...),
    files: List[UploadFile] = File(...)
):
    """Принимает файлы и мгновенно отвечает клиенту, генерируя PDF в фоне."""
    logger.info(f"Mini App /api/generate_webapp called for chat {chat_id} with {len(files)} files")

    # Защита API WebApp от неавторизованных запросов
    if ALLOWED_USERS and chat_id not in ALLOWED_USERS:
        logger.warning(f"Unauthorized WebApp API attempt by chat_id {chat_id}")
        return {"success": False, "error": "Доступ ограничен. Ваш ID отсутствует в белом списке."}

    temp_paths = []
    temp_dir = tempfile.gettempdir()

    # 1. Защищенный импорт файлов во временную директорию
    try:
        for upload_file in files:
            unique_filename = f"upload_{uuid.uuid4().hex}.jpg"
            temp_path = os.path.join(temp_dir, unique_filename)
            with open(temp_path, "wb") as f:
                f.write(upload_file.file.read())
            temp_paths.append(temp_path)
    except Exception as e:
        logger.error(f"Failed to write uploaded files to temporary storage: {e}")
        # Немедленно чистим то, что уже успели записать до падения
        for p in temp_paths:
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        return {"success": False, "error": "Не удалось сохранить загруженные файлы на сервере."}

    # 2. Мгновенно отправляем пользователю в чат временный красивый плейсхолдер
    placeholder_id = None
    try:
        placeholder_text = f"⏳ Документ *«{caption}»* формируется в фоновом режиме... Пожалуйста, подождите."
        placeholder_msg = bot.send_message(chat_id, placeholder_text, parse_mode="Markdown")
        placeholder_id = placeholder_msg.message_id
    except Exception as e:
        logger.error(f"Failed to send placeholder message: {e}")

    # 3. Добавляем задачу сборки PDF в асинхронный фоновый поток FastAPI, передав ID плейсхолдера
    background_tasks.add_task(
        background_pdf_generation,
        chat_id=chat_id,
        caption=caption,
        is_color=is_color,
        temp_paths=temp_paths,
        placeholder_id=placeholder_id
    )

    # 4. Сбрасываем чат-сессию, чтобы старые фото не мешались в диалоге
    if chat_id in user_sessions:
        user_sessions[chat_id] = {
            "state": "idle",
            "caption": None,
            "is_color": True,
            "photos": [],
            "last_message_id": None
        }

    # 5. Моментально отвечаем "успех" (приложение закроется за секунду, а PDF прилетит позже)
    return {"success": True}


# =====================================================================
# РЕЖИМ 2: ДИАЛОГ С БОТОМ В ЧАТЕ (Мгновенная генерация, авторедактирование)
# =====================================================================

@bot.message_handler(commands=['start', 'reset'])
@check_authorization
def cmd_start(message):
    chat_id = message.chat.id
    session = get_session(chat_id)
    session["state"] = "idle"
    session["photos"] = []
    session["caption"] = None
    session["is_color"] = True
    session["last_message_id"] = None

    markup = types.InlineKeyboardMarkup()
    web_app_url = f"{RENDER_EXTERNAL_URL.rstrip('/')}/app" if RENDER_EXTERNAL_URL else "https://your-render-url.onrender.com/app"
    markup.add(types.InlineKeyboardButton("📱 Открыть Конструктор", web_app=types.WebAppInfo(url=web_app_url)))

    bot.send_message(
        chat_id,
        "👋 Привет! Я помогу собрать ваши фотографии в один красивый PDF-отчет.\n\n"
        "Вы можете сделать это двумя способами:\n\n"
        "1️⃣ **Через визуальный конструктор (рекомендуется)**:\n"
        "Нажмите кнопку «Открыть Конструктор» ниже. Там можно загрузить сразу много фото и наглядно менять их местами.\n\n"
        "2️⃣ **Прямо в этом чате**:\n"
        "Просто отправьте или перешлите мне фотографии прямо сюда, а затем следуйте подсказкам.",
        reply_markup=markup,
        parse_mode="Markdown"
    )


@bot.message_handler(content_types=['photo'])
@check_authorization
def handle_photo(message):
    chat_id = message.chat.id
    session = get_session(chat_id)

    if session["state"] != "collecting":
        session["state"] = "collecting"
        session["photos"] = []
        session["caption"] = None
        session["is_color"] = True
        session["last_message_id"] = None

    file_info = bot.get_file(message.photo[-1].file_id)
    session["photos"].append(file_info.file_path)

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("➡️ Перейти к подписи", callback_data="step_caption"))

    text_message = f"📸 Сохранено фотографий в чате: {len(session['photos'])}. Вы можете прислать еще фото или продолжить."

    if session["last_message_id"]:
        try:
            bot.edit_message_text(
                chat_id=chat_id,
                message_id=session["last_message_id"],
                text=text_message,
                reply_markup=markup
            )
            return
        except Exception:
            pass

    msg = bot.send_message(chat_id, text_message, reply_markup=markup)
    session["last_message_id"] = msg.message_id


@bot.callback_query_handler(func=lambda call: call.data == "step_caption")
@check_authorization
def callback_step_caption(call):
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    bot.answer_callback_query(call.id)

    session["state"] = "awaiting_caption"

    try:
        bot.edit_message_text(
            chat_id=chat_id,
            message_id=call.message.message_id,
            text="📥 Сбор фотографий завершен. Пожалуйста, отправьте текст заголовка для вашего PDF-документа:"
        )
    except Exception:
        msg = bot.send_message(chat_id, "📥 Сбор фотографий завершен. Пожалуйста, отправьте текст заголовка для вашего PDF-документа:")
        session["last_message_id"] = msg.message_id


@bot.message_handler(func=lambda msg: get_session(msg.chat.id)["state"] == "awaiting_caption")
@check_authorization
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

    text_message = f"✍️ Подпись сохранена: \"{message.text}\"\n\nТеперь выберите режим цвета для генерации PDF:"

    if session["last_message_id"]:
        try:
            bot.edit_message_text(
                chat_id=chat_id,
                message_id=session["last_message_id"],
                text=text_message,
                reply_markup=markup
            )
            return
        except Exception:
            pass

    msg = bot.send_message(chat_id, text_message, reply_markup=markup)
    session["last_message_id"] = msg.message_id


@bot.callback_query_handler(func=lambda call: call.data in ["color_yes", "color_no"])
@check_authorization
def callback_color(call):
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    bot.answer_callback_query(call.id)

    session["is_color"] = (call.data == "color_yes")
    session["state"] = "ready"

    mode_text = "🌈 Цветной" if session["is_color"] else "🔲 Черно-белый"

    try:
        bot.edit_message_text(
            chat_id=chat_id,
            message_id=call.message.message_id,
            text=f"🎨 Выбран режим: {mode_text}.\n\n⏳ Генерирую PDF... Пожалуйста, подождите."
        )
    except Exception:
        bot.send_message(chat_id, f"🎨 Выбран режим: {mode_text}.\n\n⏳ Генерирую PDF... Пожалуйста, подождите.")

    if not session["photos"]:
        bot.send_message(chat_id, "❌ Ошибка: фотографии не найдены в сессии. Начните сначала с команды /reset.")
        return

    success = compile_and_send_pdf(
        chat_id=chat_id,
        caption=session["caption"] or "Без названия",
        is_color=session["is_color"],
        telegram_file_paths=session["photos"]
    )

    if success:
        session["photos"] = []
        session["state"] = "idle"
        session["caption"] = None
        session["last_message_id"] = None
    else:
        bot.send_message(chat_id, "❌ Произошла ошибка генерации PDF.")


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
