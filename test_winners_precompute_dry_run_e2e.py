"""P-423: the real `run_winners_precompute.py --dry-run` writes nothing. Test specialist 2026-12-29.

test_winners_precompute.py stubs the builders, so a write made inside them would not show there. Here the real main(),
snapshot load, builders and stores run in their own process; only the edges are replaced: the Postgres driver (records
every statement, answers the reads), the snapshot download and the network. An audit hook records every file opened for
writing, created, renamed or removed. HVF_LIVE=1, so db_pool's own read-only gate is NOT what stops a write. The same
run without --dry-run is the control: it must show every kind of write the dry run must not.
"""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import run_winners_precompute
import scanner_snapshot_store
import schema_once

ROOT = Path(__file__).resolve().parent

DRIVER = r'''
import datetime as dt, json, os, sys
import dotenv
dotenv.load_dotenv = lambda *a, **k: False           # a developer's .env must not reach this process
sql, files, net = [], [], []

def hook(event, args):
    if event == "open":
        path, mode, flags = args
        writing = any(c in (mode or "") for c in "wax+") if isinstance(mode, str) else \
            bool((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        if writing and isinstance(path, (str, bytes)) and os.fsdecode(path).lower() not in ("nul", os.devnull):
            files.append("open " + os.fsdecode(path))
    elif event in ("os.rename", "os.mkdir", "os.remove", "os.rmdir", "os.truncate"):
        files.append(event + " " + str(args[0]))
    elif event == "subprocess.Popen":
        files.append("subprocess " + str(args[0]))
    elif event == "socket.connect":
        net.append(str(args[1]))
        raise ConnectionRefusedError("no network in this test")

today = dt.date.today()
trig = today - dt.timedelta(days=60)
bars = [(today - dt.timedelta(days=d), 101.0 + d % 3, 99.0 - d % 2, 100.0 + d % 2, 1000.0 + d) for d in range(300, 0, -1)]
squeeze = ["RR.L", "FTSE100", "DAILY", "BULLISH", 80, 4.0, None, "TARGET_HIT", 12.0, trig, trig + dt.timedelta(days=9),
           100.0, 95.0, 120.0]

def answer(q):
    if "pg_stat_user_tables" in q: return [[7]]
    if "from squeeze_history" in q: return [squeeze]
    if "p.bar_date, p.high" in q: return [["RR.L", *b] for b in bars]
    if "max(bar_date)" in q: return [[bars[-1][0], 5]]
    if "cross join lateral" in q: return [["RR.L", 100.0]]
    if "from instrument_mcap" in q: return [["RR.L", 5e10, "GBP"]]
    if "insert into web_json_store" in q or "update web_json_store" in q: return [[1]]
    return []

import pg8000.native
class Connection:
    _transaction_status = b"I"
    row_count, columns = 0, []
    def __init__(self, *a, **k): pass
    def run(self, q, *a, **k):
        q = " ".join(q.split())
        sql.append(q)
        return answer(q)
    def close(self): pass
pg8000.native.Connection = Connection

sys.addaudithook(hook)
tmp = sys.argv[1]
import scanner_snapshot_store as sss
snap = {"generated_utc": "2026-08-23T06:00:00Z", "count": 1, "records": [
    {"ticker": "RR.L", "name": "Rolls-Royce Holdings plc", "location": "UK", "current_price": 100.0}]}
sss.storage_configured = lambda purpose="read": True
sss.current_metadata = lambda: {"object_path": "o", "sha256": "h"}
sss.download_snapshot = lambda m=None, purpose="read": (snap, dict(m), b"{}")
import run_winners_precompute as rwp
sys.argv = ["run_winners_precompute.py"] + sys.argv[2:]

def paths_then(real):
    def key():
        # _dataset_key is the first thing build() calls: the server import stays inside build(), as in production.
        from hvf_web import server
        server.SNAPSHOT = os.path.join(tmp, "snapshot.json")
        server.SUMMARY_FILE = os.path.join(tmp, "none.json")
        server._SQH_WEB_FILE = os.path.join(tmp, "none2.json")
        return real()
    return key
rwp._dataset_key = paths_then(rwp._dataset_key)
rc = rwp.main()
sys.stdout.write("\nRESULT " + json.dumps({"rc": rc, "sql": list(sql), "files": list(files), "net": net,
    "left_on": [m for m in ("schema_once", "scanner_snapshot_store") if getattr(sys.modules[m], "READ_ONLY", False)]}))
'''


def _run(tmp_path, *args):
    env = {k: v for k, v in os.environ.items()
           if k not in ("GITHUB_ACTIONS", "HVF_WEB_TIER", "PRICE_BARS", "PRICE_BARS_DIR", "SQUEEZE_HISTORY_FILE",
                        "PYTEST_CURRENT_TEST")}
    env.update(HVF_LIVE="1", PRECOMPUTED_OUT=str(tmp_path / "precomputed"), PYTHONDONTWRITEBYTECODE="1",
               PYTHONIOENCODING="utf-8", SUPABASE_USER="x", SUPABASE_DB_PASSWORD="x", PYTHONPATH=str(ROOT))
    p = subprocess.run([sys.executable, "-c", DRIVER, str(tmp_path), *args], cwd=ROOT, env=env, capture_output=True,
                       text=True, encoding="utf-8", timeout=180)
    assert "RESULT " in p.stdout, p.stderr[-3000:]
    return json.loads(p.stdout.rsplit("RESULT ", 1)[1]), p.stderr


