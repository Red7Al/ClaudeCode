"""P-407 (P-96 D2=A): at order time get_epic never searches IG for a ticker with no pinned or stored epic, and the
refused order is emailed to the account holder. The tickers are real members of the scanned universe (run_hvf_report)
with no epic_lookup row (project-manager register P-407, 2026-12-29). IG, Yahoo, the database and the email sender are
replaced: nothing real is read or sent. The IG market answer stands for "the search would have found something"."""
import logging

import pytest

import ig_shim
import notify
from test_ig_listing_evidence import PRU, _Db

TICKERS = ["601988.SS", "LT.NS", "TITAN.NS"]
NAMES = {"601988.SS": "Bank of China Limited", "LT.NS": "Larsen & Toubro Limited", "TITAN.NS": "Titan Company Limited"}
WHY = "no IG epic is stored for this ticker, so IG was not searched at order time; it needs a proven mapping first"
HOLDER = ["holder@example.invalid"]


@pytest.fixture
def world(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    w = {"db": _Db(), "asked": [], "epic_alerts": []}

    def get(path, params=None, version=None):
        term = params["searchTerm"] if params else path
        w["asked"].append(term)
        name = next((n for t, n in NAMES.items() if t == term or t.split(".")[0] == term), "Prudential PLC")
        return {"markets": [{**PRU, "instrumentName": name}]}

    monkeypatch.setattr(ig_shim, "get_db", lambda: w["db"])
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: NAMES.get(t, "Prudential plc"))
    monkeypatch.setattr(ig_shim, "_last_close", lambda t: [1180.0])
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: None)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: w["epic_alerts"].append(a))
    monkeypatch.setattr(ig_shim.session, "get", get)
    return w


@pytest.mark.parametrize("ticker", TICKERS)
def test_no_stored_epic_is_refused_without_asking_ig(world, ticker, caplog):
    assert ig_shim.get_epic(ticker) is None
    assert world["asked"] == [] and world["db"].writes() == [] and world["epic_alerts"] == []
    assert ig_shim.epic_missing_why(ticker) == WHY
    assert WHY in caplog.text


def test_a_stored_epic_is_still_used(world):
    world["db"] = _Db((PRU["epic"], "Prudential PLC"))
    assert ig_shim.get_epic("PRU.L") == PRU["epic"]
    assert world["asked"] == [] and world["db"].writes() == []


def test_a_pinned_epic_is_still_used(world):
    assert ig_shim.get_epic("APA") == "SA.D.APA.DAILY.IP"
    assert world["asked"] == []


@pytest.mark.parametrize("ticker", TICKERS)
def test_the_evidence_search_still_searches_and_writes_nothing(world, ticker):
    ig_shim.get_epic(ticker, store=False)
    assert world["asked"] and world["db"].writes() == []
    ig_shim.epic_missing_why(ticker)


# ---- the refused order is emailed to the account holder ------------------------------------------------------------

@pytest.fixture
def mail(world, monkeypatch):
    import trade_email
    sent = []
    monkeypatch.setattr(trade_email, "send_simple_email",
                        lambda subject, text, **k: sent.append((subject, text, k.get("recipients"))) or True)
    # The database is down for missed_trade_log: the email goes, deduplicated in this process (notify).
    import db_pool

    def down():
        raise RuntimeError("database down")

    monkeypatch.setattr(db_pool, "get_db", down)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    monkeypatch.setattr(notify, "_send", lambda *a, **k: True)
    monkeypatch.setattr(ig_shim, "_order_gate", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "check_circuit_breakers", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: list(HOLDER))
    return sent


def _place(recipients=HOLDER, **kw):
    return ig_shim.place_working_order("u1", "LT.NS", "BUY", 1.5, 3600.0, 3400.0, 4100.0, "s", "sig",
                                       good_till_days=28, proximity_pct=1.0, recipients=recipients, **kw)


