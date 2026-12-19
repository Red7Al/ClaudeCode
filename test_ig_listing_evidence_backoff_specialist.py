"""Test specialist additions for P-212 items 8 and 9 (run_ig_listing_evidence: pending() back-off, _alert_refusal).
Nothing real is read: IG, the database and the email sender are replaced. Each case was added because a mutant of the
P-212 code survived the author's tests (boundary, latest-row choice, empty-string last_error, fixed subject, exact
body, a failing email send)."""
from datetime import datetime, timedelta, timezone

import pytest

import ig_shim
from test_ig_listing_evidence import EPIC, PATH, _main_with, _Refusal, _wire

UTC = timezone.utc
NOW = datetime(2026, 12, 20, 1, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _not_the_website(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


def _job():
    import run_ig_listing_evidence
    return run_ig_listing_evidence


def _queue(monkeypatch, rows, cached=(), lately=()):
    """pending() over tickers N1..N3 (FTSE 100) with evidence rows (ticker, epic, attempted_at, outcome, last_error)."""
    job = _job()
    import run_hvf_report
    monkeypatch.setattr(run_hvf_report, "UNIVERSE", {"FTSE 100": ["N1", "N2", "N3"]})
    monkeypatch.setattr(job, "_db_run", lambda sql, **k: list(cached) if "epic_lookup" in sql else rows)
    monkeypatch.setattr(job, "_refused_lately", lambda: set(lately))
    monkeypatch.setattr(job, "_now", lambda: NOW)
    return [t for t, _, _ in job.pending()]


def test_exactly_30_days_is_due_again_and_one_second_less_is_not(monkeypatch):
    """'less than BACKOFF_DAYS ago is left out': at exactly 30 days the ticker is queued again."""
    since = NOW - timedelta(days=30)
    rows = [("N1", "", since, "not_found", None), ("N2", "", since + timedelta(seconds=1), "not_found", None)]
    assert _queue(monkeypatch, rows) == ["N3", "N1"]


@pytest.mark.parametrize("empty", [None, ""])
def test_an_empty_last_error_counts_as_completed_whether_null_or_empty_string(monkeypatch, empty):
    assert _queue(monkeypatch, [("N1", "", NOW - timedelta(days=2), "refused", empty)]) == ["N2", "N3"]


def test_the_latest_row_of_a_ticker_with_no_stored_code_decides(monkeypatch):
    """A found row (code X) two days ago and a not_found search one day ago -> backs off; the reverse -> queued.
    Rows come newest-last for one ticker and newest-first for the other, so neither 'first seen' nor 'last seen' passes."""
    d = lambda n: NOW - timedelta(days=n)
    rows = [("N1", "X1", d(2), "found", None), ("N1", "", d(1), "not_found", None),
            ("N2", "", d(1), "not_found", None), ("N2", "X2", d(2), "found", None)]
    assert _queue(monkeypatch, rows) == ["N3"]
    rows = [("N2", "X2", d(1), "found", None), ("N2", "", d(2), "not_found", None),
            ("N1", "", d(1), "not_found", None), ("N1", "X1", d(2), "found", None)]
    assert _queue(monkeypatch, rows) == ["N3", "N2"]


def test_a_stored_code_ticker_is_judged_on_its_own_pair_only(monkeypatch):
    """N1 has the stored code S1: its search row ('' not_found, yesterday) is not its evidence, so it is not backed off;
    its own pair was listed 5 days ago."""
    d = lambda n: NOW - timedelta(days=n)
    rows = [("N1", "", d(1), "not_found", None), ("N1", "S1", d(5), "listed", None)]
    got = _queue(monkeypatch, rows, cached=[("N1", "S1")])
    assert "N1" in got


def test_a_not_found_row_whose_later_attempt_errored_is_retried(monkeypatch):
    """save() keeps outcome not_found and sets only attempted_at and last_error on an error: retried tonight."""
    rows = [("N1", "", NOW - timedelta(hours=20), "not_found", "ReadTimeout")]
    assert "N1" in _queue(monkeypatch, rows)


def _capture(monkeypatch):
    import notify
    sent = []
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: sent.append((a, k)))
    return sent


def test_the_email_from_a_real_ig_refusal_names_no_ticker_epic_or_name_and_has_a_fixed_text(monkeypatch):
    """Drive the real collect() with IG's 403 on PRU.L's market call, then the real _alert_refusal."""
    _wire(monkeypatch, {PATH: _Refusal(403, "error.public-api.exceeded-api-key-allowance")})
    job = _job()
    _, stop = job.collect("PRU.L", EPIC, "FTSE 100")
    sent = _capture(monkeypatch)
    job._alert_refusal(stop)
    (session, component, summary, detail), kwargs = sent[0]
    assert (session, component, summary) == ("IG Listing Evidence", "IG data refusal",
                                             "IG refused a data call mid-run; the run stopped")
    assert detail.split("\n")[0].endswith(" HTTP 403 error.public-api.exceeded-api-key-allowance")  # type, status, code
    assert not detail.startswith(job.REFUSED_PREFIX), "the body starts with the cause, not the log prefix"
    for secret in ("PRU", "KA.D", "Prudential", "/markets", "1180"):
        assert secret not in session + component + summary + detail


def test_a_real_login_pause_stop_is_not_an_ig_data_refusal(monkeypatch):
    block = {"since": "2026-12-01 00:40 UTC", "reason": "error.security.invalid-details", "last_try": 1, "status": 401}
    _wire(monkeypatch, {PATH: ig_shim.IGLoginBlocked(block)})
    _, stop = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert not stop.startswith(_job().REFUSED_PREFIX)


def _real_notify(monkeypatch, store, mails, send=None):
    import config_store
    import notify
    import trade_email
    monkeypatch.setenv("RESEND_API_KEY", "k")
    monkeypatch.setattr(trade_email, "email_allowed", lambda s: True)
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: "ref")
    monkeypatch.setattr(trade_email, "send_simple_email", send or (lambda **k: mails.append(k) or True))
    monkeypatch.setattr(config_store, "get_value", lambda key, default="": store.get(key, default))
    monkeypatch.setattr(config_store, "set_value", lambda key, v, updated_by="": store.__setitem__(key, v) or True)
    monkeypatch.setattr(notify, "slack_enabled", lambda *a, **k: False)


