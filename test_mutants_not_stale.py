"""Every mutant in mutants/*.py still points at code that exists (test specialist 2026-12-17; owner 2026-11-30: a
check done by hand once becomes a test that runs without an agent).

mutation_check.py reports a mutant whose `find` text no longer occurs exactly once as STALE, but only when somebody
runs it. MEASURED 2026-12-17 on origin/main 0be598f: 6 mutants in 3 files were stale and nothing said so -- 05d4821
(single market gate) reworded or removed the code under five of them (the gate's catch-all reason, `capped`, the
Actions check in log_mask) and 8abbdb1 one more. A stale mutant is a decision no test is proven to guard any longer.
This costs a second or two and reads files only.

P-188 (2026-12-18): it also fails a mutant whose mutated file does not compile or names a global the original did not
leave unresolved (mutation_check.mutant_faults). MEASURED that day on 7670615: x_trade_no_rcpt_not_recorded removed 8 of
the line's 12 spaces of indent, leaving an IndentationError; re-anchored on the full line."""
import runpy
from pathlib import Path

import pytest

from mutation_check import mutant_faults

ROOT = Path(__file__).resolve().parent
FILES = sorted((ROOT / "mutants").glob("*.py"))


def test_there_are_mutant_files():
    assert FILES, "mutants/ is empty or missing: this check would pass while guarding nothing"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_mutant_points_at_code_and_tests_that_exist(path):
    mutants = runpy.run_path(str(path))["MUTANTS"]
    assert mutants, f"{path.name} defines no mutants"
    ids = [m["id"] for m in mutants]
    assert len(ids) == len(set(ids)), f"{path.name}: duplicate mutant ids {sorted(i for i in ids if ids.count(i) > 1)}"
    faults = []
    for m in mutants:
        target = ROOT / m["file"]
        text = target.read_text(encoding="utf-8") if target.is_file() else ""
        found = text.count(m["find"]) if target.is_file() else -1
        if found != 1:
            faults.append(f"{m['id']}: `find` occurs {found} time(s) in {m['file']} (-1 = no such file); needs exactly 1")
        else:  # P-188: a mutant that cannot compile or names an undefined variable dies without testing anything
            faults += [f"{m['id']}: broken mutant, {f}" for f in mutant_faults(text, m)]
        if m["find"] == m["replace"]:
            faults.append(f"{m['id']}: `replace` equals `find`, so it changes nothing")
        faults += [f"{m['id']}: test file {t} does not exist" for t in m["tests"]
                   if not (ROOT / t.split("::")[0]).is_file()]
        if not m["tests"]:
            faults.append(f"{m['id']}: no tests listed")
    assert not faults, f"{path.name}: {len(faults)} stale or broken mutant(s):\n  " + "\n  ".join(faults)
