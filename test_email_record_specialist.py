"""P-160 release 1 -- test specialist cases (2026-12-17, rule 12). The emails the design says are NEVER counted or capped
still go when every alert place is used, when the database is down and when the recorder itself fails; a failing
sender step is real (Resend's HTTP answer, Yahoo's SMTP login, the database connect), not a mocked outcome; no address,
subject, instrument or deal id reaches a public (GitHub Actions) log line on any path. Mutants: mutants/email_record.py."""
import datetime as dt
import json
import logging
import smtplib
import types

import pytest

import log_mask
import notify
import run_cron_watch as cw
import trade_email
from test_ig_login_pause import ig  # noqa: F401
from test_email_record import HOLDER, _REAL_STORE, _fill, _job, _subjects, cron, mail  # noqa: F401

TICKER = "ZZQX"
DEAL = "DIAAAAAAAAAA1"
LEAKS = (TICKER, DEAL, HOLDER, "Zzqx plc")


def _missed_trade_db(monkeypatch, up=True):
    """missed_trade_log: the first occurrence today (up), or a connect that fails (down)."""
    import db_pool
    if up:
        db = types.SimpleNamespace(run=lambda *a, **k: [[1]], close=lambda: None)
        monkeypatch.setattr(db_pool, "get_db", lambda *a, **k: db)
    else:
        def down(*a, **k):
            raise ConnectionError("Supabase unreachable")
        monkeypatch.setattr(db_pool, "get_db", down)


def _to_holder(w):
    return [p for p in w["sent"] if p.get("to") == [HOLDER]]


def _all_places_used(w):
    _fill(w, 6)
    for i in range(4):
        assert notify._email_alert(f"reserved {i}", "b", reserved=True) is True
    assert notify._email_alert("one more reserved", "b", reserved=True) is False     # the day's 10 are gone


def _public(caplog):
    """What a public Actions log would show: every record, through the mask db_pool installs there."""
    return "\n".join(log_mask.mask(r.getMessage()) for r in caplog.records)


# ---- order-not-placed: never counted, never capped, never blocked by the record --------------------------------------

def test_order_not_placed_goes_when_all_ten_alert_places_are_used(mail, email_rows, monkeypatch):
    _missed_trade_db(monkeypatch)
    _all_places_used(mail)
    notify.alert_missed_trade(TICKER, "BUY", "no IG epic", recipients=[HOLDER], email=True)
    assert len(_to_holder(mail)) == 1
    assert (email_rows[-1]["kind"], email_rows[-1]["outcome"]) == ("order_not_placed", "sent")


def test_order_not_placed_goes_with_the_database_down_after_the_one_outage_email(mail, email_rows, monkeypatch, caplog):
    mail["db_up"] = False
    assert notify._email_alert("outage alert", "b") is True             # this process's one outage-time email
    assert notify._email_alert("second outage alert", "b", reserved=True) is False
    _missed_trade_db(monkeypatch, up=False)                              # the dedupe upsert fails for real
    monkeypatch.setattr(trade_email, "_store_email_log", _REAL_STORE)    # and so does the email_log row
    with caplog.at_level(logging.WARNING):
        notify.alert_missed_trade(TICKER, "BUY", "no IG epic", recipients=[HOLDER], email=True)
    assert len(_to_holder(mail)) == 1
    assert "email_log row not written" in caplog.text and "Supabase unreachable" in caplog.text


@pytest.mark.parametrize("where", ["store", "recipient_class"])
def test_order_not_placed_goes_once_when_the_recorder_raises(mail, monkeypatch, where):
    def boom(*a, **k):
        raise RuntimeError("recorder broken")
    if where == "store":
        monkeypatch.setattr(trade_email, "_store_email_log", boom)
    else:
        monkeypatch.setattr(trade_email, "_recipient_class", boom)
    _missed_trade_db(monkeypatch)
    notify.alert_missed_trade(TICKER, "BUY", "no IG epic", recipients=[HOLDER], email=True)
    assert len(_to_holder(mail)) == 1, "sent exactly once: a recorder fault must not turn a sent email into a retry"
    assert trade_email.send_simple_email("s", "t", recipients=[HOLDER], kind="order_not_placed") is True


