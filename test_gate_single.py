"""The single market gate (architect 2026-12-16): P-137 (a WATCHING promotion asks _order_gate), P-140 (a ticker in no
market is a fixed state with its own wording), P-141 (every refused order is mailed; no capped path), and the reason
names the error's type only."""
import inspect
import logging

import pytest

import config_store
import ig_shim
import notify
from hvf_web import web_users

NO_MARKET = "IEM.L"      # a real ticker removed from the FTSE 250: market_of_ticker is None for it
SECRET = "connection to db.pooler.example as postgres.abc failed"


def _config(monkeypatch, deny="", fail=False):
    def get_value(k, d="", strict=False):
        if k == "markets_disabled":
            if fail:
                raise ConnectionError(SECRET)
            return deny
        return d
    monkeypatch.setattr(config_store, "get_value", get_value)


def test_the_deny_list_refusal_names_the_type_and_the_log_has_the_cause(monkeypatch, caplog):
    def get_value(k, d="", strict=False):
        if k == "markets_disabled" and strict:
            raise config_store.ConfigUnreadable("unreadable") from ConnectionError(SECRET)
        return d
    monkeypatch.setattr(config_store, "get_value", get_value)
    ok, why = config_store.trade_allowed(market="FTSE 100")
    assert not ok and why.endswith("is unreadable (ConnectionError)") and SECRET not in why
    assert any(r.levelno == logging.ERROR and "unreadable" in r.getMessage() for r in caplog.records
               if r.name == "config_store")


def test_a_raising_gate_gives_the_type_only_and_logs_the_cause(monkeypatch, caplog):
    _config(monkeypatch)
    monkeypatch.setattr(config_store, "trade_allowed", lambda **k: (_ for _ in ()).throw(RuntimeError(SECRET)))
    why = ig_shim._order_gate("AAPL", "WEB_BRIDGE", True)
    assert why == "market gate failed closed: the trade gate raised RuntimeError"
    assert SECRET in caplog.text


def test_a_ticker_in_no_market_is_a_fixed_state(monkeypatch):
    _config(monkeypatch)
    why = ig_shim._order_gate(NO_MARKET, "WEB_BRIDGE", True)
    assert why == f"market of {NO_MARKET} unknown: not in any scanned market, Markets Admin cannot switch it"
    assert notify._classify_missed_trade(why)[0] == "NO_MARKET"


def test_a_no_market_refusal_is_mailed_with_the_order(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: got.append(k))
    why = f"market of {NO_MARKET} unknown: not in any scanned market, Markets Admin cannot switch it"
    order = {"ticker": NO_MARKET}
    ig_shim._refuse_on_gate(NO_MARKET, "BUY", why, "s", ["h@example.invalid"], order)
    assert got == [{"recipients": ["h@example.invalid"], "email": True, "order": order, "user_id": ""}]


def test_alert_missed_trade_has_no_capped_parameter():
    assert "capped" not in inspect.signature(notify.alert_missed_trade).parameters


@pytest.mark.parametrize("setup,lead", [
    (None, "AAPL BUY was due to be ordered. Your trading limits were not checked."),
    ("WATCHING", "AAPL BUY is a WATCHING order that was due to be sent to IG; it stays WATCHING")])
def test_a_gate_email_claims_no_limits(monkeypatch, setup, lead):
    sent = []
    monkeypatch.setattr("trade_email.send_simple_email", lambda s, t, recipients=None, **k: sent.append(t))
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    monkeypatch.setattr("db_pool.get_db", lambda: (_ for _ in ()).throw(ConnectionError("down")))
    notify.alert_missed_trade("AAPL", "BUY", "market gate failed closed: x", email=True, order={"setup": setup})
    assert sent[0].startswith(lead) and "passed your limits" not in sent[0]


# ---- the WATCHING promotion --------------------------------------------------------------------------------------
def _promote(monkeypatch, ticker="AAPL"):
    got = {"posts": [], "mails": [], "status": [], "profiles": []}
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: {"snapshot": {"bid": 99.0, "offer": 99.0}})
    monkeypatch.setattr(ig_shim.session, "post", lambda *a, **k: got["posts"].append(k) or {})
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ("E", None))
    monkeypatch.setattr(ig_shim, "_set_working_order_status", lambda *a, **k: got["status"].append(a))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: got["profiles"].append(p) or ["h@example.invalid"])
    monkeypatch.setattr(notify, "alert_missed_trade", lambda t, d, reason, *a, **k: got["mails"].append((reason, k)))
    # paper=True: a row that passes the gate only changes our own status, so a missing gate is visible without IG.
    row = ("WATCH-1", None, "Alex", ticker, "IX.D.X.DAILY.IP", "BUY", 1.0, 100.0, 95.0, 130.0, "STOP", "WEB_BRIDGE",
           "s", None, "HVF", True, None, None)
    return ig_shim._promote_watching_order(row), got


@pytest.mark.parametrize("ticker,fail,needle", [("AAPL", True, "market gate failed closed"),
                                                (NO_MARKET, False, "not in any scanned market")])
def test_a_refused_watching_row_stays_watching_and_the_holder_is_mailed(monkeypatch, ticker, fail, needle):
    _config(monkeypatch, fail=fail)
    ok, got = _promote(monkeypatch, ticker)
    assert ok is False and got["posts"] == [] and got["status"] == []
    (reason, kw), = got["mails"]
    assert needle in reason and kw["email"] is True and kw["recipients"] == ["h@example.invalid"]
    assert kw["order"]["setup"] == "WATCHING" and kw["order"]["ticker"] == ticker and kw["order"]["epic"] is None
    assert got["profiles"] == [{"user_id": "Alex", "uid_may_be_login": True}]


def test_a_watching_row_in_a_switched_off_market_is_only_logged(monkeypatch, caplog):
    _config(monkeypatch, deny="NASDAQ 100")
    caplog.set_level(logging.INFO)
    ok, got = _promote(monkeypatch)
    assert ok is False and got["posts"] == got["status"] == got["mails"] == []
    assert "market NASDAQ 100 is disabled" in caplog.text


def test_guard_an_allowed_watching_row_is_still_promoted(monkeypatch):
    _config(monkeypatch)
    ok, got = _promote(monkeypatch)
    assert ok is True and len(got["status"]) == 1 and got["mails"] == []


# ---- whose email a bare working_orders.user_id resolves to --------------------------------------------------------
def _book(monkeypatch, bound):
    monkeypatch.setattr(web_users, "email_for", lambda name: f"{name}@example.invalid")
    monkeypatch.setattr(ig_shim._account_scope, "login_for_profile", lambda uid: bound.get(uid))


def test_a_bound_profile_id_resolves_to_its_login(monkeypatch):
    _book(monkeypatch, {"uuid-1": "Alex"})
    assert ig_shim._profile_recipients({"user_id": "uuid-1"}) == ["Alex@example.invalid"]


def test_an_unbound_id_is_a_login_only_when_the_caller_says_so(monkeypatch):
    _book(monkeypatch, {})
    assert ig_shim._profile_recipients({"user_id": "Wife"}) is None
    assert ig_shim._profile_recipients({"user_id": "Wife", "uid_may_be_login": True}) == ["Wife@example.invalid"]


def test_hide_in_masks_an_instrument_only_in_actions(monkeypatch):
    import log_mask
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert log_mask.hide_in("AAPL failed, AAPLX did not", "AAPL") == "<instrument> failed, AAPLX did not"
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    assert log_mask.hide_in("AAPL failed", "AAPL") == "AAPL failed"
