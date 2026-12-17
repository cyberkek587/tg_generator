"""Скачивание файлов: порядок, ретраи, устойчивость к ошибкам."""

from unittest import mock

from app.services.tg_files import download_many


def test_download_many_preserves_order():
    def fake_download(file_id, get_file_path):
        return file_id.encode()

    with mock.patch("app.services.tg_files.download_file_by_id", side_effect=fake_download):
        result = download_many(["a", "b", "c"], lambda file_id: f"path/{file_id}")

    assert result == [b"a", b"b", b"c"]


def test_download_many_returns_none_for_failed():
    def fake_download(file_id, get_file_path):
        if file_id == "bad":
            raise RuntimeError("boom")
        return file_id.encode()

    with mock.patch("app.services.tg_files.download_file_by_id", side_effect=fake_download):
        result = download_many(["good", "bad", "good2"], lambda file_id: file_id)

    assert result == [b"good", None, b"good2"]


def test_download_retries_then_succeeds():
    calls = {"count": 0}

    def flaky(url, timeout):
        calls["count"] += 1
        if calls["count"] < 3:
            raise RuntimeError("network")
        return mock.Mock(status_code=200, content=b"data")

    with mock.patch("app.services.tg_files._session.get", side_effect=flaky):
        result = download_many(["one"], lambda file_id: "path")

    assert result == [b"data"]
    assert calls["count"] == 3


def test_download_many_empty_list():
    assert download_many([], lambda file_id: file_id) == []
