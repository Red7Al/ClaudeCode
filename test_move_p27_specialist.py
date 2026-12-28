"""Test-specialist cases for move_p27_epic_rows.py (P-27, 2026-12-28): the REAL remove_instruments.ig_checks,
account_scope and order_bridge._already_working over the author's sqlite tables. Only IG's HTTP answer and the IG login
are stubbed, so a failure here is a real step failing, not a canned refusal."""
import contextlib

import pytest

import ig_shim
import move_p27_epic_rows as mv
from test_move_p27_epic_rows import ROWS, Db

ALEX, RICH = "770a76b5-0e84-460b-b575-186c724dabdd", "11111111-2222-3333-4444-555555555555"


class FullDb(Db):
    """Db plus what the IG check reads: user_profiles and working_orders.user_id. `down` = SQL text whose first
    `times` runs fail (a dropped connection that then recovers)."""
    def __init__(self, down=None, times=1, **kw):
        super().__init__(**kw)
        self.con.create_function("btrim", 1, lambda s: s and s.strip())
        self.con.execute("alter table working_orders add column user_id text")
        self.con.execute("create table user_profiles (login text, id text)")
        self.con.executemany("insert into user_profiles values (?,?)", [("Alex", ALEX), ("Rich", RICH)])
        self.down, self.times, self.closed, self.sql = down, times, 0, []

    def run(self, sql, **kw):
        self.sql.append(sql)
        if self.down and self.down in sql and self.times:
            self.times -= 1
            raise RuntimeError("connection reset by peer")
        return super().run(sql.replace("order by ctid", "order by rowid"), **kw)

    def close(self):
        self.closed += 1


@pytest.fixture
def live(monkeypatch):
    """go(db, ig, *args): ig = {login: {path: list or exception}}; a login not named holds nothing."""
    def go(db, ig, *args):
        acting = []

        @contextlib.contextmanager
        def session(login=None):
            acting.append(login)
            yield

        def ig_list(path, version, key):
            answer = ig.get(acting[-1], {}).get(path, [])
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr("db_pool.get_db", lambda *a, **k: db)
        monkeypatch.setattr(ig_shim, "get_db", lambda *a, **k: db)
        monkeypatch.setattr(ig_shim, "login_for_job", lambda job: None)
        monkeypatch.setattr(ig_shim, "acting_session", session)
        monkeypatch.setattr(ig_shim, "_ig_list", ig_list)
        monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: None)
        return mv.main(list(args)), acting
    return go


ORDER = [{"workingOrderData": {"epic": "KA.D.SDR.DAILY.IP"}, "marketData": {"instrumentName": "Schroders PLC"}}]
HELD = [{"market": {"epic": "KA.D.BEZ.DAILY.IP", "instrumentName": "Beazley PLC"}, "position": {}}]


def test_every_bound_login_is_read_before_the_move(live):
    db = FullDb()
    rc, acting = live(db, {}, "--apply")
    assert rc == 0 and acting == ["Alex", "Rich"]
    assert db.state()[0] == [] and len(db.state()[1]) == 3
    assert db.closed


@pytest.mark.parametrize("ig,why", [
    ({"Rich": {"/workingorders": ORDER}}, "Rich: SDR.L is at IG or on our book (IG working order)"),
    ({"Rich": {"/positions": HELD}}, "Rich: BEZ.L is at IG or on our book (IG open position)"),
    ({"Rich": {"/positions": RuntimeError("IG 503")}}, "Rich: UNKNOWN: IdentityUnresolved: IG open positions could not be read"),
    ({"Alex": {"/workingorders": RuntimeError("IG 503")}}, "Alex: UNKNOWN: IdentityUnresolved: IG working orders could not be read"),
], ids=["order", "position", "positions unread", "orders unread"])
def test_what_ig_really_answers_refuses(live, capsys, ig, why):
    db = FullDb()
    before = db.state()
    assert live(db, ig, "--apply")[0] == 2
    assert db.state() == before
    out = capsys.readouterr().out
    assert "REFUSED, nothing moved" in out and why in out


