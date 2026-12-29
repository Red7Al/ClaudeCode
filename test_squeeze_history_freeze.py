"""P-418 freeze: once a squeeze_history row has a triggered_date the daily upsert keeps what the trigger was judged on,
and a reading in the opposite direction changes nothing on the row.

The real upsert statement is run, against the real table and unique-index DDL, in an in-memory SQLite database
(now/greatest/least supplied; no Postgres, no network). The readings come from the live tables, read 2026-12-29, each
pair on the same timeframe, h3_date and l3_date:
  COHR   squeeze_history 91811 (BEARISH, triggered 10-02, STOPPED) / hvf_triggers 46745 (BULLISH, 10-02)
  FIE.DE squeeze_history 2768  (BEARISH, triggered 07-09, STOPPED) / hvf_triggers 3251  (BEARISH, levels moved)"""
import datetime as dt
import logging
import sqlite3

import pytest

import squeeze_history

PIVOTS = {"ticker": "COHR", "market": "S&P 500", "timeframe": "daily-240", "h3_date": "2026-09-21",
          "l3_date": "2026-09-28"}
STORED = dict(PIVOTS, hvf_type="BEARISH", entry_level=275.790009, stop_level=333.525705, target_level=85.324997,
              quality=38.0, risk_reward=3.3, first_seen="2026-10-01", last_seen="2026-10-01", first_signal="READY",
              ready_date="2026-09-28")
OPPOSITE = dict(PIVOTS, hvf_type="BULLISH", entry_level=332.859985, stop_level=275.238429, target_level=523.324997,
                quality=51.0, risk_reward=3.31, first_seen="2026-09-30", last_seen="2026-10-02",
                first_signal="TRIGGERED", ready_date="2026-09-27")

FIE = {"ticker": "FIE.DE", "market": "DAX", "timeframe": "daily-240", "h3_date": "2026-06-26",
       "l3_date": "2026-06-30", "hvf_type": "BEARISH"}
FIE_STORED = dict(FIE, entry_level=41.186727, stop_level=42.528491, target_level=34.999052, quality=45.0,
                  risk_reward=4.61, first_seen="2026-07-14", last_seen="2026-07-14", first_signal="TRIGGERED",
                  ready_date="2026-07-14")
FIE_MOVED = dict(FIE, entry_level=42.599998, stop_level=43.987802, target_level=36.200001, quality=23.0,
                 risk_reward=4.61, first_seen="2026-07-09", last_seen="2026-07-15", first_signal="TRIGGERED",
                 ready_date="2026-06-30")
JUDGED = ("hvf_type", "entry_level", "stop_level", "target_level", "quality", "risk_reward")


class _Db:
    def __init__(self, reject_batches=False):
        self.reject_batches = reject_batches
        self.c = sqlite3.connect(":memory:")
        self.c.create_function("now", 0, lambda: dt.datetime(2026, 12, 29).isoformat())
        self.c.create_function("greatest", 2, max)
        self.c.create_function("least", 2, min)
        for ddl in (squeeze_history._DDL[0], squeeze_history._DDL[2]):
            self.c.execute(ddl.replace("bigserial", "integer").replace("default now()", "default current_timestamp"))

    def run(self, sql, **params):
        if self.reject_batches and "ticker0" in params:
            raise RuntimeError("batch refused")
        return self.c.execute(sql, params).fetchall()

    def rows(self):
        cur = self.c.execute("select * from squeeze_history order by id")
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]


def _triggered(db, stored, on, outcome="STOPPED"):
    squeeze_history.store(db, [stored], update_existing=True)
    db.c.execute("update squeeze_history set triggered_date=?, outcome=?, refreshed_at='2026-10-22' "
                 "where ticker=?", (on, outcome, stored["ticker"]))


def _judged(row):
    return {c: row[c] for c in JUDGED}


@pytest.fixture(autouse=True)
def private_log(monkeypatch):
    """CI sets GITHUB_ACTIONS=true, where a ticker is logged as <instrument>. The cases that read a ticker from the
    log run as outside Actions; the masking case sets the variable itself."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture(params=[False, True], ids=["batch", "row by row"])
def db(request):
    """Every case runs through both write paths."""
    return _Db(reject_batches=request.param)


def test_same_direction_after_the_trigger_keeps_the_judged_columns(db):
    _triggered(db, FIE_STORED, "2026-07-09")
    assert squeeze_history.store(db, [FIE_MOVED], update_existing=True) == 1
    (row,) = db.rows()
    assert _judged(row) == _judged(FIE_STORED)
    assert (row["last_seen"], row["first_seen"]) == ("2026-07-15", "2026-07-09"), "seen dates still move"
    assert row["ready_date"] == "2026-07-14", "a stored ready date is not moved earlier"
    assert row["refreshed_at"] != "2026-10-22"
    assert (row["triggered_date"], row["outcome"]) == ("2026-07-09", "STOPPED")


def test_opposite_direction_after_the_trigger_changes_nothing_and_is_logged(db, caplog):
    _triggered(db, STORED, "2026-10-02")
    before = db.rows()
    with caplog.at_level(logging.WARNING, logger="squeeze_history"):
        assert squeeze_history.store(db, [OPPOSITE], update_existing=True) == 0
    assert db.rows() == before
    (line,) = [m for m in caplog.messages if "opposite direction" in m]
    assert line.startswith("squeeze history: 1 triggered row(s) left unchanged") and line.endswith("COHR")


def test_the_public_log_names_no_instrument(db, caplog, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _triggered(db, STORED, "2026-10-02")
    with caplog.at_level(logging.WARNING, logger="squeeze_history"):
        squeeze_history.store(db, [OPPOSITE], update_existing=True)
    (line,) = [m for m in caplog.messages if "opposite direction" in m]
    assert line.endswith("<instrument>") and not any("COHR" in m for m in caplog.messages)


def test_only_the_opposite_row_of_a_mixed_batch_is_reported(db, caplog):
    _triggered(db, STORED, "2026-10-02")
    _triggered(db, FIE_STORED, "2026-07-09")
    with caplog.at_level(logging.WARNING, logger="squeeze_history"):
        assert squeeze_history.store(db, [OPPOSITE, FIE_MOVED], update_existing=True) == 1
    (line,) = [m for m in caplog.messages if "opposite direction" in m]
    assert ": 1 triggered" in line and line.endswith("COHR")


def test_a_flip_before_the_trigger_still_applies(db):
    squeeze_history.store(db, [STORED], update_existing=True)
    assert squeeze_history.store(db, [OPPOSITE], update_existing=True) == 1
    (row,) = db.rows()
    assert _judged(row) == _judged(OPPOSITE)
    assert (row["ready_date"], row["first_seen"]) == ("2026-09-27", "2026-09-30")


def test_an_empty_ready_date_still_fills_after_the_trigger(db):
    _triggered(db, dict(FIE_STORED, ready_date=None), "2026-07-09")
    squeeze_history.store(db, [FIE_MOVED], update_existing=True)
    (row,) = db.rows()
    assert row["ready_date"] == "2026-06-30" and _judged(row) == _judged(FIE_STORED)


def test_new_pivots_on_the_same_ticker_are_a_new_row(db):
    _triggered(db, STORED, "2026-10-02")
    new = dict(OPPOSITE, h3_date="2026-10-13", l3_date="2026-10-26")
    assert squeeze_history.store(db, [new], update_existing=True) == 1
    first, second = db.rows()
    assert _judged(first) == _judged(STORED)
    assert _judged(second) == _judged(OPPOSITE) and second["triggered_date"] is None
