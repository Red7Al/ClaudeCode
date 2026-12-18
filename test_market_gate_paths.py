"""P-118 (owner 2026-12-11), test-specialist additions: the fail-closed market gate on every order entry point.

test_market_gate_fail_closed.py and test_bridge_disabled_market.py cover the config reads, the classifier and the Order
Bridge. These add what they leave open:
  * open_trade (the market-order entry point) refuses before any epic lookup, circuit breaker or IG call when the
    deny-list read fails for real (db_pool.get_db raises), and refuses a disabled market named only by its ticker;
  * place_hvf_order_from_sig with no 'index' on the signal still finds the market from the ticker;
  * only a fail-closed refusal is emailed: the execution switch and the ordinary filters stay log-only (INFO);
  * a failing refusal email is logged with its cause and never lets the order through;
  * the capped email itself, unstubbed down to the send call, during a real database failure: it reaches the account
    holder with the order details, and the per-process outage cap is visible (owner 2026-11-15, option B).
Real failing step everywhere: db_pool.get_db raises ConnectionError. The only stubs are the network edges (IG placement,
the email send, live_access) and the steps after the gate, which must never be reached here.
"""
import logging

import pytest

import config_store
import ig_shim
import notify
import trade_email

POOL_FULL = "simulated: Supabase session pool full (15 clients)"


@pytest.fixture(autouse=True)
def _no_user_lookup(monkeypatch):
    """_profile_recipients reads web_users (the database); every refusal computes it. Fixed here, checked below."""
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: [])


def _db_down(monkeypatch):
    def _refused():
        raise ConnectionError(POOL_FULL)
    monkeypatch.setattr("db_pool.get_db", _refused)


def _nothing_after_the_gate(monkeypatch):
    """Every step after the gate fails the test if reached."""
    for name in ("get_epic", "check_circuit_breakers", "place_working_order", "size_working_order", "_get_session"):
        if hasattr(ig_shim, name):
            monkeypatch.setattr(ig_shim, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} reached past the gate"))


def _recorded_alerts(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: got.append((a, k)))
    return got


def _open(ticker="AAPL", direction="BUY", session="WEB_BRIDGE"):
    return ig_shim.open_trade(user_id="u1", ticker=ticker, direction=direction, size=2.5, stop_distance=1.0,
                              limit_distance=2.0, session_name=session, signal_summary="sig")


# ---- open_trade ------------------------------------------------------------------------------------------------------

def test_open_trade_refuses_when_the_deny_list_read_fails(monkeypatch, caplog):
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.invalid"])
    _db_down(monkeypatch)
    _nothing_after_the_gate(monkeypatch)
    alerts = _recorded_alerts(monkeypatch)
    caplog.set_level(logging.INFO)
    assert _open() is None
    errs = [r.getMessage() for r in caplog.records if r.name == "ig_shim" and r.levelno == logging.ERROR]
    assert errs == ["<instrument>: order refused, market gate failed closed (ConnectionError); the cause is on the "
                    "order page and in the alert email."]
    assert "AAPL" not in errs[0] and POOL_FULL not in errs[0]                         # public log: no ticker, no raw text
    assert ig_shim.order_skip_reason("AAPL").startswith("market gate failed closed: market NASDAQ 100 not checked")
    (a, k), = alerts
    assert a[:2] == ("AAPL", "BUY") and a[2].startswith(config_store.GATE_FAIL_CLOSED)
    assert k["email"] is True and "capped" not in k
    assert k["order"]["ticker"] == "AAPL" and k["order"]["direction"] == "BUY" and k["order"]["size"] == 2.5


def test_open_trade_refuses_a_disabled_market_named_only_by_its_ticker(monkeypatch, caplog):
    """open_trade has no market argument: the gate must look it up (was P-119: open_trade never passed one)."""
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: "Commodities" if key == "markets_disabled" else default)
    _nothing_after_the_gate(monkeypatch)
    alerts = _recorded_alerts(monkeypatch)
    caplog.set_level(logging.INFO)
    assert _open(ticker="ZS=F") is None
    msgs = [(r.levelno, r.getMessage()) for r in caplog.records if r.name == "ig_shim"]
    assert (logging.INFO, "ZS=F: blocked by trade filters (Config) — market Commodities is disabled (Markets Admin).") in msgs
    assert alerts == [], "an ordinary deny-list refusal is not mailed; only a fail-closed one is"


def test_open_trade_passes_the_gate_for_an_allowed_market(monkeypatch):
    """Control: the same wiring with a readable, non-matching deny-list reaches the next step (circuit breakers)."""
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: "Commodities" if key == "markets_disabled" else default)
    reached = []
    monkeypatch.setattr(ig_shim, "check_circuit_breakers",
                        lambda *a, **k: reached.append(a[1]) or (False, "stop here (test)"))
    _recorded_alerts(monkeypatch)
    assert _open() is None and reached == ["AAPL"]


