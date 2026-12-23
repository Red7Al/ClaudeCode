"""Specialist cases for remove_instruments.py (P-18), added by the test specialist 2026-12-02.

Each closes a mutant the author's tests let survive, or a failure path with a real failing step: a refused IG login,
no trading login, a session that cannot be opened, a lineage that git cannot find, a reordered or duplicated list, an
edit that cannot be made. Reuses the `world` fixture of test_remove_instruments (offline; get_epic/search/POST raise).
"""
import pathlib
import re
import shutil
import subprocess

import pytest

import account_scope
import ig_shim
import remove_instruments as ri
import run_hvf_report
from hvf_web import order_bridge
from test_remove_instruments import EPIC, ROOT, _Db, _rows, _run, world  # noqa: F401  (world is a fixture)

REAL_ACTING = ig_shim.acting_session


def _unchanged(fn):
    before = pathlib.Path(ri.REPORT).read_bytes()
    rc = fn()
    assert pathlib.Path(ri.REPORT).read_bytes() == before, "run_hvf_report.py was edited"
    return rc


# ------------------------------------------------------------------------------------------ the confirm refusals
def test_a_reordered_confirm_list_is_refused(world, capsys):
    assert _unchanged(lambda: _run("--confirm", "FOUR.L,3IN.L", tickers="3IN.L,FOUR.L")) == 1
    assert "not identical" in capsys.readouterr().out


def test_a_repeated_ticker_is_refused_before_anything_is_read(world, monkeypatch, capsys):
    monkeypatch.setattr(ri, "gather", lambda *a: pytest.fail("gather reached on a refused list"))
    assert _unchanged(lambda: _run("--confirm", "3IN.L,3IN.L", tickers="3IN.L,3IN.L")) == 1
    assert "REFUSED: --tickers needs at least one distinct ticker" in capsys.readouterr().out


def test_an_empty_reason_is_refused(world, capsys):
    rc = _unchanged(lambda: ri.main(["--market", "FTSE 250", "--tickers", "3IN.L", "--reason", "  ",
                                     "--confirm", "3IN.L"]))
    assert rc == 1 and "--reason must not be empty" in capsys.readouterr().out


def test_an_unknown_market_is_refused_naming_it(world, capsys):
    rc = _unchanged(lambda: ri.main(["--market", "FTSE 350", "--tickers", "3IN.L", "--reason", "x",
                                     "--confirm", "3IN.L"]))
    assert rc == 1 and "unknown market 'FTSE 350'" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------ UNKNOWN, each real cause
def test_refused_ig_login_is_unknown_and_confirm_refuses(world, monkeypatch, capsys):
    monkeypatch.setattr(ig_shim, "login_for_job", lambda job: "IG LOGIN REFUSED (HTTP 401)")
    r = _rows()[0]
    assert r["verdict"] == "UNKNOWN" and any("IG LOGIN REFUSED (HTTP 401)" in u for u in r["unknowns"]), r
    assert _unchanged(lambda: _run("--confirm", "3IN.L")) == 1
    assert "REFUSED: not every ticker is CLEAR" in capsys.readouterr().out


def test_no_trading_login_is_unknown(world, monkeypatch):
    monkeypatch.setattr(account_scope, "trading_logins", lambda: [])
    r = _rows()[0]
    assert r["verdict"] == "UNKNOWN" and "IG: no trading login to read" in r["unknowns"], r


def test_a_session_that_cannot_open_is_unknown_naming_the_login(world, monkeypatch):
    """The real acting_session, real failing step: session_for has no session for a login with no credentials."""
    monkeypatch.setattr(ig_shim, "acting_session", REAL_ACTING)
    monkeypatch.setattr(account_scope, "trading_logins", lambda: ["Alex", "Rich"])
    owner = ig_shim.session
    monkeypatch.setattr(ig_shim, "session_for", lambda login=None: None if login == "Rich" else owner)
    r = _rows()[0]
    assert r["verdict"] == "UNKNOWN", r
    assert any(u.startswith("Rich: RuntimeError: Rich has no IG credentials") for u in r["unknowns"]), r["unknowns"]
    assert r["ig"]["Alex"] == "none"


def test_lineage_not_found_is_unknown(world, monkeypatch):
    def none(t):
        raise ri.RemovalError(f"no commit ever added {t!r} to run_hvf_report.py")
    monkeypatch.setattr(ri, "lineage", none)
    r = _rows()[0]
    assert r["verdict"] == "UNKNOWN" and any("lineage: RemovalError: no commit ever added" in u for u in r["unknowns"])


def test_ig_working_orders_unreadable_is_unknown(world, monkeypatch):
    def down():
        raise TimeoutError("IG read timed out")
    monkeypatch.setattr(ig_shim, "get_working_orders", down)
    r = _rows()[0]
    assert r["verdict"] == "UNKNOWN" and any("IG working orders could not be read" in u and "[TimeoutError]" in u for u in r["unknowns"]), r


