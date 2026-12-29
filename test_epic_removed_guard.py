"""P-25/P-26: get_epic Step 1c (epic_lookup_removed) and the migrations that create the table.
Fixture rows are live epic_lookup_removed rows read 2026-11-22 (SHOP, 7270.T)."""
import ast
import datetime as dt
import logging
import pathlib
import subprocess

import pytest

import ig_shim
import run_schema

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)

UTC = dt.timezone.utc
SHOP_ROW = [dt.datetime(2026, 11, 8, 12, 42, 4, 230517, tzinfo=UTC),
            "P-02 2026-11-08: IG 'Shopify Inc (CA)' at 21047/21047 is not Shopify Inc. at 148.91",
            "KN.D.SHOPCN.DAILY.IP"]
OLDER_ROW = [dt.datetime(2026, 11, 7, 8, 11, 20, tzinfo=UTC), "older removal", "UA.D.OLD.DAILY.IP"]
MARKET = {"epic": "UA.D.SHOPUS.DAILY.IP", "instrumentName": "Shopify Inc", "expiry": "DFB", "instrumentType": "SHARES", "bid": 148.9, "offer": 149.0}


class _Db:
    def __init__(self, removed=(), raises=None):
        self.removed, self.raises, self.sql, self.params = list(removed), raises, [], []

    def run(self, sql, **kw):
        self.sql.append(sql)
        if sql.startswith("insert into epic_lookup"):
            return [(kw["v_ticker"],)]                 # cache_epic: one row written
        if sql.startswith("select removed_at"):
            self.params.append(kw)
            if self.raises:
                raise self.raises
            return self.removed          # the SQL itself filters cleared rows and takes the newest: fake returns what it would
        return []

    def close(self):
        pass


def _removed_sql(db):
    return " ".join([x for x in db.sql if x.startswith("select removed_at")][0].split()).lower()


@pytest.fixture
def wired(monkeypatch):
    monkeypatch.setattr(ig_shim, "_EPIC_VERIFIED_OVERRIDES", {})
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Shopify Inc.")
    monkeypatch.setattr(ig_shim, "_last_close", lambda t: [148.9])
    monkeypatch.setattr(ig_shim, "EPIC_REMOVED_WOULD_REFUSE", 0)
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    searches = []
    monkeypatch.setattr(ig_shim.session, "get",
                        lambda path, params=None, version=None: searches.append(path) or {"markets": [MARKET]})
    alerts = []
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: alerts.append((a, k)))

    def wire(db, enforce=False):
        monkeypatch.setattr(ig_shim, "get_db", lambda: db)
        monkeypatch.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", enforce)
        return searches, alerts
    return wire


