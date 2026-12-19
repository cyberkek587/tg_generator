"""Isolated, short-lived source documents for Telegram PDF editing."""

import base64
import hashlib
import hmac
import io
import json
import math
import os
import re
import threading
import time
from contextlib import contextmanager
from urllib.parse import parse_qsl

from pypdf import PdfReader, PdfWriter

from app.config import BOT_TOKEN, MAX_FILE_BYTES
from app.services.naming import get_safe_filename
from app.services.pdf import send_document
from app.storage import create_job_dir, job_dir

PDF_EDIT_TTL = 24 * 60 * 60
PDF_EDIT_MAX_PAGES = 300
PDF_EDIT_NAME_CHARS = 60  # keeps the signed token (and the button URL) short
_DATE_PREFIX = re.compile(r"^\d{2}\.\d{2}\.\d{4}_")
_guard = threading.RLock()
# PDFium's native library is not thread-safe: serialise all calls within the process.
_render_slots = threading.BoundedSemaphore(1)
_documents: dict[str, tuple[int, int, str, float]] = {}
_document_locks: dict[str, threading.RLock] = {}
_active_documents: dict[str, int] = {}


def create_pdf_token(file_id: str, chat_id: int, user_id: int, name: str = "") -> str:
    """Stateless signed reference; lets a sleeping Render instance recover the source from Telegram.

    ``name`` (the uploaded file name) travels inside the token, so the result can be named after
    the source even when the in-memory registry is gone.
    """
    claims = {"f": file_id, "c": chat_id, "u": user_id, "e": int(time.time()) + PDF_EDIT_TTL}
    if name:
        claims["n"] = name[:PDF_EDIT_NAME_CHARS]
    payload = json.dumps(claims, separators=(",", ":"), ensure_ascii=False).encode()
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode()
    signature = hmac.new(BOT_TOKEN.encode(), encoded.encode(), hashlib.sha256).digest()
    signed = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
    return f"{encoded}.{signed}"


def _token_claims(token: str) -> dict | None:
    try:
        encoded, received_signature = token.split(".", 1)
        signature = hmac.new(BOT_TOKEN.encode(), encoded.encode(), hashlib.sha256).digest()
        expected = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
        if not hmac.compare_digest(received_signature, expected):
            return None
        payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        claims = json.loads(payload)
        if int(claims["e"]) < int(time.time()) or not isinstance(claims["f"], str):
            return None
        return claims
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def pdf_job_id(token: str) -> str:
    return f"pdf-edit-{hashlib.sha256(token.encode()).hexdigest()[:24]}"


def register_pdf(token: str, chat_id: int, user_id: int, path: str) -> None:
    with _guard:
        _cleanup_locked()
        claims = _token_claims(token)
        created = int(claims["e"]) - PDF_EDIT_TTL if claims else time.time()
        _documents[token] = (chat_id, user_id, path, created)


def get_pdf(token: str, chat_id: int, user_id: int) -> tuple[str, int] | None:
    with _guard:
        _cleanup_locked()
        item = _documents.get(token)
        if (
            item
            and time.time() - item[3] <= PDF_EDIT_TTL
            and item[0] == chat_id
            and item[1] == user_id
            and os.path.isfile(item[2])
        ):
            return item[2], int(time.time() - item[3])

        claims = _token_claims(token)
        if not claims or claims.get("c") != chat_id or claims.get("u") != user_id:
            return None

        job_id = pdf_job_id(token)
        path = os.path.join(job_dir(job_id), "source.pdf")
        try:
            if not os.path.isfile(path):
                from app.bot import bot
                from app.services.tg_files import download_file_from_telegram

                file_info = bot.get_file(claims["f"])
                if getattr(file_info, "file_size", 0) and file_info.file_size > MAX_FILE_BYTES:
                    return None
                data = download_file_from_telegram(file_info.file_path)
                if len(data) > MAX_FILE_BYTES:
                    return None
                reader = PdfReader(io.BytesIO(data), strict=False)
                if not reader.pages or len(reader.pages) > PDF_EDIT_MAX_PAGES:
                    return None
                directory = create_job_dir(job_id)
                path = os.path.join(directory, "source.pdf")
                with open(path, "wb") as handle:
                    handle.write(data)
            page_count(path)
        except Exception:  # noqa: BLE001 - expired Telegram file or invalid PDF
            return None
        register_pdf(token, chat_id, user_id, path)
        return path, int(time.time() - (int(claims["e"]) - PDF_EDIT_TTL))


