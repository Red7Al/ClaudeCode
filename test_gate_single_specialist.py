"""Test specialist 2026-12-16, branch gate-single-20261216: cases the author's test_gate_single.py did not cover.
  * the WATCHING promotion asks the gate with the row's own direction and session (a BEAR-only filter refuses a BUY
    row; a switched-off session holds every row), and a refused row is never sent to IG on later passes;
  * the refusal email for a WATCHING row reaches the holder once a day however many reconcile passes repeat it, with
    the order details, through the real notify path (no stub of alert_missed_trade);
  * a NO_MARKET refusal email says nothing about passed limits;
  * the gate's ERROR line in a GitHub Actions run names no instrument, and its reason never carries the error text;
  * _profile_recipients: a profile with a name still goes through trading_limits; a raising lookup names the type.
No test reaches IG (session.post is faked), the database (get_db raises or is faked) or email (send_simple_email faked)."""
import logging

import config_store
import ig_shim
import notify
from hvf_web import web_users

NO_MARKET = "IEM.L"
SECRET = "connection to db.pooler.example as postgres.abc failed"


def _config(monkeypatch, values=None, fail=False):
    values = dict(values or {})

    def get_value(k, d="", strict=False):
        if k == "markets_disabled" and fail:
            raise ConnectionError(SECRET)
        return values.get(k, d)
    monkeypatch.setattr(config_store, "get_value", get_value)


def _row(direction="BUY", sess="WEB_BRIDGE", ticker="AAPL"):
    return ("WATCH-1", None, "Alex", ticker, "IX.D.X.DAILY.IP", direction, 1.0, 100.0, 95.0, 130.0, "STOP", sess,
            "s", None, "HVF", True, None, None)


def _wire(monkeypatch):
    got = {"posts": [], "status": [], "mails": []}
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: {"snapshot": {"bid": 99.0, "offer": 99.0}})
    monkeypatch.setattr(ig_shim.session, "post", lambda *a, **k: got["posts"].append(k) or {})
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ("E", None))
    monkeypatch.setattr(ig_shim, "_set_working_order_status", lambda *a, **k: got["status"].append(a))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["h@example.invalid"])
    return got


def test_a_buy_watching_row_is_refused_by_a_bear_only_filter_and_a_sell_row_is_not(monkeypatch):
    _config(monkeypatch, {config_store.TRADE_FILTER_KEYS["directions"]: "BEAR"})
    got = _wire(monkeypatch)
    assert ig_shim._promote_watching_order(_row("BUY")) is False
    assert got["posts"] == [] and got["status"] == []
    assert ig_shim._promote_watching_order(_row("SELL")) is True and len(got["status"]) == 1


def test_a_watching_row_from_a_switched_off_session_is_held(monkeypatch):
    _config(monkeypatch, {"exec_WEB_BRIDGE": "false"})
    got = _wire(monkeypatch)
    assert ig_shim._promote_watching_order(_row()) is False
    assert got["posts"] == [] and got["status"] == []


class _CountingDB:
    """missed_trade_log's upsert: counts occurrences per (ticker, direction, class); missed_trade_email's claim adds the holder."""
    def __init__(self, store):
        self.store = store

    def run(self, sql, **k):
        key = (k["t"], k["d"], k["c"])
        if "insert into missed_trade_email" in sql:          # P-154: one claim per key and holder, like the real insert ... on conflict
            first = ("claimed", k["u"]) + key not in self.store
            self.store[("claimed", k["u"]) + key] = True
            return [[1]] if first else []
        self.store[key] = self.store.get(key, 0) + 1
        return [[self.store[key]]]

    def close(self):
        pass


def test_a_refused_watching_row_is_mailed_once_and_never_sent_on_later_passes(monkeypatch):
    _config(monkeypatch, fail=True)
    got = _wire(monkeypatch)
    store, sent = {}, []
    monkeypatch.setattr("db_pool.get_db", lambda: _CountingDB(store))
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr("trade_email.send_simple_email",
                        lambda s, t, recipients=None, **k: sent.append((s, t, recipients)) or True)
    for _ in range(4):                                    # four reconcile passes
        assert ig_shim._promote_watching_order(_row()) is False
    assert got["posts"] == [] and got["status"] == []
    assert len(sent) == 1
    subject, text, rcpts = sent[0]
    assert rcpts == ["h@example.invalid"] and "MARKET_GATE" in subject
    assert text.startswith("AAPL BUY is a WATCHING order") and "passed your limits" not in text
    assert "(ConnectionError)" in text and SECRET not in text
    assert "Entry" in text or "entry" in text.lower()      # the order details are carried


def test_a_no_market_email_claims_no_limits_and_names_the_fixed_state(monkeypatch):
    sent = []
    monkeypatch.setattr("trade_email.send_simple_email", lambda s, t, recipients=None, **k: sent.append((s, t)) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    monkeypatch.setattr("db_pool.get_db", lambda: (_ for _ in ()).throw(ConnectionError("down")))
    notify.alert_missed_trade(NO_MARKET, "SELL", config_store.no_market_reason(NO_MARKET), email=True,
                              order={"ticker": NO_MARKET})
    (subject, text), = sent
    assert "(NO_MARKET)" in subject and "passed your limits" not in text
    assert text.startswith(f"{NO_MARKET} SELL was due to be ordered.")
    assert "Markets Admin cannot switch it" in text


def test_the_gate_error_line_names_no_instrument_in_actions(monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _config(monkeypatch)
    monkeypatch.setattr(config_store, "trade_allowed",
                        lambda **k: (_ for _ in ()).throw(RuntimeError(f"AAPL: {SECRET}")))
    why = ig_shim._order_gate("AAPL", "WEB_BRIDGE", True)
    assert why == "market gate failed closed: the trade gate raised RuntimeError"
    errors = [r.getMessage() for r in caplog.records if r.name == "ig_shim" and r.levelno == logging.ERROR]
    assert errors and all("AAPL" not in e for e in errors)
    assert any("<instrument>: the trade gate raised RuntimeError: <instrument>: " in e for e in errors)


def test_a_named_profile_still_resolves_through_trading_limits(monkeypatch):
    import trading_limits
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "Alex")
    monkeypatch.setattr(ig_shim._account_scope, "login_for_profile", lambda uid: "Wrong")
    monkeypatch.setattr(web_users, "email_for", lambda name: f"{name}@example.invalid")
    assert ig_shim._profile_recipients({"name": "Owner", "user_id": "uuid-1"}) == ["Alex@example.invalid"]


def test_a_raising_holder_lookup_falls_back_and_names_the_type(monkeypatch, caplog):
    monkeypatch.setattr(ig_shim._account_scope, "login_for_profile",
                        lambda uid: (_ for _ in ()).throw(ConnectionError(SECRET)))
    assert ig_shim._profile_recipients({"user_id": "uuid-1"}) is None
    assert "(ConnectionError)" in caplog.text and SECRET not in caplog.text


def test_hide_in_hides_the_longer_value_first(monkeypatch):
    """Kills lm_hide_in_short_first: 'BT' inside 'BT.A' would leave '<instrument>.A' in a public log."""
    import log_mask
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert log_mask.hide_in("BT.A refused, BT ok", "BT", "BT.A") == "<instrument> refused, <instrument> ok"