def _has(text, *parts):
    missing = [p for p in parts if p not in text]
    assert not missing, (missing, text)


@pytest.mark.parametrize("ticker", TICKERS)
def test_market_order_without_an_epic_emails_the_holder_the_order(mail, world, ticker):
    assert ig_shim.open_trade("u1", ticker, "BUY", 2.0, 30.0, 90.0, "US_OPEN", "sig") is None
    assert world["asked"] == []
    [(subject, text, to)] = mail
    assert to == HOLDER and ticker in subject and "NOT placed" in subject
    _has(text, WHY, "Direction: BUY", "Order type: MARKET", "Size: 2.0", "Entry (order level): at market",
         "Stop level: 30.0 points from entry", "Take-profit (limit): 90.0 points from entry")


@pytest.mark.usefixtures("order_bindings")
def test_working_order_without_an_epic_emails_the_holder_the_order(mail, world, monkeypatch):
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    assert _place(setup={"trig_date": "2026-12-28"}) is None
    assert world["asked"] == []
    [(subject, text, to)] = mail
    assert to == HOLDER and "LT.NS" in subject
    _has(text, WHY, "triggered on 2026-12-28", "Order type: STOP/LIMIT", "Size: 1.5", "Entry (order level): 3600.0",
         "Stop level: 3400.0", "Take-profit (limit): 4100.0", "Good till: 2")


EXISTING = {"deal_id": "DIAAAA1", "direction": "BUY", "entry_level": 3500.0, "stop_level": 3300.0,
            "limit_level": 4000.0, "otype": "STOP", "good_till": None, "size": 1.5}


@pytest.mark.usefixtures("order_bindings")
def test_a_pending_order_is_left_alone_and_the_email_says_so(mail, world, monkeypatch):
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: dict(EXISTING))
    monkeypatch.setattr(ig_shim, "delete_working_order", lambda *a, **k: pytest.fail("deleted"))
    assert _place() is None
    [(_, text, to)] = mail
    assert to == HOLDER
    _has(text, "[working order amend or replace]", "was not changed or cancelled", "Entry (order level): 3600.0")


def test_the_direct_amend_emails_the_holder_the_order(mail, world, monkeypatch):
    monkeypatch.setattr(ig_shim.session, "ensure_authenticated", lambda: None)
    assert ig_shim.update_working_order("DIAAAA1", "LT.NS", "BUY", 3600.0, 3400.0, 4100.0, dict(EXISTING), "s", "u1",
                                        recipients=HOLDER) is None
    [(_, text, to)] = mail
    assert to == HOLDER
    _has(text, "[working order amend]", "was not changed or cancelled", "Entry (order level): 3600.0", "Size: 1.5")


@pytest.mark.usefixtures("order_bindings")
def test_with_no_known_holder_the_owner_is_told_without_the_order(mail, monkeypatch):
    import config
    monkeypatch.setattr(config, "EMAIL_RECIPIENTS", ["owner@example.invalid"])
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    assert _place(recipients=None) is None
    [(_, text, to)] = mail
    assert to == ["owner@example.invalid"] and "ORDER DETAILS" not in text and "3600" not in text


@pytest.mark.usefixtures("order_bindings")
@pytest.mark.parametrize("path", ["market", "working"])
def test_a_failed_alert_is_logged_as_one(mail, monkeypatch, caplog, path):
    def boom(*a, **k):
        raise RuntimeError("mailer broke")

    monkeypatch.setattr(notify, "alert_missed_trade", boom)
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    with caplog.at_level(logging.ERROR):
        if path == "market":
            assert ig_shim.open_trade("u1", "LT.NS", "BUY", 2.0, 30.0, 90.0, "US_OPEN", "sig") is None
        else:
            assert _place() is None
    assert "the refused-order alert FAILED (RuntimeError) -- nothing was emailed: mailer broke" in caplog.text


# ---- the session monitors' own market-order sizing emails the holder too ---------------------------------------------

