"""remove_instruments.py (P-18): read-only checks, then one confirmed edit of run_hvf_report.py.

Offline: the database is a fake like test_order_bridge._stub_db, IG's reads are stubs, and get_epic, search and
every IG POST are set to RAISE, so a run that reaches for any of them fails the test. The golden fixtures are the
FTSE250 list of 5861063^ and 5861063 as `git show` printed them (CI clones are shallow, so git is not asked).
"""
import contextlib
import pathlib
import shutil

import pytest

import account_scope
import ig_shim
import remove_instruments as ri
import run_hvf_report
from hvf_web import order_bridge

ROOT = pathlib.Path(__file__).parent
EPIC = "KA.D.TIN.DAILY.IP"
REAL_LOAD = ri.load_universe


class _Db:
    def __init__(self, held_epics=()):
        self.held = held_epics

    def run(self, sql, **k):
        if "union all" in sql:
            return []                                              # no history rows
        if "from epic_lookup_removed" in sql:
            return []
        if "order_hold from epic_lookup" in sql:
            return [("3IN.L", EPIC, None)]
        if "from epic_lookup where epic" in sql:
            return [("3IN.L", EPIC)] if EPIC in k["e"] else []
        if "from working_orders where status" in sql:
            return []
        raise AssertionError(sql)

    def close(self):
        pass


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A clear world: DB empty, one trading login, IG holds nothing, nothing can search or POST at IG."""
    def boom(*a, **k):
        raise AssertionError("remove_instruments reached IG for more than a read")
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(), raising=False)
    monkeypatch.setattr(ig_shim, "live_tickers", lambda: set())
    monkeypatch.setattr(ig_shim, "login_for_job", lambda job: None)
    monkeypatch.setattr(ig_shim, "acting_session", lambda login=None: contextlib.nullcontext())
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, "get_epic", boom)
    monkeypatch.setattr(ig_shim, "search_markets", boom, raising=False)
    monkeypatch.setattr(ig_shim.session, "post", boom, raising=False)
    monkeypatch.setattr(account_scope, "trading_logins", lambda: ["Alex"])
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda owner=None: ["p1"])
    monkeypatch.setattr(account_scope, "row_identities", lambda owner=None: ["Alex", "p1"])
    monkeypatch.setattr(ri, "lineage", lambda t: "8f348d1 Expand FTSE250")
    monkeypatch.setattr(ri, "load_universe", lambda path=None: {m: list(ts) for m, ts in run_hvf_report.UNIVERSE.items()})
    monkeypatch.setattr(ri, "OUT_DIR", str(tmp_path / "out"))
    copy = tmp_path / "run_hvf_report.py"
    shutil.copy(ROOT / "run_hvf_report.py", copy)
    monkeypatch.setattr(ri, "REPORT", str(copy))
    return copy


def _rows(tickers=("3IN.L",), market="FTSE 250"):
    return ri.gather(market, list(tickers))[1]


def _run(*extra, tickers="3IN.L"):
    return ri.main(["--market", "FTSE 250", "--tickers", tickers, "--reason", "IG does not list it 2026-12-02", *extra])


def test_clear_ticker_gets_the_confirm_line(world, capsys):
    assert _run() == 0
    out = capsys.readouterr().out
    assert "| CLEAR" in out and '--confirm "3IN.L"' in out
    n = len(run_hvf_report.FTSE250)     # live size, so the next removal does not break this pin
    assert f"FTSE 250: {n} -> {n - 1} (target 250)" in out


def test_held_ig_position_is_blocked_naming_login_and_source(world, monkeypatch):
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(), raising=False)
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [{"market": {"epic": EPIC}}])
    r = _rows()[0]
    assert r["verdict"] == "BLOCKED"
    assert any("Alex" in b and "IG open position" in b for b in r["blocks"]), r["blocks"]


def test_ig_read_failing_is_unknown_and_confirm_refuses(world, monkeypatch, capsys):
    def down():
        raise ConnectionError("IG 503")
    monkeypatch.setattr(ig_shim, "get_open_positions", down)
    r = _rows()[0]
    assert r["verdict"] == "UNKNOWN"
    assert any("Alex" in u and "ConnectionError: IG 503" in u for u in r["unknowns"]), r["unknowns"]
    before = pathlib.Path(ri.REPORT).read_text(encoding="utf-8")
    assert _run("--confirm", "3IN.L") == 1
    assert "REFUSED: not every ticker is CLEAR" in capsys.readouterr().out
    assert pathlib.Path(ri.REPORT).read_text(encoding="utf-8") == before


def test_database_down_is_named_and_confirm_refuses(world, monkeypatch, capsys):
    def down(*a, **k):
        raise OSError("db down")
    monkeypatch.setattr("db_pool.get_db", down, raising=False)
    r = _rows()[0]
    assert r["verdict"] == "UNKNOWN" and any("database: OSError: db down" in u for u in r["unknowns"]), r["unknowns"]
    before = pathlib.Path(ri.REPORT).read_text(encoding="utf-8")
    assert _run("--confirm", "3IN.L") == 1
    assert pathlib.Path(ri.REPORT).read_text(encoding="utf-8") == before


def test_a_different_confirm_list_is_refused(world, capsys):
    before = pathlib.Path(ri.REPORT).read_text(encoding="utf-8")
    assert _run("--confirm", "3IN.L,FOUR.L", tickers="3IN.L") == 1
    assert "not identical" in capsys.readouterr().out
    assert pathlib.Path(ri.REPORT).read_text(encoding="utf-8") == before


def test_ticker_not_in_the_named_market_is_blocked(world):
    r = _rows(("AAPL",))[0]
    assert r["verdict"] == "BLOCKED" and "not in FTSE 250" in r["blocks"][0]


def test_confirmed_run_edits_only_the_named_ticker_and_records_it(world, monkeypatch):
    monkeypatch.setattr(ri, "load_universe", REAL_LOAD)
    assert _run("--confirm", "3IN.L") == 0
    text = pathlib.Path(ri.REPORT).read_text(encoding="utf-8")
    assert '"3IN.L": "' in text.split("REMOVED = {")[1]
    after = REAL_LOAD()
    assert "3IN.L" not in after["FTSE 250"] and len(after["FTSE 250"]) == len(run_hvf_report.FTSE250) - 1
    assert {m: ts for m, ts in after.items() if m != "FTSE 250"} ==         {m: ts for m, ts in run_hvf_report.UNIVERSE.items() if m != "FTSE 250"}


def test_bby_pair_loses_only_the_named_one(tmp_path):
    """BBY.L (FTSE 100) and BBY (S&P 500) are different instruments (test_universe_markets)."""
    copy = tmp_path / "run_hvf_report.py"
    shutil.copy(ROOT / "run_hvf_report.py", copy)
    ri.apply_edit(str(copy), "FTSE 100", ["BBY.L"], {"BBY.L": "2026-12-02 | test | entered x"})
    after = ri.load_universe(str(copy))
    assert "BBY.L" not in after["FTSE 100"] and "BBY" in after["S&P 500"]
    assert len(after["FTSE 100"]) == len(run_hvf_report.UNIVERSE["FTSE 100"]) - 1
    assert after["FTSE 250"] == run_hvf_report.UNIVERSE["FTSE 250"]


def test_edit_that_changes_more_than_the_list_is_restored(tmp_path, monkeypatch):
    copy = tmp_path / "run_hvf_report.py"
    shutil.copy(ROOT / "run_hvf_report.py", copy)
    original = copy.read_text(encoding="utf-8")
    monkeypatch.setattr(ri, "edit_source", lambda text, m, t, r: text.replace('"3IN.L", ', "").replace('"AAS.L", ', ""))
    with pytest.raises(ri.RemovalError, match="file restored"):
        ri.apply_edit(str(copy), "FTSE 250", ["3IN.L"], {"3IN.L": "x"})
    assert copy.read_text(encoding="utf-8") == original


def test_golden_the_edit_reproduces_commit_5861063():
    eight = ["AML.L", "BSIF.L", "CHRY.L", "GBG.L", "IEM.L", "IPF.L", "JTC.L", "MSLH.L"]
    fx = ROOT / "tests_fixtures"
    before = (fx / "ftse250_before_5861063.txt").read_text(encoding="utf-8")
    want = (fx / "ftse250_after_5861063.txt").read_text(encoding="utf-8")
    got = ri.edit_source(before, "FTSE 250", eight, {t: f"2026-12-01 | x | entered 8f348d1" for t in eight})

    def lines(t):
        return [l for l in t.split("FTSE250 = [")[1].split("\n]")[0].splitlines() if l.lstrip().startswith('"')]
    assert lines(got) == lines(want)
    assert all(f'"{t}": ' in got.split("REMOVED = {")[1] for t in eight)


def test_edit_refuses_a_ticker_that_is_not_exactly_once(tmp_path):
    with pytest.raises(ri.RemovalError, match="0 times"):
        ri.edit_source((ROOT / "tests_fixtures" / "ftse250_after_5861063.txt").read_text(encoding="utf-8"),
                       "FTSE 250", ["AML.L"], {"AML.L": "x"})


def test_strict_raises_on_unreadable_positions_and_default_still_fails_open(monkeypatch):
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda owner=None: ["p1"])
    monkeypatch.setattr(account_scope, "row_identities", lambda owner=None: ["Alex", "p1"])
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(), raising=False)
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])

    def down():
        raise ConnectionError("IG 503")
    monkeypatch.setattr(ig_shim, "get_open_positions", down)
    assert order_bridge._already_working("Alex") == set()
    with pytest.raises(order_bridge.IdentityUnresolved, match="ConnectionError: IG 503"):
        order_bridge._already_working("Alex", strict=True)


def test_nothing_removed_is_still_in_the_universe_with_or_without_its_suffix():
    scanned = {t for ts in run_hvf_report.UNIVERSE.values() for t in ts}
    assert run_hvf_report.REMOVED, "the record exists"
    assert not set(run_hvf_report.REMOVED) & scanned
    assert not {t.split(".")[0] for t in run_hvf_report.REMOVED} & scanned, "a suffix-less copy would scan it again"


def test_live_database_row_blocks(world, monkeypatch):
    monkeypatch.setattr(ig_shim, "live_tickers", lambda: {"3IN.L"})
    r = _rows()[0]
    assert r["verdict"] == "BLOCKED" and any(b.startswith("database: live") for b in r["blocks"]), r["blocks"]


def test_edit_drops_a_ticker_alone_on_its_line_and_keeps_crlf():
    src = 'FTSE250 = [\r\n    "A.L", "B.L",\r\n    "C.L",\r\n    "D.L",\r\n]\r\n\r\nUNIVERSE = {"FTSE 250": FTSE250,}\r\n'
    got = ri.edit_source(src, "FTSE 250", ["C.L", "B.L"], {"C.L": "x", "B.L": "y"})
    assert got.startswith('FTSE250 = [\r\n    "A.L",\r\n    "D.L",\r\n]\r\n')
    assert "\n" not in got.replace("\r\n", "") and '    "C.L": "x",' in got