def test_a_failed_order_not_placed_line_hides_the_instrument_in_actions(mail, monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _missed_trade_db(monkeypatch)
    mail["status"] = 500
    with caplog.at_level(logging.ERROR):
        notify.alert_missed_trade(TICKER, "BUY", "no IG epic", recipients=[HOLDER], email=True)
    (line,) = [r.getMessage() for r in caplog.records if "order-not-placed email NOT sent" in r.getMessage()]
    assert TICKER not in line and "<instrument> BUY" in line


# ---- the other never-capped emails ----------------------------------------------------------------------------------

def test_a_trade_confirmation_goes_when_all_places_are_used_and_the_database_is_down(mail, email_rows, monkeypatch):
    monkeypatch.setenv("HVF_WEB_TIER", "1")         # the website's levels-only confirmation: no numpy, no charts
    _all_places_used(mail)
    mail["db_up"] = False
    assert trade_email.send_trade_email(TICKER, "BUY", {}, {"level": 7, "deal_id": DEAL}, recipients=[HOLDER]) is True
    assert len(_to_holder(mail)) == 1 and (email_rows[-1]["kind"], email_rows[-1]["outcome"]) == ("trade", "sent")


def test_live_order_data_quality_email_goes_when_all_places_are_used(mail, email_rows, monkeypatch):
    import run_data_quality_audit as dq
    _all_places_used(mail)
    monkeypatch.setattr(dq, "_live_tickers", lambda: {TICKER})
    assert dq._email_findings([{"ticker": TICKER, "verdict": "IDENTITY_MISMATCH", "detail": "name differs"}]) is True
    assert (email_rows[-1]["kind"], email_rows[-1]["outcome"]) == ("data_quality", "sent")


def test_account_request_password_and_scanner_report_kinds_go_when_all_places_are_used(mail, email_rows):
    _all_places_used(mail)
    for kind in ("account_request", "password_changed", "reset_code", "scanner_report"):
        assert trade_email.send_simple_email(f"s {kind}", "t", recipients=[HOLDER], kind=kind) is True
    assert [r["outcome"] for r in email_rows[-4:]] == ["sent"] * 4


# ---- the sender's real failing steps ---------------------------------------------------------------------------------

def test_resend_refused_then_yahoo_login_refused_records_both_causes(mail, email_rows, monkeypatch):
    mail["status"] = 403
    monkeypatch.setenv("YAHOO_USER", "u@example.invalid")
    monkeypatch.setenv("YAHOO_APP_PASSWORD", "abcd efgh ijkl mnop")

    class _Smtp:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def ehlo(self):
            pass

        def login(self, u, p):
            raise smtplib.SMTPAuthenticationError(535, b"invalid credentials")

    monkeypatch.setattr(trade_email.smtplib, "SMTP_SSL", _Smtp)
    assert trade_email.send_simple_email("s", "t", kind="bounce") is False
    (row,) = email_rows
    assert row["outcome"] == "failed"
    assert "Resend API 403" in row["cause"] and "SMTPAuthenticationError" in row["cause"]


def test_a_cause_from_an_earlier_send_is_not_carried_into_the_next(mail, email_rows, monkeypatch):
    mail["status"] = 403
    assert trade_email.send_simple_email("first", "t") is False

    def down(*a, **k):
        raise ConnectionError("no route")
    monkeypatch.setattr(trade_email.requests, "post", down)
    assert trade_email.send_simple_email("second", "t") is False
    assert "403" not in email_rows[-1]["cause"] and "no route" in email_rows[-1]["cause"]


def test_a_mixed_or_differently_cased_list_is_classed_right(monkeypatch):
    monkeypatch.setattr(trade_email, "_owner_list", lambda: ["Owner@Example.invalid"])
    assert trade_email._recipient_class("x", [" owner@example.INVALID"]) == "owner list"
    assert trade_email._recipient_class("x", ["owner@example.invalid", HOLDER]) == "account holder"
    assert trade_email._recipient_class("scanner_report", ["owner@example.invalid"]) == "user"


def test_the_row_writer_closes_its_connection_when_the_insert_fails(monkeypatch):
    import db_pool
    closed = []

    def run(sql, **k):
        raise RuntimeError('relation "email_log" does not exist')
    db = types.SimpleNamespace(run=run, close=lambda: closed.append(1))
    monkeypatch.setattr(db_pool, "get_db", lambda **k: db)
    monkeypatch.setenv("HVF_WEB_TIER", "1")
    with pytest.raises(RuntimeError):
        _REAL_STORE({"ref": "r", "kind": "k", "job": "j", "rcpt_class": "c", "outcome": "o", "subject": "s",
                     "cause": ""})
    assert closed == [1]


# ---- the IG pause start, through its real caller --------------------------------------------------------------------

def test_an_allowance_pause_start_goes_when_all_ten_places_are_used(ig, monkeypatch):
    """Through the real IGSession login and _block_after_refusal: the day's 10 are used, the pause start still goes."""
    import test_ig_login_allowance as a
    ig["store"][f"alert_emails:{dt.datetime.now(dt.timezone.utc):%Y-%m-%d}"] = json.dumps(
        {"sent": [f"alert_emails/{i:012x}" for i in range(10)]})
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(notify, "_ALERTED_NO_DB", set())
    a._answers(ig, monkeypatch, 403, a.KEY_CODE)
    assert a._login(a._job()) == "refused"
    assert [e["subject"] for e in ig["emails"]] == [f"IG refused the login ({a.KEY_CODE}) - IG logins paused"]


# ---- Cron Watch: a job failing again the same day ------------------------------------------------------------------

def test_a_job_failing_again_the_same_day_is_held_not_lost_and_goes_the_next_day(mail, cron, monkeypatch):
    cron["jobs"] = [_job("Morning Chain", "failure")]
    cw.check()
    cron["jobs"] = [_job("Morning Chain", "success")]
    cw.check()
    cron["jobs"] = [_job("Morning Chain", "failure")]
    cw.check()                                            # same subject as this morning's: withheld as a duplicate
    assert _subjects(mail) == ["⚠ Scheduled jobs FAILING: Morning Chain",
                               "✅ Scheduled jobs RECOVERED: Morning Chain"]
    assert cron["state"]["statuses"]["Morning Chain"] == "success", "not recorded as told: tried again next run"
    tomorrow = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)

    class _Tomorrow(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return tomorrow
    monkeypatch.setattr(notify, "datetime", _Tomorrow)
    cw.check()
    assert _subjects(mail)[-1] == "⚠ Scheduled jobs FAILING: Morning Chain"
    assert cron["state"]["statuses"]["Morning Chain"] == "failure"


# ---- public logs: no address, subject, instrument or deal id on any _email_alert path --------------------------------

SUBJ = f"System alert: Order Bridge - {TICKER} {DEAL} for {HOLDER}"
BODY = f"positions still lists {TICKER} (deal {DEAL}) Instrument: Zzqx plc; holder {HOLDER}"


@pytest.mark.parametrize("path", ["sent", "duplicate", "capped", "no-sender", "refused", "db-down-sent",
                                  "db-down-withheld", "send-failed"])
def test_no_alert_path_puts_private_words_in_the_public_log(mail, monkeypatch, caplog, path):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_WORKFLOW", "Order Bridge")
    if path == "duplicate":
        assert notify._email_alert(SUBJ, BODY) is True
    elif path == "capped":
        _fill(mail, 6)
    elif path == "no-sender":
        monkeypatch.delenv("RESEND_API_KEY")
    elif path == "refused":
        monkeypatch.setattr(trade_email, "email_allowed", lambda subject: False)
    elif path.startswith("db-down"):
        mail["db_up"] = False
        if path == "db-down-withheld":
            assert notify._email_alert("first outage", "b") is True
    elif path == "send-failed":
        mail["status"] = 500
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        for who in (None, [HOLDER]):
            notify._email_alert(SUBJ + (" (holder)" if who else ""), BODY, recipients=who, kind="system_alert")
    public = _public(caplog)
    assert not [w for w in LEAKS if w in public], public


# ---- survivors of the first mutation pass ----------------------------------------------------------------------------

def test_a_blank_yahoo_password_is_a_failed_send_not_a_sent_one(mail, email_rows, monkeypatch):
    mail["status"] = 403
    monkeypatch.setenv("YAHOO_USER", "u@example.invalid")
    monkeypatch.setenv("YAHOO_APP_PASSWORD", "    ")          # set, but blank once its spaces are stripped
    assert trade_email.send_simple_email("s", "t") is False
    assert email_rows[-1]["outcome"] == "failed" and "Yahoo SMTP did not send it" in email_rows[-1]["cause"]


def test_an_uncounted_pause_entry_takes_no_place_from_the_ten(mail):
    import ig_shim
    _fill(mail, 6)
    ig_shim._pause_email("IG logins paused", "t", "HTTP 403", once_a_day=True, counted=False)
    for i in range(4):
        assert notify._email_alert(f"reserved {i}", "b", reserved=True) is True, i
    assert notify._email_alert("eleventh", "b", reserved=True) is False


def test_a_reserved_system_alert_goes_after_six_ordinary(mail):
    _fill(mail, 6)
    notify.alert_system_error("s", "Trading state audit", "2 findings", "d", reserved=True)
    notify.alert_system_error("s", "Other", "ordinary", "d")
    assert _subjects(mail)[6:] == ["System alert: Trading state audit - 2 findings"]


_REAL_NOTIFY_SEND = notify._send


def test_a_channel_alert_is_recorded_as_one(mail, email_rows):
    _REAL_NOTIFY_SEND("alerts", [{"type": "section", "text": {"type": "mrkdwn", "text": "*Slip*\nJob: x"}}])
    assert email_rows and email_rows[-1]["kind"] == "channel_alert"


def test_a_never_seen_job_whose_failure_email_did_not_go_is_new_again_next_run(mail, cron):
    cron["jobs"] = [_job("Brand New Job", "failure")]
    mail["status"] = 500
    cw.check()
    assert "Brand New Job" not in cron["state"]["statuses"]
    mail["status"] = 200
    cw.check()
    assert _subjects(mail) == ["⚠ Scheduled jobs FAILING: Brand New Job"]


def test_a_stale_snapshot_through_check_is_reserved(mail, monkeypatch):
    import check_snapshot_publication as chk
    now = dt.datetime.now(dt.timezone.utc)
    monkeypatch.setattr(chk, "local_generated", lambda path=None: now)
    monkeypatch.setattr(chk, "remote_generated", lambda: (now - dt.timedelta(days=30), {"record_count": 1}))
    monkeypatch.setattr(chk, "_was_stale", lambda: False)
    monkeypatch.setattr(chk, "_remember", lambda *a, **k: None)
    monkeypatch.setattr(notify, "alert_system_error", lambda **k: None)
    _fill(mail, 6)
    chk.check()
    assert _subjects(mail)[6:] == ["Scanner snapshot backup is 30 days stale"]


# ---- re-review of 97550ea (2026-12-17) ---------------------------------------------------------------------------------

def test_every_column_the_insert_writes_is_declared_by_the_table_ddl():
    """A column the insert names but the create table does not declare fails every email_log write (caught, logged,
    never raised -- so nothing else would notice). Read from the module's own SQL, not a copy."""
    import inspect
    import re
    ddl = trade_email._EMAIL_LOG_DDL[0]
    declared = {c.strip().split()[0] for c in ddl[ddl.index("(") + 1:ddl.rindex(")")].split(",")}
    insert = re.search(r"insert into email_log \(([^)]*)\)", inspect.getsource(_REAL_STORE)).group(1)
    written = {c.strip() for c in insert.split(",")}
    assert written <= declared, written - declared
    assert "body" in written


def test_a_withheld_alert_in_actions_logs_its_ref_and_kind_and_the_row_holds_what_ops_need(mail, email_rows, caplog,
                                                                                           monkeypatch):
    """The public line has no subject or body, so the row its ref names must: subject, cause and the body."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _fill(mail, 6)
    with caplog.at_level(logging.WARNING):
        assert notify._email_alert(SUBJ, BODY, kind="system_alert") is False
    row = email_rows[-1]
    assert (row["outcome"], row["subject"], row["body"]) == ("capped", SUBJ, BODY) and row["cause"]
    assert f"(kind=system_alert ref={row['ref']})" in caplog.text
    assert not [w for w in LEAKS + ("System alert",) if w in caplog.text], caplog.text
