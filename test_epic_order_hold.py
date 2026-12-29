"""epic_lookup.order_hold: get_epic refuses a held ticker and the missed-order messages carry the hold text.
Rows are live epic_lookup rows read 2026-11-30 (2502.T and 3407.T share one epic); order_hold is the runbook's text."""
import sqlite3

import pytest

import ig_shim
import notify
import run_schema

pytestmark = pytest.mark.usefixtures('live_search', "empty_database", "order_bindings")

HOLD = "2026-11-30: stored IG epic not confirmed as this instrument; blocked until corrected"
ROWS = {"2502.T": ("AJ.D.3407JT.DAILY.IP", "Asahi Kasei Corp", HOLD),
        "3407.T": ("AJ.D.3407JT.DAILY.IP", "Asahi Kasei Corp", None)}


class _Db:
    def __init__(self, raises=None):
        self.raises, self.sql = raises, []

    def run(self, sql, **kw):
        self.sql.append(sql)
        if self.raises:
            raise self.raises
        if "from epic_lookup where" in sql:
            row = ROWS[kw["t"]]
            return [row if "order_hold" in sql else row[:2]]
        return []

    def close(self):
        pass


@pytest.fixture
def db(monkeypatch):
    fake = _Db()
    monkeypatch.setattr(ig_shim, "get_db", lambda: fake)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Asahi Kasei Corporation")
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: pytest.fail("IG must not be called"))
    return fake


def test_a_held_ticker_gets_no_epic_and_says_why(db):
    assert ig_shim.get_epic("2502.T") is None
    assert ig_shim.epic_missing_why("2502.T") == f"order hold: {HOLD}"
    assert len(db.sql) == 1                      # nothing purged, nothing searched


def test_the_ticker_sharing_the_held_epic_is_still_returned(db):
    assert ig_shim.get_epic("3407.T") == "AJ.D.3407JT.DAILY.IP"


def test_a_database_error_raises(db):
    db.raises = RuntimeError("pool full")
    with pytest.raises(RuntimeError, match="pool full"):
        ig_shim.get_epic("2502.T")


@pytest.mark.parametrize("tag", ["", "[working order] "])
def test_the_missed_order_alert_is_the_hold_alone(db, monkeypatch, tag):
    got = []
    import config_store
    monkeypatch.setattr(config_store, "get_disabled_markets", lambda strict=False: [])   # P-118: gate fails closed
    monkeypatch.setattr(notify, "alert_missed_trade", lambda t, d, reason, *a, **k: got.append(reason))
    monkeypatch.setattr(ig_shim, "check_circuit_breakers", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    common = dict(user_id="u1", ticker="2502.T", direction="BUY", size=1.0, session_name="WEB_BRIDGE",
                  signal_summary="s")
    if tag:
        assert ig_shim.place_working_order(entry_level=100.0, stop_level=95.0, limit_level=130.0, watch=False,
                                           **common) is None
    else:
        assert ig_shim.open_trade(stop_distance=1.0, limit_distance=2.0, **common) is None
    assert got == [f"{tag}order hold: {HOLD}"]
    assert notify._classify_missed_trade(got[0])[0] == "ORDER_HOLD"  # paged, not silenced


def test_the_sizing_refusal_carries_the_hold(db):
    r = ig_shim.size_working_order("2502.T", "BUY", 150.0, 140.0, 170.0, {"risk_per_trade": 0.02})
    assert r["size"] == 0.0
    assert f"order hold: {HOLD}" in r["reason"] and "no IG epic" not in r["reason"]
    assert notify._classify_missed_trade(r["reason"])[0] == "ORDER_HOLD"


def test_the_migration_adds_a_nullable_column():
    assert ("epic_lookup: add order_hold",
            "ALTER TABLE epic_lookup ADD COLUMN IF NOT EXISTS order_hold text") in run_schema.MIGRATIONS


# The WATCHING promotion places from the epic stored on the row, without get_epic.
def _promote(monkeypatch):
    got, posts = [], []
    monkeypatch.setattr("config_store.get_disabled_markets", lambda strict=False: [])   # P-137: promotion is gated
    monkeypatch.setattr(notify, "alert_missed_trade", lambda t, d, reason, *a, **k: got.append((reason, k)))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.invalid"])
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: {"snapshot": {"bid": 99.0, "offer": 99.0}})
    monkeypatch.setattr(ig_shim.session, "post", lambda *a, **k: posts.append(k) or {})
    row = ("WATCH-1", None, "Alex", "2502.T", "AJ.D.3407JT.DAILY.IP", "BUY", 1.0, 100.0, 95.0, 130.0, "STOP",
           "WEB_BRIDGE", "s", None, "HVF", False, None, None)
    return ig_shim._promote_watching_order(row), got, posts


def test_a_held_watching_row_is_not_promoted_and_the_holder_is_told(db, monkeypatch):
    ok, got, posts = _promote(monkeypatch)
    assert ok is False and posts == []
    reason, kw = got[0]
    assert reason == f"[watching order] order hold: {HOLD}"
    assert kw["email"] and kw["recipients"] == ["holder@example.invalid"] and kw["order"]["ticker"] == "2502.T"


