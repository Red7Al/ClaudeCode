"""P-118 (owner 2026-12-11): new orders must NOT go in when the market gate cannot be read.

Units for the pieces: config_store.get_value(strict=True), the MARKET_GATE missed-trade class, and the refusal email.
The end-to-end refusals through the Order Bridge are in test_bridge_disabled_market.py."""
import flask
import pytest

import config_store
import notify


class _Db:
    def __init__(self, table=None, raises=None):
        self.table, self.raises = table or {}, raises

    def run(self, sql, **k):
        if self.raises:
            raise self.raises
        if "select key, value from app_config" in sql:
            return list(self.table.items())
        return [[self.table[k["k"]]]] if k["k"] in self.table else []

    def close(self):
        pass


def _patch(monkeypatch, db):
    monkeypatch.setattr("db_pool.get_db", lambda: db)
    monkeypatch.setattr(config_store, "_ensure", lambda d: None)


def test_strict_get_value_raises_naming_the_cause_outside_a_request(monkeypatch):
    _patch(monkeypatch, _Db(raises=ConnectionError("pool full")))
    with pytest.raises(config_store.ConfigUnreadable, match=r"app_config 'markets_disabled' unreadable: ConnectionError: pool full"):
        config_store.get_value("markets_disabled", "", strict=True)
    assert config_store.get_value("markets_disabled", "dflt") == "dflt"        # non-strict is unchanged: default


def test_strict_get_value_raises_naming_the_cause_inside_a_request(monkeypatch):
    _patch(monkeypatch, _Db(raises=ConnectionError("pool full")))
    with flask.Flask(__name__).test_request_context("/"):
        with pytest.raises(config_store.ConfigUnreadable, match=r"unreadable: ConnectionError: pool full") as ei:
            config_store.get_value("markets_disabled", "", strict=True)
        assert isinstance(ei.value.__cause__, ConnectionError)
        assert config_store.get_value("markets_disabled", "dflt") == "dflt"


@pytest.mark.parametrize("in_request", [False, True])
def test_strict_get_value_missing_key_is_a_normal_read(monkeypatch, in_request):
    _patch(monkeypatch, _Db({"other": "x"}))
    if in_request:
        with flask.Flask(__name__).test_request_context("/"):
            assert config_store.get_value("markets_disabled", "dflt", strict=True) == "dflt"
    else:
        assert config_store.get_value("markets_disabled", "dflt", strict=True) == "dflt"


def test_get_disabled_markets_passes_strict_through(monkeypatch):
    _patch(monkeypatch, _Db(raises=ConnectionError("pool full")))
    assert config_store.get_disabled_markets() == []
    with pytest.raises(config_store.ConfigUnreadable):
        config_store.get_disabled_markets(strict=True)


def test_trade_allowed_without_a_market_does_not_read_the_deny_list(monkeypatch):
    monkeypatch.setattr(config_store, "get_disabled_markets", lambda strict=False: pytest.fail("deny-list read"))
    monkeypatch.setattr(config_store, "get_value", lambda k, d="", **kw: d)
    assert config_store.trade_allowed(direction="BULL", market=None, location="US") == (True, "")


def test_direction_and_location_filters_still_fail_open(monkeypatch):
    monkeypatch.setattr(config_store, "get_disabled_markets", lambda strict=False: [])
    monkeypatch.setattr(config_store, "get_trade_filters", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert config_store.trade_allowed(direction="BULL", market="FTSE 100", location="UK") == (True, "")


def test_market_gate_class_wins_against_a_cause_containing_cap():
    reason = ("market gate failed closed: market Commodities not checked, the Markets Admin deny-list is unreadable "
              "(ConfigUnreadable: app_config 'markets_disabled' unreadable: OperationalError: capacity reject)")
    cls, action = notify._classify_missed_trade(reason)
    assert cls == "MARKET_GATE" and "Check IG working orders and positions for this instrument first" in action
    assert cls not in notify._SILENT_MISSED_TRADE_CLASSES
    assert reason.startswith(config_store.GATE_FAIL_CLOSED)
    assert notify._classify_missed_trade("over the risk cap")[0] == "RISK_CAP"       # others unchanged


def test_the_refusal_email_is_sent_direct_not_through_the_capped_alert_bucket(monkeypatch):
    """Owner 2026-12-15 (P-141, answer b): every refused order is mailed; no daily cap."""
    direct, capped = [], []
    monkeypatch.setattr(notify, "_email_alert", lambda *a, **k: capped.append(a))
    monkeypatch.setattr("trade_email.send_simple_email",
                        lambda subject, text, recipients=None, **k: direct.append((subject, text, recipients)) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr("db_pool.get_db", lambda: _Db())      # reads/writes nothing real; upsert result is ignored below
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    reason = "market gate failed closed: the trade gate raised RuntimeError: x"
    order = {"ticker": "ZC=F", "epic": None, "direction": "SELL", "otype": "STOP/LIMIT", "size": None, "entry": 430.25,
             "stop": 468.936, "limit": None, "target": 327.125}
    notify.alert_missed_trade("ZC=F", "SELL", reason, "s", recipients=["h@example.invalid"], email=True, order=order)
    assert capped == [] and len(direct) == 1
    subject, text, recipients = direct[0]
    assert recipients == ["h@example.invalid"]
    assert "MARKET_GATE" in subject and reason in text and "468.936" in text
