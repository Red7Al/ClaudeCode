"""Closing Window history comes from the price bars file, fetched only when something is being judged (owner
2026-10-22: "400 days history every 10 mins should not come from supabase - unless performance is terrible
from flat files"). MEASURED 2026-10-21: 51 of 51 runs had nothing in a closing window."""
import datetime as dt

import closing_bar_capture as cbc
import contextlib
import market_hours
import ig_shim
import pytest
import instrument_metrics
import price_bars

HIST = [((dt.date(2026, 9, 1) + dt.timedelta(days=i)).isoformat(), 2.0, 1.0, 1.5, 100.0) for i in range(40)]


class _Db:
    def run(self, sql, **kw):
        return []

    def close(self):
        pass


def _wire(monkeypatch):
    seen = {"fetch": 0, "bulk": []}

    def fetch(want="shadow"):
        seen["fetch"] += 1
        seen["want"] = want   # owner 2026-10-23 "move this live asap": the file answers ("on"), not shadow
        return True
    monkeypatch.setattr(price_bars, "fetch_when_needed", fetch)
    monkeypatch.setattr(instrument_metrics, "ensure_schema", lambda db: None)
    monkeypatch.setattr(instrument_metrics, "_bars_bulk", lambda ts, end, db, **k: seen["bulk"].append(list(ts)) or {t: HIST for t in ts})
    monkeypatch.setattr(instrument_metrics, "_bars", lambda *a, **k: (_ for _ in ()).throw(AssertionError("one read per ticker")))
    monkeypatch.setattr(cbc, "todays_bar", lambda t: ("2026-10-22", 2.1, 1.1, 2.0, 500.0))
    return seen


def test_one_read_for_every_ticker_through_the_file_reader(monkeypatch):
    seen = _wire(monkeypatch)
    out = cbc.capture(["AAA", "BBB"], as_of=dt.date(2026, 10, 22), dry_run=True, db=_Db())
    assert seen == {"fetch": 1, "want": "on", "bulk": [["AAA", "BBB"]]}
    assert out["attempted"] == 2 and [r["ticker"] for r in out["rows"]] == ["AAA", "BBB"]


def test_a_run_with_nothing_to_judge_fetches_nothing(monkeypatch):
    seen = _wire(monkeypatch)
    cbc.capture([], dry_run=True, db=_Db())
    assert seen == {"fetch": 0, "bulk": []}


def test_the_fetch_does_nothing_outside_github_actions(monkeypatch):
    for k in ("PRICE_BARS_DIR", "RUNNER_TEMP", "GITHUB_ENV", "IONOS_SSH_KEY"):
        monkeypatch.delenv(k, raising=False)
    ran = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: ran.append(a))
    assert price_bars.fetch_when_needed() is False and ran == []


def test_a_successful_fetch_points_this_process_at_the_file(monkeypatch, tmp_path):
    import subprocess
    monkeypatch.delenv("PRICE_BARS_DIR", raising=False)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "env"))
    monkeypatch.setenv("IONOS_SSH_KEY", "k")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **k: calls.append(args) or subprocess.CompletedProcess(args, 0, "fetched", ""))
    assert price_bars.fetch_when_needed("shadow") is True
    assert calls[0][-1] == "shadow" and calls[0][1].endswith("fetch_price_bars.sh")
    import os
    assert os.environ["PRICE_BARS_DIR"] == str(tmp_path / "price_bars") and os.environ["PRICE_BARS"] == "shadow"


def test_a_failed_fetch_leaves_the_database_answering(monkeypatch, tmp_path):
    import subprocess
    monkeypatch.delenv("PRICE_BARS_DIR", raising=False)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "env"))
    monkeypatch.setenv("IONOS_SSH_KEY", "k")
    monkeypatch.setattr(subprocess, "run", lambda args, **k: subprocess.CompletedProcess(args, 1, "", "ssh refused"))
    assert price_bars.fetch_when_needed() is False
    import os
    assert "PRICE_BARS_DIR" not in os.environ


def test_nothing_is_fetched_when_no_instrument_has_todays_bar(monkeypatch):
    """Efficiency review 2026-10-22: the file was fetched and read before asking whether anything had a bar."""
    seen = _wire(monkeypatch)
    monkeypatch.setattr(cbc, "todays_bar", lambda t: None)
    out = cbc.capture(["AAA", "BBB"], as_of=dt.date(2026, 10, 22), dry_run=True, db=_Db())
    assert seen == {"fetch": 0, "bulk": []} and out["attempted"] == 2 and out["skipped"] == 2


def test_only_instruments_with_todays_bar_are_read(monkeypatch):
    seen = _wire(monkeypatch)
    monkeypatch.setattr(cbc, "todays_bar", lambda t: ("2026-10-22", 2.1, 1.1, 2.0, 500.0) if t == "BBB" else None)
    cbc.capture(["AAA", "BBB"], as_of=dt.date(2026, 10, 22), dry_run=True, db=_Db())
    assert seen["bulk"] == [["BBB"]]