@contextmanager
def pdf_session(token: str, chat_id: int, user_id: int):
    """Hold a per-document lease so expiry cleanup cannot unlink an active source."""
    with _guard:
        lock = _document_locks.setdefault(token, threading.RLock())
        _active_documents[token] = _active_documents.get(token, 0) + 1
    lock.acquire()
    try:
        yield get_pdf(token, chat_id, user_id)
    finally:
        lock.release()
        with _guard:
            active = _active_documents[token] - 1
            if active:
                _active_documents[token] = active
            else:
                _active_documents.pop(token, None)
                _cleanup_locked()
                if token not in _documents:
                    _document_locks.pop(token, None)


def discard_pdf(token: str) -> None:
    """Remove an editor document when its Telegram launch message was not delivered."""
    with _guard:
        if _active_documents.get(token):
            return
        item = _documents.pop(token, None)
    if item:
        path = item[2]
        try:
            os.remove(path)
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass


def _cleanup_locked() -> None:
    now = time.time()
    for token, (_, _, path, created) in list(_documents.items()):
        if _active_documents.get(token):
            continue
        if now - created > PDF_EDIT_TTL or not os.path.isfile(path):
            _documents.pop(token, None)
            try:
                os.remove(path)
                os.rmdir(os.path.dirname(path))
            except OSError:
                pass


def cleanup_pdf_edits() -> int:
    """Expire idle editor tokens and release their source files."""
    with _guard:
        before = len(_documents)
        _cleanup_locked()
        return before - len(_documents)


def page_count(path: str) -> int:
    reader = PdfReader(path, strict=False)
    count = len(reader.pages)
    if not count or count > PDF_EDIT_MAX_PAGES:
        raise ValueError("unsupported page count")
    return count


def verify_init_data(init_data: str, expected_user_id: int) -> bool:
    """Validate Telegram Mini App launch data and bind it to the uploading user."""
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        received_hash = values.pop("hash")
        auth_date = int(values["auth_date"])
        now = int(time.time())
        if auth_date > now + 60 or now - auth_date > PDF_EDIT_TTL:
            return False
        data_check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected_hash = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received_hash, expected_hash):
            return False
        user = json.loads(values["user"])
        return int(user["id"]) == expected_user_id
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False


def render_page(path: str, page_index: int) -> bytes:
    """Render one bounded JPEG thumbnail; original pages stay untouched in pypdf."""
    import pypdfium2 as pdfium

    with _render_slots:
        document = pdfium.PdfDocument(path)
        page = None
        bitmap = None
        image = None
        try:
            if page_index < 0 or page_index >= len(document):
                raise IndexError(page_index)
            page = document[page_index]
            width, height = page.get_size()
            max_dimension = max(width, height)
            if not math.isfinite(max_dimension) or max_dimension <= 0 or max_dimension > 200_000:
                raise ValueError("unsupported page dimensions")
            scale = min(0.35, 600 / max_dimension)
            bitmap = page.render(scale=scale)
            image = bitmap.to_pil()
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=75, optimize=True)
            return output.getvalue()
        finally:
            if image is not None:
                image.close()
            if bitmap is not None:
                bitmap.close()
            if page is not None:
                page.close()
            document.close()


def result_filename(token: str) -> str:
    """Output name in the bot's ``ДД.ММ.ГГГГ_подпись.pdf`` style: the source name plus ``_ред``."""
    source = str((_token_claims(token) or {}).get("n") or "")
    stem = _DATE_PREFIX.sub("", os.path.splitext(source)[0]).strip()
    if not stem:
        return get_safe_filename("редактированный_документ")
    return get_safe_filename(f"{stem}_ред")


def export_pdf(token: str, chat_id: int, user_id: int, page_order: list[int]) -> bool:
    with pdf_session(token, chat_id, user_id) as item:
        if not item:
            raise FileNotFoundError("PDF editor session expired")
        path, _ = item
        reader = PdfReader(path, strict=False)
        count = len(reader.pages)
        if not page_order or len(page_order) > count or len(set(page_order)) != len(page_order):
            raise ValueError("invalid page selection")
        if any(type(index) is not int or index < 0 or index >= count for index in page_order):
            raise ValueError("invalid page index")
        writer = PdfWriter()
        for index in page_order:
            writer.add_page(reader.pages[index])
        if reader.metadata:
            writer.add_metadata({key: str(value) for key, value in reader.metadata.items() if value is not None})
        output = io.BytesIO()
        writer.write(output)
        pdf_bytes = output.getvalue()
        # Re-open generated bytes before handing them to Telegram.
        if len(PdfReader(io.BytesIO(pdf_bytes), strict=False).pages) != len(page_order):
            raise ValueError("generated PDF failed validation")
        send_document(
            chat_id,
            pdf_bytes,
            result_filename(token),
            f"✅ PDF готов · {len(page_order)} стр.",
        )
        return True
