"""Tests for mailer helper functions and edge cases."""

import smtplib
import socket
import ssl
import time
from dataclasses import replace
from datetime import date, datetime
from email import message_from_string, policy
from email.mime.multipart import MIMEMultipart
from unittest.mock import ANY, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.mailer import (
    _as_date,
    _build_message,
    _default_sender,
    _format_diff_value,
    _log_sent_email,
    _Mail,
    _prepare_diff_for_display,
    _resolve_date_accuracy,
    _send_message,
    _Sender,
    render_template,
    send_entry_changed_email,
    send_member_change_request_resolved_email,
    send_member_change_request_submitted_email,
    send_own_image_changed_email,
    send_to_recipients,
)
from app.core.mailer import _send_to_multiple as _real_send_to_multiple

# Captured at import time, before the autouse _block_all_emails fixture
# (see conftest.py) replaces these two names on the app.core.mailer module
# for the duration of every test.
from app.core.mailer import send_reset_email as _real_send_reset_email
from app.models.sent_email import SentEmail


class TestFormatDiffValue:
    def test_none_returns_dash(self):
        assert _format_diff_value("vorname", None, {}) == "-"

    def test_string_value(self):
        assert _format_diff_value("vorname", "Max", {}) == "Max"

    def test_list_value(self):
        result = _format_diff_value("badges", ["Band1", "Band2"], {})
        assert "Band1" in result
        assert "Band2" in result

    def test_empty_list_returns_dash(self):
        assert _format_diff_value("badges", [], {}) == "-"

    def test_date_with_accuracy_3(self):
        diff = {"geburtsdatum_accuracy": {"new": 3}}
        result = _format_diff_value("geburtsdatum", date(1978, 7, 5), diff)
        assert "5" in result
        assert "Juli" in result
        assert "1978" in result

    def test_date_with_accuracy_2(self):
        diff = {"aufnahmedatum_accuracy": {"new": 2}}
        result = _format_diff_value("aufnahmedatum", date(1995, 12, 16), diff)
        assert "Dezember" in result
        assert "1995" in result
        assert "16" not in result

    def test_date_with_accuracy_1(self):
        diff = {"branderdatum_accuracy": {"new": 1}}
        result = _format_diff_value("branderdatum", date(1996, 6, 1), diff)
        assert result == "1996"

    def test_date_with_accuracy_0(self):
        diff = {"sterbedatum_accuracy": {"new": 0}}
        result = _format_diff_value("sterbedatum", date(2020, 1, 1), diff)
        assert result == "unbekannt"

    def test_non_date_field_with_date_value(self):
        result = _format_diff_value("vorname", date(2020, 1, 1), {})
        assert result == "2020-01-01"

    def test_iso_date_string_is_formatted_like_a_date_object(self) -> None:
        # Jobs travel through the queue as JSON, so a date arrives as text.
        diff = {"geburtsdatum_accuracy": {"new": 3}}

        from_object = _format_diff_value("geburtsdatum", date(2001, 5, 4), diff)
        from_text = _format_diff_value("geburtsdatum", "2001-05-04", diff)

        assert from_text == from_object == "4. Mai 2001"

    def test_text_that_is_not_a_date_stays_text(self) -> None:
        assert _format_diff_value("sterbedatum", "unbekannt", {}) == "unbekannt"


