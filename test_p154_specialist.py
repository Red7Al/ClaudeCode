"""P-154 independent test-specialist additions (2026-12-21): the holes the developer's tests left open.
Each test here was shown red on a mutant of the P-154 code (mutants/p154_specialist.py)."""
import re

import pytest

import notify
import run_schema
import trade_email
from test_missed_email_retry import HOLDER, _Log, nt, te  # noqa: F401  (fixtures)


def _p154_migrations():
    return [(name, sql) for name, sql in run_schema.MIGRATIONS if "email_claimed_at" in sql or "email_sent_at" in sql]


def test_both_claim_columns_are_added_nullable_and_nothing_else_is_altered():
    rows = _p154_migrations()
    assert {re.search(r"ADD COLUMN IF NOT EXISTS (\w+)", sql).group(1) for _, sql in rows} == {"email_claimed_at", "email_sent_at"}
    for _, sql in rows:
        s = " ".join(sql.split()).lower()
        assert s.startswith("alter table missed_trade_log add column if not exists") and s.endswith(" timestamptz")
        assert "not null" not in s and "default" not in s and "drop" not in s


def test_a_retried_send_after_a_released_claim_does_not_post_the_first_occurrence_alert_again(nt, monkeypatch):
    posts = []
    monkeypatch.setattr(notify, "_send", lambda *a, **k: posts.append(a))
    nt["ok"] = [False]
    notify.alert_missed_trade("ZZQX", "BUY", "no IG epic", "", recipients=HOLDER, email=True)
    first = len(posts)
    notify.alert_missed_trade("ZZQX", "BUY", "no IG epic", "", recipients=HOLDER, email=True)
    assert len(nt["sent"]) == 2 and len(posts) == first     # the retry emailed; the channel post is not repeated


def test_a_failed_non_order_email_does_not_cut_the_next_order_email_to_one_attempt(te):
    te["script"] = [503]
    assert trade_email.send_simple_email("s", "t", recipients=HOLDER, kind="system_alert") is False
    te["script"] = [503, 200]
    assert trade_email.send_simple_email("s", "t", recipients=HOLDER, kind="order_not_placed") is True
    assert te["sleeps"] == [2]


def test_a_yahoo_exception_on_the_first_attempt_still_gets_the_retry(te, monkeypatch):
    import smtplib
    monkeypatch.setenv("YAHOO_USER", "u")
    monkeypatch.setenv("YAHOO_APP_PASSWORD", "p")
    te["script"] = [503, 503]
    calls = []

    def yahoo(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise smtplib.SMTPServerDisconnected("gone")
        return True
    monkeypatch.setattr(trade_email, "_send_via_yahoo", yahoo)
    assert trade_email.send_simple_email("s", "t", recipients=HOLDER, kind="order_not_placed") is True
    assert len(calls) == 2 and te["sleeps"] == [2]
    assert "Yahoo SMTP SMTPServerDisconnected" in te["rows"][-1][4]          # attempt 1's real cause is kept


def test_only_a_read_timeout_is_ambiguous_a_refused_connection_is_failed(te):
    import requests
    te["script"] = [requests.ConnectionError("refused"), requests.ConnectionError("refused")]
    assert trade_email.send_simple_email("s", "t", recipients=HOLDER, kind="order_not_placed") is False
    assert te["rows"][-1][3] == "failed"


def test_the_trade_email_failure_log_has_no_recipient_address(te, monkeypatch, caplog):
    import logging
    import smtplib

    def boom(*a, **k):
        raise smtplib.SMTPRecipientsRefused({"secret.person@example.invalid": (550, b"no")})
    monkeypatch.setattr(trade_email, "_investment_case", boom)
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    with caplog.at_level(logging.ERROR):
        assert trade_email.send_trade_email("ZZQX", "BUY", {}, {"level": 1}, recipients=HOLDER) is False
    assert "SMTPRecipientsRefused" in caplog.text and "secret.person" not in caplog.text
    assert "secret.person" in te["rows"][-1][4]
