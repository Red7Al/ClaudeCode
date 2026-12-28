"""move_p27_epic_rows.py (P-27). sqlite runs the script's real SQL over both tables; IG is a stub.
The epic_lookup rows and working_orders row 355 are the live rows, read 2026-12-28 (read-only)."""
import re
import sqlite3

import pytest

import account_scope
import move_p27_epic_rows as mv
import remove_instruments as ri

ROWS = [("BEZ.L", "KA.D.BEZ.DAILY.IP", "Beazley PLC", None, "SHARES", "2026-07-13 17:30:59.220270+00:00", None),
        ("SDR.L", "KA.D.SDR.DAILY.IP", "Schroders PLC", None, "SHARES", "2026-07-13 17:35:24.115747+00:00", None),
        ("SNR.L", "KA.D.SNR.DAILY.IP", "Senior PLC", None, "SHARES", "2026-07-13 17:50:20.232857+00:00", None)]
ORDER_355 = (355, "SNR.L", "KA.D.SNR.DAILY.IP", "EXPIRED")


class Db:
    """pg8000's run() over sqlite: `= any(:x)` becomes `in (...)`."""
    def __init__(self, rows=ROWS, orders=(ORDER_355,), positions=(), removed=()):
        self.con = sqlite3.connect(":memory:", isolation_level=None)
        self.con.create_function("now", 0, lambda: "NOW")
        self.con.execute("create table epic_lookup (ticker text, epic text, description text, currency text, "
                         "market_type text, last_seen text, order_hold text)")
        self.con.execute("create table epic_lookup_removed (ticker text, epic text, description text, currency text, "
                         "market_type text, last_seen text, removed_at text, reason text, cleared_at text, "
                         "cleared_note text, order_hold text)")
        self.con.execute("create table working_orders (id integer, ticker text, epic text, status text)")
        self.con.execute("create table positions (ticker text, epic text)")
        self.con.executemany("insert into epic_lookup values (?,?,?,?,?,?,?)", rows)
        self.con.executemany("insert into working_orders values (?,?,?,?)", orders)
        self.con.executemany("insert into positions values (?,?)", positions)
        self.con.executemany("insert into epic_lookup_removed (ticker) values (?)", [(t,) for t in removed])
        self.fail = None                  # (text in the SQL, exception or rows to answer with)

    def run(self, sql, **kw):
        if self.fail and self.fail[0] in sql:
            if isinstance(self.fail[1], Exception):
                raise self.fail[1]
            return self.fail[1]

        names = dict.fromkeys(re.findall(r"= any\(:(\w+)\)", sql))
        lists = {n: kw[n] for n in names}
        sql = re.sub(r"= any\(:(\w+)\)", lambda m: "in (" + ",".join(
            f":{m.group(1)}{i}" for i in range(len(lists[m.group(1)]))) + ")", sql)
        for n in names:
            kw.pop(n)
            kw.update({f"{n}{i}": v for i, v in enumerate(lists[n])})
        return self.con.execute(sql, kw).fetchall()

    def close(self):
        pass

    def state(self):
        return (self.con.execute("select * from epic_lookup order by ticker").fetchall(),
                self.con.execute("select * from epic_lookup_removed order by ticker").fetchall())


@pytest.fixture
def run(monkeypatch):
    def go(db, *args, ig=None, bound=("Alex",)):
        def bindings(strict=False):
            assert strict, "the floor must never answer this read"
            if isinstance(bound, Exception):
                raise bound
            return {login: ("profile",) for login in bound}
        monkeypatch.setattr(account_scope, "_load_bindings", bindings)
        monkeypatch.setattr("db_pool.get_db", lambda *a, **k: db)
        monkeypatch.setattr(ri, "ig_checks", lambda: {"Alex": {}} if ig is None else ig)
        return mv.main(list(args))
    return go


def test_dry_run_is_the_default_and_writes_nothing(run, capsys):
    db = Db()
    before = db.state()
    assert run(db) == 0
    assert db.state() == before
    assert "DRY RUN CLEAR" in capsys.readouterr().out


def test_apply_moves_all_seven_columns_with_removed_at_reason_and_cleared_at_null(run, capsys):
    db = Db()
    assert run(db, "--apply") == 0
    cached, removed = db.state()
    assert cached == []
    assert removed == [r[:6] + ("NOW", mv.REASON, None, None, r[6]) for r in ROWS]
    assert "MOVED" in capsys.readouterr().out


def test_other_tickers_rows_are_left_alone(run):
    other = ("AZN.L", "KA.D.AZN.DAILY.IP", "AstraZeneca PLC", None, "SHARES", "x", None)
    db = Db(rows=ROWS + [other])
    assert run(db, "--apply") == 0
    assert db.state()[0] == [other]


