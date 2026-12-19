"""Mutation check: does a test fail when the code is wrong? (CLAUDE.md rule 4; test specialist 2026-11-30, owner: "make us
much automated as it can to reduce token cost over the long run").

A mutants file is a Python file defining MUTANTS, a list of dicts:
    {"id": "short name", "file": "ig_shim.py", "find": "exact text", "replace": "mutated text", "tests": ["test_x.py"]}
`find` must occur EXACTLY once in the file (else the mutant is STALE: the code moved, update the file). Each mutant is
applied alone in a clean tree (clean_suite.build_tree: HEAD plus the working changes, CI placeholder env) and its tests are
run. KILLED = pytest exit 1 (a test failed). SURVIVED = exit 0. Any other exit (collection or import error) is ERROR: a
mutant that only breaks the import proves nothing about the tests.

    usage: mutation_check.py mutants/identity_check.py [mutant-id ...]
Exit 0 only when every selected mutant is KILLED.
"""
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

import clean_suite


def main(argv) -> int:
    if not argv:
        print(__doc__)
        return 2
    clean_suite.require_interpreter()
    mutants = runpy.run_path(argv[0])["MUTANTS"]
    only = set(argv[1:])
    if only:
        mutants = [m for m in mutants if m["id"] in only]
    tmp = Path(tempfile.mkdtemp(prefix="mutation_check_")) / "tree"
    results = []
    try:
        clean_suite.build_tree(tmp)
        env = clean_suite.ci_env()
        for m in mutants:
            path = tmp / m["file"]
            original = path.read_text(encoding="utf-8")
            n = original.count(m["find"])
            if n != 1:
                results.append((m["id"], f"STALE (found {n} times in {m['file']})"))
                continue
            path.write_text(original.replace(m["find"], m["replace"]), encoding="utf-8")
            try:
                rc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                                     "-m", "not live_state", *m["tests"]], cwd=tmp, env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace").returncode
            finally:
                path.write_text(original, encoding="utf-8")
            results.append((m["id"], {0: "SURVIVED", 1: "KILLED"}.get(rc, f"ERROR (pytest exit {rc})")))
            print(f"{results[-1][1]:<10} {m['id']}", flush=True)
    finally:
        clean_suite.remove_tree(tmp)
    bad = [r for r in results if r[1] != "KILLED"]
    print(f"mutation_check: {len(results) - len(bad)} of {len(results)} killed"
          + "".join(f"\n  NOT KILLED: {i}: {s}" for i, s in bad))
    return 1 if bad or not results else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
