"""Операции редактора сохраняют исходные PDF-страницы без растрирования."""

import hashlib
import hmac
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.errors import FileNotDecryptedError, PdfReadError
from pypdf.generic import NameObject, NumberObject
from reportlab.pdfgen import canvas

from app.main import app
from app.services import pdf_editor


def _sample_pdf(path, count=3):
    writer = PdfWriter()
    for index in range(count):
        page = writer.add_blank_page(width=600 + index * 10, height=800 + index * 10)
        overlay_bytes = io.BytesIO()
        overlay = canvas.Canvas(overlay_bytes, pagesize=(600 + index * 10, 800 + index * 10))
        overlay.drawString(40, 760, f"Original page {index + 1}")
        overlay.save()
        page.merge_page(PdfReader(overlay_bytes).pages[0])
        page[NameObject("/Rotate")] = NumberObject(index * 90)
    writer.add_metadata({"/Title": "Source document"})
    with open(path, "wb") as handle:
        writer.write(handle)


def test_export_keeps_selected_order_rotation_and_page_size(tmp_path, monkeypatch):
    path = tmp_path / "source.pdf"
    _sample_pdf(path)
    pdf_editor.register_pdf("token-order", 101, 101, str(path))
    sent = {}
    monkeypatch.setattr(pdf_editor, "send_document", lambda chat, data, name, caption: sent.update(
        chat=chat, reader=PdfReader(io.BytesIO(data)), caption=caption
    ))

    assert pdf_editor.export_pdf("token-order", 101, 101, [2, 0]) is True
    pages = sent["reader"].pages
    assert sent["chat"] == 101
    assert len(pages) == 2
    assert float(pages[0].mediabox.width) == 620
    assert pages[0].get("/Rotate") == 180
    assert "Original page 3" in pages[0].extract_text()
    assert float(pages[1].mediabox.width) == 600
    assert "Original page 1" in pages[1].extract_text()
    assert sent["reader"].metadata.title == "Source document"


@pytest.mark.parametrize("order", [[], [0, 0], [-1], [3], ["1"]])
def test_export_rejects_empty_duplicate_or_invalid_page_indexes(tmp_path, order):
    path = tmp_path / "source.pdf"
    _sample_pdf(path, 3)
    pdf_editor.register_pdf(f"token-{str(order)}", 102, 102, str(path))
    with pytest.raises(ValueError):
        pdf_editor.export_pdf(f"token-{str(order)}", 102, 102, order)


def test_single_page_and_unchanged_export_are_supported(tmp_path, monkeypatch):
    path = tmp_path / "single.pdf"
    _sample_pdf(path, 1)
    pdf_editor.register_pdf("token-single", 107, 107, str(path))
    sent = {}
    monkeypatch.setattr(pdf_editor, "send_document", lambda chat, data, name, caption: sent.update(
        chat=chat, reader=PdfReader(io.BytesIO(data))
    ))

    assert pdf_editor.page_count(str(path)) == 1
    assert pdf_editor.export_pdf("token-single", 107, 107, [0]) is True
    assert sent["chat"] == 107
    assert len(sent["reader"].pages) == 1
    assert "Original page 1" in sent["reader"].pages[0].extract_text()
    pdf_editor.discard_pdf("token-single")


def test_same_source_can_be_edited_more_than_once(tmp_path, monkeypatch):
    path = tmp_path / "repeat.pdf"
    _sample_pdf(path, 3)
    pdf_editor.register_pdf("token-repeat", 114, 114, str(path))
    sent = []
    monkeypatch.setattr(pdf_editor, "send_document", lambda chat, data, name, caption: sent.append(PdfReader(io.BytesIO(data))))

    pdf_editor.export_pdf("token-repeat", 114, 114, [2, 0])
    pdf_editor.export_pdf("token-repeat", 114, 114, [1])
    assert len(sent) == 2
    assert "Original page 3" in sent[0].pages[0].extract_text()
    assert len(sent[1].pages) == 1
    assert "Original page 2" in sent[1].pages[0].extract_text()
    assert path.is_file()
    pdf_editor.discard_pdf("token-repeat")