def test_promotion_fails_closed_when_the_hold_cannot_be_read(db, monkeypatch):
    db.raises = RuntimeError("pool full host=db.secret.example")
    ok, got, posts = _promote(monkeypatch)
    assert ok is False and posts == []
    assert "could not be read (RuntimeError" in got[0][0] and "secret.example" not in got[0][0]


def test_an_unheld_watching_row_still_reaches_ig(db, monkeypatch):
    """Test specialist 2026-11-30: kills 'always refuse' -- 3407.T shares the held epic and must still be placed."""
    monkeypatch.setattr("config_store.get_disabled_markets", lambda strict=False: [])   # P-137: promotion is gated
    got, posts = [], []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: got.append(a))
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: {"snapshot": {"bid": 99.0, "offer": 99.0}})
    monkeypatch.setattr(ig_shim.session, "post", lambda *a, **k: posts.append(k) or {})
    row = ("WATCH-2", None, "Alex", "3407.T", "AJ.D.3407JT.DAILY.IP", "BUY", 1.0, 100.0, 95.0, 130.0, "STOP",
           "WEB_BRIDGE", "s", None, "HVF", False, None, None)
    ig_shim._promote_watching_order(row)
    assert got == [] and len(posts) == 1 and posts[0]["body"]["epic"] == "AJ.D.3407JT.DAILY.IP"


# ---- a held row moved to epic_lookup_removed keeps its hold. sqlite runs the real query over both tables. ----
class _Sql:
    def __init__(self, cached=(), removed=()):
        self.con = sqlite3.connect(":memory:")
        self.con.execute("create table epic_lookup (ticker text, epic text, description text, order_hold text)")
        self.con.execute("create table epic_lookup_removed (ticker text, epic text, description text, removed_at text, "
                         "reason text, cleared_at text, order_hold text)")
        self.con.executemany("insert into epic_lookup values (?,?,?,?)", cached)
        self.con.executemany("insert into epic_lookup_removed values (?,?,?,?,?,?,?)", removed)

    def run(self, sql, **kw):
        return self.con.execute(sql, kw).fetchall()

    def close(self):
        pass


def _moved(cleared=None, hold=HOLD):
    return ("2502.T", "AJ.D.3407JT.DAILY.IP", "Asahi Kasei Corp", "2026-11-30", "moved", cleared, hold)


KEPT = ("3407.T",) + ROWS["3407.T"]


def _use(monkeypatch, fake):
    monkeypatch.setattr(ig_shim, "get_db", lambda: fake)


def test_a_moved_held_row_still_refuses_and_ig_is_never_searched(db, monkeypatch):
    _use(monkeypatch, _Sql([KEPT], [_moved()]))
    assert ig_shim.get_epic("2502.T") is None
    assert ig_shim.epic_missing_why("2502.T") == f"order hold: {HOLD}"
    assert ig_shim.get_epic("3407.T") == "AJ.D.3407JT.DAILY.IP"


def test_the_hold_wins_over_a_row_that_has_come_back(db, monkeypatch):
    _use(monkeypatch, _Sql([("2502.T",) + ROWS["3407.T"]], [_moved()]))
    assert ig_shim.get_epic("2502.T") is None
    assert ig_shim.epic_missing_why("2502.T") == f"order hold: {HOLD}"


@pytest.mark.parametrize("removed", [_moved(cleared="2026-12-01"), _moved(hold=None)])
def test_a_cleared_or_unheld_removed_row_is_no_hold_and_no_cached_match(db, monkeypatch, removed):
    _use(monkeypatch, _Sql([], [removed]))
    assert ig_shim._epic_row("2502.T") == ([], None)


def test_a_moved_held_watching_row_is_not_promoted(db, monkeypatch):
    _use(monkeypatch, _Sql([], [_moved()]))
    ok, got, posts = _promote(monkeypatch)
    assert ok is False and posts == []
    assert got[0][0] == f"[watching order] order hold: {HOLD}"


def test_the_migration_adds_the_removed_table_hold_after_the_table_is_created():
    names = [n for n, _ in run_schema.MIGRATIONS]
    assert ("epic_lookup_removed: add order_hold",
            "ALTER TABLE epic_lookup_removed ADD COLUMN IF NOT EXISTS order_hold text") in run_schema.MIGRATIONS
    assert names.index("epic_lookup_removed: create") < names.index("epic_lookup_removed: add order_hold")


def test_an_empty_hold_on_a_removed_row_is_no_hold_and_no_epicless_cached_row(db, monkeypatch):
    # Test specialist 2026-11-30: '' passes "order_hold is not null" but is no hold (as on epic_lookup); the epic-less
    # removed row must never be returned as a cached row (rows[0][0] would be None).
    _use(monkeypatch, _Sql([], [_moved(hold="")]))
    assert ig_shim._epic_row("2502.T") == ([], None)
