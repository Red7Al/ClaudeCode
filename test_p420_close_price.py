"""P-420: a close is recorded only at IG's own price. Missing or zero writes nothing and keeps the positions row; the
open price and a market snapshot are never used instead. IG, the database and the email sender are replaced. The
positions row is test_reconcile_history's (_prow / _Ledger), as test_p407_stored_epic_only uses it."""
import pytest

import ig_shim
import notify
import test_reconcile_history as h

HOLDER = ["holder@example.invalid"]
NO_PRICE = "IG gave no close price"


@pytest.fixture
def book(monkeypatch):
    import db_pool
    ledger = h._Ledger(positions={"ORDER1"})
    ledger.opened = []

    def get():
        ledger.opened.append(1)
        return ledger

    monkeypatch.setattr(ig_shim, "get_db", get)
    monkeypatch.setattr(db_pool, "get_db", get)
    return ledger


@pytest.mark.parametrize("price", [None, 0, 0.0], ids=["missing", "zero_int", "zero"])
def test_a_missing_or_zero_close_price_is_refused_before_anything_is_touched(book, price, caplog):
    assert ig_shim._log_trade_close_to_db("ORDER1", price, "SYSTEM") == NO_PRICE
    assert book.opened == [] and book.trades == [] and book.positions == {"ORDER1"}
    assert "NOT recorded: IG gave no close price" in caplog.text


def _close_at(monkeypatch, confirm):
    monkeypatch.setattr(ig_shim, "get_position_by_deal", lambda d: {
        "market": {"epic": "E"}, "position": {"direction": "BUY", "size": 0.5}})
    monkeypatch.setattr(ig_shim.session, "delete", lambda *a, **k: {"dealReference": "R1"})
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: dict(confirm))
    monkeypatch.setattr(ig_shim.time, "sleep", lambda s: None)
    outcome = []
    monkeypatch.setattr(ig_shim, "_set_close_outcome", lambda *a: outcome.append(a))
    return ig_shim.close_trade("ORDER1", "WEB_USER_CONFIRMED"), outcome


@pytest.mark.parametrize("confirm", [{"dealStatus": "ACCEPTED"}, {"dealStatus": "ACCEPTED", "level": None},
                                     {"dealStatus": "ACCEPTED", "level": 0}], ids=["no_level", "null", "zero"])
def test_a_confirmed_close_with_no_level_is_closed_but_not_logged_at_zero(book, monkeypatch, confirm, caplog):
    done, outcome = _close_at(monkeypatch, confirm)
    assert done is True and outcome[0][1] is True
    assert book.trades == [] and book.positions == {"ORDER1"}
    assert "closed at IG but NOT fully recorded: IG gave no close price" in caplog.text


def test_a_true_breakeven_from_ig_is_recorded(monkeypatch):
    calls = []
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda **k: calls.append(k))
    _close_at(monkeypatch, {"dealStatus": "ACCEPTED", "level": h._prow()["open_price"]})
    assert calls[0]["close_price"] == h._prow()["open_price"]


# ---- the commodity monitor ----------------------------------------------------------------------------------------

class _Commodity:
    def run(self, sql, **kw):
        assert "user_id" in sql
        return [("D1", "XAUUSD", "BUY", 2400.0, 2350.0, 2.0, 2500.0, "u1")]

    def close(self):
        pass


@pytest.fixture
def commodity(monkeypatch):
    import run_commodity_monitor as cm
    w = {"price": 0.0, "told": [], "alerts": [], "logged": []}
    oil = {"market": {"epic": "CC.D.CL.USS.IP", "instrumentName": "Oil"},
           "position": {"dealId": "D2", "direction": "BUY", "level": 70.0, "size": 1.0}}
    real = ig_shim._log_trade_close_to_db
    monkeypatch.setattr(cm, "_pool_get_db", _Commodity)
    monkeypatch.setattr(ig_shim, "health_check", lambda: {"status": "OK"})
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [oil])
    monkeypatch.setattr(ig_shim, "get_snapshot", lambda e: {})
    monkeypatch.setattr(ig_shim, "get_close_reason", lambda d: ("SYSTEM", w["price"]))
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db",
                        lambda *a: w["logged"].append(a) if a[1] else real(*a))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: HOLDER if p == {"user_id": "u1"} else None)
    monkeypatch.setattr(notify, "trade_closed", lambda *a, **k: w["told"].append(a))
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: w["alerts"].append((a, k)))
    w["run"] = cm.run
    return w


def test_the_commodity_monitor_never_records_the_open_price(commodity):
    commodity["run"]()
    assert commodity["logged"] == [] and commodity["told"] == []
    [(args, kw)] = commodity["alerts"]
    assert args[:3] == ("COMMODITIES", "close recording", "XAUUSD: closed at IG but not recorded (no close price)")
    assert kw["recipients"] == HOLDER and "Deal D1: BUY 2 XAUUSD opened at 2400" in args[3]


@pytest.mark.parametrize("price", [2450.0, 2400.0], ids=["gain", "breakeven"])
def test_the_commodity_monitor_records_igs_price(commodity, price):
    commodity["price"] = price
    commodity["run"]()
    assert commodity["logged"] == [("D1", price, "SYSTEM")] and commodity["alerts"] == []
    assert commodity["told"][0][3:5] == (price, (price - 2400.0) * 2)


# ---- a write that fails is not reported as a missing price ----------------------------------------------------------

CAUSE = "OperationalError: update refused for size 2 at 3450"


@pytest.mark.parametrize("holder", [HOLDER, None], ids=["holder", "global_list"])
def test_a_failed_write_is_named_and_the_global_list_gets_its_class_only(monkeypatch, holder):
    alerts = []
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: holder)
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: alerts.append((a, k)))
    ig_shim.close_not_recorded("AUS_MONITOR", "D1", "LT.NS", "BUY", 2.0, 3500.0, "SYSTEM", "u1", CAUSE)
    [(args, kw)] = alerts
    assert "recording failed" in args[2] and "no close price" not in args[2] + args[3]
    assert "OperationalError" in args[3] and ("3450" in args[3]) is bool(holder)
    assert "If " in args[3] and "blocks new orders on LT.NS" in args[3]