@pytest.mark.parametrize("cfg,ticker,direction,refused", [
    ({"trade_directions": "BULL"}, "AAPL", "SELL", "direction BEAR not in allowed ['BULL']"),
    ({"trade_directions": "BULL"}, "AAPL", "BUY", None),
    ({"trade_locations": "UK"}, "AAPL", "BUY", "location US not in allowed ['UK']"),
    ({"trade_locations": "UK"}, "HWDN.L", "BUY", None),
], ids=["sell-vs-bull-only", "buy-vs-bull-only", "us-vs-uk-only", "uk-vs-uk-only"])
def test_open_trade_direction_and_location_come_from_the_order(monkeypatch, caplog, cfg, ticker, direction, refused):
    """open_trade passes neither a market nor a location: the gate derives both from the ticker and BUY/SELL."""
    monkeypatch.setattr(config_store, "get_value", lambda key, default="", **k: cfg.get(key, default))
    reached = []
    monkeypatch.setattr(ig_shim, "check_circuit_breakers",
                        lambda *a, **k: reached.append(a[1]) or (False, "stop here (test)"))
    _recorded_alerts(monkeypatch)
    caplog.set_level(logging.INFO)
    assert _open(ticker=ticker, direction=direction) is None
    if refused:
        assert reached == [] and any(refused in r.getMessage() for r in caplog.records if r.name == "ig_shim")
    else:
        assert reached == [ticker]


# ---- place_hvf_order_from_sig ----------------------------------------------------------------------------------------

def test_the_signals_own_market_is_the_one_checked(monkeypatch, caplog):
    """sig['index'] (the snapshot record's market) is what the gate judges; the ticker lookup is only the fallback."""
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: "FTSE 100" if key == "markets_disabled" else default)
    _nothing_after_the_gate(monkeypatch)
    _recorded_alerts(monkeypatch)
    caplog.set_level(logging.INFO)
    assert config_store.market_of_ticker("ZC=F") == "Commodities"
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, index="FTSE 100"), {"name": "Owner"}, "WEB_BRIDGE") is None
    assert any("market FTSE 100 is disabled" in r.getMessage() for r in caplog.records)


SIG = {"ticker": "ZC=F", "direction": "SELL", "hvf_type": "BEARISH", "hvf_signal": "READY", "hvf_h3_level": 430.25,
       "hvf_stop_level": 468.936, "hvf_target": 327.125, "hvf_quality": 21, "location": "US"}   # ZC=F snapshot row


def test_a_signal_without_index_still_gets_its_market_from_the_ticker(monkeypatch, caplog):
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: "Commodities" if key == "markets_disabled" else default)
    _nothing_after_the_gate(monkeypatch)
    _recorded_alerts(monkeypatch)
    caplog.set_level(logging.INFO)
    assert "index" not in SIG
    assert ig_shim.place_hvf_order_from_sig(dict(SIG), {"name": "Owner"}, "WEB_BRIDGE") is None
    assert any(r.getMessage() == "ZC=F: blocked by trade filters (Config) — market Commodities is disabled "
               "(Markets Admin)." for r in caplog.records)


def test_switched_off_source_and_direction_filter_are_log_only(monkeypatch, caplog):
    _nothing_after_the_gate(monkeypatch)
    alerts = _recorded_alerts(monkeypatch)
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: {"exec_WEB_BRIDGE": "false"}.get(key, default))
    caplog.set_level(logging.INFO)
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, index="Commodities"), {"name": "Owner"}, "WEB_BRIDGE") is None
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: {"trade_directions": "BULL"}.get(key, default))
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, index="Commodities"), {"name": "Owner"}, "WEB_BRIDGE") is None
    lines = [(r.levelno, r.getMessage()) for r in caplog.records if r.name == "ig_shim"]
    assert lines[0] == (logging.INFO, "ZC=F: trade execution for WEB_BRIDGE is switched OFF (Config) — no order placed.")
    assert lines[1][0] == logging.INFO and lines[1][1].startswith("ZC=F: blocked by trade filters (Config) — direction BEAR")
    assert alerts == []


def test_a_failing_refusal_email_is_logged_and_the_order_still_refused(monkeypatch, caplog):
    _db_down(monkeypatch)
    _nothing_after_the_gate(monkeypatch)

    def _mail_down(*a, **k):
        raise OSError("simulated: mail relay unreachable")
    monkeypatch.setattr(notify, "alert_missed_trade", _mail_down)
    caplog.set_level(logging.INFO)
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, index="Commodities"), {"name": "Owner"}, "WEB_BRIDGE") is None
    errs = [r.getMessage() for r in caplog.records if r.name == "ig_shim" and r.levelno == logging.ERROR]
    assert len(errs) == 2
    assert errs[1] == ("<instrument>: market-gate refusal email failed (OSError) -- the reason is on the order page")
    assert "mail relay" not in errs[1] and "ZC=F" not in errs[1]


