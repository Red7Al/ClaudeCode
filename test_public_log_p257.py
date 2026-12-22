"""P-257 and the narrow leak set (owner 2026-12-22, "A": no public job log names an instrument).

Each test runs the REAL function that writes the line, once as a GitHub Actions run and once outside it. Message shapes
were read from run logs on 2026-12-22. Instruments are public members of the scanned universe; every price, frame and
failure is CONSTRUCTED; the epics are constructed in IG's form (not read from IG).
"""

import logging
import sys
import types

import pandas as pd
import pytest

import ig_shim
import log_mask
import price_action
import run_data_quality_audit as dqa
import run_hvf_report
import trade_email
import web_store

TICKER = "RR.L"


@pytest.fixture(params=[True, False], ids=["actions", "elsewhere"])
def actions(request, monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "true" if request.param else "")
    caplog.set_level(logging.INFO)
    return request.param


def said(caplog, words, actions, ticker=TICKER):
    """The lines holding `words`: each names the instrument outside Actions and never inside."""
    lines = [r.getMessage() for r in caplog.records if words in r.getMessage()]
    assert lines, (words, caplog.text)
    for line in lines:
        assert (ticker in line) is not actions, line
        assert ("<instrument>" in line) is actions, line
    return lines


def test_the_phantom_wick_line(actions, caplog):
    frame = pd.DataFrame({"Open": [10.0] * 30, "High": [11.0] * 29 + [40.0], "Low": [9.0] * 30, "Close": [10.0] * 30})

    out = price_action._sanitise_ohlc(frame, TICKER)

    assert out["High"].iloc[-1] == 10.0                       # the data change is the same in both places
    said(caplog, "OHLC sanitise", actions)


@pytest.mark.parametrize("closes, structure, expected", [
    # 40 weekly closes: well below the 26-week-ago price with higher highs and lows lately, and the mirror of it.
    ([200.0] * 30 + [100 + 2 * i for i in range(10)], "said up", "DOWNTREND"),
    ([50.0] * 30 + [200 - 2 * i for i in range(10)], "said down", "UPTREND"),
])
def test_the_trend_reclassified_lines(actions, caplog, closes, structure, expected):
    weekly = pd.DataFrame({"Open": closes, "High": [c + 1 for c in closes], "Low": [c - 1 for c in closes],
                           "Close": closes})

    result = price_action._trend_from_weekly(weekly, TICKER)

    assert result["signal"] == expected
    said(caplog, structure, actions)


def _scan(monkeypatch, found):
    """get_hvf_signal_mtf with the detector replaced by one CONSTRUCTED weekly result; no network, no database."""
    import hvf_clean
    bars = pd.DataFrame({k: [100.0] * 40 for k in ("Open", "High", "Low", "Close", "Volume")})
    monkeypatch.setattr(price_action, "_get_daily", lambda ticker, days=220: bars.iloc[:0])
    fake = types.SimpleNamespace(Ticker=lambda t: types.SimpleNamespace(history=lambda **kw: bars))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    monkeypatch.setattr(hvf_clean, "detect_hvf",
                        lambda t, frame, trend, weekly=False: dict(found) if weekly else {"hvf_type": None})
    rows = []
    db = types.SimpleNamespace(run=lambda sql, **kw: rows.append(kw), close=lambda: None)
    monkeypatch.setattr("db_pool.get_db", lambda: db)
    price_action.get_hvf_signal_mtf(TICKER, trend_hint={"signal": "UPTREND"})
    return rows


def test_the_stale_trigger_line_and_the_private_row(actions, caplog, monkeypatch):
    rows = _scan(monkeypatch, {"hvf_type": "BULLISH", "hvf_signal": "TRIGGERED", "h3_level": 100.0, "target": 120.0,
                               "current_price": 130.0})

    said(caplog, "HVF stale-TRIGGERED dropped", actions)
    assert [r["t"] for r in rows] == [TICKER]


def test_the_invariant_violation_line_says_where_the_instrument_is(actions, caplog, monkeypatch):
    monkeypatch.setattr(price_action, "check_hvf_invariants", lambda r: ["risk_reward 99 outside sane range"])

    rows = _scan(monkeypatch, {"hvf_type": "BULLISH", "hvf_signal": "READY", "h3_level": 100.0})

    line = said(caplog, "HVF invariant violation", actions)[0]
    assert "hvf_suppressed_log" in line and "risk_reward 99" in line
    assert [r["t"] for r in rows] == [TICKER]                  # ... and it really is there


def test_the_tradeable_and_developing_lines(actions, caplog, monkeypatch):
    row = {"ticker": TICKER, "hvf_type": "BULLISH", "hvf_signal": "READY", "pattern_quality": 70, "risk_reward": 4,
           "hvf_timeframe": "weekly"}

    class Done(Exception):
        pass

    def stop(*a, **k):
        raise Done

    monkeypatch.setattr(run_hvf_report, "scan_universe", lambda: {"FTSE 100": [row]})
    monkeypatch.setattr(run_hvf_report, "categorise", lambda results: ([row], [row]))
    monkeypatch.setitem(sys.modules, "hvf_recorder", types.SimpleNamespace(record_triggers=lambda *a: None))
    monkeypatch.setattr(run_hvf_report, "build_slack_blocks", stop)      # the two lines are written just before this

    with pytest.raises(Done):
        run_hvf_report.main()

    said(caplog, "TRADEABLE:", actions)
    said(caplog, "DEVELOPING:", actions)


