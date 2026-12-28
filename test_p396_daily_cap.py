"""P-396 (owner 2026-12-28, "8 - yes"): "Max trades per instrument / day" is enforced before every new IG order.
The real count query runs in sqlite over tables with the live column names (ah-data-dictionary); the rows are made up,
not live ones. IG, the settings store and the sender are stand-ins: nothing real is touched."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import ig_shim
import notify
import web_store
from test_order_emails_truthful import PROFILE, SGO_SIG, _bridge_gates

pytestmark = pytest.mark.usefixtures("empty_database")
P1, HOLDER = "11111111-2222-3333-4444-555555555555", "holder@example.invalid"
NOW = datetime.now(timezone.utc)
TODAY = NOW.replace(hour=0, minute=0, second=1, microsecond=0)
EARLIER = TODAY - timedelta(seconds=2)          # the day before, UTC


class Db:
    """The three trade tables and the login bindings. Any other table is unreachable, like the empty_database."""
    def __init__(self):
        self.c = sqlite3.connect(":memory:")
        self.c.create_function("now", 0, lambda: NOW.isoformat())
        self.broken = None
        for t in ("positions", "trade_log"):
            self.c.execute(f"create table {t} (id integer primary key, deal_id, ticker, user_id, paper_trade, opened_at)")
        self.c.execute("create table working_orders (id integer primary key, deal_id, fill_deal_id, ticker, user_id, "
                       "paper_trade, status, deal_ref, updated_at, placed_at, filled_at, notes, entry_level default 280.5, "
                       "stop_level default 291.0, "
                       "limit_level default 200.2, direction default 'SELL', otype, good_till, size default 1)")

    def add(self, table, ticker="ARM", user=P1, **k):
        row = {"ticker": ticker, "user_id": user, **{a: (b.isoformat() if isinstance(b, datetime) else b)
                                                     for a, b in k.items()}}
        self.c.execute(f"insert into {table} ({','.join(row)}) values ({','.join(':' + a for a in row)})", row)

    def trades(self, n, **k):
        """n trades opened and closed today. (An OPEN position stops a working order before the cap is asked.)"""
        for i in range(n):
            self.add("trade_log", deal_id=f"DEAL{i}", opened_at=TODAY, **k)

    def run(self, sql, **k):
        if "from user_profiles" in sql:
            if self.broken == "bindings":
                raise ConnectionError("pool full")
            return [("Carl", P1)]
        if self.broken == "count" and "count(distinct" in sql:
            raise ConnectionError("pool full")
        if not any(f" {t} " in " ".join(sql.split()) + " " for t in ("positions", "trade_log", "working_orders")):
            raise RuntimeError("not reachable")
        k = {a: (b.isoformat() if isinstance(b, datetime) else b) for a, b in k.items()}
        ids = k.pop("ids", ())
        k.update({f"i{n}": v for n, v in enumerate(ids)})
        sql = sql.replace("= any(:ids)", "in (" + ",".join(f":i{n}" for n in range(len(ids))) + ")")
        return self.c.execute(sql, k).fetchall()

    def close(self):
        pass


class Ig:
    """IG: a TRADEABLE market at 280/280.1; every POST is kept and accepted."""
    _account_id = "X"

    def __init__(self):
        self.posts = []

    def get(self, path, **k):
        if "/confirms/" in path:
            return {"dealStatus": "ACCEPTED", "dealId": "NEW", "level": 280.0}
        return {"snapshot": {"bid": 280.0, "offer": 280.1, "marketStatus": "TRADEABLE"}}

    def post(self, path, body=None, version=None):
        self.posts.append(body)
        return {"dealReference": "REF"}


@pytest.fixture
def w(monkeypatch):
    class World:
        db, ig, mail, deleted = Db(), Ig(), [], []
        users = {"Carl": {"settings": {"limits": {}}}}
        store_up = True

        def cap(self, value):
            self.users["Carl"]["settings"]["limits"]["max_trades_per_instrument_per_day"] = value
    world = World()
    world.users = {"Carl": {"settings": {"limits": {}}}}
    world.mail, world.deleted = [], []
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(ig_shim, "get_db", lambda: world.db)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: world.db)
    monkeypatch.setattr(web_store, "read_json_store_versioned",
                        lambda key: (True, world.users, 1) if world.store_up else (False, None, None))
    monkeypatch.setattr(ig_shim, "session", world.ig)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: "EC.D.ARM.DAILY.IP")
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ("EC.D.ARM.DAILY.IP", None))
    monkeypatch.setattr(ig_shim, "_order_gate", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "check_circuit_breakers", lambda *a, **k: (True, "OK"))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: [HOLDER])
    monkeypatch.setattr(ig_shim, "_log_working_order_to_db", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "_log_position_to_db", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim.time, "sleep", lambda s: None)

    def delete(deal_id, reason=""):
        world.deleted.append(deal_id)
        world.db.c.execute("update working_orders set status='CANCELLED' where deal_id=?", (deal_id,))
        return True
    monkeypatch.setattr(ig_shim, "delete_working_order", delete)
    monkeypatch.setattr("trade_email.send_simple_email",
                        lambda subj, text, html=None, recipients=None, **k: world.mail.append((subj, text, recipients))
                        or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    notify._EMAILED_NO_DB.clear()
    ig_shim.LAST_ORDER_SKIP.clear() if hasattr(ig_shim.LAST_ORDER_SKIP, "clear") else None
    ig_shim.order_skip_reason("ARM")
    return world


def _working(w, direction="BUY", **kw):
    levels = (280.5, 266.1, 360.2) if direction == "BUY" else (279.0, 291.0, 200.2)
    return ig_shim.place_working_order(P1, "ARM", direction, 1.5, *levels, "WEB_BRIDGE", "s", proximity_pct=5.0,
                                       recipients=[HOLDER], good_till_days=28, **kw)


def _promote(w):
    row = ("WATCH-1", None, P1, "ARM", "EC.D.ARM.DAILY.IP", "BUY", 1.5, 280.5, 266.1, 360.2, "STOP", "WEB_BRIDGE", "s",
           None, "HVF", False, None, None)
    return ig_shim._promote_watching_order(row)


def _market(w):
    return ig_shim.open_trade(user_id=P1, ticker="ARM", direction="BUY", size=1.5, stop_distance=14.4,
                              limit_distance=79.7, session_name="UK_OPEN", signal_summary="s")


PATHS = {"working": _working, "promote": _promote, "market": _market}
ENTRY_IN_EMAIL = {"working": "Entry (order level): 280.5", "promote": "Entry (order level): 280.5",
                  "market": "Entry (order level): market price"}


def _refused_with(w, path, subject_class, words):
    assert not PATHS[path](w)
    assert w.ig.posts == [], "an order reached IG"
    (subject, text, to), = w.mail
    assert subject == f"Order NOT placed: ARM BUY ({subject_class})" and to == [HOLDER]
    assert words in text and "Unclassified" not in text
    for line in ("IG epic EC.D.ARM.DAILY.IP", "Direction: BUY", "Size: 1.5", ENTRY_IN_EMAIL[path], "Stop level: ",
                 "Take-profit (limit): "):
        assert line in text, line
    assert words in ig_shim.order_skip_reason("ARM")


@pytest.mark.parametrize("path", PATHS)
def test_each_path_refuses_at_the_cap_and_emails_the_order(w, path):
    w.db.trades(5)
    _refused_with(w, path, "TRADE_CAP", "5 of 5 trades on ARM today (UTC)")


@pytest.mark.parametrize("path", PATHS)
def test_each_path_still_sends_the_order_below_the_cap(w, path):
    w.db.trades(4)
    assert PATHS[path](w)
    assert len(w.ig.posts) == 1 and w.mail == []


@pytest.mark.parametrize("saved, held, sent", [
    (35, 5, False), (35, 4, True), (0, 5, False), (0, 4, True), (None, 5, False), (None, 4, True),
    (2, 2, False), (2, 1, True), (2.0, 2, False), (1, 1, False)])
def test_the_cap_is_the_saved_number_never_above_5_and_0_or_unset_is_5(w, saved, held, sent):
    w.cap(saved)
    w.db.trades(held)
    _working(w)
    assert len(w.ig.posts) == int(sent)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("saved", [-1, "3", True, 2.5, float("nan"), float("inf")])
def test_a_saved_value_that_is_not_a_cap_refuses_and_names_it(w, path, saved):
    w.cap(saved)
    _refused_with(w, path, "TRADE_CAP_UNREAD", f"instrument / day is {saved!r}, not a whole number")


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("broken, words", [
    ("store", "the stored user settings could not be read"),
    ("count", "our record of today's trades could not be read (ConnectionError)")])
def test_a_failed_read_refuses_each_path_and_emails_the_cause(w, path, broken, words, caplog):
    if broken == "store":
        w.store_up = False
    else:
        w.db.broken = broken
    _refused_with(w, path, "TRADE_CAP_UNREAD", words)
    assert any(r.levelname == "ERROR" and "trade cap could not be checked" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("path", ["promote", "market"])
def test_unreadable_bindings_refuse(w, path):
    """(place_working_order refuses these earlier, P-368.)"""
    w.db.broken = "bindings"
    _refused_with(w, path, "TRADE_CAP_UNREAD", "the login/profile bindings could not be read (ConnectionError)")


def test_what_counts_as_a_trade(w):
    add = w.db.add
    # one deal in all three tables, with two partial closes: once
    add("working_orders", deal_id="WO1", fill_deal_id="D1", status="FILLED", placed_at=EARLIER, filled_at=TODAY)
    add("positions", deal_id="D1", opened_at=TODAY)
    add("trade_log", deal_id="D1", opened_at=TODAY)
    add("trade_log", deal_id="D1", opened_at=TODAY)
    # under the login name, not the profile id: the same account
    add("working_orders", user="Carl", deal_id="WO2", status="PENDING", placed_at=TODAY)
    # no deal id: the row itself
    add("trade_log", opened_at=TODAY)
    add("positions", opened_at=TODAY)
    for status in ("WATCHING", "CANCELLED", "EXPIRED", "DELETED"):
        add("working_orders", deal_id=status, status=status, placed_at=TODAY, filled_at=TODAY)
    add("working_orders", deal_id="OLD", status="PENDING", placed_at=EARLIER)
    add("working_orders", deal_id="OLDFILL", status="FILLED", placed_at=EARLIER, filled_at=EARLIER)
    add("working_orders", deal_id="PAPER-WO", status="PENDING", placed_at=TODAY, paper_trade=True)
    add("positions", deal_id="PAPER-1", opened_at=TODAY, paper_trade=True)
    add("trade_log", deal_id="PAPER-2", opened_at=TODAY, paper_trade=True)
    add("positions", deal_id="Y", opened_at=EARLIER)
    add("trade_log", deal_id="Y2", opened_at=EARLIER)
    for table in ("positions", "trade_log"):
        add(table, deal_id="OTHER", ticker="AAPL", opened_at=TODAY)
        add(table, deal_id="OTHERUSER", user="99999999", opened_at=TODAY)
    assert ig_shim._trades_today("ARM", ["Carl", P1]) == 4          # D1, WO2, two id-less rows
    assert ig_shim._trades_today("ARM", ["Carl", P1], "WO2") == 3


def test_a_working_order_filled_today_counts_alone(w):
    w.db.add("working_orders", deal_id="WO1", fill_deal_id="D1", status="FILLED", placed_at=EARLIER, filled_at=TODAY)
    assert ig_shim._trades_today("ARM", [P1]) == 1


def _pending_sell(w):
    w.db.add("working_orders", deal_id="OLDSELL", status="PENDING", placed_at=TODAY)


def test_a_direction_flip_at_cap_1_is_allowed(w):
    w.cap(1)
    _pending_sell(w)
    _working(w)
    assert w.deleted == ["OLDSELL"] and len(w.ig.posts) == 1 and w.mail == []


@pytest.mark.parametrize("broken", [None, "count"])
def test_a_refused_flip_leaves_the_old_order_alone(w, broken):
    w.cap(1)
    _pending_sell(w)
    w.db.trades(1)
    w.db.broken = broken
    assert _working(w) is None
    assert w.deleted == [] and w.ig.posts == []
    (subject, text, to), = w.mail
    assert "the pending SELL order was left in place, not replaced" in text and to == [HOLDER]
    assert "IG epic EC.D.ARM.DAILY.IP" in text and "Entry (order level): 280.5" in text


def test_an_amendment_is_exempt(w, monkeypatch):
    w.cap(1)
    w.db.add("working_orders", deal_id="OLDBUY", status="PENDING", placed_at=TODAY, direction="BUY")
    w.db.trades(5)
    amended = []
    monkeypatch.setattr(ig_shim, "update_working_order", lambda *a, **k: amended.append(a) or {"updated": True})
    assert _working(w) == {"updated": True}
    assert len(amended) == 1 and w.mail == []


def test_a_paper_order_is_not_capped(w):
    w.db.trades(5)
    assert _working(w, paper_trade=True)["deal_id"].startswith("PAPER-")
    assert w.mail == []


def test_a_refused_promotion_stays_watching_and_emails_once_a_day(w):
    w.db.add("working_orders", deal_id="WATCH-1", status="WATCHING", placed_at=TODAY, direction="BUY")
    w.db.trades(5)
    assert _promote(w) is False and _promote(w) is False
    assert len(w.mail) == 1 and "WATCHING order" in w.mail[0][1]
    assert w.db.c.execute("select status, deal_id from working_orders").fetchall() == [("WATCHING", "WATCH-1")]


def test_with_no_known_holder_the_owner_is_told_without_the_order(w, monkeypatch):
    from config import EMAIL_RECIPIENTS
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: None)
    w.db.trades(5)
    _market(w)
    (subject, text, to), = w.mail
    assert to == list(EMAIL_RECIPIENTS) and "ORDER DETAILS" not in text


def test_a_failed_email_still_refuses_and_says_so(w, monkeypatch, caplog):
    w.db.trades(5)
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: (_ for _ in ()).throw(OSError("smtp")))
    assert _working(w) is None and w.ig.posts == []
    assert "daily-cap refusal email failed (OSError)" in caplog.text


def test_an_actions_log_shows_neither_the_instrument_nor_the_cap(w, monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    w.db.trades(5)
    with caplog.at_level("INFO", logger="ig_shim"):
        _working(w)
    lines = [r.getMessage() for r in caplog.records if r.name == "ig_shim"]
    assert any("order refused by the daily trade cap" in m for m in lines)
    assert not any("ARM" in m or "5 of 5" in m for m in lines)


@pytest.mark.parametrize("session_name", ["WEB_BRIDGE", "WEB_MANUAL"])
def test_the_bridge_and_the_website_order_are_both_capped(w, monkeypatch, session_name):
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(ig_shim, "size_working_order", lambda t, d, e, s, tg, *a, **k: {
        "size": 1.5, "epic": "EC.D.ARM.DAILY.IP", "entry": 280.5, "stop": 266.1, "target": 360.2, "min_size": 0.1,
        "reason": ""})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "_lwr_cfg", lambda name: (False, 0.0, 0.0))
    w.users["u1"] = {}                      # a record with nothing saved: the cap is 5
    for i in range(5):
        w.db.add("trade_log", ticker="SGO.PA", user="u1", deal_id=f"D{i}", opened_at=TODAY)
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, session_name, 1.0) is None
    assert w.ig.posts == []
    assert "max trades per instrument / day reached" in ig_shim.order_skip_reason("SGO.PA")
    assert [s for s, _t, _to in w.mail] == ["Order NOT placed: SGO.PA BUY (TRADE_CAP)"]


@pytest.mark.parametrize("path", PATHS)
def test_an_account_with_no_stored_settings_record_is_refused(w, path):
    """quant-dev 2026-12-28: no record at all is not "unset"."""
    w.users = {"SomeoneElse": {"settings": {}}}
    _refused_with(w, path, "TRADE_CAP_UNREAD", "no stored settings record for this account")


@pytest.mark.parametrize("record", [{}, {"settings": {}}, {"settings": {"limits": {}}}])
def test_a_record_with_nothing_saved_is_5(w, record):
    w.users = {"Carl": record}
    w.db.trades(4)
    assert _working(w)
    assert len(w.ig.posts) == 1 and w.mail == []


@pytest.mark.parametrize("before, after", [(None, "queued "), ("earlier note", "earlier note | queued ")])
def test_a_promotion_notes_when_the_row_was_queued(w, before, after):
    w.db.add("working_orders", deal_id="WATCH-1", status="WATCHING", placed_at=EARLIER, notes=before, direction="BUY")
    assert _promote(w) is True
    (notes, placed), = w.db.c.execute("select notes, placed_at from working_orders").fetchall()
    assert notes == after + EARLIER.isoformat() and placed == NOW.isoformat()


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("damaged", [None, [], "", "text", 0, 3])
@pytest.mark.parametrize("level", ["settings", "limits"])
def test_a_damaged_block_is_refused_not_given_5(w, path, level, damaged):
    """quant-dev 2026-12-28: present but not a dict is a damaged record, not an account with nothing saved."""
    w.users["Carl"] = {"settings": damaged} if level == "settings" else {"settings": {"limits": damaged}}
    _refused_with(w, path, "TRADE_CAP_UNREAD", f"the stored {level} record for this account is damaged")


KEY = "max_trades_per_instrument_per_day"


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("record", [{}, {"settings": {}}, {"settings": {"limits": {}}},
                                    {"settings": {"limits": {KEY: None}}}, {"settings": {"limits": {KEY: 0}}}])
@pytest.mark.parametrize("held, sent", [(4, 1), (5, 0)])
def test_nothing_saved_is_5_on_each_path(w, path, record, held, sent):
    w.users["Carl"] = record
    w.db.trades(held)
    PATHS[path](w)
    assert len(w.ig.posts) == sent