def test_removing_every_page_is_rejected_without_sending(tmp_path, monkeypatch):
    path = tmp_path / "all-pages.pdf"
    _sample_pdf(path, 1)
    pdf_editor.register_pdf("token-all", 108, 108, str(path))
    send = mock.Mock()
    monkeypatch.setattr(pdf_editor, "send_document", send)

    with pytest.raises(ValueError, match="invalid page selection"):
        pdf_editor.export_pdf("token-all", 108, 108, [])
    send.assert_not_called()
    assert path.is_file()
    pdf_editor.discard_pdf("token-all")


def test_result_is_named_after_the_source_document(tmp_path, monkeypatch):
    path = tmp_path / "source.pdf"
    _sample_pdf(path, 2)
    token = pdf_editor.create_pdf_token("telegram-file-id", 118, 118, "18.12.2026_Отчёт отдела.pdf")
    pdf_editor.register_pdf(token, 118, 118, str(path))
    sent = {}
    monkeypatch.setattr(pdf_editor, "send_document", lambda chat, data, name, caption: sent.update(name=name))

    assert pdf_editor.export_pdf(token, 118, 118, [1, 0]) is True
    # Дата исходника заменяется датой сборки, имя и суффикс _ред остаются
    assert sent["name"].endswith("_Отчёт_отдела_ред.pdf")
    scan = pdf_editor.create_pdf_token("file-id", 118, 118, "scan.pdf")
    assert pdf_editor.result_filename(scan).endswith("_scan_ред.pdf")
    assert pdf_editor.result_filename(pdf_editor.create_pdf_token("file-id", 118, 118)).endswith(
        "_редактированный_документ.pdf"
    )
    assert pdf_editor.result_filename("token-without-claims").endswith("_редактированный_документ.pdf")
    pdf_editor.discard_pdf(token)


def test_corrupt_pdf_is_rejected_and_does_not_create_editor_session(tmp_path):
    path = tmp_path / "corrupt.pdf"
    path.write_bytes(b"%PDF-1.7\nthis is not a PDF")
    with pytest.raises(PdfReadError):
        pdf_editor.page_count(str(path))


def test_encrypted_pdf_is_rejected_without_a_password_prompt(tmp_path):
    path = tmp_path / "encrypted.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.encrypt("secret")
    with path.open("wb") as handle:
        writer.write(handle)
    with pytest.raises(FileNotDecryptedError):
        pdf_editor.page_count(str(path))


def test_parallel_documents_are_isolated_by_chat_and_user(tmp_path):
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    _sample_pdf(first, 1)
    _sample_pdf(second, 2)
    pdf_editor.register_pdf("token-isolation-a", 109, 109, str(first))
    pdf_editor.register_pdf("token-isolation-b", 110, 111, str(second))

    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(
            lambda args: pdf_editor.get_pdf(*args)[0],
            [("token-isolation-a", 109, 109), ("token-isolation-b", 110, 111)],
        ))
    assert paths == [str(first), str(second)]
    assert pdf_editor.get_pdf("token-isolation-a", 110, 111) is None
    assert pdf_editor.get_pdf("token-isolation-b", 109, 109) is None
    pdf_editor.discard_pdf("token-isolation-a")
    pdf_editor.discard_pdf("token-isolation-b")


def test_expired_editor_entry_is_removed_with_its_source_file(tmp_path, monkeypatch):
    path = tmp_path / "expired.pdf"
    _sample_pdf(path, 1)
    pdf_editor.register_pdf("token-expired", 112, 112, str(path))
    chat_id, user_id, registered_path, _ = pdf_editor._documents["token-expired"]
    pdf_editor._documents["token-expired"] = (chat_id, user_id, registered_path, time.time() - pdf_editor.PDF_EDIT_TTL - 1)

    assert pdf_editor.cleanup_pdf_edits() == 1
    assert "token-expired" not in pdf_editor._documents
    assert not path.exists()


