"""P-407, test specialist 2026-12-29: cases the author's file left open, one per surviving mutant
(mutants/p407_specialist.py), and the paths this change must not touch (close, stop, cancel). Nothing real is read
or sent: the fixtures are the author's."""
import pytest

import ig_shim
import notify
import run_session
import trading_limits
from test_p407_stored_epic_only import (EXISTING, HOLDER, PROFILE, _RunDb, _has, _place, _run, closure, mail,  # noqa: F401
                                        monitors, world)
from test_ig_listing_evidence import PRU, _Db

STORED = PRU["epic"]


def _no_lookup(*a, **k):
    pytest.fail("get_epic was asked")


# ---- closing, moving a stop and cancelling need no epic ----------------------------------------------------------------

@pytest.fixture
def at_ig(monkeypatch):
    sent = []

    class Ok(dict):
        def raise_for_status(self):
            pass

    def call(verb):
        return lambda path, *a, **k: sent.append((verb, path)) or Ok(dealReference="R1", dealStatus="ACCEPTED", level=3600.0)

    for verb in ("get", "put", "delete", "post"):
        monkeypatch.setattr(ig_shim.session, verb, call(verb))
    monkeypatch.setattr(ig_shim, "get_epic", _no_lookup)
    monkeypatch.setattr(ig_shim.time, "sleep", lambda s: None)
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [
        {"market": {"epic": "ANY"}, "position": {"dealId": "D1", "direction": "BUY", "size": 2.0}}])
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda **k: None)
    monkeypatch.setattr(ig_shim, "_set_working_order_status", lambda *a, **k: None)
    return sent


@pytest.mark.parametrize("act,verb,path", [
    (lambda: ig_shim.close_trade("D1", "WEB_USER_CONFIRMED"), "delete", "/positions/otc"),
    (lambda: ig_shim.update_stop("D1", 3450.0), "put", "/positions/otc/D1"),
    (lambda: ig_shim.delete_working_order("W1", "user"), "delete", "/workingorders/otc/W1")],
    ids=["close", "stop", "cancel"])
def test_close_stop_and_cancel_reach_ig_without_an_epic_lookup(at_ig, act, verb, path):
    assert act() is True
    assert (verb, path) in at_ig


# ---- the refused-order email --------------------------------------------------------------------------------------------

@pytest.fixture
def refused(monkeypatch, mail):
    calls = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: calls.append((a, k)))
    return calls


@pytest.mark.usefixtures("order_bindings")
def test_the_alert_carries_the_holders_id_so_one_holders_email_never_stops_anothers(refused, monkeypatch):
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    _place()
    ig_shim.open_trade("u2", "LT.NS", "BUY", 2.0, 30.0, 90.0, "US_OPEN", "sig")
    assert [k["user_id"] for _, k in refused] == ["u1", "u2"]


@pytest.mark.usefixtures("order_bindings")
def test_with_no_pending_order_the_email_does_not_speak_of_one(mail, monkeypatch):
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    _place()
    assert "older pending order" not in mail[0][1]


@pytest.mark.usefixtures("order_bindings")
def test_an_epic_lost_between_the_check_and_the_amend_still_emails_the_holder(mail, world, monkeypatch):
    """place_working_order finds the epic, update_working_order (called by it) does not."""
    answers = iter([STORED, None])
    monkeypatch.setattr(ig_shim, "get_epic", lambda t, **k: next(answers))
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: dict(EXISTING))
    monkeypatch.setattr(ig_shim.session, "ensure_authenticated", lambda: None)
    assert _place() is None
    [(_, text, to)] = mail
    assert to == HOLDER
    _has(text, "[working order amend]", "Entry (order level): 3600.0")


@pytest.mark.usefixtures("order_bindings")
@pytest.mark.parametrize("live,line", [(False, "Take-profit (limit): 4100.0"),
                                       (True, "Take-profit (limit): none -- let winners run (target 4100.0)")])
def test_the_take_profit_is_the_one_the_order_would_have_carried(mail, monkeypatch, live, line):
    monkeypatch.setattr(ig_shim, "LIVE_LET_WINNERS_RUN_ENABLED", live)
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    _place(let_run=True)
    _has(mail[0][1], line)


@pytest.mark.usefixtures("order_bindings")
@pytest.mark.parametrize("setup,epic", [({"epic": "CALLER.EPIC"}, "CALLER.EPIC"),
                                        (None, "not looked up: the order was refused before the lookup")])
def test_a_refusal_before_the_lookup_says_so(mail, monkeypatch, setup, epic):
    """The conflict of P-396 and P-407: both build this order; there is one builder (_pre_order_details)."""
    def boom(*a):
        raise OSError("database down")

    monkeypatch.setattr(ig_shim, "_open_position_deal", boom)
    assert _place(setup=setup) is None
    _has(mail[0][1], f"(IG epic {epic})", "our record of open positions could not be read")


@pytest.mark.parametrize("which", ["open", "monitor", "us_monitor"])
def test_a_monitor_order_sized_to_nothing_names_its_stored_epic(monitors, world, monkeypatch, which):
    world["db"] = _Db((STORED, "Larsen & Toubro Limited"))
    monkeypatch.setattr(ig_shim, "get_epic", lambda t, **k: STORED)
    monkeypatch.setattr(ig_shim, "calculate_position_size", lambda *a, **k: (0.0, 30.0))
    _run(which)
    [(_, text, to)] = monitors
    assert to == HOLDER
    _has(text, f"LT.NS  (IG epic {STORED})", f"(epic {STORED})")


def test_a_us_monitor_failure_before_the_lookup_claims_no_epic(monitors, monkeypatch):
    def boom():
        raise RuntimeError("x")

    monkeypatch.setattr(ig_shim, "get_account_balance", boom)
    _run("us_monitor")
    _has(monitors[0][1], "IG epic none confirmed for this ticker")


# ---- an unpriced close ---------------------------------------------------------------------------------------------------

def test_the_unrecorded_close_goes_to_the_positions_own_holder(closure, monkeypatch):
    asked = []
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: asked.append(p) or list(HOLDER))
    _run("monitor")
    assert {"user_id": "u1"} in asked and len(closure["alerts"]) == 1


def test_an_unrecorded_close_still_blocks_a_new_order_on_that_ticker_in_the_same_pass(closure, monkeypatch):
    """The entry scan's own positions read is empty here, so only the closure itself can keep LT.NS out."""
    import config
    import signals
    rows = [("D1", "LT.NS", "BUY", 3500.0, 2.0, None, 3400.0, 4100.0, "", "u1")]

    class Db(_RunDb):
        def run(self, sql, **kw):
            return [] if " ".join(sql.split()) == "select ticker from positions" else super().run(sql, **kw)

    closure["epic"] = ""
    monkeypatch.setattr(run_session, "_pool_get_db", lambda: Db(rows))
    monkeypatch.setattr(config, "SESSION_INSTRUMENTS", {"AUS_OPEN": ["LT.NS", "TITAN.NS"]})
    scanned = []
    monkeypatch.setattr(signals, "scan_instrument", lambda t, *a, **k: scanned.append(t) or {})
    _run("monitor")
    assert len(closure["alerts"]) == 1 and "LT.NS" not in scanned and "TITAN.NS" in scanned
