"""Old vs new get_epic over the whole scanned universe -- which tickers a get_epic / identity change would start or stop
ordering (test specialist 2026-11-30; owner: "make us much automated as it can to reduce token cost over the long run").

Runs the REAL get_epic of two code trees -- BASE (git archive) and this checkout with its working changes
(clean_suite.build_tree) -- on every ticker in run_hvf_report.UNIVERSE, against the epic_lookup rows read ONCE, read-only,
from the database. No IG call (a search is recorded, not run), no database write, no Yahoo call unless --fetch-names.
Two name sources, as in production: "job" (Yahoo's name, from --names, the job's _yahoo_name) and "web" (the name the
scan stored in hvf_web/snapshot.json, the website's scan_name). Prints every changed decision and writes a CSV to --out
(default: a temporary folder; scanner output is never tracked in git).

    usage: get_epic_old_new.py [BASE=HEAD] [--names names.json] [--fetch-names] [--out DIR]
    exit 0: ran (decisions may differ; read them). exit 1: could not run.
"""
import argparse
import collections
import csv
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from io import BytesIO
from pathlib import Path

import clean_suite

ROOT = clean_suite.ROOT

# Runs inside one tree: argv = rows.json names.json snapshot.json job|web out.json
_DECIDE = r'''
import json, logging, sys
rows, names, snap_path, mode, out = sys.argv[1:6]
sys.path.insert(0, ".")
import ig_shim, run_hvf_report
from instrument_name import is_placeholder_name
logging.disable(logging.CRITICAL)
R = json.load(open(rows, encoding="utf-8")); names = json.load(open(names, encoding="utf-8"))
try:
    snap = {x["ticker"]: str(x.get("name") or "") for x in json.load(open(snap_path, encoding="utf-8"))["records"]}
except OSError:
    snap = {}
live = {r[0]: r for r in R["live"]}; removed = {r[0]: r for r in R["held_removed"]}
class Search(Exception): pass
class Db:
    deleted = written = False
    def run(self, sql, **kw):
        s = sql.lstrip().lower()
        if s.startswith("select epic, description, order_hold from epic_lookup"):
            t = kw["t"]
            r = [[live[t][1], live[t][2], live[t][3]]] if t in live else []
            return r + ([[None, None, removed[t][3]]] if t in removed else [])
        if s.startswith("delete"):
            self.deleted = True; return []
        if s.startswith(("update", "insert")):
            self.written = True; return []
        raise RuntimeError("get_epic_old_new: unexpected SQL " + sql[:80])
    def close(self): pass
def _search(*a, **k): raise Search
ig_shim.session.get = _search
ig_shim._epic_alert = lambda *a, **k: None
ig_shim._heuristic_epic = lambda t: ig_shim._EPIC_HEURISTIC_PINS.get(t)
if hasattr(ig_shim, "_removed_epic_refusal"):
    ig_shim._removed_epic_refusal = lambda t: None
ig_shim._yahoo_name = ((lambda t: "" if is_placeholder_name(snap.get(t, ""), t) else snap.get(t, "")) if mode == "web"
                       else (lambda t: names.get(t, "")))
result = {}
for t in sorted({t for ts in run_hvf_report.UNIVERSE.values() for t in ts}):
    db = Db(); ig_shim.get_db = lambda db=db: db
    if mode == "job" and t in live and t not in names:
        result[t] = ["NO NAME FETCHED", ""]; continue
    try:
        epic = ig_shim.get_epic(t)
        result[t] = ["USE", epic] if epic else ["REFUSE", ig_shim.LAST_EPIC_WHY.pop(t, "")]
    except Search:
        result[t] = ["PURGE then IG search" if db.deleted else "IG search (not cached)", ""]
    if db.written:
        result[t][0] += " (WROTE)"
    result[t] += list((live.get(t) or removed.get(t) or [t, "", ""])[1:3])
    result[t].append(names.get(t, "") if mode == "job" else snap.get(t, ""))
json.dump(result, open(out, "w", encoding="utf-8"))
'''