# ---- the refusal email, unstubbed down to the send, during a real database failure -----------------------------------

@pytest.fixture
def outage_mail(monkeypatch):
    _db_down(monkeypatch)
    _nothing_after_the_gate(monkeypatch)
    monkeypatch.setenv("RESEND_API_KEY", "ci-placeholder")
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)          # live_access: network edge
    sent = []
    monkeypatch.setattr(trade_email, "send_simple_email",
                        lambda subject=None, text=None, recipients=None, **k: sent.append((subject, text, recipients)) or True)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    monkeypatch.setattr(notify, "_ALERTED_NO_DB", set())
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)                          # Slack is off; not under test
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.invalid"])
    return sent


def test_the_refusal_email_reaches_the_account_holder_with_the_order(outage_mail, caplog):
    caplog.set_level(logging.INFO)
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, index="Commodities"), {"name": "Owner"}, "WEB_BRIDGE") is None
    (subject, text, recipients), = outage_mail
    assert subject == "Order NOT placed: ZC=F SELL (MARKET_GATE)"
    assert recipients == ["holder@example.invalid"]
    assert "(ConnectionError)" in text and POOL_FULL not in text and "No order was sent to IG" in text
    for line in ("Instrument: ZC=F", "Direction: SELL", "Order type: STOP/LIMIT", "Entry (order level): 430.25",
                 "Stop level: 468.936", "(target 327.125)"):
        assert line in text, line


def test_during_an_outage_every_refused_order_is_mailed_once(outage_mail):
    """Owner 2026-12-15 (P-141, answer b): one email for every refused order, also while the database is down. Two
    different orders are both mailed; the same order again in the same process is not mailed twice."""
    zs = dict(SIG, ticker="ZS=F", direction="BUY", hvf_type="BULLISH", index="Commodities")
    for sig in (dict(SIG, index="Commodities"), zs, dict(SIG, index="Commodities")):
        ig_shim.place_hvf_order_from_sig(sig, {"name": "Owner"}, "WEB_BRIDGE")
    assert [s for s, _, _ in outage_mail] == ["Order NOT placed: ZC=F SELL (MARKET_GATE)",
                                              "Order NOT placed: ZS=F BUY (MARKET_GATE)"]


def test_the_other_callers_send_directly_too(monkeypatch):
    """The other callers of alert_missed_trade keep the direct send."""
    sent, capped = [], []
    monkeypatch.setattr(trade_email, "send_simple_email", lambda s, t, recipients=None, **k: sent.append(s) or True)
    monkeypatch.setattr(notify, "_email_alert", lambda *a, **k: capped.append(a))
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    _db_down(monkeypatch)
    notify.alert_missed_trade("AAPL", "BUY", "over the risk cap", "s", email=True)
    assert sent == ["Order NOT placed: AAPL BUY (risk cap)"] and capped == []


# ---- review findings: F1 fixed (marker removed); F2 fixed (the gate email no longer claims the limits were passed) ----------

def test_create_an_order_page_names_the_cause_during_a_gate_failure(monkeypatch, empty_database):
    """Real route (/api/place-order) and real place_hvf_order_from_sig; only the database fails (real failing step)."""
    import test_create_order as tco
    real = ig_shim.place_hvf_order_from_sig
    _wire_create_order(monkeypatch, tco)
    monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", real)
    _db_down(monkeypatch)
    _nothing_after_the_gate(monkeypatch)
    monkeypatch.setenv("RESEND_API_KEY", "ci-placeholder")                 # production has a sender
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(trade_email, "send_simple_email", lambda *a, **k: True)
    monkeypatch.setattr(notify, "_ALERTED_NO_DB", set())
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    r = tco._post({"entry": 280.5, "stop": 266.1, "target": 360.2})
    err = r.get_json()["error"]
    assert r.get_json()["placed"] is False
    assert "deny-list is unreadable" in err and "ConnectionError" in err, err


def test_a_web_manual_gate_refusal_sends_no_email_but_still_logs_and_names_the_cause(outage_mail, caplog):
    """The page shows the cause (F1); the person sitting at it is not also emailed (same rule as the size refusal)."""
    caplog.set_level(logging.INFO)
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, index="Commodities"), {"name": "Owner"}, "WEB_MANUAL") is None
    assert outage_mail == []
    assert sum(r.levelno == logging.ERROR for r in caplog.records if r.name == "ig_shim") == 1
    assert "(ConnectionError)" in ig_shim.order_skip_reason("ZC=F")


