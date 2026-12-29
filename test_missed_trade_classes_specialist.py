"""Test-specialist cases for P-110 (2026-12-13). The reasons come from the real wording functions
(ig_shim.describe_size_skip, _missing_epic_alert), not typed copies, so a reworded reason that falls into another class
fails here. The silent classes (daily digest, no page or email) must stay silent with the new classes in front of them,
and a name-matched IG market off the stored price is still refused and not cached on the order path."""
import pytest

import ig_shim
import notify
from test_order_emails_truthful import AIR_IG, _search

pytestmark = pytest.mark.usefixtures('live_search', "empty_database")


def _skip(ticker, epic, skip=None, err=None, why=None):
    ig_shim.LAST_SIZE_SKIP.pop(epic or "", None)
    ig_shim.LAST_SIZE_ERROR.pop(ticker, None)
    if skip:
        ig_shim.LAST_SIZE_SKIP[epic] = skip
    if err:
        ig_shim.LAST_SIZE_ERROR[ticker] = err
    if why:
        ig_shim._no_epic(ticker, why)
    try:
        return ig_shim.describe_size_skip(ticker, epic)
    finally:
        ig_shim.LAST_SIZE_SKIP.pop(epic or "", None)


@pytest.mark.parametrize("kw,cls", [
    (dict(epic="E", skip=("RISK_CAP", 40.0, 20.0, 0.5)), "RISK_CAP"),
    (dict(epic="E", skip=("ACCOUNT_TOO_SMALL", 300.0, 10.0, 0.5)), "ACCOUNT_TOO_SMALL"),
    (dict(epic="E", skip=("ACCOUNT_TOO_SMALL", 300.0, -5.0)), "ACCOUNT_TOO_SMALL"),
    # A real failing step whose quoted text carries another class's words: the step failure wins over them.
    (dict(epic="E", err="HTTPError: 500 no IG epic; IG API error"), "STEP_FAILED"),
    (dict(epic="E", skip=("ERROR", "TimeoutError: snapshot")), "STEP_FAILED"),
    (dict(epic=None, why="order hold: checking the listing"), "ORDER_HOLD"),
    (dict(epic=None, why="identity check: IG returned markets but none matches the company name Yahoo gives"),
     "WRONG_INSTRUMENT"),
    (dict(epic=None, why="IG's market search returned no market for any search term tried"), "NO_EPIC"),
    (dict(epic="E"), "SIZE_ZERO"),
])
def test_each_size_skip_reason_lands_in_its_own_class(kw, cls):
    reason = _skip("TST.PA", kw.pop("epic"), **kw)
    assert notify._classify_missed_trade(reason)[0] == cls, reason


def test_the_silent_classes_are_still_silent():
    for skip in (("RISK_CAP", 40.0, 20.0, 0.5), ("ACCOUNT_TOO_SMALL", 300.0, 10.0, 0.5)):
        assert notify._classify_missed_trade(_skip("TST.PA", "E", skip=skip))[0] in notify._SILENT_MISSED_TRADE_CLASSES
    assert notify._classify_missed_trade("[working order] IG rejected the pending order: INSUFFICIENT_FUNDS")[0] \
        == "INSUFFICIENT_FUNDS"


def test_the_removed_row_refusal_is_a_missing_epic_not_a_size_problem():
    reason = ig_shim._missing_epic_alert("this ticker's epic X was removed from the cache as the wrong instrument", "Check.")
    assert notify._classify_missed_trade(reason)[0] == "NO_EPIC"


def test_a_name_match_off_the_stored_price_is_refused_and_not_cached(monkeypatch):
    """The order path's name retry (ticker search matched no name) keeps the price gate and caches nothing."""
    off = dict(AIR_IG, bid=100.0, offer=101.0)
    other = dict(AIR_IG, epic="EC.D.OTHER.DAILY.IP", instrumentName="Sanofi")
    asked, alerts, db = _search(monkeypatch, {"AIR.PA": [other], "airbus": [off]}, "Airbus SE", [196.779999])
    assert ig_shim.get_epic("AIR.PA") is None
    assert asked == ["AIR.PA", "airbus"]
    assert "not at the last close" in ig_shim.epic_missing_why("AIR.PA")
    assert not [w for w in db.writes() if w.startswith("insert into epic_lookup")]
    assert alerts, "a wrong-instrument risk on the order path is alerted"


def test_a_cache_miss_with_no_company_name_is_refused_unsearched(monkeypatch):
    # A job, not the website: an earlier test can leave HVF_WEB_TIER=1, and the website fails open without a name.
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    asked, _, db = _search(monkeypatch, {"AIR": [AIR_IG]}, "", [196.779999])
    assert ig_shim.get_epic("AIR.PA") is None
    assert asked == [] and not db.writes()


@pytest.mark.parametrize("extra,expect", [({"trig_date": "2026-12-08", "hvf_signal": "TRIGGERED"},
                                           {"trig_date": "2026-12-08", "setup": "TRIGGERED"}),
                                          ({}, {"trig_date": None, "setup": "READY"})])
def test_the_bridge_hands_the_setup_to_the_order_it_sends(monkeypatch, extra, expect):
    """Interface: place_working_order's own failure emails (IG 4xx, unknown, live-not-recorded) can only say what the
    setup was if the bridge passes it. Placement itself is captured; nothing reaches IG."""
    import config_store
    import order_metrics
    import trading_limits
    from test_order_emails_truthful import PROFILE, SGO_SIG
    monkeypatch.setattr(config_store, "monitor_enabled", lambda s: True)
    monkeypatch.setattr(config_store, "trade_allowed", lambda **k: (True, ""))
    monkeypatch.setattr(config_store, "cfg_num", lambda k, d=None: d)
    monkeypatch.setattr(order_metrics, "live_order_metrics", lambda *a, **k: {})
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "Alex")
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **k: None)
    monkeypatch.setattr(trading_limits, "user_limits", lambda n: {"min_rvol": 1.7})
    monkeypatch.setattr(ig_shim, "size_working_order", lambda *a, **k: {
        "size": 1.0, "epic": "EC.D.SGO.DAILY.IP", "entry": 7518.0, "stop": 7277.4, "target": 9771.0, "ig_units": True})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: True)
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.com"])
    sent = []
    monkeypatch.setattr(ig_shim, "place_working_order", lambda **k: sent.append(k) or None)
    ig_shim.place_hvf_order_from_sig(dict(SGO_SIG, **extra), PROFILE, "WEB_BRIDGE", 1.0)
    assert len(sent) == 1, "the bridge did not reach placement, so this test proves nothing"
    # and what sizing said of the units, and the epic it looked up (P-368: the bindings refusal email names it)
    assert sent[0]["setup"] == {**expect, "ig_units": True, "ig_scale": None, "epic": "EC.D.SGO.DAILY.IP"}
