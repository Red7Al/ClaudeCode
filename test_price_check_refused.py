"""P-300: a refused IG price read is "could not check" and fails the price check, naming the cause.

MEASURED, Data Quality Audit run 50912170199 (2026-12-21): all 23 IG price reads were refused with HTTP 403
exceeded-account-historical-data-allowance, each was written as a NO_IG_DATA row, and the run logged "225 tickers,
0 could not be checked". The lines below are copied from that run's log."""

import logging
import re

import pandas as pd
import pytest
import requests

import ig_shim
import run_data_quality_audit as dqa
import web_store

pytestmark = pytest.mark.usefixtures("empty_database")

# (the refusal line ig_shim logged, the verdict line the audit logged for the same ticker)
LOG = [
    ("2026-12-21 22:15:51,274 [WARNING] IG GET /prices/KA.D.JUP.DAILY.IP refused: HTTP 403 "
     "errorCode=error.public-api.exceeded-account-historical-data-allowance",
     "2026-12-21 22:15:51,275 [INFO]   JUP.L    NO_IG_DATA         close_dev=None% wicks=0+0"),
    ("2026-12-21 22:15:52,131 [WARNING] IG GET /prices/KA.D.KNOSLN.DAILY.IP refused: HTTP 403 "
     "errorCode=error.public-api.exceeded-account-historical-data-allowance",
     "2026-12-21 22:15:52,133 [INFO]   KNOS.L   NO_IG_DATA         close_dev=None% wicks=0+0"),
    ("2026-12-21 22:15:53,119 [WARNING] IG GET /prices/KA.D.KLR.DAILY.IP refused: HTTP 403 "
     "errorCode=error.public-api.exceeded-account-historical-data-allowance",
     "2026-12-21 22:15:53,121 [INFO]   KLR.L    NO_IG_DATA         close_dev=None% wicks=0+0"),
]
NO_EPIC_LINE = "2026-12-21 22:16:02,644 [INFO]   GROW.L   NO_EPIC            close_dev=None% wicks=0+0"
ALLOWANCE = "error.public-api.exceeded-account-historical-data-allowance"


def _ticker(verdict_line):
    return re.search(r"\]\s+(\S+)\s+NO_", verdict_line).group(1)


def _refusals():
    """ticker -> (epic, status, errorCode), read out of the real lines."""
    out = {}
    for refused, verdict in LOG:
        epic, status, code = re.search(r"/prices/(\S+) refused: HTTP (\d+) errorCode=(\S+)", refused).groups()
        out[_ticker(verdict)] = (epic, int(status), code)
    return out


def _http_error(epic, status, body):
    resp = requests.Response()
    resp.status_code = status
    resp._content = body.encode()
    resp.url = f"https://api.ig.com/gateway/deal/prices/{epic}?resolution=DAY&max=30&pageSize=30"
    return requests.HTTPError(f"{status} Client Error: Forbidden for url: {resp.url}", response=resp)


def _run(monkeypatch, batch, epics, get):
    """main() on `batch`. Returns (the SystemExit text or None, saved rows, Batch Activity texts)."""
    saved, batches = [], []
    monkeypatch.setattr(dqa.sys, "argv", ["run_data_quality_audit.py"] + batch)
    monkeypatch.setattr(ig_shim, "login_for_job", lambda job: None)
    monkeypatch.setattr(ig_shim.session, "get", get)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: epics.get(t))
    monkeypatch.setattr(ig_shim, "epic_missing_why", lambda t: "not listed")
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "")
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: type("D", (), {
        "run": lambda s, q, **k: [], "close": lambda s: None})())
    monkeypatch.setattr(dqa, "_identity_sweep_all_cached", lambda: [])
    monkeypatch.setattr(dqa, "_pin_sweep", lambda: [])
    monkeypatch.setattr(dqa, "_save", saved.extend)
    monkeypatch.setattr(dqa, "_post_slack", lambda *a: None)
    monkeypatch.setattr(dqa, "_absurd_outcomes", lambda *a, **k: [])
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **k: batches.append(a[1]))
    try:
        dqa.main()
    except SystemExit as e:
        return str(e), saved, batches
    return None, saved, batches


def _refuse_all(monkeypatch, caplog):
    refusals = _refusals()

    def get(path, **k):
        epic, status, code = next(v for v in refusals.values() if path == f"/prices/{v[0]}")
        raise _http_error(epic, status, '{"errorCode":"%s"}' % code)

    batch = list(refusals) + [_ticker(NO_EPIC_LINE)]
    with caplog.at_level(logging.INFO):
        return _run(monkeypatch, batch, {t: v[0] for t, v in refusals.items()}, get)


def test_refused_price_reads_are_could_not_check_and_fail_the_run(monkeypatch, caplog):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    exit_text, saved, batches = _refuse_all(monkeypatch, caplog)
    cause = f"HTTP 403 errorCode={ALLOWANCE}"
    assert exit_text == f"price check FAILED: 3 of 4 tickers not checked, IG price read failed ({cause})"
    assert [r["verdict"] for r in saved] == ["NO_EPIC"]        # no row says a refused read was a check
    assert "1 tickers, 3 could not be checked" in caplog.text
    assert f"JUP.L: could not check — IG price read failed: {cause}" in caplog.text
    assert "could not check 3: JUP.L, KNOS.L, KLR.L" in batches[0] and exit_text in batches[0]