class TestSendEntryChangedEmail:
    @patch("app.core.mailer._send_to_multiple")
    def test_empty_diff_no_send(self, mock_send):
        send_entry_changed_email(
            ["a@b.at"], "member", "Test", {}, change_type="update", modifier_cn="Admin"
        )
        mock_send.assert_not_called()

    @patch("app.core.mailer._send_to_multiple")
    def test_empty_recipients_no_send(self, mock_send):
        send_entry_changed_email(
            [],
            "member",
            "Test",
            {"vorname": {"old": "A", "new": "B"}},
            change_type="update",
            modifier_cn="Admin",
        )
        mock_send.assert_not_called()

    @patch("app.core.mailer._send_to_multiple")
    def test_valid_diff_sends(self, mock_send):
        send_entry_changed_email(
            ["admin@test.at"],
            "member",
            "Max Muster",
            {"vorname": {"old": "Alt", "new": "Neu"}},
            change_type="update",
            modifier_cn="Admin User",
        )
        mock_send.assert_called_once()
        args = mock_send.call_args[0]
        assert args[0] == ["admin@test.at"]
        assert "Verbindungsdatenbank" in args[1]
        assert "Max Muster" in args[2]

    @patch("app.core.mailer._send_to_multiple")
    def test_store_type_in_subject(self, mock_send):
        send_entry_changed_email(
            ["a@b.at"],
            "contact",
            "Kontakt X",
            {"name": {"old": None, "new": "Kontakt X"}},
            change_type="store",
            modifier_cn="Admin",
        )
        args = mock_send.call_args[0]
        html = args[2]
        assert "Neuanlage" in html

    @patch("app.core.mailer._send_to_multiple")
    def test_the_readable_changes_are_shown_as_given(self, mock_send):
        send_entry_changed_email(
            ["a@b.at"],
            "member",
            "Test",
            {
                "geburtsdatum": {"old": "1978", "new": "5. Juli 1978"},
                "badges": {"old": "-", "new": "Fuxenband (17. Mai 2020)"},
            },
            change_type="update",
            modifier_cn="Admin",
        )
        _, _, html, text = mock_send.call_args[0][:4]
        assert "Geburtsdatum:\n  alt: 1978\n  neu: 5. Juli 1978" in text
        assert "  neu: Fuxenband (17. Mai 2020)" in text
        assert "alt:&nbsp; 1978<br>" in html
        assert "neu:&nbsp; 5. Juli 1978" in html
        assert "neu:&nbsp; Fuxenband (17. Mai 2020)" in html

    @patch("app.core.mailer._send_to_multiple")
    def test_subject_timestamp_uses_configured_app_timezone(
        self, mock_send, monkeypatch
    ):
        # Regression: previously hardcoded datetime.now(UTC), showing
        # recipients a subject timestamp off by 1-2h from local wall-clock
        # time — the same bug class fixed for the scheduler (see
        # tests/test_scheduled_jobs.py::TestSchedulerTimezone). UTC+14 is
        # never equal to UTC, so this reliably fails if the code reverts to
        # datetime.now(UTC).
        monkeypatch.setenv("APP_TIMEZONE", "Pacific/Kiritimati")

        send_entry_changed_email(
            ["a@b.at"],
            "member",
            "Test",
            {"vorname": {"old": "Alt", "new": "Neu"}},
            change_type="update",
            modifier_cn="Admin",
        )

        subject = mock_send.call_args[0][1]
        expected = datetime.now(ZoneInfo("Pacific/Kiritimati"))
        assert expected.strftime("%Y-%m-%d %H:%M") in subject


