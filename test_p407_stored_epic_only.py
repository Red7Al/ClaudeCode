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
