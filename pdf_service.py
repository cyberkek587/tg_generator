import os
import io
import base64
import logging
import tempfile
import requests
from typing import List
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML, CSS
from weasyprint.text.fonts import FontConfiguration
from PIL import Image, ImageOps

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("pdf_service")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

app = FastAPI()

class PDFRequest(BaseModel):
    chat_id: int
    caption: str
    is_color: bool
    photos: List[str]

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

def download_file_from_telegram(token: str, file_path: str) -> bytes:
    url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    response = requests.get(url)
    if response.status_code != 200:
        raise Exception(f"Failed to download image from Telegram: {response.status_code}")
    return response.content

@app.post("/generate")
async def generate_pdf(req: PDFRequest):
    # Если токен не задан в переменных облака, можно передавать его из JS-бота (безопаснее использовать секрет на сервере)
    token_to_use = BOT_TOKEN
    if not token_to_use:
         return {"success": False, "error": "Server configuration error: TELEGRAM_BOT_TOKEN is missing"}

    try:
        processed_photos = []
        with tempfile.TemporaryDirectory() as temp_dir:
            for idx, file_path in enumerate(req.photos):
                try:
                    file_bytes = download_file_from_telegram(token_to_use, file_path)
                    temp_file_path = os.path.join(temp_dir, f"photo_{idx}.jpg")

                    with open(temp_file_path, "wb") as f:
                        f.write(file_bytes)

                    convert_to_grayscale = not req.is_color
                    data_uri = image_to_data_uri(temp_file_path, convert_to_grayscale=convert_to_grayscale)
                    processed_photos.append({"photo_path_for_pdf": data_uri})
                except Exception as e:
                    logger.error(f"Error processing {file_path}: {e}")
                    processed_photos.append({"photo_path_for_pdf": None, "id": f"Failed_ID_{idx}"})

            env = Environment(loader=FileSystemLoader("."))
            template = env.get_template('pdf_template.html')
            job_data = {"address_for_pdf_header": req.caption}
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

            telegram_url = f"https://api.telegram.org/bot{token_to_use}/sendDocument"
            files = {'document': ('report.pdf', pdf_bytes, 'application/pdf')}
            data = {'chat_id': req.chat_id, 'caption': '✅ Ваш PDF документ успешно сгенерирован!'}
            tg_res = requests.post(telegram_url, data=data, files=files)

            if tg_res.status_code != 200:
                return {"success": False, "error": f"Telegram error: {tg_res.text}"}

            return {"success": True}

    except Exception as e:
        logger.exception("Error in generator")
        return {"success": False, "error": str(e)}
