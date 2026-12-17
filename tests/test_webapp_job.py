"""Фоновая задача Mini App: исход всегда виден в чате (v3.1)."""

from unittest import mock

from app.api import webapp
from app.services.jobs import BuildResult, registry
from app.services.pdf import PdfOptions


def _ok(job_id: str) -> BuildResult:
    return BuildResult(ok=True, pdf=b"%PDF-1.4", pages=1, photos=1, job_id=job_id, prepared_paths=["/tmp/x.jpg"])


def test_send_failure_turns_placeholder_into_error_with_retry():
    """send_result упал → «⏳» превращается в «❌» с «Повторить», а не висит вечно."""
    with (
        mock.patch.object(webapp, "run_build", return_value=_ok("job-send-fail")),
        mock.patch.object(webapp, "send_result", side_effect=RuntimeError("telegram down")),
        mock.patch("app.bot.bot.edit_message_text") as edit,
        mock.patch("app.bot.bot.delete_message") as delete,
    ):
        webapp._build_webapp_job(70, "job-send-fail", "Отчёт", PdfOptions(), ["/tmp/a.jpg"], 900)

    delete.assert_not_called()
    edit.assert_called_once()
    kwargs = edit.call_args.kwargs
    assert kwargs["message_id"] == 900
    assert kwargs["reply_markup"] is not None, "нужна кнопка «Повторить»"
    assert registry.get("job-send-fail") is not None, "запись для retry сохранена"


def test_success_deletes_placeholder():
    with (
        mock.patch.object(webapp, "run_build", return_value=_ok("job-ok")),
        mock.patch.object(webapp, "send_result"),
        mock.patch("app.bot.bot.edit_message_text") as edit,
        mock.patch("app.bot.bot.delete_message") as delete,
    ):
        webapp._build_webapp_job(71, "job-ok", "Отчёт", PdfOptions(), ["/tmp/a.jpg"], 901)

    delete.assert_called_once_with(71, 901)
    edit.assert_not_called()


def test_failure_without_placeholder_sends_new_message():
    """Плейсхолдер не отправился → об ошибке всё равно сообщаем отдельным сообщением."""
    failed = BuildResult(ok=False, error="boom", job_id="")
    with (
        mock.patch.object(webapp, "run_build", return_value=failed),
        mock.patch("app.bot.bot.send_message") as send,
        mock.patch("app.bot.bot.edit_message_text") as edit,
    ):
        webapp._build_webapp_job(72, "job-x", "Отчёт", PdfOptions(), ["/tmp/a.jpg"], None)

    edit.assert_not_called()
    send.assert_called_once()
    assert send.call_args.args[0] == 72