def _rescan_signal(ticker, *a, **k):
    return {"trade_signal": True, "ticker": ticker, "direction": "BUY", "hvf_type": None, "stop_distance": 30.0,
            "signal_summary": "rescan sig", "confirmation_count": 2}


class _RunDb:
    """run_session's / intraday_signals' own database: `positions` rows as given, no trades today."""
    def __init__(self, positions=()):
        self.positions = list(positions)

    def run(self, sql, **kw):
        sql = " ".join(sql.split())
        if sql.startswith("select (select count(*)"):
            return [[0]]
        return self.positions if sql.startswith("select deal_id") else []

    def close(self):
        pass


PROFILE = {"user_id": "u1", "name": "Owner", "email": HOLDER[0], "risk_per_trade": 0.02, "paper_trade": False}


@pytest.fixture
def monitors(mail, monkeypatch):
    import sys
    import types
    import config
    import intraday_signals
    import run_session
    import signals
    macro = {"macro_gate_pass": True, "stress_size_multiplier": 1.0}
    monkeypatch.setattr(signals, "get_macro_gate", lambda *a: dict(macro))
    monkeypatch.setattr(signals, "scan_instrument", _rescan_signal)
    import social_monitor
    monkeypatch.setattr(social_monitor, "scan_social_feeds", lambda **k: None)     # no network
    monkeypatch.setattr(signals, "run_session_scan", lambda s: {
        "block_trading": False, "macro": macro, "instruments_scanned": 1,
        "trade_candidates": [_rescan_signal("LT.NS")]})
    monkeypatch.setattr(run_session, "get_user_profile", lambda *a: dict(PROFILE))
    monkeypatch.setattr(run_session, "already_ran_today", lambda s: False)
    monkeypatch.setattr(run_session, "_pool_get_db", lambda: _RunDb())
    monkeypatch.setattr(intraday_signals, "_pool_get_db", lambda: _RunDb())
    monkeypatch.setattr(config, "SESSION_INSTRUMENTS", {"US_OPEN": ["LT.NS"], "AUS_OPEN": ["LT.NS"]})
    monkeypatch.setattr(ig_shim, "health_check", lambda: {"status": "OK"})
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, "reconcile_working_orders", lambda: {"filled": 0, "cancelled": 0, "expired": 0})
    monkeypatch.setattr(ig_shim, "get_account_balance", lambda: {"available": 1000.0, "balance": 1000.0})
    monkeypatch.setattr(ig_shim, "open_trade", lambda **k: pytest.fail("an order was opened"))
    for name in ("session_summary", "session_heartbeat", "alert_system_error"):
        monkeypatch.setattr(notify, name, lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=lambda t: None))
    return mail


def _run(which):
    import intraday_signals
    import run_session
    if which == "open":
        run_session.run_session_open("US_OPEN")
    elif which == "monitor":
        run_session.run_monitor("AUS_MONITOR")
    else:
        intraday_signals.run_us_monitor(notify_slack=False)


@pytest.mark.parametrize("which", ["open", "monitor", "us_monitor"])
def test_a_monitor_order_without_an_epic_emails_the_holder_the_true_reason(monitors, world, which):
    _run(which)
    assert world["asked"] == []
    [(subject, text, to)] = monitors
    assert to == HOLDER and subject == "Order NOT placed: LT.NS BUY (NO_EPIC)"
    _has(text, WHY, "Order type: MARKET", "Stop level: 30.0 points from entry", "Size: not calculated")
    assert "margin too small" not in text.lower() and "recorded no reason" not in text


@pytest.mark.parametrize("which", ["open", "monitor", "us_monitor"])
def test_a_monitor_sizing_failure_is_emailed_as_a_failure(monitors, monkeypatch, which):
    def boom():
        raise RuntimeError("secret host detail")

    monkeypatch.setattr(ig_shim, "get_account_balance", boom)
    _run(which)
    [(subject, text, to)] = monitors
    assert to == HOLDER and "(STEP_FAILED)" in subject
    _has(text, "a step FAILED -- IG sizing raised RuntimeError")
    assert "secret host detail" not in text and "margin too small" not in text.lower()


