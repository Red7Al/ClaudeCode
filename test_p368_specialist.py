"""P-368, test specialist: which rows a manual order's duplicate checks can see. No IG, no database: fakes only."""
import sqlite3

import pytest

import account_scope
import ig_shim
import trading_limits
from hvf_web import server

pytestmark = pytest.mark.usefixtures("empty_database")
OWNER_ID = "770a76b5-0e84-460b-b575-186c724dabdd"
CARL_ID = "11111111-2222-3333-4444-555555555555"


class Book:
    """working_orders / positions / user_profiles as rows; refuses the binding read while `down`."""
    def __init__(self, rows=(), positions=()):
        self.rows, self.positions, self.down = list(rows), list(positions), False

    def run(self, sql, **k):
        if "from user_profiles" in sql:
            if self.down:
                raise ConnectionError("pool full")
            return [("Alex", OWNER_ID), ("Carl", CARL_ID)]
        want = k.get("u", k.get("ids", ()))
        want = {want} if isinstance(want, str) else set(want)
        if "from positions" in sql:
            c = sqlite3.connect(":memory:")            # the query itself is executed, so its where clause is tested
            c.execute("create table positions (deal_id text, ticker text, user_id text)")
            c.executemany("insert into positions values (?, ?, ?)", self.positions)
            return c.execute(sql, k).fetchall()
        if "from   working_orders" in sql:
            return [(d, 280.5, 266.1, 360.2, "BUY", "STOP", None, 1.0, "PENDING")
                    for d, t, u in self.rows if t == k["t"] and u in want]
        return []

    def close(self):
        pass


@pytest.fixture
def place(monkeypatch):
    import run_session
    monkeypatch.setattr(run_session, "get_user_profile", lambda user_id=OWNER_ID: {"user_id": user_id, "name": "Owner"})
    monkeypatch.setattr(server._wu, "email_for", lambda n: None)
    monkeypatch.setattr(server._wu, "get_settings", lambda n: {})
    monkeypatch.setattr(account_scope, "_cache", {"at": 0.0, "map": None})

    def go(book, login):
        reached = []
        monkeypatch.setattr("db_pool.get_db", lambda *a, **k: book)
        monkeypatch.setattr(ig_shim, "get_db", lambda *a, **k: book)
        monkeypatch.setattr(ig_shim, "get_epic", lambda t: "EPIC")

        class S:
            _account_id = "X"
            def get(self, *a, **k):
                reached.append(a[0])
                raise RuntimeError("stop at the IG read")
        monkeypatch.setattr(ig_shim, "session", S())
        import notify
        monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: None)
        ig_shim.place_working_order(server._order_profile(login)["user_id"], "ARM", "BUY", 1.0, 280.5, 266.1, 360.2,
                                    "WEB_MANUAL", "s", good_till_days=28, proximity_pct=5.0)
        return bool(reached)          # True: past both duplicate checks, on its way to IG
    return go


def test_no_rows_goes_on_to_ig(place):
    assert place(Book(), "Carl") is True


@pytest.mark.parametrize("login, uid", [("Alex", OWNER_ID), ("Carl", CARL_ID), ("Rich", "Rich")])
def test_the_logins_own_pending_order_stops_a_second(place, login, uid):
    assert place(Book(rows=[("D1", "ARM", uid)]), login) is False


@pytest.mark.parametrize("login, uid", [("Alex", OWNER_ID), ("Carl", CARL_ID)])
def test_the_logins_own_open_position_stops_an_order(place, login, uid):
    assert place(Book(positions=[("P1", "ARM", uid)]), login) is False


@pytest.mark.parametrize("login", ["Carl", "Rich"])
def test_the_owners_order_and_position_do_not_touch_another_login(place, login):
    assert place(Book(rows=[("D1", "ARM", OWNER_ID)], positions=[("P1", "ARM", OWNER_ID)]), login) is True


def test_a_failed_binding_read_never_lets_a_bound_login_order_twice(place):
    book = Book(rows=[("D1", "ARM", CARL_ID)])
    book.down = True
    assert place(book, "Carl") is False


def test_an_order_recorded_under_the_login_name_is_still_seen_once_a_profile_is_bound(place):
    assert place(Book(rows=[("D1", "ARM", "Carl")]), "Carl") is False


def test_a_login_with_no_email_does_not_send_its_order_emails_to_the_owner(monkeypatch, place):
    monkeypatch.setattr(server._wu, "email_for", lambda n: "owner@example.test" if n == "Alex" else None)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: Book())
    assert ig_shim._profile_recipients(server._order_profile("Rich")) is None


def test_setup_between_the_two_rulebooks(monkeypatch, place):
    """Documents the changed number: Rich, nothing saved, is judged on the code defaults."""
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: Book())
    login = trading_limits.login_for_profile(server._order_profile("Rich"))
    assert login == "Rich" and trading_limits.user_limits(login) == trading_limits.limit_defaults()


def test_sequence_second_order_after_a_binding_blip(place, monkeypatch):
    """Order 1 is recorded under the id the code itself chose; five minutes later the binding read fails once."""
    book = Book()
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: book)
    first = server._order_profile("Carl")["user_id"]
    book.rows.append(("D1", "ARM", first))
    monkeypatch.setattr(account_scope, "_cache", {"at": 0.0, "map": None})
    book.down = True
    assert place(book, "Carl") is False


def test_a_position_on_another_instrument_does_not_stop_the_order(place):
    assert place(Book(positions=[("P1", "AAPL", OWNER_ID)]), "Alex") is True
