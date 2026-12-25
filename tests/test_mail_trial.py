"""The trial message in Settings and the names of the mail password variable."""

import smtplib
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

import config
import main
from main import App
from utils import credential_manager, email_notifier
from utils.email_notifier import send_test_email

FORM = ("mail.example.com", "587", "tdr@example.com", "secret", "nhan@example.com")


@pytest.fixture
def server(monkeypatch):
    plain, secure = MagicMock(), MagicMock()
    monkeypatch.setattr(smtplib, "SMTP", plain)
    monkeypatch.setattr(smtplib, "SMTP_SSL", secure)
    return SimpleNamespace(plain=plain, secure=secure)


def test_trial_really_sends_to_the_recipient(server):
    sent, text = send_test_email(*FORM)
    smtp = server.plain.return_value.__enter__.return_value
    assert sent and "nhan@example.com" in text
    assert [c[0] for c in smtp.method_calls] == ["starttls", "login", "sendmail"]
    assert smtp.sendmail.call_args.args[:2] == ("tdr@example.com", "nhan@example.com")


def test_port_465_is_encrypted_from_the_start(server):
    assert send_test_email(FORM[0], "465", *FORM[2:])[0]
    smtp = server.secure.return_value.__enter__.return_value
    assert [c[0] for c in smtp.method_calls] == ["login", "sendmail"] and not server.plain.called


@pytest.mark.parametrize("error, words", [
    (smtplib.SMTPAuthenticationError(535, b"secret detail"), "Sai tài khoản hoặc mật khẩu"),
    (smtplib.SMTPRecipientsRefused({}), "Kiểm tra ô Người nhận"),
    (smtplib.SMTPServerDisconnected("x"), "Kiểm tra ô Cổng"),
    (smtplib.SMTPDataError(550, b"secret detail"), "từ chối"),
    (socket.gaierror(11001, "x"), "Không tìm thấy máy chủ"),
    (TimeoutError(), "Không nối được"),
    (ConnectionRefusedError(), "Không nối được"),
])
def test_failures_say_what_to_check(server, error, words):
    server.plain.return_value.__enter__.return_value.login.side_effect = error
    sent, text = send_test_email(*FORM)
    assert not sent and words in text and "secret" not in text


@pytest.mark.parametrize("position, value, words", [
    (0, "sai..may chu", "Máy chủ gửi thư"), (1, "abc", "Cổng"), (3, "", "Mật khẩu"), (4, "khong-dung", "Người nhận"),
])
def test_wrong_fields_never_reach_the_network(server, position, value, words):
    form = list(FORM)
    form[position] = value
    sent, text = send_test_email(*form)
    assert not sent and words in text and not server.plain.called


def window(monkeypatch, user="", password="", stored=("luu@example.com", "stored")):
    values = dict(smtp_server=FORM[0], smtp_port=FORM[1], recipient_email=FORM[4], smtp_user=user, smtp_pass=password)
    app = SimpleNamespace(_mail_test=False, settings_box=Mock(), later=[],
                          **{key + "_var": Mock(get=lambda v=v: v) for key, v in values.items()})
    app.after = lambda _, call: app.later.append(call)
    monkeypatch.setattr(main, "get_smtp_credentials", lambda: stored)
    monkeypatch.setattr(main.threading, "Thread", lambda target, daemon: SimpleNamespace(start=target))
    return app


def test_stored_account_needs_no_second_typing(monkeypatch):
    send = Mock(return_value=(True, "xong"))
    monkeypatch.setattr(main, "send_test_email", send)
    app = window(monkeypatch)
    App._send_test_mail(app)
    assert send.call_args.args == (FORM[0], FORM[1], "luu@example.com", "stored", FORM[4])
    app.later.pop()()
    app.settings_box.show_note.assert_called_with("xong", good=True)
    assert not app._mail_test


def test_typed_account_wins_and_one_trial_runs_at_a_time(monkeypatch):
    send = Mock(return_value=(False, "sai"))
    monkeypatch.setattr(main, "send_test_email", send)
    app = window(monkeypatch, "moi@example.com", "new")
    App._send_test_mail(app)
    App._send_test_mail(app)
    assert send.call_count == 1 and send.call_args.args[2:4] == ("moi@example.com", "new")
    app.later.pop()()
    app.settings_box.show_error.assert_called_once_with("sai")


def test_closed_settings_window_is_left_alone(monkeypatch):
    monkeypatch.setattr(main, "send_test_email", Mock(return_value=(True, "xong")))
    app = window(monkeypatch)
    app.settings_box.window.winfo_exists.return_value = False
    App._send_test_mail(app)
    app.settings_box.reset_mock()
    app.settings_box.window.winfo_exists.return_value = False
    app.later.pop()()
    assert not app.settings_box.show_note.called and not app._mail_test


@pytest.mark.parametrize("names, expected", [
    (("TDR_SMTP_PASSWORD",), "a"), (("TDR_SMTP_PASS",), "a"), (("TDR_SMTP_PASSWORD", "TDR_SMTP_PASS"), "a"),
])
def test_both_password_names_work_everywhere(monkeypatch, names, expected):
    for name in ("TDR_SMTP_PASSWORD", "TDR_SMTP_PASS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TDR_SMTP_USER", "u@example.com")
    for name, value in zip(names, ("a", "b")):
        monkeypatch.setenv(name, value)
    assert credential_manager.get_smtp_credentials() == ("u@example.com", expected)
    assert email_notifier.get_smtp_credentials() == ("u@example.com", expected)
    for name in ("_config", "LOG_LEVEL"):
        monkeypatch.setattr(config, name, getattr(config, name))  # put back afterwards
    config.load_environment_config()
    assert config.get_config().smtp.password == expected