# ---- a close whose price cannot be read is never recorded as 0.00 ----------------------------------------------------

STORED = "KA.D.PRU.DAILY.IP"
REAL_LOG_CLOSE = ig_shim._log_trade_close_to_db      # taken before the closure fixture replaces it


@pytest.fixture
def closure(monitors, monkeypatch):
    import run_session
    w = {"logged": [], "told": [], "alerts": [], "snapshots": [], "snap": {}, "history": 0.0, "epic": STORED}
    other = {"market": {"epic": "OTHER", "instrumentName": "other"},
             "position": {"dealId": "D-OTHER", "direction": "BUY"}}

    def snapshot(epic):
        w["snapshots"].append(epic)
        return w["snap"] if epic == w["epic"] else {}

    monkeypatch.setattr(run_session, "_pool_get_db", lambda: _RunDb([
        ("D1", "LT.NS", "BUY", 3500.0, 2.0, None, 3400.0, 4100.0, w["epic"], "u1")]))
    import config
    monkeypatch.setattr(config, "SESSION_INSTRUMENTS", {})
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [other])
    monkeypatch.setattr(ig_shim, "get_snapshot", snapshot)
    monkeypatch.setattr(ig_shim, "get_close_reason", lambda d: ("UNKNOWN", w["history"]))
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a: w["logged"].append(a))
    monkeypatch.setattr(notify, "trade_closed", lambda *a, **k: w["told"].append(a))
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: w["alerts"].append((a, k)))
    return w


def test_the_close_price_comes_from_the_positions_own_epic(closure, monkeypatch):
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: pytest.fail("looked the epic up again"))
    closure["snap"] = {"bid": 3600.0, "offer": 3601.0}
    _run("monitor")
    assert closure["logged"] == [("D1", 3600.0, "UNKNOWN")] and closure["alerts"] == []
    assert closure["told"][0][3:5] == (3600.0, 200.0)


def test_igs_own_close_price_is_used_as_before(closure):
    closure["history"] = 3450.0
    _run("monitor")
    assert closure["logged"] == [("D1", 3450.0, "UNKNOWN")] and closure["snapshots"] == ["OTHER"]


@pytest.mark.parametrize("epic,snap", [("", {"bid": 3600.0}), (STORED, {}), (STORED, {"bid": 0, "offer": 0})],
                         ids=["no_epic", "snapshot_failed", "snapshot_no_price"])
def test_an_unknown_close_price_is_not_recorded_and_the_holder_is_told(closure, epic, snap):
    closure["epic"], closure["snap"] = epic, snap
    _run("monitor")
    assert closure["logged"] == [] and closure["told"] == []
    [(args, kw)] = closure["alerts"]
    assert kw["recipients"] == HOLDER
    assert args[2] == "LT.NS: closed at IG but not recorded (no close price)"
    _has(args[3], "Deal D1", "BUY 2 LT.NS opened at 3500", "UNKNOWN", "Nothing was closed or changed at IG")