REFUSALS = {
    "two rows only": (dict(rows=ROWS[:2]), "expected exactly BEZ.L, SDR.L, SNR.L, got 2"),
    "a ticker twice": (dict(rows=ROWS + ROWS[:1]), "got 4"),
    "already moved": (dict(removed=["SDR.L"]), "already holds: SDR.L"),
    "pending order": (dict(orders=[(355, "SNR.L", "KA.D.SNR.DAILY.IP", "PENDING")]), "id 355 SNR.L PENDING"),
    "watching, bare": (dict(orders=[(1, "BEZ", None, "WATCHING")]), "id 1 BEZ WATCHING"),
    "ready": (dict(orders=[(2, "SDR.L", None, "READY")]), "id 2 SDR.L READY"),
    "no status": (dict(orders=[(3, "SDR.L", None, None)]), "id 3 SDR.L"),
    "order by epic": (dict(orders=[(4, "OTHER", "KA.D.BEZ.DAILY.IP", "PENDING")]), "id 4 OTHER PENDING"),
    "position": (dict(positions=[("SNR.L", "KA.D.SNR.DAILY.IP")]), "position SNR.L"),
    "position by epic": (dict(positions=[("OTHER", "KA.D.SDR.DAILY.IP")]), "position OTHER"),
}


@pytest.mark.parametrize("flags", [[], ["--apply"]], ids=["dry", "apply"])
@pytest.mark.parametrize("name", REFUSALS)
def test_database_refusals_move_nothing(run, capsys, name, flags):
    setup, why = REFUSALS[name]
    db = Db(**setup)
    before = db.state()
    assert run(db, *flags) == 2
    assert db.state() == before
    out = capsys.readouterr().out
    assert "REFUSED, nothing moved" in out and why in out


@pytest.mark.parametrize("ig,why", [
    ({"Alex": {"BEZ.L": ["IG open position"]}}, "Alex: BEZ.L is at IG or on our book (IG open position)"),
    ({"Alex": {}, "Rich": {"SNR": ["IG working order"]}}, "Rich: SNR is at IG"),
    ({"Alex": {}, "Rich": "UNKNOWN: RuntimeError: IG 500"}, "Rich: UNKNOWN: RuntimeError: IG 500"),
    ({"IG login": "UNKNOWN: IG LOGIN REFUSED"}, "IG LOGIN REFUSED"),
    ({}, "no trading login"),
])
def test_ig_refusals_move_nothing(run, capsys, ig, why):
    db = Db()
    before = db.state()
    assert run(db, "--apply", ig=ig) == 2
    assert db.state() == before
    assert why in capsys.readouterr().out


@pytest.mark.parametrize("flags", [[], ["--apply"]], ids=["dry", "apply"])
def test_a_bound_login_ig_was_not_asked_about_refuses(run, capsys, flags):
    db = Db()
    before = db.state()
    assert run(db, *flags, bound=("Alex", "Rich")) == 2
    assert db.state() == before
    assert "REFUSED, nothing moved: IG was not checked for Rich (checked: Alex)" in capsys.readouterr().out


def test_an_unreadable_binding_list_moves_nothing_and_is_named(run, capsys):
    db = Db()
    before = db.state()
    assert run(db, "--apply", bound=RuntimeError("connection reset")) == 1
    assert db.state() == before
    assert "FAILED while reading the login bindings: RuntimeError: connection reset" in capsys.readouterr().out


@pytest.mark.parametrize("flags,word", [([], "DRY RUN CLEAR"), (["--apply"], "MOVED")], ids=["dry", "apply"])
def test_success_names_the_logins_checked(run, capsys, flags, word):
    assert run(Db(), *flags, ig={"Rich": {}, "Alex": {}}, bound=("Alex", "Rich")) == 0
    out = capsys.readouterr().out
    assert word in out and "IG checked for: Alex, Rich" in out and "profile" not in out


@pytest.mark.parametrize("verb,short,why", [
    ("insert into", [["BEZ.L"], ["SDR.L"]], "inserted into epic_lookup_removed"),
    ("delete from", [["BEZ.L"], ["SDR.L"]], "deleted from epic_lookup"),
])
def test_a_short_insert_or_delete_is_rolled_back(run, capsys, verb, short, why):
    db = Db()
    before = db.state()
    db.fail = (verb, short)
    assert run(db, "--apply") == 2
    assert db.state() == before and not db.con.in_transaction
    assert why in capsys.readouterr().out


def test_a_failing_delete_rolls_the_insert_back_and_names_the_cause(run, capsys):
    db = Db()
    before = db.state()
    db.fail = ("delete from", RuntimeError("deadlock detected"))
    assert run(db, "--apply") == 1
    assert db.state() == before and not db.con.in_transaction
    assert "FAILED while moving the rows: RuntimeError: deadlock detected" in capsys.readouterr().out


@pytest.mark.parametrize("sql,why", [("rollback", "ROLLBACK also failed"), ("commit", "COMMIT failed")])
def test_a_failed_rollback_or_commit_says_to_check_both_tables(run, capsys, sql, why):
    db = Db(rows=ROWS if sql == "commit" else ROWS[:2])
    db.fail = (sql, RuntimeError("connection lost"))
    assert run(db, "--apply") == 1
    out = capsys.readouterr().out
    assert why in out and "connection lost" in out and "SELECT both tables" in out


def test_an_order_hold_travels_with_its_row(run):
    """The live three carry none; a hold set before the run must not be dropped (it blocks orders wherever it sits)."""
    held = ROWS[0][:6] + ("2026-12-28 held",)
    db = Db(rows=[held] + ROWS[1:])
    assert run(db, "--apply") == 0
    assert [r[10] for r in db.state()[1]] == ["2026-12-28 held", None, None]
