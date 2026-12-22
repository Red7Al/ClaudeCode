"""P-160 independent re-review (test specialist, 2026-12-17, on 150d4ab): cases for the mutants that survived the first
two files -- a trade email whose build raises leaves a row, a refused alert leaves a row, the cause is bounded, every
email gets its own ref, a failure is a WARNING line, and the owner list is the fallback when config cannot be read.
The real senders run; only the network, the database and app_config are fakes (the `mail` fixture)."""
import logging
import sys
import types

import notify
import run_cron_watch as cw
import trade_email
from test_email_record import mail  # noqa: F401


def test_a_trade_email_whose_charts_raise_leaves_a_failed_row_naming_the_cause(mail, email_rows, monkeypatch):
    """The failing step is real: build_charts raises inside send_trade_email, before any sender is reached."""
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(trade_email, "_investment_case", lambda *a, **k: ("text", "<p>case</p>"))

    def charts(*a):
        raise ValueError("chart data has no bars")
    monkeypatch.setattr(trade_email, "build_charts", charts)
    assert trade_email.send_trade_email("IWG.L", "BUY", {}, {"level": 7}) is False
    assert mail["sent"] == []
    assert [(r["kind"], r["outcome"]) for r in email_rows] == [("trade", "failed")]
    assert "ValueError: chart data has no bars" in email_rows[0]["cause"]


def test_an_alert_refused_by_live_access_leaves_a_refused_row(mail, email_rows, monkeypatch):
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: False)
    assert notify._email_alert("System alert: x", "body", kind="system_alert") is False
    assert [(r["kind"], r["outcome"], r["subject"]) for r in email_rows] == [
        ("system_alert", "refused", "System alert: x")]


def test_a_long_cause_is_cut_to_1000_characters(mail, email_rows, monkeypatch):
    def down(*a, **k):
        raise ConnectionError("x" * 5000)
    monkeypatch.setattr(trade_email.requests, "post", down)
    assert trade_email.send_simple_email("s", "t") is False
    assert len(email_rows[0]["cause"]) == 1000


def test_every_email_gets_its_own_ref(mail, email_rows):
    for i in range(5):
        assert trade_email.send_simple_email(f"s{i}", "t") is True
    refs = [r["ref"] for r in email_rows]
    assert len(set(refs)) == 5, refs


def test_a_failed_email_is_a_warning_and_a_sent_one_is_info(mail, caplog):
    with caplog.at_level(logging.INFO):
        trade_email.send_simple_email("ok", "t")
        mail["status"] = 403
        trade_email.send_simple_email("no", "t")
    levels = [(r.levelno, r.getMessage().split()[1]) for r in caplog.records if r.getMessage().startswith("email ")]
    assert levels == [(logging.INFO, "sent"), (logging.WARNING, "failed")]


def test_unreadable_config_falls_back_to_the_owner_address(mail, monkeypatch, caplog):
    broken = types.ModuleType("config")          # importable, but has no EMAIL_RECIPIENTS: a real ImportError
    monkeypatch.setitem(sys.modules, "config", broken)
    with caplog.at_level(logging.WARNING):
        assert trade_email.send_simple_email("s", "t") is True
    assert mail["sent"][0]["to"] == ["eahind@yahoo.co.uk"]
    assert "config.EMAIL_RECIPIENTS unreadable" in caplog.text


def test_a_subject_of_exactly_200_characters_is_not_cut():
    assert cw._subject("a" * 200) == "a" * 200
    assert len(cw._subject("a" * 201)) <= 200 and cw._subject("a" * 201) != "a" * 200


def test_a_trade_email_with_no_recipients_leaves_a_refused_row(mail, email_rows, monkeypatch):
    """P-188 (test specialist 2026-12-18): x_trade_no_rcpt_not_recorded used to count as killed by an IndentationError
    (its `find` took 8 of the line's 12 spaces); re-anchored, it survived. The failing step is real: no recipients
    passed and the owner list is empty."""
    monkeypatch.setattr(trade_email, "_owner_list", lambda: [])
    assert trade_email.send_trade_email("IWG.L", "BUY", {}, {"level": 7}) is False
    assert mail["sent"] == []
    assert [(r["kind"], r["outcome"], r["cause"]) for r in email_rows] == [("trade", "refused", "no recipients")]