def test_an_unrecorded_close_is_then_recorded_once_by_reconcile_fills(closure, monkeypatch):
    """The two halves joined: the monitor writes nothing for a close with no price, and reconcile_fills, on the row it
    kept, writes one trade at IG's figures and removes the row. The close and transaction are test_reconcile_history's."""
    import account_scope
    import reconcile_fills
    import run_session
    import test_reconcile_history as h
    row = h._prow()

    class _Book(h._Ledger):
        def run(self, sql, **kw):
            text = " ".join(sql.split())
            if text.startswith("select deal_id, ticker"):
                return [(d, row["ticker"], row["direction"], row["open_price"], row["size"], row["opened_at"],
                         row["stop_loss"], row["take_profit"], row["epic"], row["user_id"]) for d in self.positions]
            if text.startswith("select (select count(*)"):
                return [[0]]
            if text.startswith("select id, user_id, epic"):     # the close logger's own read of the row
                cols = text[len("select "):text.index(" from ")].split(", ")
                return [[row[c] for c in cols]] if kw["d"] in self.positions else []
            return super().run(sql, **kw)

    book = _Book(positions={"ORDER1"})
    monkeypatch.setattr(run_session, "_pool_get_db", lambda: book)
    monkeypatch.setattr(ig_shim, "get_db", lambda: book)
    import db_pool
    monkeypatch.setattr(db_pool, "get_db", lambda: book)
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", REAL_LOG_CLOSE)
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda *a: [h.PROFILE])
    closure["epic"] = ""                     # the monitor reads no snapshot price

    _run("monitor")
    assert book.trades == [] and book.positions == {"ORDER1"} and len(closure["alerts"]) == 1
    detail = closure["alerts"][0][0][3]
    _has(detail, "normally records the close from IG's history on its next weekday run",
         "If the position is still listed after that, it needs a person.")

    plan = h._plan([h._order()], rows={d: row for d in book.positions})
    summary = {"filled": 0, "closed": 0, "errors": []}
    reconcile_fills.apply_plan(plan, "Alex", summary)
    assert summary["errors"] == [] and summary["closed"] == 1
    [trade] = book.trades
    assert (trade["deal"], trade["cid"], trade["price"], trade["pnl"]) == ("ORDER1", "CLOSE1", 1010.0, -4.75)
    assert book.positions == set()


def test_a_failed_unrecorded_close_alert_is_logged_as_one(closure, monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(notify, "alert_system_error", boom)
    _run("monitor")
    assert "the unrecorded-close alert FAILED (RuntimeError) -- nothing was emailed" in caplog.text


# ---- the sizing refusal says an older pending order may still be at IG -------------------------------------------------

def test_the_bridge_sizing_refusal_says_an_older_order_may_still_be_live(mail, world, monkeypatch):
    from test_order_emails_truthful import SGO_SIG, _bridge_gates
    _bridge_gates(monkeypatch)
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0) is None
    [(subject, text, to)] = mail
    assert to == HOLDER and subject.endswith("(NO_EPIC)")
    _has(text, WHY, "An older pending order for this instrument may remain live at IG")


def test_the_older_order_sentence_cannot_change_what_a_refusal_is_classed_as():
    assert notify._classify_missed_trade(ig_shim._OLDER_PENDING)[0] == "OTHER"


# ---- P-396's daily cap: an order with no epic is refused for the epic, once, before the cap is asked -----------------

@pytest.mark.usefixtures("order_bindings")
@pytest.mark.parametrize("path", ["market", "new", "flip", "amend"])
def test_no_epic_is_said_once_and_the_daily_cap_is_not_asked(mail, world, monkeypatch, path):
    monkeypatch.setattr(ig_shim, "_daily_cap_refusal", lambda *a, **k: pytest.fail("the daily cap was asked"))
    monkeypatch.setattr(ig_shim, "delete_working_order", lambda *a, **k: pytest.fail("deleted"))
    existing = {"new": None, "flip": dict(EXISTING, direction="SELL"), "amend": dict(EXISTING)}.get(path)
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: existing)
    if path == "market":
        assert ig_shim.open_trade("u1", "LT.NS", "BUY", 2.0, 30.0, 90.0, "US_OPEN", "sig") is None
    else:
        assert _place() is None
    [(subject, text, to)] = mail
    assert to == HOLDER and subject == "Order NOT placed: LT.NS BUY (NO_EPIC)"
    _has(text, WHY, "IG epic none confirmed for this ticker")
    assert "not looked up" not in text and "daily" not in text.lower()