class TestSendToRecipients:
    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_bcc_header_never_set_on_message(self, mock_send_message, mock_log):
        send_to_recipients(
            to_emails=["a@b.at"],
            subject="S",
            html_content="<p>hi</p>",
            bcc_emails=["c@d.at"],
            from_addr="noreply@test.at",
        )
        msg = mock_send_message.call_args[0][0]
        assert "Bcc" not in msg

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_bcc_only_send_uses_placeholder_to_header(
        self, mock_send_message, mock_log
    ):
        send_to_recipients(
            to_emails=[],
            subject="S",
            html_content="<p>hi</p>",
            bcc_emails=["x@y.at"],
            from_addr="noreply@test.at",
        )
        msg = mock_send_message.call_args[0][0]
        assert msg["To"] == "Undisclosed-Recipients:;"

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_bcc_only_send_reaches_smtp_recipients(self, mock_send_message, mock_log):
        send_to_recipients(
            to_emails=[],
            subject="S",
            html_content="<p>hi</p>",
            bcc_emails=["x@y.at"],
            from_addr="noreply@test.at",
        )
        recipients = mock_send_message.call_args[0][1]
        assert recipients == ["x@y.at"]

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_empty_to_and_empty_bcc_no_send(self, mock_send_message, mock_log):
        send_to_recipients(to_emails=[], subject="S", html_content="<p>hi</p>")
        mock_send_message.assert_not_called()
        mock_log.assert_not_called()

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_to_only_still_works(self, mock_send_message, mock_log):
        send_to_recipients(
            to_emails=["a@b.at", "c@d.at"],
            subject="S",
            html_content="<p>hi</p>",
            from_addr="noreply@test.at",
        )
        msg = mock_send_message.call_args[0][0]
        assert msg["To"] == "a@b.at, c@d.at"
        assert "Bcc" not in msg
        recipients = mock_send_message.call_args[0][1]
        assert recipients == ["a@b.at", "c@d.at"]

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_from_name_overrides_smtp_from_name_env(self, mock_send_message, mock_log):
        send_to_recipients(
            to_emails=["a@b.at"],
            subject="S",
            html_content="<p>hi</p>",
            from_name="Philister-ChC Vindobona II",
            from_addr="noreply@test.at",
        )
        msg = mock_send_message.call_args[0][0]
        assert msg["From"].addresses[0].display_name == "Philister-ChC Vindobona II"
        assert msg["From"].addresses[0].addr_spec == "noreply@test.at"

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_text_part_is_derived_from_the_html(self, mock_send_message, mock_log):
        send_to_recipients(
            to_emails=["a@b.at"],
            subject="S",
            html_content="<p>Grüße an <strong>alle</strong></p>",
            from_addr="noreply@test.at",
        )
        msg = mock_send_message.call_args[0][0]
        assert msg.get_body(("plain",)).get_content().strip() == "Grüße an alle"

    @patch("app.core.mailer.SessionLocal")
    @patch("app.core.mailer._send_message")
    def test_bcc_recipients_logged_to_sent_email(
        self, mock_send_message, mock_session_local, db_session
    ):
        mock_session_local.return_value = db_session
        send_to_recipients(
            to_emails=[],
            subject="S",
            html_content="<p>hi</p>",
            bcc_emails=["x@y.at", "z@y.at"],
            from_addr="noreply@test.at",
        )
        entry = db_session.query(SentEmail).one()
        assert entry.bcc == "x@y.at, z@y.at"

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_reply_to_sets_header(self, mock_send_message, mock_log):
        send_to_recipients(
            to_emails=["a@b.at"],
            subject="S",
            html_content="<p>hi</p>",
            reply_to="reply@test.at",
            from_addr="noreply@test.at",
        )
        msg = mock_send_message.call_args[0][0]
        assert msg["Reply-To"] == "reply@test.at"


class TestDefaultSender:
    def test_default_from_name(self, monkeypatch):
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        monkeypatch.delenv("SMTP_FROM_NAME", raising=False)

        sender = _default_sender()

        assert sender == _Sender(email="noreply@test.at", name="Vindobona")
        assert sender.log_header == '"Vindobona" <noreply@test.at>'

    def test_custom_from_name(self, monkeypatch):
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        monkeypatch.setenv("SMTP_FROM_NAME", "Philister-ChC Vindobona II")

        sender = _default_sender()

        assert sender.log_header == '"Philister-ChC Vindobona II" <noreply@test.at>'