def test_two_different_refusals_on_one_utc_day_send_one_email(monkeypatch):
    """The subject is fixed, so a 403 then a 429 the same day is one email (notify._email_alert's day count)."""
    store, mails = {}, []
    _real_notify(monkeypatch, store, mails)
    _job()._alert_refusal("IG refused: HTTPError HTTP 403 error.public-api.exceeded-api-key-allowance")
    _job()._alert_refusal("IG refused: HTTPError HTTP 429 ")
    assert len(mails) == 1 and mails[0]["subject"].startswith("System alert: IG data refusal - ")


def test_a_failing_email_send_does_not_change_the_job_result(monkeypatch, capsys):
    """The sender raising inside notify: the job still fails with code 1 on the refusal and still logs its summary."""
    store, mails = {}, []

    def broken(**k):
        raise ConnectionError("smtp down")
    _real_notify(monkeypatch, store, mails, send=broken)
    job = _job()
    code, text = _main_with(monkeypatch, capsys, collect=lambda t, e, m: (
        job._row(t, "", "error", why="x", last_error="x"), "IG refused: HTTPError HTTP 403 x"))
    assert code == 1 and "Recorded 1 of 5" in text and "Stopped: IG refused: HTTPError HTTP 403 x" in text


def test_an_alert_that_raises_is_reported_by_type_and_fails_the_job(monkeypatch, capsys):
    """If the alert itself raised, run()'s guard names the failure (type, no message) and the job fails."""
    job = _job()
    hidden = "secret" + " detail"         # the traceback prints code lines, so the message is built, not written

    def broken(stop):
        raise RuntimeError(hidden)
    monkeypatch.setattr(job, "_alert_refusal", broken)
    code, text = _main_with(monkeypatch, capsys, collect=lambda t, e, m: (
        job._row(t, "", "error", why="x", last_error="x"), "IG refused: HTTPError HTTP 403 x"))
    assert code == 1 and "IG listing evidence failed: RuntimeError" in text and "secret detail" not in text
    assert text.index("Recorded 1 of 5") < text.index("IG listing evidence failed")
