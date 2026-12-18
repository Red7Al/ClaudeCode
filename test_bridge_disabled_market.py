"""P-117 step (b): a market on the admin deny-list (`markets_disabled`) is never ordered by the Order Bridge.

Live value stated by the caller 2026-12-11: 'Crypto,FX,Government Bonds,Commodities'. The previous value
(owner 2026-12-08) had no 'Commodities'; that value is used below as the old behaviour, under which a
commodity DOES reach the IG placement call -- so the blocked tests cannot pass vacuously.

The real path is kept: order_bridge.run_bridge -> _candidates -> (report trigger: server.report_order_sigs ->
_report_pick -> _sig_from_pick; READY: run_bridge's own sig) -> ig_shim.place_hvf_order_from_sig ->
config_store.trade_allowed -> get_disabled_markets. Stubbed: the config read (config_store.get_value), the IG
placement call (ig_shim.place_working_order) and the steps between the market gate and that call that read the
database or IG (metrics, limits, sizing). conftest.py refuses any database or network call that is left.

Fixtures: rows copied verbatim from hvf_web/snapshot.json, generated_utc 2026-12-08T19:29:06.015280+00:00.
That snapshot has no Commodities row with status READY, so READY_ZC is ZC=F's real row with status and
current_price changed (labelled DERIVED) so that it passes _candidates' 1.5%-of-entry pre-filter.
"""

import datetime
import logging

import pytest

import config_store
import ig_shim
import order_metrics
import trading_limits
from hvf_web import order_bridge, server

LIVE_DENY = "Crypto,FX,Government Bonds,Commodities"   # P-117, live value per caller 2026-12-11 (UNVERIFIED here)
OLD_DENY = "Crypto,FX,Government Bonds"                # owner 2026-12-08, before Commodities was added

# --- real snapshot rows (2026-12-08T19:29:06Z) ---
ZS_TRIG = {"ticker": "ZS=F", "market": "Commodities", "location": "US", "status": "TRIGGERED", "has_signal": True,
           "direction": "BULL", "entry": 1222.0, "stop": 1175.644, "target": 1522.0, "quality": 31, "rr": 6.47,
           "timeframe": "weekly", "current_price": 1264.75}
HWDN_TRIG = {"ticker": "HWDN.L", "market": "FTSE 100", "location": "UK", "status": "TRIGGERED", "has_signal": True,
             "direction": "BULL", "entry": 783.948477, "stop": 737.473495, "target": 924.439236, "quality": 16,
             "rr": 3.02, "timeframe": "daily-240", "current_price": 785.0}
ICG_READY = {"ticker": "ICG.L", "market": "FTSE 100", "location": "UK", "status": "READY", "has_signal": True,
             "direction": "BULL", "entry": 1816.714333, "stop": 1736.247006, "target": 2118.526129, "quality": 29,
             "rr": 3.75, "timeframe": "daily-240", "current_price": 1792.0}
ZC_REAL = {"ticker": "ZC=F", "market": "Commodities", "location": "US", "status": "DEVELOPING", "has_signal": True,
           "direction": "BEAR", "entry": 430.25, "stop": 468.936, "target": 327.125, "quality": 21, "rr": 2.67,
           "timeframe": "weekly", "current_price": 454.0}
READY_ZC = dict(ZC_REAL, status="READY", current_price=432.0)   # DERIVED: see module docstring

TRIG_DATE = "2026-12-08"
TODAY = datetime.date(2026, 12, 8)


def _pick(rec):
    """The report setup for a real row: its own levels; measures are irrelevant (check_limits is stubbed)."""
    return {"trig_date": TRIG_DATE, "direction": rec["direction"], "timeframe": rec["timeframe"],
            "entry": rec["entry"], "stop": rec["stop"], "target": rec["target"], "rr": rec["rr"],
            "quality": rec["quality"], "rvol": None, "volume_score": None, "above_vwap": None,
            "atr_expanding": None, "outcome": "OPEN"}


