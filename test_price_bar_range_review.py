"""P-353 bar-range guard, cases added in the independent review (test specialist 2026-12-26).

upsert_bars runs the hourly wick check BEFORE the range guard. The wick check rebuilds a contradicted high as
max(hourly high, open, close), so a close far outside the range becomes the new high and the guard no longer sees it.
"""
from datetime import date

import pytest

import price_audit
import price_store
from test_price_bar_range import BAD, D18, D21, D22, GOOD18, GOOD22, _DB, _frame, _no_schema_no_network  # noqa: F401


@pytest.mark.parametrize("bar, hourly", [
    ((2624.0, 2644.0, 2400.0, 3111.75, 1), (2615.0, 2600.0, 2612.0)),    # III.L's bad close with a phantom low wick
    ((100.0, 107.0, 98.0, 90.0, 1), (101.0, 99.5, 100.0)),               # close below the low, phantom high wick
])
def test_the_wick_check_does_not_turn_a_bad_bar_into_a_written_one(bar, hourly, monkeypatch):
    monkeypatch.setattr(price_store, "_intraday_extremes", lambda s, d: {D21: hourly})
    frame, db = _frame((D21, bar)), _DB()
    assert price_store.valid_rows(frame) == []                           # what the audit says will be stored
    assert price_store.upsert_bars("III.L", frame, "YF", db=db) == 0
    assert db.written() == []


def test_a_valid_bar_with_a_phantom_wick_is_still_corrected_and_written(monkeypatch):
    monkeypatch.setattr(price_store, "_intraday_extremes", lambda s, d: {D21: (535.6, 527.6, 533.4)})
    db = _DB()
    assert price_store.upsert_bars("TSCO.L", _frame((D21, (530.0, 622.5, 527.6, 534.6, 1))), "YF", db=db) == 1
    row = [k for s, k in db.sql if "insert into price_history" in s][0]
    assert (row["h0"], row["c0"]) == (535.6, 534.6)


def test_an_all_refused_frame_opens_no_connection(monkeypatch):
    def no_db():
        raise AssertionError("a connection was opened with nothing to write")
    monkeypatch.setattr(price_store, "get_db", no_db)
    assert price_store.upsert_bars("III.L", _frame((D21, BAD)), "YF") == 0


def test_a_zero_range_bar_with_a_real_close_is_refused():
    # Yahoo, ^STOXX50E 2026-12-24, read 2026-12-26: open, high and low 0, close 6257.19
    assert price_store.upsert_bars("^STOXX50E", _frame((date(2026, 12, 24), (0.0, 0.0, 0.0, 6257.18994140625, 0))),
                                   "YF", db=_DB()) == 0


def test_the_audit_note_is_silent_when_nothing_is_refused(monkeypatch):
    import web_store
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **k: None)
    db = _DB()
    monkeypatch.setattr(price_audit, "get_db", lambda: db)
    monkeypatch.setattr(price_audit, "_universe", lambda: {"III.L": "III.L"})
    monkeypatch.setattr(price_audit, "_ensure_audit_log", lambda d: None)
    monkeypatch.setattr(price_audit, "PER_TICKER_PAUSE_S", 0)
    monkeypatch.setattr(price_store, "prune_older_than", lambda: 0)
    monkeypatch.setattr(price_audit, "audit_ticker", lambda tk, y, w, source, d, last_bar=None: (
        price_store.upsert_bars(tk, _frame((D18, GOOD18), (D22, GOOD22)), source, db=d), 0, None))
    assert "refused" not in price_audit.run("backfill", 30, "YF", use_ig=False)
    assert "refused" not in [k["no"] for s, k in db.sql if "insert into price_audit_log" in s][0]


def test_the_retry_does_not_report_a_refused_bar_as_recovered(monkeypatch):
    import yfinance

    class _T:
        def __init__(self, s):
            pass

        def history(self, **k):
            return _frame((D18, GOOD18), (D21, BAD))
    monkeypatch.setattr(yfinance, "Ticker", _T)
    db = _DB()
    assert price_audit._retry_prev_bar({"III.L": "III.L"}, {"III.L": D21}, D22, "YF", db) == ([], [])
    assert db.written() == [D18]