def test_in_actions_the_price_check_names_no_instrument(monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    exit_text, _, batches = _refuse_all(monkeypatch, caplog)
    ours = [r.getMessage() for r in caplog.records if r.name == dqa.log.name]
    text = "\n".join(ours + [exit_text])
    assert not [n for n in ("JUP", "KNOS", "KLR", "GROW", "KA.D.") if n in text], text
    assert "could not check — IG price read failed: HTTP 403" in text
    assert "could not check 3: JUP.L, KNOS.L, KLR.L" in batches[0]     # the private admin row still names them


@pytest.mark.parametrize("body,cause", [
    ('{"errorCode":"error.price-history.io-error"}', "HTTP 403 errorCode=error.price-history.io-error"),
    ("<html>blocked</html>", "HTTP 403 with an unreadable body (JSONDecodeError)"),
], ids=["another-ig-code", "not-json"])
def test_any_refused_read_names_its_own_cause(monkeypatch, body, cause):
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: (_ for _ in ()).throw(
        _http_error("KA.D.JUP.DAILY.IP", 403, body)))
    df, remaining = ig_shim.get_prices_df("KA.D.JUP.DAILY.IP", count=30)
    assert df.empty and remaining is None and df.attrs["failed"] == cause


def test_a_read_that_never_got_an_answer_fails_the_check_too(monkeypatch, caplog):
    def get(path, **k):
        raise requests.ConnectionError("connection to KA.D.JUP.DAILY.IP timed out")
    exit_text, saved, _ = _run(monkeypatch, ["JUP.L"], {"JUP.L": "KA.D.JUP.DAILY.IP"}, get)
    assert exit_text == "price check FAILED: 1 of 1 tickers not checked, IG price read failed (ConnectionError)" and saved == []


def test_ig_answering_with_no_candles_is_still_no_ig_data_and_passes(monkeypatch):
    exit_text, saved, _ = _run(monkeypatch, ["JUP.L"], {"JUP.L": "KA.D.JUP.DAILY.IP"},
                               lambda path, **k: {"prices": [], "metadata": {}})
    assert exit_text is None and [r["verdict"] for r in saved] == ["NO_IG_DATA"]


def test_a_failed_price_check_does_not_replace_a_failed_sweep(monkeypatch):
    def sweep_fails():
        raise dqa.IdentitySweepFailed("canary IGG.L came out OK", [])

    def get(path, **k):
        monkeypatch.setattr(dqa, "_identity_sweep_all_cached", sweep_fails)   # set after _run's own stand-in
        raise _http_error("KA.D.JUP.DAILY.IP", 403, '{"errorCode":"%s"}' % ALLOWANCE)

    exit_text, _, batches = _run(monkeypatch, ["JUP.L"], {"JUP.L": "KA.D.JUP.DAILY.IP"}, get)
    for part in ("identity sweep FAILED: canary IGG.L came out OK", "price check FAILED: 1 of 1 tickers not checked"):
        assert part in exit_text and part in batches[0]


class _Yahoo:
    """yfinance.Ticker that fails for the tickers named, and otherwise returns the one candle IG returned."""

    broken = ()

    def __init__(self, ticker):
        self.ticker = ticker

    def history(self, **k):
        if self.ticker in self.broken:
            raise ValueError("yahoo answered garbage")
        return pd.DataFrame({"Open": [100.0], "High": [100.0], "Low": [100.0], "Close": [100.0]},
                            index=pd.DatetimeIndex(["2026-12-21"], tz="Europe/London"))


_CANDLE = {"snapshotTime": "2026/12/21 00:00:00", "lastTradedVolume": 1,
           **{k: {"bid": 100.0, "ask": 100.0} for k in ("openPrice", "highPrice", "lowPrice", "closePrice")}}


def test_a_mixed_batch_keeps_the_checked_rows_and_counts_only_failed_ig_reads(monkeypatch, caplog):
    """One read works, two IG reads fail for different reasons, one ticker fails at Yahoo."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # in Actions the line hides the instrument
    monkeypatch.setattr("yfinance.Ticker", type("Y", (_Yahoo,), {"broken": ("GROW.L",)}))

    def get(path, **k):
        if path.endswith("KNOS"):
            raise requests.ConnectionError("timed out")
        if path.endswith("KLR"):
            raise _http_error("KLR", 403, '{"errorCode":"%s"}' % ALLOWANCE)
        return {"prices": [_CANDLE], "metadata": {"allowance": {"remainingAllowance": 9000}}}

    batch = ["JUP.L", "KNOS.L", "KLR.L", "GROW.L"]
    with caplog.at_level(logging.INFO):
        exit_text, saved, _ = _run(monkeypatch, batch, {t: t[:-2] for t in batch}, get)
    assert exit_text == ("price check FAILED: 2 of 4 tickers not checked, IG price read failed "
                         f"(ConnectionError; HTTP 403 errorCode={ALLOWANCE})")
    assert [(r["ticker"], r["verdict"]) for r in saved] == [("JUP.L", "OK")]
    assert f"Price check {exit_text[len('price check '):]}" in caplog.text
    assert "GROW.L: could not check — ValueError: yahoo answered garbage" in caplog.text


def test_a_failure_that_is_not_an_ig_price_read_does_not_fail_the_price_check(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker", type("Y", (_Yahoo,), {"broken": ("JUP.L",)}))
    exit_text, saved, batches = _run(monkeypatch, ["JUP.L"], {"JUP.L": "JUP"},
                                     lambda path, **k: {"prices": [_CANDLE], "metadata": {}})
    assert exit_text is None and saved == [] and "could not check 1: JUP.L" in batches[0]