class TestBuildMessage:
    """The raw message as a receiving server sees it, read back by a parser."""

    BASE = _Mail(
        subject="Betreff",
        sender=_Sender(email="kassier@vindobona2.at", name="Karl Kassier"),
        to_emails=["a@b.at"],
        html="<p>Hallo</p>",
        text="Hallo",
    )

    def _received(self, **changes: object):
        raw = _build_message(replace(self.BASE, **changes)).as_string()
        return raw, message_from_string(raw, policy=policy.default)

    def test_a_sender_name_with_umlaut_and_quotes_keeps_a_readable_address(self):
        _, msg = self._received(
            sender=_Sender(email="kassier@vindobona2.at", name='Stephan "Dr." Müller')
        )

        sender = msg["From"].addresses[0]
        assert sender.display_name == 'Stephan "Dr." Müller'
        assert sender.addr_spec == "kassier@vindobona2.at"

    def test_date_message_id_and_auto_submitted_are_set(self):
        _, msg = self._received()

        assert msg["Date"].datetime is not None
        assert msg["Message-ID"].endswith("@vindobona2.at>")
        assert msg["Auto-Submitted"] == "auto-generated"

    def test_text_and_html_alternatives_in_quoted_printable(self):
        raw, msg = self._received(html="<p>Grüße</p>", text="Grüße")

        assert msg.get_content_type() == "multipart/alternative"
        parts = [
            (p.get_content_type(), p["Content-Transfer-Encoding"])
            for p in msg.iter_parts()
        ]
        assert parts == [
            ("text/plain", "quoted-printable"),
            ("text/html", "quoted-printable"),
        ]
        assert msg.get_body(("plain",)).get_content().strip() == "Grüße"
        assert msg.get_body(("html",)).get_content().strip() == "<p>Grüße</p>"
        assert "\r\n" in raw

    @pytest.mark.parametrize("separator", ["\n", "\r", "\t", "   "])
    def test_any_whitespace_run_in_the_subject_becomes_one_space(self, separator):
        _, msg = self._received(subject=f"Kontakt von{separator}Max")

        assert msg["Subject"] == "Kontakt von Max"

    def test_a_line_break_in_the_subject_cannot_end_the_header(self):
        _, msg = self._received(subject="Neue Kontaktaufnahme von Max\r\nBcc: x@y.at")

        assert msg["Subject"] == "Neue Kontaktaufnahme von Max Bcc: x@y.at"
        assert "Bcc" not in msg

    def test_without_visible_recipients_the_to_header_is_the_empty_group(self):
        _, msg = self._received(to_emails=[])

        assert msg["To"] == "Undisclosed-Recipients:;"

    def test_reply_to_only_when_given(self):
        _, without = self._received()
        _, with_reply = self._received(reply_to="antwort@b.at")

        assert "Reply-To" not in without
        assert with_reply["Reply-To"] == "antwort@b.at"


def _assert_verifying(context: ssl.SSLContext) -> None:
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