def test_open_trade_mails_the_holder_resolved_from_user_id(outage_mail, monkeypatch):
    seen = []
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: seen.append(p) or ["holder@example.invalid"])
    assert _open(ticker="ZC=F") is None
    assert seen == [{"user_id": "u1"}]
    (_, text, recipients), = outage_mail
    assert recipients == ["holder@example.invalid"] and "Instrument: ZC=F" in text


@pytest.mark.parametrize("holder", [None, []], ids=["unresolved", "empty"])
@pytest.mark.parametrize("entry", ["open_trade", "bridge"])
def test_no_known_holder_means_the_owner_only_and_no_order_details(outage_mail, monkeypatch, entry, holder):
    """Security SME: an order whose holder cannot be found never sends its details to the global list."""
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: holder)
    if entry == "open_trade":
        assert _open(ticker="ZC=F") is None
    else:
        assert ig_shim.place_hvf_order_from_sig(dict(SIG, index="Commodities"), {"name": "Owner"}, "WEB_BRIDGE") is None
    (_, text, recipients), = outage_mail
    import config
    assert recipients == list(config.EMAIL_RECIPIENTS)
    assert "(ConnectionError)" in text                                                 # the owner still gets the cause
    for detail in ("Entry (order level)", "Stop level", "Order type", "430.25", "468.936", "Size"):
        assert detail not in text, detail


def test_the_fail_closed_log_line_is_clean_in_a_public_log(caplog, monkeypatch):
    """log_mask has no pattern for this line: it must be clean at source. Same check on notify's two subject lines."""
    import log_mask
    _db_down(monkeypatch)
    _nothing_after_the_gate(monkeypatch)
    caplog.set_level(logging.INFO)
    ig_shim.place_hvf_order_from_sig(dict(SIG, index="Commodities"), {"name": "Owner"}, "WEB_BRIDGE")
    err = [r.getMessage() for r in caplog.records if r.name == "ig_shim" and r.levelno == logging.ERROR][0]
    for line in (err,
                 "alert email was not sent -- it will be tried again: Order NOT placed: ZC=F SELL (MARKET_GATE)",
                 "alert email count could not be recorded -- sending anyway (database unreachable): "
                 "Order NOT placed: ZC=F SELL (MARKET_GATE)"):
        masked = log_mask.mask_line(line)
        assert "ZC=F" not in masked and POOL_FULL not in masked and "pooler" not in masked, masked


def _wire_create_order(monkeypatch, tco):
    """test_create_order's `wired` fixture body, minus its placement stub."""
    import contextlib
    import run_session
    import trading_limits
    from hvf_web import server
    monkeypatch.setattr(config_store, "PREORDERS_TO_IG_ENABLED", True)
    monkeypatch.setattr(server, "_load_snapshot", lambda: tco.SNAP)
    monkeypatch.setattr(server._wu, "valid_tokens", lambda: {"tok"})
    monkeypatch.setattr(server._wu, "name_for_token", lambda t: "Alex")
    monkeypatch.setattr(server._wu, "get_subscription", lambda n: "pro")
    monkeypatch.setattr(server._wu, "get_settings", lambda n: {})
    monkeypatch.setattr(server._wu, "email_for", lambda n: None)
    monkeypatch.setattr(server._wu, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(server, "_append_batch", lambda *a, **k: None)
    monkeypatch.setattr(server, "_user_trade_allows", lambda n, r: True)
    monkeypatch.setattr(server, "_user_limits", lambda s: {})
    monkeypatch.setattr(trading_limits, "user_limits", lambda n: tco.LIMITS)
    monkeypatch.setattr(server, "_mcap_map", lambda: {"ARM": 248e9})
    monkeypatch.setattr(server, "_live_vwap_atr", lambda s: {"ARM": (True, True)})
    monkeypatch.setattr(server, "_open_trigger_setups", lambda s: {"ARM": [tco.ARM_29_SEP, tco.ARM_18_SEP]})
    monkeypatch.setattr(ig_shim, "session_for", lambda n=None: object())
    monkeypatch.setattr(ig_shim, "acting_session", lambda n=None: contextlib.nullcontext())
    monkeypatch.setattr(run_session, "get_user_profile", lambda: {})


def test_the_refusal_email_does_not_claim_limits_that_were_never_checked(outage_mail):
    low = dict(SIG, index="Commodities", hvf_quality=5)     # below WO_MIN_QUALITY: never an order, gate or no gate
    assert ig_shim.place_hvf_order_from_sig(low, {"name": "Owner"}, "WEB_BRIDGE") is None
    assert all("passed your limits" not in text for _, text, _ in outage_mail), outage_mail


@pytest.fixture(autouse=True)
def _hand_run_log(monkeypatch):
    """These tests read what a HAND run logs (the instrument and values named). In a GitHub Actions run the public log
    names neither (P-178): test_public_log_p178.py covers that side with GITHUB_ACTIONS=true."""
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
