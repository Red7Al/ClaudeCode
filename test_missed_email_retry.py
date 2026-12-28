"""P-154: the order-not-placed email is the account holder's one chance to place the order. trade_email.send_simple_email
retries that kind once (only), falls through to Yahoo when Resend's request raises, writes ONE email_log row per call, and
notify.alert_missed_trade claims the day's email in missed_trade_email (P-370: per account holder), releasing it when nothing
was sent."""
import logging

import pytest
import requests

import notify
import trade_email

HOLDER = ["holder@example.invalid"]
KIND = "order_not_placed"


@pytest.fixture
def te(monkeypatch):
    """The REAL send_simple_email; Resend's HTTP post and Yahoo are scripted, the log rows and sleeps recorded."""
    st = {"posts": [], "yahoo": 0, "yahoo_ok": False, "script": [], "rows": [], "sleeps": []}
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.delenv("YAHOO_USER", raising=False)
    monkeypatch.delenv("YAHOO_APP_PASSWORD", raising=False)
    monkeypatch.setattr(trade_email, "email_allowed", lambda s: True)

    class _R:
        def __init__(self, code): self.status_code, self.text = code, "{}"

    def post(url, headers=None, json=None, timeout=None):
        st["posts"].append(headers)
        step = st["script"].pop(0) if st["script"] else 200
        if isinstance(step, Exception):
            raise step
        return _R(step)

    def yahoo(*a, **k):
        st["yahoo"] += 1
        return st["yahoo_ok"]

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(trade_email, "_send_via_yahoo", yahoo)
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: st["rows"].append(a) or "ref")
    monkeypatch.setattr("time.sleep", lambda s: st["sleeps"].append(s))
    monkeypatch.setattr(trade_email, "_RETRY_SLEEP", 2)
    return st


def _send(kind=KIND, subject="s"):
    return trade_email.send_simple_email(subject, "t", recipients=HOLDER, kind=kind)


def test_the_order_email_is_retried_once_after_a_pause(te):
    te["script"] = [503, 200]
    assert _send() is True
    assert len(te["posts"]) == 2 and te["sleeps"] == [2]
    assert len(te["rows"]) == 1 and te["rows"][0][3] == "sent"          # ONE row per call


def test_every_other_kind_gets_one_attempt(te):
    te["script"] = [503, 200]
    assert _send(kind="system_alert") is False
    assert len(te["posts"]) == 1 and te["sleeps"] == []


@pytest.mark.parametrize("step", [400, 403, 422])
def test_a_resend_4xx_is_not_retried(te, step):
    te["script"] = [step, 200]
    assert _send() is False and len(te["posts"]) == 1 and te["sleeps"] == []


def test_a_refusal_and_a_missing_sender_are_not_retried(te, monkeypatch):
    monkeypatch.setattr(trade_email, "email_allowed", lambda s: False)
    assert _send() is False and not te["posts"] and te["sleeps"] == [] and te["rows"][-1][3] == "refused"
    monkeypatch.setattr(trade_email, "email_allowed", lambda s: True)
    monkeypatch.delenv("RESEND_API_KEY")
    assert _send() is False and te["sleeps"] == [] and te["rows"][-1][3] == "no-sender"


def test_a_resend_request_that_raises_falls_through_to_yahoo(te, monkeypatch):
    monkeypatch.setenv("YAHOO_USER", "u")
    monkeypatch.setenv("YAHOO_APP_PASSWORD", "p")
    te["script"] = [requests.ConnectionError("reset")]
    te["yahoo_ok"] = True
    assert _send(kind="system_alert") is True and te["yahoo"] == 1


def test_two_timeouts_are_recorded_once_as_failed_ambiguous_with_each_cause(te):
    te["script"] = [requests.ReadTimeout("slow"), requests.ReadTimeout("slow")]
    assert _send() is False
    (row,) = te["rows"]
    assert row[3] == "failed-ambiguous" and row[4].count("Resend outcome unknown: ReadTimeout") == 2
    assert "attempt 1" in row[4] and "attempt 2" in row[4]


def test_the_cause_is_per_thread_and_the_module_global_is_gone(te):
    te["script"] = [403]
    _send()
    assert "Resend API 403" in trade_email.last_send_cause()
    assert not hasattr(trade_email, "_resend_cause")