def _wire(monkeypatch, records, triggers, deny):
    """Everything outside the market gate stubbed; returns the list of IG placement calls."""
    import scanner_snapshot_store
    cfg = {"markets_disabled": deny, "bridge_min_quality": "10"}
    monkeypatch.setattr(config_store, "get_value", lambda key, default="", **k: cfg.get(key, default))
    monkeypatch.setattr(scanner_snapshot_store, "load_snapshot",
                        lambda path: {"generated_utc": "2026-12-08T19:29:06.015280+00:00", "records": records})
    monkeypatch.setattr(server, "_open_trigger_setups", lambda snap: {t: [{}] for t in triggers})
    monkeypatch.setattr(server, "_report_setup",
                        lambda name, tk, setups, mcap, limits=None: _pick(next(r for r in records if r["ticker"] == tk)))
    monkeypatch.setattr(server, "_mcap_map", lambda: {})
    monkeypatch.setattr(server, "_utc_today", lambda: TODAY)
    monkeypatch.setattr(server, "_summary_section", lambda name, snap=None: {})
    monkeypatch.setattr(server._wu, "get_settings", lambda name: {"trade_filters": {}, "markets_off": []})
    monkeypatch.setattr(server, "_live_vwap_atr", lambda snap: {})
    monkeypatch.setattr("run_session.get_user_profile", lambda: {"name": "Owner", "user_id": "u1"})
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda profile: "Alex")
    monkeypatch.setattr(trading_limits, "user_limits", lambda name: {"min_quality": 0})
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **k: None)
    monkeypatch.setattr(order_metrics, "live_order_metrics", lambda *a, **k: {})
    monkeypatch.setattr(order_bridge, "_already_working", lambda: set())
    monkeypatch.setattr(order_bridge, "_ordered_triggers", lambda sigs, owner=None: set())
    unaccounted = []
    monkeypatch.setattr(order_bridge, "_alert_unaccounted", lambda u, s: unaccounted.append(dict(u)) or [])
    monkeypatch.setattr(ig_shim, "run_let_winners_run", lambda: None)
    monkeypatch.setattr(ig_shim, "size_working_order",
                        lambda tk, d, e, s, t, p, m: {"size": 1.0, "epic": "TEST.EPIC." + tk, "entry": e, "stop": s,
                                                      "target": t, "min_size": 0.5, "reason": None})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: True)
    monkeypatch.setattr(ig_shim, "_lwr_cfg", lambda user: (False,))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda profile: [])
    placed = []
    # The IG network call. updated=True keeps the success notification/email (not under test) from running.
    monkeypatch.setattr(ig_shim, "place_working_order",
                        lambda **kw: placed.append(kw["ticker"]) or {"updated": True, "level": kw["entry_level"]})
    return placed, unaccounted


def _gate_lines(caplog, ticker):
    return [r.getMessage() for r in caplog.records
            if r.name == "ig_shim" and r.getMessage().startswith(f"{ticker}: blocked by trade filters")]


def test_a_commodity_report_trigger_is_refused_by_the_engine_gate(monkeypatch, caplog):
    """Engine gate as the line of defence: the report's own per-user gate is bypassed (as if it failed open),
    so the commodity trigger reaches place_hvf_order_from_sig and must be refused THERE."""
    placed, unaccounted = _wire(monkeypatch, [ZS_TRIG, HWDN_TRIG], ["ZS=F", "HWDN.L"], LIVE_DENY)
    monkeypatch.setattr(server, "_user_trade_allows", lambda name, rec: True)
    caplog.set_level(logging.INFO)
    summary = order_bridge.run_bridge()
    assert "ZS=F" not in placed, "a disabled-market trigger reached the IG placement call"
    assert placed == ["HWDN.L"], "the FTSE 100 control must pass the market gate and reach IG"
    assert summary["attempted"] == 2 and summary["placed"] == 1
    assert _gate_lines(caplog, "ZS=F") == [
        "ZS=F: blocked by trade filters (Config) — market Commodities is disabled (Markets Admin)."]
    assert _gate_lines(caplog, "HWDN.L") == []
    # the bridge now carries the engine's private reason into the unaccounted-trigger email (P-178)
    assert unaccounted == [{"ZS=F": "blocked by trade filters (Config) — market Commodities is disabled (Markets Admin)"}]