# ── P-88: a whole pass that failed exits 1; a paused login and one bad instrument do not ──────────

def _blocked():
    return ig_shim.IGLoginBlocked({"since": "2026-12-17 14:21 UTC", "last_try": 1797517260.0, "status": 403,
                                   "job": "Closing Window", "reason": "HTTP 403"})


@pytest.mark.parametrize("exc, code, key", [
    (_blocked(), 0, "paused"),
    (ig_shim.IGRunnerDenied(1797517260.0), 1, "error"),
    (RuntimeError("database is down"), 1, "error"),
])
def test_the_exit_code_when_the_pass_cannot_start(monkeypatch, capsys, caplog, exc, code, key):
    def failing(user=None):
        raise exc
    monkeypatch.setattr(cbc, "held_today", failing)

    assert cbc.main([]) == code
    out = capsys.readouterr().out
    assert f"'{key}':" in out and str(exc)[:40] in out
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("PASS ")]
    assert line.startswith("PASS PAUSED" if key == "paused" else "PASS FAILED")
    assert "considered 0" in line and "stored 0" in line and str(exc)[:40] in line


def test_a_failure_of_the_capture_pass_itself_fails_the_run(monkeypatch, caplog):
    _wire(monkeypatch)
    monkeypatch.setattr(cbc, "due", lambda tickers, **k: list(tickers))
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("pool full")))

    assert cbc.main(["--tickers", "AAA"]) == 1
    assert "closing capture pass failed: RuntimeError: pool full" in caplog.text
    assert "PASS FAILED" in caplog.text and "attempted 0, stored 0" in caplog.text


def test_one_instrument_failing_leaves_the_run_green(monkeypatch, caplog):
    _wire(monkeypatch)
    monkeypatch.setattr(cbc, "due", lambda tickers, **k: list(tickers))
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db())

    def bar(ticker):
        raise RuntimeError("yahoo 404")
    monkeypatch.setattr(cbc, "todays_bar", bar)

    caplog.set_level("INFO")

    assert cbc.main(["--tickers", "AAA"]) == 0
    assert "closing capture failed for AAA: RuntimeError: yahoo 404" in caplog.text
    assert "PASS COMPLETE: considered 1, due 1, attempted 1, stored 0, skipped 1" in caplog.text


def test_an_empty_answer_for_one_instrument_is_logged(monkeypatch, caplog):
    import yfinance
    monkeypatch.setattr(market_hours, "volume_projection_factor", lambda t: 0.9)
    monkeypatch.setattr(yfinance, "Ticker", lambda s: type("T", (), {"history": lambda self, **k: None})())

    assert cbc.todays_bar("AAA") is None
    assert "AAA: the exchange data source returned no daily bar" in caplog.text


def test_a_database_that_will_not_close_is_logged(monkeypatch, caplog):
    _wire(monkeypatch)

    class _Stuck(_Db):
        def close(self):
            raise OSError("broken pipe")
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Stuck())

    cbc.capture(["AAA"], as_of=dt.date(2026, 10, 22), dry_run=True)
    assert "did not close cleanly: OSError: broken pipe" in caplog.text


def test_a_position_opened_today_with_an_unknown_epic_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(ig_shim, "session_for", lambda user=None: object())
    monkeypatch.setattr(ig_shim, "acting_session", lambda user=None: contextlib.nullcontext())
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [
        {"market": {"epic": "EPIC.A"}, "position": {"createdDateUTC": "2026-12-17T09:00:00"}}])
    monkeypatch.setattr(ig_shim, "tickers_for_epics", lambda epics: {})

    assert cbc.held_today("Alex", on_date="2026-12-17") == []
    assert "1 position(s) opened today have an epic that is not in epic_lookup" in caplog.text


def test_one_instrument_failing_to_store_leaves_the_run_green_and_the_others_stored(monkeypatch, caplog):
    """Test specialist, P-88: the failure is in the STORE loop (the insert), not the bar fetch. One instrument's
    write failing is counted as skipped and logged with its cause; the next instrument is still stored; exit 0."""
    _wire(monkeypatch)
    monkeypatch.setattr(cbc, "due", lambda tickers, **k: list(tickers))
    written = []

    class _Picky(_Db):
        def run(self, sql, **kw):
            if kw.get("t") == "AAA":
                raise RuntimeError("no unique or exclusion constraint")
            written.append(kw.get("t"))
            return []
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Picky())
    caplog.set_level("INFO")

    assert cbc.main(["--tickers", "AAA,BBB"]) == 0
    assert written == ["BBB"]
    assert "closing capture failed for AAA: RuntimeError: no unique or exclusion constraint" in caplog.text
    assert "PASS COMPLETE: considered 2, due 2, attempted 2, stored 1, skipped 1" in caplog.text