def test_telegram_send_failure_is_reported_and_source_remains_retryable(tmp_path, monkeypatch):
    path = tmp_path / "retry.pdf"
    _sample_pdf(path, 2)
    pdf_editor.register_pdf("token-retry", 113, 113, str(path))
    monkeypatch.setattr(pdf_editor, "send_document", mock.Mock(side_effect=RuntimeError("Telegram unavailable")))

    with pytest.raises(RuntimeError, match="Telegram unavailable"):
        pdf_editor.export_pdf("token-retry", 113, 113, [1])
    assert path.is_file()
    assert pdf_editor.get_pdf("token-retry", 113, 113) is not None
    pdf_editor.discard_pdf("token-retry")


def test_expiry_cleanup_waits_for_inflight_export(tmp_path, monkeypatch):
    path = tmp_path / "leased.pdf"
    _sample_pdf(path, 2)
    token = "token-leased"
    pdf_editor.register_pdf(token, 116, 116, str(path))
    sending = threading.Event()
    continue_send = threading.Event()
    result = []

    def delayed_send(*args, **kwargs):
        sending.set()
        assert continue_send.wait(timeout=5)

    monkeypatch.setattr(pdf_editor, "send_document", delayed_send)
    worker = threading.Thread(target=lambda: result.append(pdf_editor.export_pdf(token, 116, 116, [1])))
    worker.start()
    assert sending.wait(timeout=5)

    chat_id, user_id, registered_path, _ = pdf_editor._documents[token]
    pdf_editor._documents[token] = (
        chat_id, user_id, registered_path, time.time() - pdf_editor.PDF_EDIT_TTL - 1
    )
    assert pdf_editor.cleanup_pdf_edits() == 0
    assert path.is_file()

    continue_send.set()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert result == [True]
    assert not path.exists()
    assert token not in pdf_editor._documents