def test_uncleared_row_logs_in_log_only_mode_and_still_searches(wired, caplog, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # what a run outside Actions logs; Actions hides names (P-308)
    searches, alerts = wired(_Db([SHOP_ROW]))
    with caplog.at_level(logging.WARNING):
        assert ig_shim.get_epic("SHOP") == "UA.D.SHOPUS.DAILY.IP"
    assert "instrument-master has not cleared it, so IG was not searched" in caplog.text
    assert "KN.D.SHOPCN.DAILY.IP was removed from the cache as the wrong instrument on 2026-11-08" in caplog.text
    assert ig_shim.EPIC_REMOVED_WOULD_REFUSE == 1 and searches and not alerts


def test_uncleared_row_refuses_in_enforce_mode_without_searching(wired):
    searches, alerts = wired(_Db([SHOP_ROW]), enforce=True)
    assert ig_shim.get_epic("SHOP") is None
    why = ig_shim.epic_missing_why("SHOP")
    assert "KN.D.SHOPCN.DAILY.IP was removed from the cache as the wrong instrument" in why and "IG was not searched" in why
    assert not searches and len(alerts) == 1 and not alerts[0][1].get("always")


def test_cleared_row_or_no_row_resolves(wired):
    db = _Db([])                     # the query keeps only cleared_at is null rows: a cleared row comes back as no row
    searches, _ = wired(db, enforce=True)
    assert ig_shim.get_epic("SHOP") == "UA.D.SHOPUS.DAILY.IP"
    assert searches, "IG must be searched when nothing uncleared is held"
    assert "cleared_at is null" in _removed_sql(db) and db.params[0] == {"t": "SHOP"}


def test_two_removals_one_cleared_uses_the_newest_uncleared_row(wired):
    db = _Db([SHOP_ROW])
    wired(db, enforce=True)
    assert ig_shim.get_epic("SHOP") is None
    q = _removed_sql(db)
    assert "cleared_at is null order by removed_at desc limit 1" in q


@pytest.mark.parametrize("enforce", [False, True])
def test_read_error_fails_safe_and_shows_only_the_exception_type(wired, caplog, enforce):
    secret = "relation epic_lookup_removed does not exist host=db.secret.example"
    searches, _ = wired(_Db(raises=RuntimeError(secret)), enforce=enforce)
    with caplog.at_level(logging.WARNING):
        got = ig_shim.get_epic("SHOP")
    if enforce:
        assert got is None and not searches
        why = ig_shim.epic_missing_why("SHOP")
        assert "epic_lookup_removed could not be read (RuntimeError; the log has the full error)" in why
        assert "secret.example" not in why
    else:
        assert searches and "could not be read (RuntimeError)" in caplog.text
        assert "secret.example" not in caplog.text


def test_pin_bypasses_the_guard(wired, monkeypatch):
    db = _Db([SHOP_ROW])
    wired(db, enforce=True)
    monkeypatch.setattr(ig_shim, "_EPIC_VERIFIED_OVERRIDES", {"SHOP": "UA.D.SHOPUS.DAILY.IP"})
    assert ig_shim.get_epic("SHOP") == "UA.D.SHOPUS.DAILY.IP"
    assert not [s for s in db.sql if s.startswith("select removed_at")]


def test_cache_hit_is_untouched(wired):
    class _Hit(_Db):
        def run(self, sql, **kw):
            if sql.startswith("select epic, description, order_hold from epic_lookup"):
                return [("UA.D.SHOPUS.DAILY.IP", "Shopify Inc", None)]
            return super().run(sql, **kw)
    db = _Hit([SHOP_ROW])
    wired(db, enforce=True)
    assert ig_shim.get_epic("SHOP") == "UA.D.SHOPUS.DAILY.IP"
    assert not [s for s in db.sql if s.startswith("select removed_at")]


# ---- migrations ----
def _sql(prefix):
    return [s for n, s in run_schema.MIGRATIONS if n.startswith(prefix)]


def test_migrations_create_the_table_rls_columns_and_index_idempotently():
    stmts = _sql("epic_lookup_removed")
    assert len(stmts) == 5
    names = [n for n, _ in run_schema.MIGRATIONS if n.startswith("epic_lookup_removed")]
    assert names[0].endswith("create") and names[-1].endswith("add order_hold")
    create, rls, cols, idx, hold = [s.upper() for s in stmts]
    assert create.startswith("CREATE TABLE IF NOT EXISTS EPIC_LOOKUP_REMOVED") and "PRIMARY KEY" not in create
    assert "ENABLE ROW LEVEL SECURITY" in rls
    assert cols.count("ADD COLUMN IF NOT EXISTS") == 2 and "CLEARED_AT" in cols and "CLEARED_NOTE" in cols
    assert idx.startswith("CREATE INDEX IF NOT EXISTS EPIC_LOOKUP_REMOVED_TICKER_OPEN_IDX")
    assert "WHERE CLEARED_AT IS NULL" in idx
    assert hold.endswith("ADD COLUMN IF NOT EXISTS ORDER_HOLD TEXT")
    for s in create, rls, cols, idx, hold:
        assert not any(w in s for w in ("DROP ", "DELETE ", "TRUNCATE", "UPDATE "))


# ---- added by the independent test specialist 2026-11-22 ----------------------------------------------------------------
def test_the_shipped_default_is_enforce_and_the_query_is_keyed_on_the_ticker_alone(wired):
    # the fixture sets the flag per test, so the shipped value is read from the source
    src = open(ig_shim.__file__, encoding="utf-8").read()
    assert "\nEPIC_REMOVED_ENFORCE = True\n" in src.replace("\r\n", "\n")
    db = _Db([])
    wired(db)
    ig_shim.get_epic("SHOP")
    assert "where ticker = :t and cleared_at is null" in _removed_sql(db) and " epic " not in _removed_sql(db).split("where")[1]


class DatabaseError(Exception):
    """pg8000's name for a server error; its text names the missing column and the host."""


@pytest.mark.parametrize("enforce", [False, True])
def test_before_the_migration_a_missing_cleared_at_column_fails_safe_with_the_type_only(wired, caplog, enforce):
    err = DatabaseError({"S": "ERROR", "C": "42703", "M": 'column "cleared_at" does not exist', "host": "db.secret.example"})
    searches, _ = wired(_Db(raises=err), enforce=enforce)
    with caplog.at_level(logging.WARNING):
        got = ig_shim.get_epic("SHOP")
    if enforce:
        assert got is None and "DatabaseError" in ig_shim.epic_missing_why("SHOP")
    else:
        assert got == "UA.D.SHOPUS.DAILY.IP" and searches                 # today's behaviour: carries on and searches
        assert "DatabaseError" in caplog.text and "cleared_at" not in caplog.text and "secret.example" not in caplog.text


def test_enforce_read_error_log_line_carries_no_error_text(wired, caplog, monkeypatch):
    """The order page forwards getMessage of every line naming the ticker: the type only there, the cause in exc_info."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # what a run outside Actions logs; Actions hides names (P-308)
    err = RuntimeError("host=db.secret.example password=s3cret")
    wired(_Db(raises=err), enforce=True)
    with caplog.at_level(logging.INFO):
        assert ig_shim.get_epic("SHOP") is None
    assert not any("secret" in r.getMessage() for r in caplog.records)
    [read_error] = [r for r in caplog.records if r.exc_info]
    assert read_error.exc_info[1] is err and read_error.levelno == logging.ERROR
    assert read_error.getMessage() == ("get_epic SHOP: refused -- epic_lookup_removed could not be read (RuntimeError), "
                                       "so IG was not searched")


# ---- 2026-12-01: the block is enforced; the read-only evidence search, get_epic(store=False), is exempt ------------------
@pytest.mark.parametrize("rows,error", [([SHOP_ROW], None), ([], RuntimeError("boom"))], ids=["uncleared row", "read error"])
def test_the_evidence_search_is_not_stopped_and_the_ordering_lookup_still_is(wired, rows, error):
    db = _Db(rows, raises=error)
    searches, alerts = wired(db, enforce=True)
    assert ig_shim.get_epic("SHOP", store=False) == "UA.D.SHOPUS.DAILY.IP"
    assert searches and not alerts and not [s for s in db.sql if not s.startswith("select")]
    searched = len(searches)
    assert ig_shim.get_epic("SHOP") is None
    assert len(searches) == searched


def test_only_the_evidence_job_asks_for_the_unblocked_search():
    """store=False skips the removed-epic block, so no code that can order may pass it."""
    root = pathlib.Path(ig_shim.__file__).parent
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "*.py"], cwd=root, capture_output=True,
                           text=True, check=True).stdout.splitlines()
    found = []
    for name in files:
        if pathlib.PurePosixPath(name).name.startswith("test_") or not (root / name).is_file():
            continue
        text = (root / name).read_text(encoding="utf-8-sig", errors="replace")
        if "get_epic" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            called = getattr(node.func, "id", getattr(node.func, "attr", None))
            if called == "get_epic" and (len(node.args) > 1 or any(k.arg in ("store", None) for k in node.keywords)):
                found.append(name)
    assert found == ["run_ig_listing_evidence.py"]