@pytest.mark.parametrize("status", [404, 500])
def test_the_yahoo_name_lines(actions, caplog, monkeypatch, status):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(ig_shim, "_YNAME_CACHE", {})
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})

    def boom(ticker):
        error = OSError(f"Client Error for url: https://query2.finance.yahoo.com/v10/quoteSummary/{ticker}")
        error.response = types.SimpleNamespace(status_code=status, text="Quote not found")
        raise error

    debug = types.SimpleNamespace(hide_exceptions=True)
    monkeypatch.setitem(sys.modules, "yfinance",
                        types.SimpleNamespace(Ticker=boom, config=types.SimpleNamespace(debug=debug)))

    assert ig_shim._yahoo_name(TICKER) == ""

    line = [r.getMessage() for r in caplog.records if "Yahoo name lookup" in r.getMessage()][0]
    assert (TICKER in line) is not actions, line               # the error's own URL included
    assert ("outside GitHub Actions" in line) is actions, line
    assert str(status) in line


def test_the_epic_cached_line(actions, caplog, monkeypatch):
    db = types.SimpleNamespace(run=lambda sql, **kw: [[kw["v_ticker"]]], close=lambda: None)
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)

    assert ig_shim.cache_epic(TICKER, "KA.D.RR.DAILY.IP", "Rolls-Royce", "SHARES") is True

    line = said(caplog, "Epic cached", actions)[0]
    assert ("KA.D.RR.DAILY.IP" in line) is not actions and "epic_lookup" in line


def test_the_could_not_check_line_and_the_private_batch_row(actions, caplog, monkeypatch):
    batches = []

    def audit(ticker):
        raise OSError(f"no answer for {ticker}")

    monkeypatch.setattr(dqa.sys, "argv", ["run_data_quality_audit.py", TICKER])
    monkeypatch.setattr(ig_shim, "login_for_job", lambda job: None)
    monkeypatch.setattr(dqa, "_audit_ticker", audit)
    monkeypatch.setattr(dqa, "_identity_sweep_all_cached", lambda: [])
    monkeypatch.setattr(dqa, "_pin_sweep", lambda: [])
    monkeypatch.setattr(dqa, "_save", lambda rows: None)
    monkeypatch.setattr(dqa, "_absurd_outcomes", lambda *a, **k: [])
    monkeypatch.setattr(dqa, "_email_findings", lambda rows: None)
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **k: batches.append(a))

    dqa.main()

    line = said(caplog, "could not check —", actions)[0]
    assert "OSError" in line and ("Batch Activity" in line) is actions
    assert f"could not check 1: {TICKER}" in batches[0][1]     # where the line says the name is


def test_the_trade_email_failure_line(actions, caplog, monkeypatch):
    recorded = []
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: recorded.append(a))
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)

    def broken(*a, **k):
        raise RuntimeError("no case")

    monkeypatch.setattr(trade_email, "_investment_case", broken)

    assert trade_email.send_trade_email(TICKER, "BUY", {}, {"level": 1}, recipients=["a@b.invalid"]) is False

    line = said(caplog, "Trade email failed", actions)[0]
    assert "RuntimeError" in line and "email_log" in line
    assert TICKER in recorded[0][1]                            # the private row's subject names it


# ---- the shared mask ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("epic", [
    "KA.D.ZZZ.DAILY.IP", "UC.D.ZZZUS.CASH.IP", "CS.D.ZZZUSD.TODAY.IP", "KA.D.ZZZ.Month3.IP", "AB.D.ZZZ.sep.IP",
    "XX.D.ZZZ.IP",
])
@pytest.mark.parametrize("shape", [
    "Epic cache hit: somebody → {}",
    "IG GET /prices/{}/DAY/30 refused: HTTP 403 errorCode=error.public-api.exceeded-account-historical-data-allowance",
    "IG price fetch failed for {}: 403 Client Error: Forbidden for url: https://api.ig.com/gateway/deal/prices/{}",
])
def test_an_ig_epic_is_masked_wherever_it_appears(epic, shape):
    out = log_mask.mask("2026-12-22 03:40:01,000 [WARNING] " + shape.replace("{}", epic))

    assert epic not in out and "<epic>" in out and "ZZZ" not in out
    assert "403" in out or "cache hit" in out                  # the cause survives: this is not a trade line


@pytest.mark.parametrize("line", [
    "fetched https://api.ig.com/gateway/deal/session", "version 1.2.IP of the plan", "U.S.A. data.IP",
    "Scanning FTSE 100 (100 tickers)...",
])
def test_what_is_not_an_epic_is_left_alone(line):
    assert log_mask.mask_line(line) == line