def _writes(sql):
    return [q[:90] for q in sql if not q.lower().startswith("select ")]


def test_the_real_dry_run_writes_no_row_no_schema_and_no_file(tmp_path):
    out, err = _run(tmp_path, "--dry-run")

    assert out["rc"] == 0, err[-3000:]
    assert _writes(out["sql"]) == []
    assert out["files"] == [], "a dry run wrote or removed a file"
    assert out["net"] == []
    assert list(tmp_path.iterdir()) == []
    assert out["left_on"] == []
    # It did the work: every payload was built from the one trigger, and nothing claims to be stored.
    for line in ("volscore features: 1 rows from the 3-year window (dry run, not stored)",
                 "1-year: 1 rows", "3-year: 1 rows", "performance: 1 rows", "built (dry run, nothing written)"):
        assert line in err, line
    assert "payload(s) stored" not in err


def test_the_same_run_without_the_flag_makes_every_kind_of_write(tmp_path):
    """The control: the recorder and the audit hook see the writes, so an empty list above means none were made."""
    out, err = _run(tmp_path)

    assert out["rc"] == 0, err[-3000:]
    writes = " | ".join(_writes(out["sql"]))
    for expected in ("insert into volscore_features", "insert into web_json_store", "insert into schema_migrations",
                     "create table if not exists volscore_features", "create table if not exists app_config"):
        assert expected in writes, expected
    files = " ".join(out["files"])
    assert "snapshot.json" in files and "precomputed" in files
    assert (tmp_path / "snapshot.json").is_file()
    assert sorted(p.name for p in (tmp_path / "precomputed").iterdir()) == [
        "performance_rows_12m.json", "winners_rows_1y.json", "winners_rows_3y.json"]
    assert "All 3 payload(s) stored." in err


# ----------------------------------------------------------------------------------------------------------------------
# The two switches cannot leak into a real run
# ----------------------------------------------------------------------------------------------------------------------
def _flags():
    return schema_once.READ_ONLY, scanner_snapshot_store.READ_ONLY


@pytest.mark.parametrize("error", [RuntimeError("bars"), KeyboardInterrupt()])
def test_the_switches_go_back_when_the_dry_run_dies(monkeypatch, error):
    during = []

    def dies(years, dry_run):
        during.append(_flags())
        raise error
    monkeypatch.setattr(run_winners_precompute, "_build", dies)
    with pytest.raises(type(error)):
        run_winners_precompute.build([1], dry_run=True)
    assert during == [(True, True)]
    assert _flags() == (False, False)


def test_a_real_run_never_turns_the_switches_on(monkeypatch):
    during = []
    monkeypatch.setattr(run_winners_precompute, "_build", lambda years, dry_run: during.append((_flags(), dry_run)) or 0)
    assert run_winners_precompute.build([1]) == 0
    assert during == [((False, False), False)]


def test_no_statement_at_all_is_run_under_the_switch(monkeypatch):
    """schema_once.applied() creates its own record table when it is missing, so the switch is read before it."""
    ran = []

    class Db:
        def run(self, sql, **k):
            ran.append(sql)
            raise RuntimeError("42P01 relation schema_migrations does not exist")
    monkeypatch.setattr(schema_once, "_APPLIED", None)
    monkeypatch.setattr(schema_once, "READ_ONLY", True)
    assert schema_once.ensure(Db(), "x", "create table x ()") is False
    assert ran == []


@pytest.mark.parametrize("dry_run", [True, False])
def test_the_features_are_scored_from_the_bars_not_from_the_store(monkeypatch, dry_run):
    from hvf_web import server
    import volscore_store
    asked = []
    monkeypatch.setattr(run_winners_precompute, "_dataset_key", lambda: "k")
    monkeypatch.setattr(run_winners_precompute, "build_performance", lambda dataset, dry_run=False: True)
    monkeypatch.setattr(server, "_load_snapshot", lambda: {"records": [{"ticker": "RR.L"}]})
    monkeypatch.setattr(server, "_volscore_scored", lambda years, use_store=True: asked.append((years, use_store)) or [])
    monkeypatch.setattr(volscore_store, "store", lambda rows, db=None: 0)
    monkeypatch.setattr(server, "_winners_payload", lambda years: {"rows": []})
    run_winners_precompute.build([1, 3], dry_run=dry_run)
    assert asked == [(3, False)]


def test_only_the_dry_run_may_turn_the_switches_on():
    """Both are process-wide: another module setting one would silently stop schema changes or the snapshot cache."""
    # git ls-files, not rglob: other people's untracked worktrees may sit under this folder.
    names = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    found = []
    for name in filter(None, names):
        if Path(name).name.startswith("test_") or not (ROOT / name).is_file():
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        if "READ_ONLY" not in text or name.startswith("mutants/"):
            continue
        for node in ast.walk(ast.parse(text)):
            targets = node.targets if isinstance(node, ast.Assign) else []
            for t in (x for target in targets for x in ast.walk(target)):
                if "READ_ONLY" in (getattr(t, "attr", None), getattr(t, "id", None)):
                    found.append((name, ast.unparse(node)))
    outside = [f for f in found if f[0] != "run_winners_precompute.py"]
    assert sorted(outside) == [("scanner_snapshot_store.py", "READ_ONLY = False"), ("schema_once.py", "READ_ONLY = False")]
