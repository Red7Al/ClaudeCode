"""P-110 (data-quality 2026-12-23): four real Order Bridge refusals for want of an IG epic were classed SIZE_ZERO, so
the email gave stop-distance advice -- an untrue cause (owner 2026-11-06, 2026-11-13).

Ticker, direction, time and search term are the Order Bridge job logs' own, e.g. "No IG market found for ticker:
LICI.NS (tried ['LICI.NS'])" then "Missed trade LICI.NS BUY SIZE_ZERO". The logs carry no price levels, so none are
used: the refusal is get_epic's, worded by describe_size_skip and classed by notify, all real. IG, Yahoo and the
epic table are replaced."""
import pytest

import ig_shim
import notify

pytestmark = pytest.mark.usefixtures('live_search', "empty_database")

REFUSALS = [("BERGEPAINT.NS", "SELL"),   # 2026-11-20 10:03 UTC
            ("SGO.PA", "BUY"),           # 2026-12-07 20:01 UTC
            ("LICI.NS", "BUY"),          # 2026-12-07 20:02 UTC
            ("600030.SS", "SELL")]       # 2026-12-11 (the term 600030.SS: logged 2026-12-18)


@pytest.mark.parametrize("ticker,direction", REFUSALS)
def test_a_real_no_epic_refusal_is_classed_no_epic(monkeypatch, ticker, direction):
    asked = []

    def get(path, params=None, version=None):
        asked.append(params["searchTerm"])
        return {"markets": []}

    monkeypatch.setattr(ig_shim.session, "get", get)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Any Company")    # never compared: IG returns nothing
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ([], None))
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: None)

    epic = ig_shim.get_epic(ticker)
    reason = ig_shim.describe_size_skip(ticker, epic)

    assert epic is None and asked == [ticker]
    assert "no IG epic was found" in reason and "returned no market" in reason
    cls, advice = notify._classify_missed_trade(reason)
    assert cls == "NO_EPIC", f"{ticker} {direction}: {cls} for {reason}"
    assert "not a stop distance or account size problem" in advice
    assert "Review the stop distance" not in advice