# ------------------------------------------------------------------------------------------ BLOCKED, each source named
def test_ig_working_order_blocks_naming_the_source(world, monkeypatch):
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [{"workingOrderData": {"epic": EPIC}}])
    r = _rows()[0]
    assert r["verdict"] == "BLOCKED" and any("Alex: IG working order" == b for b in r["blocks"]), r["blocks"]


class _DbRow(_Db):
    def run(self, sql, **k):
        if "from working_orders where status" in sql:
            return [("3IN.L",)]
        return super().run(sql, **k)


def test_working_orders_row_blocks_naming_the_source(world, monkeypatch):
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _DbRow(), raising=False)
    r = _rows()[0]
    assert r["verdict"] == "BLOCKED"
    assert any("working_orders row (PENDING/WATCHING)" in b for b in r["blocks"]), r["blocks"]


def test_sources_does_not_change_the_return_value(world, monkeypatch):
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _DbRow(), raising=False)
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [{"market": {"epic": EPIC}}])
    src = {}
    assert order_bridge._already_working("Alex") == order_bridge._already_working("Alex", sources=src) == {"3IN.L"}
    assert src == {"3IN.L": ["working_orders row (PENDING/WATCHING)", "IG open position"]}


# ------------------------------------------------------------------------------------------ nothing written
class _ReadOnlyDb(_Db):
    seen = []

    def run(self, sql, **k):
        _ReadOnlyDb.seen.append(sql)
        assert re.match(r"\s*select\b", sql, re.I), f"not a read: {sql[:80]}"
        return super().run(sql, **k)


def test_a_clear_run_only_selects(world, monkeypatch):
    _ReadOnlyDb.seen = []
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _ReadOnlyDb(), raising=False)
    assert _run() == 0
    assert _ReadOnlyDb.seen and all(re.match(r"\s*select\b", s, re.I) for s in _ReadOnlyDb.seen)
    removed_sql = [s for s in _ReadOnlyDb.seen if "from epic_lookup_removed" in s]
    assert removed_sql and all("cleared_at is null" in s for s in removed_sql), "a cleared removed row is not a block"


def test_no_confirm_line_is_offered_unless_every_ticker_is_clear(world, monkeypatch, capsys):
    monkeypatch.setattr(ig_shim, "live_tickers", lambda: {"FOUR.L"})
    assert _run(tickers="3IN.L,FOUR.L") == 2
    out = capsys.readouterr().out
    assert "NOT CLEAR: no --confirm line is offered" in out and "CONFIRM:" not in out


def test_the_removal_list_is_gitignored():
    p = subprocess.run(["git", "check-ignore", "-q", str(pathlib.Path(ri.OUT_DIR) / "removal-20261202.list")],
                       cwd=ROOT, capture_output=True, text=True)
    assert p.returncode == 0, f"ChangeRequests/removal-*.list would be tracked: {p.stderr}"


def test_the_sql_names_columns_the_schema_defines():
    """Static check of db_facts' SQL against the declared schema (the live database is a manual check)."""
    src = "".join((ROOT / f).read_text(encoding="utf-8")
                  for f in ("supabase_schema.sql", "run_schema.py", "auto_close_failed_opens.py"))
    for table in ri.HISTORY + ("epic_lookup",):
        m = re.search(rf"create table if not exists {table}\s*\(", src, re.I)
        body = src[m.end():].split("create table", 1)[0].lower() if m else ""
        assert re.search(r"^\s*ticker\s+text\b", body, re.M), f"{table}: no declared ticker column"
    assert re.search(r"\border_hold\b", src) and re.search(r"epic_lookup_removed ADD COLUMN IF NOT EXISTS cleared_at",
                                                           src)
    for col in ("removed_at", "reason", "epic"):
        assert re.search(rf"epic_lookup_removed \([^)]*\b{col}\b", src), col


# ------------------------------------------------------------------------------------------ an edit that cannot be made
def test_an_edit_that_cannot_be_made_leaves_the_file_intact(tmp_path):
    """edit_source raising (here: the ticker twice in the list) must not leave run_hvf_report.py truncated."""
    copy = tmp_path / "run_hvf_report.py"
    shutil.copy(ROOT / "run_hvf_report.py", copy)
    text = copy.read_text(encoding="utf-8").replace('"FOUR.L",', '"FOUR.L", "FOUR.L",', 1)
    copy.write_text(text, encoding="utf-8")
    original = copy.read_bytes()
    with pytest.raises(ri.RemovalError, match="2 times"):
        ri.apply_edit(str(copy), "FTSE 250", ["FOUR.L"], {"FOUR.L": "x"})
    assert copy.read_bytes() == original, f"file now {len(copy.read_bytes())} bytes, was {len(original)}"


def test_a_ticker_held_in_two_markets_is_not_cleared(world, monkeypatch):
    """REMOVED must never name a ticker still scanned (test_remove_instruments pins it); a share in two indices
    removed from one stays scanned, so the confirmed run must not record it as removed."""
    uni = {m: list(ts) for m, ts in run_hvf_report.UNIVERSE.items()}
    uni["FTSE 100"].append("3IN.L")
    monkeypatch.setattr(ri, "load_universe", lambda path=None: uni)
    assert _rows()[0]["verdict"] != "CLEAR"