def test_a_commodity_report_trigger_never_reaches_the_engine_through_the_real_report_gate(monkeypatch, caplog):
    """Both layers real: server._user_trade_allows reads the same deny-list, so the trigger is not on the report."""
    placed, unaccounted = _wire(monkeypatch, [ZS_TRIG, HWDN_TRIG], ["ZS=F", "HWDN.L"], LIVE_DENY)
    caplog.set_level(logging.INFO)
    summary = order_bridge.run_bridge()
    assert placed == ["HWDN.L"]
    assert summary["attempted"] == 1, "the commodity trigger must not be a bridge candidate at all"
    assert unaccounted == [], "a trigger hidden by the deny-list must not raise an 'unaccounted' email"


def test_a_commodity_ready_setup_is_refused_by_the_engine_gate(monkeypatch, caplog):
    placed, unaccounted = _wire(monkeypatch, [READY_ZC, ICG_READY], [], LIVE_DENY)
    caplog.set_level(logging.INFO)
    summary = order_bridge.run_bridge()
    assert "ZC=F" not in placed, "a disabled-market READY setup reached the IG placement call"
    assert placed == ["ICG.L"], "the FTSE 100 READY control must pass the market gate and reach IG"
    assert summary["attempted"] == 2
    assert _gate_lines(caplog, "ZC=F") == [
        "ZC=F: blocked by trade filters (Config) — market Commodities is disabled (Markets Admin)."]
    assert unaccounted == []


@pytest.mark.parametrize("records,triggers,commodity", [
    ([ZS_TRIG, HWDN_TRIG], ["ZS=F", "HWDN.L"], "ZS=F"),
    ([READY_ZC, ICG_READY], [], "ZC=F"),
], ids=["report-trigger", "ready"])
def test_under_the_old_deny_list_the_same_commodity_reaches_ig(monkeypatch, records, triggers, commodity):
    """Anti-vacuity: with 'Commodities' absent from the deny-list (old behaviour) the identical wiring places the
    commodity, so the refusals above are caused by the deny-list and nothing else."""
    placed, _ = _wire(monkeypatch, records, triggers, OLD_DENY)
    order_bridge.run_bridge()
    assert commodity in placed


# --- Fail-CLOSED market gate (P-118, owner 2026-12-11: new orders must not go in when the gate cannot be read).
# Written as strict-xfail on 2026-12-11 against the fail-open code; they pass now that the gate fails closed.
def test_a_failed_deny_list_read_does_not_allow_a_disabled_market(monkeypatch):
    """Real failing step: the database connection for the config read raises (pool full)."""
    def _refused():
        raise ConnectionError("simulated: Supabase session pool full (15 clients)")
    monkeypatch.setattr("db_pool.get_db", _refused)
    ok, why = config_store.trade_allowed(direction="BULL", market="Commodities", location="US")
    assert ok is False and "Commodities" in why
    assert why.startswith(config_store.GATE_FAIL_CLOSED) and "(ConnectionError)" in why and "pool full" not in why


def test_a_raising_market_gate_does_not_place_a_disabled_market(monkeypatch, caplog):
    placed, _ = _wire(monkeypatch, [READY_ZC], [], LIVE_DENY)
    emailed = []
    import notify
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: emailed.append((a, k)))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.invalid"])

    def _boom(*a, **k):
        raise RuntimeError("simulated: trade filter read raised")
    monkeypatch.setattr(config_store, "trade_allowed", _boom)
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    assert placed == []
    errs = [r for r in caplog.records if r.name == "ig_shim" and r.levelno == logging.ERROR
            and r.getMessage().startswith("<instrument>: order refused, market gate failed closed")]
    assert len(errs) == 1 and "(RuntimeError)" in errs[0].getMessage() and "simulated" not in errs[0].getMessage()
    assert len(emailed) == 1
    (ticker, direction, reason), kw = emailed[0][0][:3], emailed[0][1]
    assert ticker == "ZC=F" and reason.endswith("the trade gate raised RuntimeError")
    assert ig_shim.order_skip_reason("ZC=F") == reason
    assert kw["email"] is True and "capped" not in kw
    assert kw["order"]["ticker"] == "ZC=F" and kw["order"]["entry"] == READY_ZC["entry"]
    assert kw["order"]["stop"] == READY_ZC["stop"] and kw["order"]["target"] == READY_ZC["target"]