def test_pdf_writer_failure_does_not_send_partial_document(tmp_path, monkeypatch):
    path = tmp_path / "writer-failure.pdf"
    _sample_pdf(path, 2)
    pdf_editor.register_pdf("token-writer-failure", 115, 115, str(path))
    send = mock.Mock()
    monkeypatch.setattr(pdf_editor, "send_document", send)
    monkeypatch.setattr(pdf_editor.PdfWriter, "write", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")))

    with pytest.raises(OSError, match="disk full"):
        pdf_editor.export_pdf("token-writer-failure", 115, 115, [0])
    send.assert_not_called()
    assert path.is_file()
    pdf_editor.discard_pdf("token-writer-failure")


def test_orphaned_pdf_editor_directory_is_removed_by_storage_cleanup(tmp_path, monkeypatch):
    from app import storage

    jobs = tmp_path / "jobs"
    orphan = jobs / "pdf-edit-orphan"
    orphan.mkdir(parents=True)
    (orphan / "source.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(storage, "JOBS_DIR", str(jobs))
    monkeypatch.setattr(storage, "JOB_TTL_SECONDS", 10)
    old = time.time() - 20
    import os

    os.utime(orphan, (old, old))

    assert storage.cleanup_jobs() == 1
    assert not orphan.exists()


def test_pdf_editor_token_is_bound_to_originating_chat(tmp_path):
    path = tmp_path / "source.pdf"
    _sample_pdf(path, 1)
    pdf_editor.register_pdf("token-private", 103, 103, str(path))
    assert pdf_editor.get_pdf("token-private", 103, 104) is None


def test_page_thumbnail_is_rendered_and_page_limit_is_enforced(tmp_path):
    path = tmp_path / "source.pdf"
    _sample_pdf(path, 2)
    thumbnail = pdf_editor.render_page(str(path), 1)
    assert thumbnail.startswith(b"\xff\xd8\xff")
    assert pdf_editor.page_count(str(path)) == 2
    with pytest.raises(IndexError):
        pdf_editor.render_page(str(path), 2)

    large_path = tmp_path / "large.pdf"
    supported_path = tmp_path / "supported-large.pdf"
    _sample_pdf(supported_path, pdf_editor.PDF_EDIT_MAX_PAGES)
    assert pdf_editor.page_count(str(supported_path)) == pdf_editor.PDF_EDIT_MAX_PAGES
    _sample_pdf(large_path, pdf_editor.PDF_EDIT_MAX_PAGES + 1)
    with pytest.raises(ValueError, match="unsupported page count"):
        pdf_editor.page_count(str(large_path))


def test_parallel_thumbnail_requests_are_serialized(tmp_path):
    path = tmp_path / "parallel.pdf"
    _sample_pdf(path, 4)
    with ThreadPoolExecutor(max_workers=4) as pool:
        thumbnails = list(pool.map(lambda index: pdf_editor.render_page(str(path), index), range(4)))
    assert all(data.startswith(b"\xff\xd8\xff") for data in thumbnails)


def test_telegram_init_data_is_verified_and_bound_to_user():
    init_data = _signed_init_data(105)
    assert pdf_editor.verify_init_data(init_data, 105)
    assert not pdf_editor.verify_init_data(init_data, 106)
    assert not pdf_editor.verify_init_data(init_data + "&tampered=1", 105)


def test_signed_pdf_token_recovers_source_after_process_cache_is_lost(tmp_path):
    source = tmp_path / "source.pdf"
    _sample_pdf(source, 2)
    data = source.read_bytes()
    token = pdf_editor.create_pdf_token("telegram-file-id", 106, 106)
    pdf_editor._documents.clear()
    file_info = SimpleNamespace(file_path="documents/source.pdf", file_size=len(data))

    with (
        mock.patch("app.bot.bot.get_file", return_value=file_info),
        mock.patch("app.services.tg_files.download_file_from_telegram", return_value=data),
    ):
        item = pdf_editor.get_pdf(token, 106, 106)

    assert item is not None
    assert pdf_editor.page_count(item[0]) == 2
    pdf_editor.discard_pdf(token)


def _signed_init_data(user_id):
    from app.config import BOT_TOKEN

    values = {"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id})}
    data_check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def test_pdf_editor_api_thumbnail_and_finish_flow(tmp_path, monkeypatch):
    path = tmp_path / "source.pdf"
    _sample_pdf(path)
    data = path.read_bytes()
    token = pdf_editor.create_pdf_token("telegram-api-file", 201, 201)
    pdf_editor._documents.clear()
    sent = {}
    monkeypatch.setattr(
        pdf_editor,
        "send_document",
        lambda chat, data, name, caption: sent.update(chat=chat, reader=PdfReader(io.BytesIO(data))),
    )
    client = TestClient(app)
    headers = {"X-Telegram-Init-Data": _signed_init_data(201)}
    query = f"chat_id=201&token={token}"
    file_info = type("FileInfo", (), {"file_path": "documents/source.pdf", "file_size": len(data)})()

    with (
        mock.patch("app.bot.bot.get_file", return_value=file_info),
        mock.patch("app.services.tg_files.download_file_from_telegram", return_value=data),
    ):
        assert client.get(f"/api/pdf_editor?{query}", headers=headers).json() == {"pages": 3}
        thumbnail = client.get(f"/api/pdf_editor/2?{query}", headers=headers)
        assert thumbnail.status_code == 200
        assert thumbnail.content.startswith(b"\xff\xd8\xff")
        assert client.get(f"/api/pdf_editor?{query}").status_code == 403
        assert client.get(f"/api/pdf_editor?chat_id=201&token={token}", headers={
            "X-Telegram-Init-Data": _signed_init_data(202)
        }).status_code == 404
        wrong_user_headers = {"X-Telegram-Init-Data": _signed_init_data(202)}
        assert client.get(
            f"/api/pdf_editor/0?{query}", headers=wrong_user_headers
        ).status_code == 404
        denied_finish = client.post(
            "/api/pdf_editor/finish",
            data={"chat_id": 201, "token": token, "pages": "[0]"},
            headers=wrong_user_headers,
        )
        assert denied_finish.json()["success"] is False

        response = client.post(
            "/api/pdf_editor/finish",
            data={"chat_id": 201, "token": token, "pages": "[2, 0]"},
            headers=headers,
        )
    assert response.json() == {"success": True}
    assert sent["chat"] == 201
    assert len(sent["reader"].pages) == 2
    assert "Original page 3" in sent["reader"].pages[0].extract_text()
    empty = client.post(
        "/api/pdf_editor/finish",
        data={"chat_id": 201, "token": token, "pages": "[]"},
        headers=headers,
    )
    assert empty.json()["success"] is False
    assert len(sent["reader"].pages) == 2
    pdf_editor.discard_pdf(token)