class TestSendMessage:
    def test_ssl_port_logs_in_and_sends(self, monkeypatch):
        monkeypatch.setenv("SMTP_HOST", "smtp.test.at")
        monkeypatch.setenv("SMTP_PORT", "465")
        monkeypatch.setenv("SMTP_USER", "user@test.at")
        monkeypatch.setenv("SMTP_PASSWORD", "secret")
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        msg = MIMEMultipart()
        msg["Subject"] = "S"

        with patch("app.core.mailer.smtplib.SMTP_SSL") as mock_ssl:
            mock_server = mock_ssl.return_value.__enter__.return_value
            _send_message(msg, ["a@b.at"])

        mock_ssl.assert_called_once_with("smtp.test.at", 465, timeout=30, context=ANY)
        _assert_verifying(mock_ssl.call_args.kwargs["context"])
        mock_server.login.assert_called_once_with("user@test.at", "secret")
        mock_server.sendmail.assert_called_once_with(
            "noreply@test.at", ["a@b.at"], msg.as_string()
        )

    def test_ssl_port_skips_login_when_user_is_null(self, monkeypatch):
        monkeypatch.setenv("SMTP_HOST", "smtp.test.at")
        monkeypatch.setenv("SMTP_PORT", "465")
        monkeypatch.delenv("SMTP_USER", raising=False)
        monkeypatch.delenv("SMTP_PASSWORD", raising=False)
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        msg = MIMEMultipart()

        with patch("app.core.mailer.smtplib.SMTP_SSL") as mock_ssl:
            mock_server = mock_ssl.return_value.__enter__.return_value
            _send_message(msg, ["a@b.at"])

        mock_server.login.assert_not_called()
        mock_server.sendmail.assert_called_once()

    def test_starttls_used_when_available(self, monkeypatch):
        monkeypatch.setenv("SMTP_HOST", "smtp.test.at")
        monkeypatch.setenv("SMTP_PORT", "587")
        monkeypatch.setenv("SMTP_USER", "user@test.at")
        monkeypatch.setenv("SMTP_PASSWORD", "secret")
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        msg = MIMEMultipart()

        with patch("app.core.mailer.smtplib.SMTP") as mock_smtp:
            mock_server = mock_smtp.return_value.__enter__.return_value
            mock_server.has_extn.return_value = True
            _send_message(msg, ["a@b.at"])

        mock_smtp.assert_called_once_with("smtp.test.at", 587, timeout=30)
        mock_server.starttls.assert_called_once()
        _assert_verifying(mock_server.starttls.call_args.kwargs["context"])
        assert mock_server.ehlo.call_count == 2
        mock_server.login.assert_called_once_with("user@test.at", "secret")

    def test_starttls_skipped_when_unavailable(self, monkeypatch):
        monkeypatch.setenv("SMTP_HOST", "smtp.test.at")
        monkeypatch.setenv("SMTP_PORT", "25")
        monkeypatch.delenv("SMTP_USER", raising=False)
        monkeypatch.delenv("SMTP_PASSWORD", raising=False)
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        msg = MIMEMultipart()

        with patch("app.core.mailer.smtplib.SMTP") as mock_smtp:
            mock_server = mock_smtp.return_value.__enter__.return_value
            mock_server.has_extn.return_value = False
            _send_message(msg, ["a@b.at"])

        mock_server.starttls.assert_not_called()
        assert mock_server.ehlo.call_count == 1
        mock_server.login.assert_not_called()

    def test_credentials_are_never_sent_without_starttls(self, monkeypatch):
        monkeypatch.setenv("SMTP_HOST", "smtp.test.at")
        monkeypatch.setenv("SMTP_PORT", "587")
        monkeypatch.setenv("SMTP_USER", "user@test.at")
        monkeypatch.setenv("SMTP_PASSWORD", "secret")
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        msg = MIMEMultipart()

        with patch("app.core.mailer.smtplib.SMTP") as mock_smtp:
            mock_server = mock_smtp.return_value.__enter__.return_value
            mock_server.has_extn.return_value = False
            with pytest.raises(RuntimeError, match="does not offer STARTTLS"):
                _send_message(msg, ["a@b.at"])

        mock_server.login.assert_not_called()
        mock_server.sendmail.assert_not_called()

    def test_a_silent_server_ends_in_a_timeout(self, monkeypatch):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
            monkeypatch.setenv("SMTP_PORT", str(listener.getsockname()[1]))
            monkeypatch.setenv("SMTP_TIMEOUT_SECONDS", "1")
            monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
            started = time.monotonic()

            with pytest.raises(smtplib.SMTPServerDisconnected, match="timed out"):
                _send_message(MIMEMultipart(), ["a@b.at"])

        assert time.monotonic() - started < 5

    def test_missing_smtp_host_raises_runtime_error(self, monkeypatch):
        monkeypatch.delenv("SMTP_HOST", raising=False)
        monkeypatch.setenv("SMTP_PORT", "465")
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        msg = MIMEMultipart()

        with pytest.raises(RuntimeError, match="SMTP_HOST is not set"):
            _send_message(msg, ["a@b.at"])


class TestLogSentEmailDbError:
    @patch("app.core.mailer.SessionLocal")
    def test_db_error_is_swallowed(
        self, mock_session_local, db_session, monkeypatch, caplog
    ):
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        mock_session_local.return_value = db_session

        with patch.object(db_session, "commit", side_effect=SQLAlchemyError("boom")):
            _log_sent_email("a@b.at", "Subject", "<p>hi</p>", "generic")

        assert "Failed to log sent email" in caplog.text
        assert db_session.query(SentEmail).count() == 0


