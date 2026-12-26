"""A bar whose open or close is outside its low-high is never written, whatever the source (P-353).

Fixtures are Yahoo's daily bars for III.L read 2026-12-26 (auto_adjust=True): 21 Dec closes at 3111.75 on a day whose
high is 2644; 18 and 22 Dec are ordinary bars.
"""
import logging
import math
from datetime import date

import pandas as pd
import pytest

import price_audit
import price_store

D18, D21, D22 = date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)
BAD = (2624.0, 2644.0, 2610.788086, 3111.75, 1052629)          # open, high, low, close, volume
GOOD18 = (2584.0, 2627.394043, 2565.0, 2627.0, 5666273)
GOOD22 = (2644.0, 2665.0, 2631.0, 2647.0, 893488)


def _frame(*bars):
    return pd.DataFrame([b for _d, b in bars], columns=["Open", "High", "Low", "Close", "Volume"],
                        index=pd.to_datetime([d for d, _b in bars]))


class _DB:
    def __init__(self):
        self.sql = []

    def run(self, sql, **k):
        self.sql.append((sql, k))
        return []

    def close(self):
        pass

    def written(self):
        return [v for s, k in self.sql if "insert into price_history" in s
                for name, v in k.items() if name.startswith("d")]


@pytest.fixture(autouse=True)
def _no_schema_no_network(monkeypatch):
    monkeypatch.setattr(price_store, "ensure_schema", lambda db: None)
    monkeypatch.setattr(price_store, "_intraday_extremes", lambda s, d: {})


@pytest.mark.parametrize("source", ["YF", "IG", "YF_AUDIT_20260821"])
def test_the_bad_bar_is_not_written_from_any_source_and_the_good_bars_are(source, caplog, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    db = _DB()
    with caplog.at_level(logging.WARNING, "price_store"):
        n = price_store.upsert_bars("III.L", _frame((D18, GOOD18), (D21, BAD), (D22, GOOD22)), source, db=db)
    assert n == 2 and db.written() == [D18, D22]
    assert [r.getMessage() for r in caplog.records] == [
        f"III.L 2026-12-21: bar REFUSED, not written - open or close outside low-high "
        f"(O 2624.0 H 2644.0 L 2610.788086 C 3111.75, source {source})"]


def test_the_public_actions_log_does_not_name_the_instrument(caplog, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with caplog.at_level(logging.WARNING, "price_store"):
        assert price_store.upsert_bars("III.L", _frame((D21, BAD)), "YF", db=_DB()) == 0
    assert "III.L" not in caplog.text and "<instrument> 2026-12-21: bar REFUSED" in caplog.text


@pytest.mark.parametrize("bar", [
    (2624.0, 2644.0, 2610.788086, 2600.0, 1),       # close below the low
    (3111.75, 2644.0, 2610.788086, 2624.0, 1),      # open above the high
    (2600.0, 2644.0, 2610.788086, 2624.0, 1),       # open below the low
])
def test_every_side_of_the_range_is_checked(bar):
    db = _DB()
    assert price_store.upsert_bars("III.L", _frame((D21, bar)), "YF", db=db) == 0
    assert db.sql == []


def test_float_rounding_and_missing_values_are_not_refused():
    high = GOOD18[1]
    one_step = (GOOD18[0], high, GOOD18[2], math.nextafter(high, math.inf), GOOD18[4])
    no_range = (float("nan"), float("nan"), float("nan"), 2647.0, 1)
    db = _DB()
    assert price_store.upsert_bars("III.L", _frame((D18, one_step), (D22, no_range)), "YF", db=db) == 2


def test_no_correction_is_recorded_for_a_bar_that_is_refused(monkeypatch):
    monkeypatch.setattr(price_store, "_verify_wicks", lambda t, y, rows: (rows, [(D21, "low", 2000.0, 2610.8)]))
    db = _DB()
    price_store.upsert_bars("III.L", _frame((D21, BAD), (D22, GOOD22)), "YF", db=db)
    assert not [s for s, _k in db.sql if "price_corrections" in s]


def test_a_refused_bar_does_not_count_as_delivered():
    assert price_audit._newest_closed_bar(_frame((D18, GOOD18), (D21, BAD))) == D18
    multi = _frame((D18, GOOD18), (D21, BAD))
    multi.columns = pd.MultiIndex.from_product([multi.columns, ["III.L"]])
    assert price_audit._newest_closed_bar(multi) == D18


def test_the_audit_does_not_report_a_refused_bar_as_a_correction(monkeypatch):
    import yfinance
    monkeypatch.setattr(yfinance, "download", lambda *a, **k: _frame((D18, GOOD18), (D21, BAD)))
    monkeypatch.setattr(price_store, "get_bars",
                        lambda *a, **k: _frame((D18, GOOD18), (D21, (2624.0, 2644.0, 2610.788086, 2630.0, 1))))
    db = _DB()
    written, discrepancies, drift = price_audit.audit_ticker("III.L", "III.L", 14, "YF", db)
    assert (written, discrepancies, drift) == (1, 0, None)
    assert db.written() == [D18]


def test_the_audit_run_reports_how_many_bars_it_refused(monkeypatch):
    import web_store
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **k: None)
    db = _DB()
    monkeypatch.setattr(price_audit, "get_db", lambda: db)
    monkeypatch.setattr(price_audit, "_universe", lambda: {"III.L": "III.L"})
    monkeypatch.setattr(price_audit, "_ensure_audit_log", lambda d: None)
    monkeypatch.setattr(price_audit, "PER_TICKER_PAUSE_S", 0)
    monkeypatch.setattr(price_store, "prune_older_than", lambda: 0)

    def audit(tk, ysym, window, source, d, last_bar=None):
        return price_store.upsert_bars(tk, _frame((D21, BAD), (D22, GOOD22)), source, db=d), 0, None

    monkeypatch.setattr(price_audit, "audit_ticker", audit)
    summary = price_audit.run("backfill", 30, "YF", use_ig=False)
    note = "refused 1 bar(s) with open or close outside low-high"
    assert note in summary
    assert [k["no"] for s, k in db.sql if "insert into price_audit_log" in s][0].endswith(note)