def read_rows(path: Path) -> None:
    import db_pool          # read-only: needs HVF_LIVE=read (db_pool.live_access); nothing set is refused, and a read-mode session cannot write
    db = db_pool.get_db()
    try:
        live = db.run("select ticker, epic, description, order_hold from epic_lookup")
        held = db.run("select ticker, epic, description, order_hold from epic_lookup_removed "
                      "where cleared_at is null and coalesce(order_hold, '') <> ''")
    finally:
        db.close()
    path.write_text(json.dumps({"live": [list(r) for r in live], "held_removed": [list(r) for r in held]}),
                    encoding="utf-8")
    print(f"epic_lookup: {len(live)} rows; held removed rows: {len(held)}", flush=True)


def fetch_names(rows: Path, names: Path) -> None:
    """Fill the names file with the job's _yahoo_name (Yahoo only). Unreachable answers are left out, not cached."""
    import ig_shim
    R = json.loads(rows.read_text(encoding="utf-8"))
    cache = json.loads(names.read_text(encoding="utf-8")) if names.exists() else {}
    todo = sorted({r[0] for r in R["live"]} | {r[0] for r in R["held_removed"]} - set(cache))
    for i, t in enumerate(todo):
        n = ig_shim._yahoo_name(t)
        if not str(ig_shim._YNAME_WHY.get(t, "")).startswith(ig_shim._WHY_UNREACHABLE):
            cache[t] = n
        if i % 50 == 0:
            names.write_text(json.dumps(cache), encoding="utf-8")
            print(f"names: {i} of {len(todo)}", flush=True)
    names.write_text(json.dumps(cache), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="HEAD")
    ap.add_argument("--names", type=Path)
    ap.add_argument("--fetch-names", action="store_true")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    out = a.out or Path(tempfile.mkdtemp(prefix="get_epic_old_new_"))
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="get_epic_trees_"))
    try:
        old, new = work / "old", work / "new"
        old.mkdir()
        tar = subprocess.run(["git", "archive", a.base], cwd=ROOT, capture_output=True, check=True).stdout
        with tarfile.open(fileobj=BytesIO(tar)) as t:
            t.extractall(old, filter="data")
        clean_suite.build_tree(new)
        rows = out / "rows.json"
        read_rows(rows)
        names = a.names or out / "names.json"
        if a.fetch_names:
            fetch_names(rows, names)
        if not names.exists():
            names.write_text("{}", encoding="utf-8")
            print("no --names: the job column is NO NAME FETCHED for every cached ticker", flush=True)
        script = work / "decide.py"
        script.write_text(_DECIDE, encoding="utf-8")
        env = clean_suite.ci_env()
        changed = []
        for mode in ("job", "web"):
            res = {}
            for label, tree in (("old", old), ("new", new)):
                dec = out / f"dec_{mode}_{label}.json"
                e = dict(env, HVF_WEB_TIER="1") if mode == "web" else env
                r = subprocess.run([sys.executable, str(script), str(rows), str(names),
                                    str(ROOT / "hvf_web" / "snapshot.json"), mode, str(dec)],
                                   cwd=tree, env=e, capture_output=True, text=True)
                if r.returncode:
                    print(f"{mode} {label} FAILED (exit {r.returncode}):\n{r.stderr[-2000:]}")
                    return 1
                res[label] = json.loads(dec.read_text(encoding="utf-8"))
                print(mode, label, dict(collections.Counter(v[0] for v in res[label].values())), flush=True)
            diff = [(mode, t, res["old"][t][0], res["old"][t][1], v[0], v[1], *v[2:])
                    for t, v in res["new"].items()
                    if v[:2] != res["old"][t][:2] and not (v[0] == res["old"][t][0] == "REFUSE")]
            print(f"{mode}: {len(diff)} decision(s) changed")
            for d in diff:
                print(f"   {d[1]} | {d[2]} {d[3]} -> {d[4]} {d[5][:120]} | stored {d[6]} '{d[7]}' | name '{d[8]}'")
            changed += diff
        with open(out / "get_epic_old_new.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["name_source", "ticker", "old", "old_epic_or_reason", "new", "new_epic_or_reason",
                        "stored_epic", "ig_name", "name_used"])
            w.writerows(changed)
        print(f"written: {out / 'get_epic_old_new.csv'}")
        return 0
    finally:
        clean_suite.remove_tree(work / "new")
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