class TestSendResetEmailReal:
    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_builds_reset_link_and_sends(
        self, mock_send_message, mock_log, monkeypatch
    ):
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")
        monkeypatch.setenv("FRONTEND_RESET_URL", "https://intern.vindobona2.at/reset")

        _real_send_reset_email("member@test.at", "tok123")

        msg = mock_send_message.call_args[0][0]
        assert msg["Subject"] == "Passwort zurücksetzen - Vindobona"
        assert msg["To"] == "member@test.at"
        recipients = mock_send_message.call_args[0][1]
        assert recipients == "member@test.at"

        log_args = mock_log.call_args[0]
        assert log_args[0] == "member@test.at"
        assert log_args[3] == "password-reset"
        assert "tok123" not in log_args[2]
        assert "token=[redacted]" in log_args[2]
        assert "email=member%40test.at" in log_args[2]

        sent_parts = [
            part.get_payload(decode=True).decode() for part in msg.get_payload()
        ]
        assert all("token=tok123" in part for part in sent_parts)


class TestSendToMultipleReal:
    def test_empty_to_emails_no_send(self):
        with patch("app.core.mailer._send_message") as mock_send_message:
            _real_send_to_multiple([], "S", "<p>hi</p>", "text")

        mock_send_message.assert_not_called()

    @patch("app.core.mailer._log_sent_email")
    @patch("app.core.mailer._send_message")
    def test_sends_to_all_recipients(self, mock_send_message, mock_log, monkeypatch):
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@test.at")

        _real_send_to_multiple(
            ["a@b.at", "c@d.at"], "Subject", "<p>hi</p>", "plain text"
        )

        msg = mock_send_message.call_args[0][0]
        assert msg["To"] == "a@b.at, c@d.at"
        recipients = mock_send_message.call_args[0][1]
        assert recipients == ["a@b.at", "c@d.at"]
        mock_log.assert_called_once()


class TestResolveDateAccuracy:
    def test_missing_accuracy_key_returns_zero(self):
        assert _resolve_date_accuracy("geburtsdatum", {}) == 0


class TestRenderTemplate:
    def test_renders_password_reset_template(self):
        html = render_template(
            "password_reset.html", reset_link="https://example.at/reset"
        )
        assert "https://example.at/reset" in html


class TestMemberChangeRequestEmailsEscapeUserInput:
    """Regression test for _jinja_env's autoescape fix: self-service
    Stammdaten fields (e.g. taetigkeit, arbeitgeber) are member-submitted
    free text with no character-level sanitization, only a length limit
    (see MemberSelfServiceSaveRequest). Without autoescape, a value like
    this would inject raw HTML into the email an org admin/the member
    opens in their mail client."""

    _PAYLOAD = "<img src=x onerror=alert(1)>"

    @patch("app.core.mailer.send_to_recipients")
    def test_submitted_email_escapes_field_value(self, mock_send):
        send_member_change_request_submitted_email(
            ["admin@test.at"],
            "Test User",
            {"taetigkeit": {"old": "Alt", "new": self._PAYLOAD}},
        )

        html = mock_send.call_args.kwargs["html_content"]
        assert self._PAYLOAD not in html
        assert "&lt;img src=x onerror=alert(1)&gt;" in html

    @patch("app.core.mailer.send_to_recipients")
    def test_resolved_email_escapes_field_value(self, mock_send):
        send_member_change_request_resolved_email(
            "member@test.at",
            {"taetigkeit": {"old": "Alt", "new": self._PAYLOAD}},
            {"taetigkeit": "approved"},
        )

        html = mock_send.call_args.kwargs["html_content"]
        assert self._PAYLOAD not in html
        assert "&lt;img src=x onerror=alert(1)&gt;" in html