def test_an_unread_login_list_refuses(live, capsys):
    """account_scope answers a failed user_profiles read with its built-in floor (Alex only). One dropped read, then a
    healthy database: Rich, who holds BEZ.L at IG, is never asked. The script promises "every trading login"."""
    db = FullDb(down="from user_profiles", times=1)
    before = db.state()
    rc, acting = live(db, {"Rich": {"/positions": HELD}}, "--apply")
    assert db.state() == before, f"rows moved after asking only {acting}"
    assert rc in (1, 2)


@pytest.mark.parametrize("table,rc", [("select ticker, epic from epic_lookup ", 1), ("from epic_lookup_removed", 1),
                                      ("from working_orders where (ticker", 1), ("select ticker, epic from positions", 1),
                                      ("insert into", 1), ("begin", 1)])
def test_a_failing_statement_moves_nothing_and_names_the_step(live, capsys, table, rc):
    db = FullDb(down=table)
    before = db.state()
    assert live(db, {}, "--apply")[0] == rc
    assert db.state() == before and not db.con.in_transaction
    assert "FAILED while moving the rows: RuntimeError: connection reset by peer" in capsys.readouterr().out


@pytest.mark.parametrize("sql,why", [
    ("select ticker, epic from epic_lookup ", "epic_lookup rows"), ("from epic_lookup_removed", "UNKNOWN"),
    ("from working_orders where (ticker", "UNKNOWN"), ("select ticker, epic from positions", "UNKNOWN"),
    ("insert into", "inserted into"), ("delete from", "deleted from")])
def test_a_read_with_no_result_set_is_not_no_rows(live, capsys, sql, why):
    db = FullDb()
    before = db.state()
    db.fail = (sql, None)
    assert live(db, {}, "--apply")[0] == 2
    assert db.state() == before and not db.con.in_transaction
    assert why in capsys.readouterr().out


def test_the_checks_run_inside_the_transaction_and_a_dry_run_opens_none(live):
    db = FullDb()
    live(db, {}, "--apply")
    tx = db.sql[db.sql.index("begin"):]
    assert tx[-1] == "commit" and sum("from positions where ticker" in s for s in tx) == 1
    dry = FullDb()
    assert live(dry, {})[0] == 0
    assert not [s for s in dry.sql if s.split()[0] in ("begin", "insert", "delete", "update", "commit")]


def test_no_database_connection_is_named(live, monkeypatch, capsys):
    monkeypatch.setattr(mv.ri, "ig_checks", lambda: {"Alex": {}})

    def refuse(*a, **k):
        raise RuntimeError("pool full")
    monkeypatch.setattr("db_pool.get_db", refuse)
    assert mv.main(["--apply"]) == 1
    assert "FAILED while connecting to the database: RuntimeError: pool full" in capsys.readouterr().out


@pytest.mark.parametrize("status", ["PENDING", "WATCHING", "READY", "SUBMITTED", "pending", "", None])
def test_any_status_not_known_finished_refuses(live, status):
    db = FullDb(orders=[(9, "SDR", None, status)])
    assert live(db, {}, "--apply")[0] == 2


@pytest.mark.parametrize("status", ["FILLED", "CANCELLED", "EXPIRED", "DELETED"])
def test_a_finished_order_does_not_block(live, status):
    assert live(FullDb(orders=[(9, "SDR.L", ROWS[1][1], status)]), {}, "--apply")[0] == 0


def test_a_second_run_refuses(live, capsys):
    db = FullDb()
    assert live(db, {}, "--apply")[0] == 0
    after = db.state()
    assert live(db, {}, "--apply")[0] == 2
    assert db.state() == after


def test_the_list_is_the_approved_three():
    assert mv.TICKERS == ["BEZ.L", "SDR.L", "SNR.L"]


@pytest.mark.parametrize("flags,rc,step", [([], 1, "checking the database"), (["--apply"], 1, "moving the rows")])
def test_the_step_is_named_and_the_connection_closed_once(monkeypatch, capsys, flags, rc, step):
    db = FullDb(down="from positions")
    monkeypatch.setattr(mv.ri, "ig_checks", lambda: {"Alex": {}})
    monkeypatch.setattr(mv, "unchecked", lambda ig: [])    # its read opens and closes a connection of its own
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: db)
    assert mv.main(flags) == rc and db.closed == 1
    assert f"FAILED while {step}: RuntimeError: connection reset by peer" in capsys.readouterr().out
