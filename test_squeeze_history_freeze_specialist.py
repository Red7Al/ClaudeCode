"""P-418 freeze, test specialist 2026-12-29: cases the developer's file leaves open, and the whole daily refresh over
several days (store, derive the trigger, store again). Rows and the SQLite stand-in come from test_squeeze_history_freeze.
The same cases were also run on a real Postgres (PGlite) through pg8000; CI has no Postgres."""
import datetime as dt
import logging

import pytest

import squeeze_history
from test_squeeze_history_freeze import FIE_MOVED, FIE_STORED, OPPOSITE, STORED, _Db, _judged, _triggered
from test_squeeze_history_freeze import private_log  # noqa: F401 -- autouse: tickers unmasked under CI too


@pytest.fixture(params=[False, True], ids=["batch", "row by row"])
def db(request):
    return _Db(reject_batches=request.param)


def _reported(caplog):
    return [m for m in caplog.messages if "opposite direction" in m]


@pytest.mark.parametrize("outcome", ["OPEN", "TARGET", "NEVER_TRIGGERED", None])
def test_the_freeze_is_decided_by_the_trigger_date_not_the_outcome(db, outcome):
    _triggered(db, STORED, "2026-10-02", outcome)
    _triggered(db, FIE_STORED, "2026-07-09", outcome)
    before = db.rows()
    assert squeeze_history.store(db, [OPPOSITE, FIE_MOVED], update_existing=True) == 1
    after = db.rows()
    assert after[0] == before[0]
    assert _judged(after[1]) == _judged(FIE_STORED)


def test_an_empty_judged_value_is_not_filled_after_the_trigger(db):
    """A later scan's quality or R:R is not what the trigger was judged on."""
    _triggered(db, dict(FIE_STORED, quality=None, risk_reward=None), "2026-07-09")
    squeeze_history.store(db, [FIE_MOVED], update_existing=True)
    (row,) = db.rows()
    assert (row["quality"], row["risk_reward"]) == (None, None)


def test_an_empty_reading_does_not_blank_an_untriggered_row(db):
    squeeze_history.store(db, [STORED], update_existing=True)
    squeeze_history.store(db, [dict(OPPOSITE, stop_level=None, quality=None)], update_existing=True)
    (row,) = db.rows()
    assert (row["stop_level"], row["quality"]) == (STORED["stop_level"], STORED["quality"])
    assert row["hvf_type"] == "BULLISH"


@pytest.mark.parametrize("stored, reading", [("BEARISH", None), (None, "BULLISH")])
def test_an_unknown_direction_is_not_called_opposite(db, caplog, stored, reading):
    _triggered(db, dict(STORED, hvf_type=stored), "2026-10-02")
    with caplog.at_level(logging.WARNING, logger="squeeze_history"):
        assert squeeze_history.store(db, [dict(OPPOSITE, hvf_type=reading)], update_existing=True) == 1
    (row,) = db.rows()
    assert _judged(row) == _judged(dict(STORED, hvf_type=stored)) and row["last_seen"] == "2026-10-02"
    assert not _reported(caplog)


def test_one_ticker_with_two_rows_is_reported_once_for_the_refused_one(db, caplog):
    """One ticker holds a row per lookback window; the other window's success must not hide the refusal."""
    _triggered(db, STORED, "2026-10-02")
    other = dict(OPPOSITE, timeframe="daily-180")
    with caplog.at_level(logging.WARNING, logger="squeeze_history"):
        assert squeeze_history.store(db, [other, OPPOSITE], update_existing=True) == 1
    (line,) = _reported(caplog)
    assert ": 1 triggered row(s)" in line and line.endswith(": COHR")


def test_the_insert_only_backfill_reports_nothing(db, caplog):
    _triggered(db, STORED, "2026-10-02")
    before = db.rows()
    with caplog.at_level(logging.WARNING, logger="squeeze_history"):
        assert squeeze_history.store(db, [OPPOSITE]) == 0
    assert db.rows() == before and not _reported(caplog)


# ---- the daily refresh, day after day -------------------------------------------------------------------------------
def _snapshot(kind, entry, stop):
    card = {"hvf_type": kind, "h3_date": STORED["h3_date"], "l3_date": STORED["l3_date"]}
    return {"generated_utc": "2026-10-06", "records": [{
        "has_signal": True, "ticker": "COHR", "market": "S&P 500", "timeframe": "daily-240", "status": "READY",
        "entry": entry, "stop": stop, "target": 85.324997, "rr": 3.3, "quality": 38.0, "_card": card}]}


def _bars(from_2_october):
    days = [dt.date(2026, 9, 20) + dt.timedelta(days=i) for i in range(20)]
    closes = [300.0 if d < dt.date(2026, 10, 2) else from_2_october for d in days]
    return {"COHR": [(d, c + 1, c - 1, c, 1000.0) for d, c in zip(days, closes)]}


@pytest.fixture
def daily(monkeypatch):
    db = _Db()
    db.close = lambda: None
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: db)
    monkeypatch.setattr(squeeze_history, "ensure_schema", lambda _db: None)

    def apply(_db, updates):        # the batched UPDATE is Postgres-only syntax; same columns, one row at a time
        for i, td, outcome, od, ret, rvol in updates:
            db.c.execute("update squeeze_history set triggered_date=?, outcome=?, outcome_date=?, return_pct=?, "
                         "rvol=coalesce(?, rvol), refreshed_at='refreshed' where id=?",
                         (td and str(td), outcome, od and str(od), ret, rvol, i))
    monkeypatch.setattr(squeeze_history, "_apply_refresh", apply)

    def day(snapshot, bars):
        monkeypatch.setattr(squeeze_history, "_price_bars_by_cutoff", lambda _db, _cutoffs: bars)
        db.c.execute("update squeeze_history set refreshed_at='stale'")
        squeeze_history.refresh_daily(snapshot)
        (row,) = db.rows()
        return row
    return day


def test_days_after_the_trigger_keep_the_deriving_runs_levels(daily):
    row = daily(_snapshot("BEARISH", 275.790009, 333.525705), _bars(300.0))
    assert row["triggered_date"] is None
    # the documented gap: the run that derives the trigger date has just stored its own levels
    row = daily(_snapshot("BEARISH", 280.0, 333.5), _bars(270.0))
    assert (row["triggered_date"], row["entry_level"], row["outcome"]) == ("2026-10-02", 280.0, "OPEN")
    frozen = _judged(row)
    for reading in (_snapshot("BEARISH", 250.0, 300.5), _snapshot("BULLISH", 332.859985, 275.238429)):
        row = daily(reading, _bars(270.0))
        assert _judged(row) == frozen and row["triggered_date"] == "2026-10-02"
        assert row["refreshed_at"] == "refreshed", "an OPEN row must stay confirmed (server._open_trigger_setups, 4 days)"


def test_an_opposite_reading_alone_does_not_confirm_an_open_row(daily):
    """No bars: nothing re-checked the outcome, so refreshed_at must not say it was."""
    daily(_snapshot("BEARISH", 275.790009, 333.525705), _bars(270.0))
    row = daily(_snapshot("BULLISH", 332.859985, 275.238429), {})
    assert (row["outcome"], row["refreshed_at"]) == ("OPEN", "stale")