class TestSendOwnImageChangedEmail:
    @patch("app.core.mailer.send_to_recipients")
    def test_nothing_is_sent_without_recipients(self, mock_send):
        send_own_image_changed_email([], "Max Muster", "upload")

        mock_send.assert_not_called()

    @pytest.mark.parametrize(
        ("action", "wording"),
        [
            ("upload", "ein neues Profilbild hochgeladen"),
            ("update", "ein Profilbild bearbeitet"),
            ("delete", "ein Profilbild gelöscht"),
            ("something-else", "ein Profilbild geändert"),
        ],
    )
    @patch("app.core.mailer.send_to_recipients")
    def test_the_mail_names_the_member_and_what_happened(
        self, mock_send, action, wording
    ):
        send_own_image_changed_email(["admin@test.at"], "Max Muster", action)

        mock_send.assert_called_once()
        assert mock_send.call_args.args == (["admin@test.at"],)
        kwargs = mock_send.call_args.kwargs
        assert kwargs["subject"] == "Profilbild geändert: Max Muster"
        assert kwargs["template_key"] == "own-image-changed"
        assert wording in kwargs["html_content"]
        assert "Max Muster" in kwargs["html_content"]

    @patch("app.core.mailer.send_to_recipients")
    def test_the_member_name_is_escaped_in_the_body(self, mock_send):
        send_own_image_changed_email(
            ["admin@test.at"], "<img src=x onerror=alert(1)>", "upload"
        )

        html = mock_send.call_args.kwargs["html_content"]
        assert "<img src=x" not in html
        assert "&lt;img src=x" in html


class TestEarlyReturnsOfTheChangeRequestMails:
    @patch("app.core.mailer.send_to_recipients")
    def test_submitted_mail_needs_recipients_and_a_diff(self, mock_send):
        diff = {"taetigkeit": {"old": "a", "new": "b"}}

        send_member_change_request_submitted_email([], "Max", diff)
        send_member_change_request_submitted_email(["a@test.at"], "Max", {})

        mock_send.assert_not_called()

    @patch("app.core.mailer.send_to_recipients")
    def test_resolved_mail_needs_an_address_and_a_diff(self, mock_send):
        diff = {"taetigkeit": {"old": "a", "new": "b"}}

        send_member_change_request_resolved_email("", diff, {"taetigkeit": "approved"})
        send_member_change_request_resolved_email("m@test.at", {}, {})

        mock_send.assert_not_called()


class TestResolvedMailSectionHeadings:
    @patch("app.core.mailer.send_to_recipients")
    def test_the_headings_carry_the_symbols_as_characters(self, mock_send):
        send_member_change_request_resolved_email(
            "m@test.at",
            {
                "taetigkeit": {"old": "a", "new": "b"},
                "arbeitgeber": {"old": "c", "new": "d"},
            },
            {"taetigkeit": "approved", "arbeitgeber": "rejected"},
        )

        html = mock_send.call_args.kwargs["html_content"]
        assert "✓ Übernommen" in html
        assert "✗ Nicht übernommen" in html


class TestDateValuesInDiffs:
    def test_a_date_and_an_iso_string_are_dates(self):
        assert _as_date(date(2001, 5, 4)) == date(2001, 5, 4)
        assert _as_date("2001-05-04") == date(2001, 5, 4)

    @pytest.mark.parametrize("value", [5, None, ["2001-05-04"], "not a date", ""])
    def test_anything_else_is_not_a_date(self, value):
        assert _as_date(value) is None

    def test_a_birth_date_string_is_converted_for_display(self):
        prepared = _prepare_diff_for_display(
            {"geburtsdatum": {"old": "2001-05-04", "new": "2002-06-07"}}
        )

        assert prepared["geburtsdatum"] == {
            "old": date(2001, 5, 4),
            "new": date(2002, 6, 7),
        }

    def test_a_birth_date_that_is_not_a_date_is_left_as_written(self):
        prepared = _prepare_diff_for_display(
            {"geburtsdatum": {"old": "unknown", "new": "2002-06-07"}}
        )

        assert prepared["geburtsdatum"] == {"old": "unknown", "new": date(2002, 6, 7)}

    def test_other_fields_are_not_converted(self):
        prepared = _prepare_diff_for_display(
            {"arbeitgeber": {"old": "2001-05-04", "new": "x"}}
        )

        assert prepared["arbeitgeber"] == {"old": "2001-05-04", "new": "x"}