def test_an_unreadable_deny_list_refuses_every_order_not_only_commodities(monkeypatch):
    """The same wiring with the strict config read failing: nothing reaches IG, and each refusal is mailed."""
    placed, _ = _wire(monkeypatch, [READY_ZC, ICG_READY], [], OLD_DENY)
    import notify
    mailed = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda t, *a, **k: mailed.append(t))

    def _unreadable(key, default="", strict=False):
        if strict:
            raise config_store.ConfigUnreadable(f"app_config '{key}' unreadable: OperationalError: connection refused")
        return {"bridge_min_quality": "10"}.get(key, default)
    monkeypatch.setattr(config_store, "get_value", _unreadable)
    order_bridge.run_bridge()
    assert placed == [] and sorted(mailed) == ["ICG.L", "ZC=F"]


def test_a_ticker_in_no_market_is_refused_naming_the_ticker(monkeypatch):
    monkeypatch.setattr(config_store, "get_value", lambda key, default="", **k: default)
    why = ig_shim._order_gate("NOSUCH.XX", "WEB_BRIDGE", True)
    assert why == "market of NOSUCH.XX unknown: not in any scanned market, Markets Admin cannot switch it"


def test_the_gate_constant_is_the_one_ig_shim_and_notify_match_on():
    assert config_store.GATE_FAIL_CLOSED == "market gate failed closed"
    import inspect
    assert inspect.getsource(ig_shim._refuse_on_gate).count('"market gate failed closed"') == 1
    assert inspect.getsource(ig_shim._order_gate).count("market gate failed closed") == 1   # the except branch


def test_market_of_ticker_is_the_first_market_listing_it():
    from run_hvf_report import UNIVERSE
    assert config_store.market_of_ticker("HWDN.L") == "FTSE 100"
    assert config_store.market_of_ticker("ZS=F") == "Commodities"
    assert config_store.market_of_ticker("NOSUCH.XX") is None
    dup = next(t for t in UNIVERSE["NASDAQ 100"] if t in UNIVERSE["S&P 500"])
    assert config_store.market_of_ticker(dup) == "NASDAQ 100"


@pytest.mark.parametrize("market", ["Crypto", "FX", "Government Bonds", "Commodities"])
def test_trade_allowed_refuses_every_live_denied_market_and_names_it(monkeypatch, market):
    monkeypatch.setattr(config_store, "get_value", lambda key, default="", **k: LIVE_DENY if key == "markets_disabled" else default)
    ok, why = config_store.trade_allowed(direction="BULL", market=market, location="US")
    assert (ok, why) == (False, f"market {market} is disabled (Markets Admin)")


def test_trade_allowed_deny_list_is_exact_match_not_substring(monkeypatch):
    """Boundary: 'FX' denied must not deny a market whose name merely contains it, and case/whitespace in the
    stored list are as the admin switch writes them."""
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: " Commodities , FX " if key == "markets_disabled" else default)
    assert config_store.trade_allowed(market="Commodities")[0] is False
    assert config_store.trade_allowed(market="FTSE 100") == (True, "")
    assert config_store.trade_allowed(market="FX Majors") == (True, "")
    assert config_store.trade_allowed(market=None) == (True, "")


@pytest.fixture(autouse=True)
def _hand_run_log(monkeypatch):
    """These tests read what a HAND run logs (the instrument and values named). In a GitHub Actions run the public log
    names neither (P-178): test_public_log_p178.py covers that side with GITHUB_ACTIONS=true."""
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