def test_after_a_total_failure_the_next_call_is_one_attempt_until_it_expires_or_a_send_clears_it(te, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    te["script"] = [503, 503]
    _send()
    assert te["sleeps"] == [2]
    te["script"] = [503, 200]
    _send()
    assert len(te["posts"]) == 3 and te["sleeps"] == [2]                # one attempt, no sleep
    now[0] += trade_email._DOWN_FOR + 1
    te["script"] = [503, 200]
    assert _send() is True and te["sleeps"] == [2, 2]                   # expired: retried, and the send clears it
    te["script"] = [503, 200]
    assert _send() is True and te["sleeps"] == [2, 2, 2]


def test_idempotency_key_only_on_the_retried_kind_and_the_same_across_the_retry(te):
    te["script"] = [503, 200]
    _send()
    k = [h.get("Idempotency-Key") for h in te["posts"]]
    assert k[0] and k[0] == k[1]
    te["posts"].clear()
    _send(kind="system_alert")
    assert "Idempotency-Key" not in te["posts"][0]


# ---- notify.alert_missed_trade: the claim ---------------------------------------------------------------------------

class _Log:
    """missed_trade_log's count and one holder's missed_trade_email claim in memory, with the SQL's own where-clauses."""
    def __init__(self):
        self.occ, self.claimed, self.sent, self.sql, self.no_table, self.n = 0, None, False, [], False, 0
    def __call__(self): return self
    def close(self): pass
    def run(self, sql, **k):
        sql = " ".join(sql.split())
        self.sql.append((sql, k))
        if "missed_trade_email" in sql and self.no_table:
            raise RuntimeError({"C": "42P01", "M": 'relation "missed_trade_email" does not exist'})
        if sql.startswith("insert into missed_trade_log"):
            self.occ += 1
            return [[self.occ]]
        if sql.startswith("insert into missed_trade_email"):
            if self.sent or (self.claimed is not None and not self.stale):
                return []
            self.n += 1
            self.claimed, self.stale = self.n, False
            return [[self.claimed]]
        if "set sent_at = now()" in sql and "claimed_at = :ts" in sql:
            self.sent = self.sent or k["ts"] == self.claimed
            return []
        if "set claimed_at = null" in sql and "claimed_at = :ts" in sql:
            if k["ts"] == self.claimed:
                self.claimed = None
            return []
        raise AssertionError(sql)
    stale = False


@pytest.fixture
def nt(monkeypatch):
    st = {"log": _Log(), "sent": [], "ok": [], "alerts": []}
    monkeypatch.setattr("db_pool.get_db", st["log"])

    def send(subject, text, recipients=None, kind="x", **k):
        st["sent"].append(subject)
        trade_email._tls.cause = "failed: attempt 1: Resend API 503: {}"
        return st["ok"].pop(0) if st["ok"] else True

    monkeypatch.setattr(trade_email, "send_simple_email", send)
    monkeypatch.setattr(notify, "_email_alert", lambda *a, **k: st["alerts"].append((a, k)) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    return st


def _go():
    notify.alert_missed_trade("ZZQX", "BUY", "no IG epic", "", recipients=HOLDER, email=True)


def test_a_failed_email_releases_the_claim_so_the_next_refusal_tries_again(nt):
    nt["ok"] = [False]
    _go()
    assert nt["log"].claimed is None and len(nt["alerts"]) == 1
    _go()
    assert len(nt["sent"]) == 2 and nt["log"].sent is True             # tried again, now sent
    _go()
    assert len(nt["sent"]) == 2                                        # and once sent, never again today


def test_occurrences_stays_a_pure_count_and_no_row_is_deleted(nt):
    nt["ok"] = [False]
    _go(); _go(); _go()
    assert nt["log"].occ == 3
    assert not [q for q, _ in nt["log"].sql if "occurrences -" in q or q.startswith("delete")]


def test_the_system_alert_names_the_cause_and_is_reserved(nt):
    nt["ok"] = [False]
    _go()
    (a, k), = nt["alerts"]
    assert k["reserved"] is True and k["kind"] == "system_alert" and "Resend API 503" in a[1]


def test_a_missing_claim_table_is_logged_and_the_email_still_goes_once(nt, caplog):
    nt["log"].no_table = True
    with caplog.at_level(logging.WARNING):
        _go()
        _go()
    assert len(nt["sent"]) == 1                                        # the second is deduplicated in this process
    assert "missed_trade_email" in caplog.text


def test_a_failed_release_says_so(nt, caplog):
    nt["ok"] = [False]
    orig = nt["log"].run

    def run(sql, **k):
        if "set claimed_at = null" in sql:
            raise RuntimeError("db gone")
        return orig(sql, **k)
    nt["log"].run = run
    with caplog.at_level(logging.ERROR):
        _go()
    assert "claim could not be released" in caplog.text and "db gone" in caplog.text


def test_the_failure_log_line_carries_no_ticker_in_actions(nt, caplog, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    nt["ok"] = [False]
    with caplog.at_level(logging.ERROR):
        _go()
    assert "NOT sent" in caplog.text and "ZZQX" not in caplog.text


def test_a_build_failure_is_not_called_a_risk_cap_miss(nt, caplog, monkeypatch):
    monkeypatch.setattr(notify, "format_order_details", lambda *a: 1 / 0)
    with caplog.at_level(logging.WARNING):
        notify.alert_missed_trade("ZZQX", "BUY", "no IG epic", "", recipients=HOLDER, email=True, order={"a": 1})
    assert "risk-cap miss" not in caplog.text and "ZeroDivisionError" in caplog.text
    assert nt["log"].claimed is None                                   # nothing was sent: the claim is given back


def test_with_the_database_down_the_in_process_claim_is_released(nt, monkeypatch):
    def boom(): raise OSError("db down")
    monkeypatch.setattr("db_pool.get_db", boom)
    nt["ok"] = [False]
    _go()
    assert notify._EMAILED_NO_DB == set()


def test_the_column_is_a_migration_and_nothing_else_adds_it():
    import run_schema
    assert any("email_claimed_at" in sql and "ADD COLUMN IF NOT EXISTS" in sql for _, sql in run_schema.MIGRATIONS)


def test_any_successful_send_clears_the_down_flag(te):
    te["script"] = [503, 503]
    _send()                                             # total failure: flag set
    assert _send(kind="system_alert") is True           # some other email goes
    te["script"] = [503, 200]
    assert _send() is True and te["sleeps"] == [2, 2]   # the order email is retried again


def test_the_cause_of_an_earlier_failure_does_not_outlive_a_send(te):
    te["script"] = [403]
    _send(kind="system_alert")
    assert trade_email.last_send_cause()
    assert _send(kind="system_alert") is True and trade_email.last_send_cause() == ""


def test_a_second_process_cannot_claim_a_day_already_claimed_or_sent_and_cannot_release_anothers_claim(nt):
    log = nt["log"]
    log.run("insert into missed_trade_log x")
    first = notify._claim_missed_email("ZZQX", "BUY", "OTHER", "ua")
    assert first and notify._claim_missed_email("ZZQX", "BUY", "OTHER", "ua") is False       # in flight: taken
    log.claimed = first + 1                                                            # another process took it over
    notify._finish_missed_email("ZZQX", "BUY", "OTHER", "ua", first, sent=False)             # our stale release
    assert log.claimed == first + 1                                                    # theirs is untouched
    notify._finish_missed_email("ZZQX", "BUY", "OTHER", "ua", first + 1, sent=True)
    assert log.sent and notify._claim_missed_email("ZZQX", "BUY", "OTHER", "ua") is False    # sent: never again today


def test_a_crashed_claim_goes_stale_and_the_email_is_not_lost(nt):
    log = nt["log"]
    log.run("insert into missed_trade_log x")
    assert notify._claim_missed_email("ZZQX", "BUY", "OTHER", "ua")
    log.stale = True                                                                   # claimed, then the process died
    assert notify._claim_missed_email("ZZQX", "BUY", "OTHER", "ua")
    q = [q for q, _ in log.sql if "returning claimed_at" in q][0]
    assert f"interval '{notify._MISSED_CLAIM_STALE_MINUTES} minutes'" in q and "missed_trade_email.sent_at is null" in q
    assert "(missed_trade_email.claimed_at is null or missed_trade_email.claimed_at < now() - interval" in q


def test_the_claim_and_the_release_name_the_whole_key_and_the_release_names_its_own_claim(nt):
    log = nt["log"]
    log.run("insert into missed_trade_log x")
    ts = notify._claim_missed_email("ZZQX", "BUY", "OTHER", "ua")
    notify._finish_missed_email("ZZQX", "BUY", "OTHER", "ua", ts, sent=False)
    claim, release = log.sql[1], log.sql[-1]
    assert "on conflict (trade_date, ticker, direction, reason_class, user_id)" in claim[0] and claim[1]["u"] == "ua"
    for part in ("trade_date = current_date", "ticker = :t", "direction = :d", "reason_class = :c", "user_id = :u"):
        assert part in release[0]
    assert release[1]["u"] == "ua" and release[1]["ts"] == ts and "claimed_at = :ts" in release[0]


# ---- review round: alert through alert_system_error, the except branch, no addresses in the log -------------------------

def test_the_failure_alert_goes_through_alert_system_error_reserved_and_names_the_cause(nt, monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: calls.append((a, k)))
    nt["ok"] = [False]
    _go()
    (a, k), = calls
    assert k["reserved"] is True and "Resend API 503" in k["detail"] and "NOT sent" in a[2]
    assert not nt["alerts"]                                             # nothing reached _email_alert directly


def test_a_build_failure_is_handled_like_a_failed_send_alert_claim_and_no_db_mark(nt, monkeypatch):
    monkeypatch.setattr(notify, "format_order_details", lambda *a: 1 / 0)
    notify.alert_missed_trade("ZZQX", "BUY", "no IG epic", "", recipients=HOLDER, email=True, order={"a": 1})
    (a, k), = nt["alerts"]
    assert k["reserved"] is True and "ZeroDivisionError" in a[1] and nt["log"].claimed is None
    assert not nt["sent"]
    def boom(): raise OSError("db down")
    monkeypatch.setattr("db_pool.get_db", boom)
    notify.alert_missed_trade("ZZQY", "BUY", "no IG epic", "", recipients=HOLDER, email=True, order={"a": 1})
    assert notify._EMAILED_NO_DB == set() and len(nt["alerts"]) == 2


def test_the_yahoo_failure_log_has_no_recipient_address_but_email_log_keeps_the_detail(te, monkeypatch, caplog):
    import smtplib
    monkeypatch.setenv("YAHOO_USER", "u")
    monkeypatch.setenv("YAHOO_APP_PASSWORD", "p")
    te["script"] = [403]

    def refuse(*a, **k):
        raise smtplib.SMTPRecipientsRefused({"secret.person@example.invalid": (550, b"no")})
    monkeypatch.setattr(trade_email, "_send_via_yahoo", refuse)
    with caplog.at_level(logging.ERROR):
        assert _send(kind="system_alert") is False
    assert "SMTPRecipientsRefused" in caplog.text and "secret.person" not in caplog.text
    assert "secret.person" in te["rows"][-1][4]                         # the detail is in the email_log cause


def test_the_outer_handler_log_has_no_recipient_address(te, monkeypatch, caplog):
    import smtplib

    def boom(*a, **k):
        raise smtplib.SMTPRecipientsRefused({"secret.person@example.invalid": (550, b"no")})
    monkeypatch.setattr(trade_email, "_attempt", boom)
    with caplog.at_level(logging.ERROR):
        assert _send(kind="system_alert") is False
    assert "SMTPRecipientsRefused" in caplog.text and "secret.person" not in caplog.text
    assert "secret.person" in te["rows"][-1][4]


# ---- a reused Idempotency-Key: Resend answers 4xx (409 for a concurrent or mismatched request) ------------------------

@pytest.mark.parametrize("code", [400, 409])
def test_a_4xx_or_409_on_a_reused_key_stops_the_retry_and_falls_through_to_yahoo(te, monkeypatch, code):
    monkeypatch.setenv("YAHOO_USER", "u")
    monkeypatch.setenv("YAHOO_APP_PASSWORD", "p")
    te["script"] = [code, 200]
    te["yahoo_ok"] = True
    assert _send() is True
    assert len(te["posts"]) == 1 and te["yahoo"] == 1 and te["sleeps"] == []


def test_a_409_with_no_yahoo_stops_after_one_post_and_records_the_cause(te):
    te["script"] = [409, 200]
    assert _send() is False and len(te["posts"]) == 1 and te["sleeps"] == []
    assert "Resend API 409" in te["rows"][-1][4]
