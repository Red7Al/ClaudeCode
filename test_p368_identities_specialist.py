"""P-368, test specialist, second review: the duplicate checks' own SQL, a login with two profiles, the refusal email."""
import sqlite3

import pytest

import account_scope
import ig_shim
import notify

pytestmark = pytest.mark.usefixtures("empty_database")
P1, P2 = "11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"


class Db:
    """Executes the real where clauses in sqlite ("= any(:ids)" is written out as an in-list, which sqlite has)."""
    def __init__(self, bindings=(("Carl", P1), ("Carl", P2)), pending=(), positions=()):
        self.bindings, self.c = bindings, sqlite3.connect(":memory:")
        self.c.execute("create table positions (deal_id, ticker, user_id)")
        self.c.execute("create table working_orders (deal_id, ticker, user_id, status, entry_level default 280.5, "
                       "stop_level default 266.1, limit_level default 360.2, direction default 'BUY', otype, good_till, "
                       "size default 1, placed_at default 1)")
        self.c.executemany("insert into positions values (?,?,?)", positions)
        self.c.executemany("insert into working_orders (deal_id, ticker, user_id, status) values (?,?,?,?)", pending)

    def run(self, sql, **k):
        if "from user_profiles" in sql:
            return self.bindings if self.bindings is None else list(self.bindings)
        for i, v in enumerate(k.pop("ids", ())):
            k[f"i{i}"] = v
        sql = sql.replace("= any(:ids)", "in (" + ", ".join(f":{n}" for n in k if n[0] == "i") + ")")
        return self.c.execute(sql, k).fetchall()

    def close(self):
        pass


@pytest.fixture
def place(monkeypatch):
    def go(db, uid=P1, **kw):
        reached = []
        monkeypatch.setattr("db_pool.get_db", lambda *a, **k: db)
        monkeypatch.setattr(ig_shim, "get_db", lambda *a, **k: db)
        monkeypatch.setattr(ig_shim, "get_epic", lambda t: "EPIC")

        class S:
            _account_id = "X"

            def get(self, *a, **k):
                reached.append(a[0])
                raise RuntimeError("stop at the IG read")
        monkeypatch.setattr(ig_shim, "session", S())
        monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: go.mail.append((a, k)))
        ig_shim.place_working_order(uid, "ARM", "BUY", 1.0, 280.5, 266.1, 360.2, "WEB_BRIDGE", "limits rvol=1/2",
                                    good_till_days=28, proximity_pct=5.0, **kw)
        return bool(reached)
    go.mail = []
    return go


@pytest.mark.parametrize("held", ["Carl", P1, P2])
@pytest.mark.parametrize("acting", ["Carl", P1, P2])
def test_every_identity_of_a_login_sees_every_other(place, held, acting):
    assert place(Db(pending=[("D", "ARM", held, "PENDING")]), acting) is False
    assert place(Db(positions=[("P", "ARM", held)]), acting) is False


@pytest.mark.parametrize("row", [("D", "AAPL", P1, "PENDING"), ("D", "ARM", "Alex", "PENDING"), ("D", "ARM", P1, "EXPIRED")])
def test_another_instrument_another_login_or_a_finished_order_does_not_stop_it(place, row):
    assert place(Db(pending=[row])) is True


def test_a_binding_read_with_no_result_set_refuses(place):
    assert place(Db(bindings=None)) is False
    assert "bindings could not be read (RuntimeError)" in ig_shim.order_skip_reason("ARM")


def test_an_empty_binding_table_is_an_answer_not_a_failure(place):
    assert place(Db(bindings=()), "Rich") is True


def test_a_refusal_with_no_known_holder_carries_no_order_details(place):
    from config import EMAIL_RECIPIENTS
    place(Db(bindings=None), recipients=None)
    (args, kw), = place.mail
    assert kw["recipients"] == list(EMAIL_RECIPIENTS) and kw["order"] is None and args[3] == ""


def test_a_failed_refusal_email_still_refuses(place, monkeypatch, caplog):
    db = Db(bindings=None)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: db)
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: (_ for _ in ()).throw(OSError("smtp")))
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: pytest.fail("went on towards IG"))
    assert ig_shim.place_working_order(P1, "ARM", "BUY", 1.0, 280.5, 266.1, 360.2, "WEB_BRIDGE", "s") is None
    assert "refused-order alert FAILED (OSError)" in caplog.text
