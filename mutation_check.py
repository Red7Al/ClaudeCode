"""Mutation check: does a test fail when the code is wrong? (CLAUDE.md rule 4; test specialist 2026-11-30, owner: "make us
much automated as it can to reduce token cost over the long run").

A mutants file is a Python file defining MUTANTS, a list of dicts:
    {"id": "short name", "file": "ig_shim.py", "find": "exact text", "replace": "mutated text", "tests": ["test_x.py"]}
`find` must occur EXACTLY once in the file (else the mutant is STALE: the code moved, update the file). Each mutant is
applied alone in a clean tree (clean_suite.build_tree: HEAD plus the working changes, CI placeholder env) and its tests are
run. KILLED = pytest exit 1 AND a test failed on something other than a broken mutant. SURVIVED = exit 0. Any other
exit (collection or import error) is ERROR: a mutant that only breaks the import proves nothing about the tests.

P-188 (2026-12-18): a false kill is not a kill. g2_release_keeps_claim and release_rereads named `sig`, a variable the
code no longer had, so they died of a NameError and counted as KILLED without testing anything. Now:
  * BROKEN (not run): the mutated .py file does not compile, or names a global the original did not leave
    unresolved (mutant_faults; also run on every mutant by test_mutants_not_stale.py, without pytest).
  * FALSE KILL: pytest exited 1 but every failure and setup/teardown error in its JUnit report is NameError,
    UnboundLocalError, ImportError, ModuleNotFoundError, SyntaxError, IndentationError or TabError (a name another
    module no longer exports, which the static check cannot see). A teardown error of another type counts as a kill:
    conftest's guard fails a test that reached IG or the database there (table_fail_open is killed only that way).

    usage: mutation_check.py mutants/identity_check.py [mutant-id ...]
Exit 0 only when every selected mutant is KILLED.
"""
import builtins
import re
import runpy
import subprocess
import symtable
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import clean_suite


BROKEN_TYPES = ("NameError", "UnboundLocalError", "ImportError", "ModuleNotFoundError", "SyntaxError",
                "IndentationError", "TabError")


def _unresolved(source: str, filename: str) -> set:
    """Global names the module reads that nothing in it binds and builtins lack. `from x import *` and globals() writes
    are invisible here, which is why mutant_faults compares with the original instead of trusting this set alone."""
    top = symtable.symtable(source, filename, "exec")
    bound = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    found, stack = set(), [top]
    while stack:
        t = stack.pop()
        stack.extend(t.get_children())
        for sym in t.get_symbols():
            module_read = t is top and sym.is_referenced() and not (sym.is_assigned() or sym.is_imported())
            if (module_read or (t is not top and sym.is_referenced() and sym.is_global())) \
                    and sym.get_name() not in bound and not hasattr(builtins, sym.get_name()):
                found.add(sym.get_name())
    return found


def mutant_faults(original: str, mutant: dict) -> list:
    """Why a mutant can only die of a broken file, not of a test: an empty list when it is sound. Non-.py targets
    (constraints.txt) have no names to resolve."""
    if not mutant["file"].endswith(".py"):
        return []
    mutated = original.replace(mutant["find"], mutant["replace"])
    try:
        compile(mutated, mutant["file"], "exec")
    except SyntaxError as e:
        return [f"does not compile: {type(e).__name__}: {e.msg} (line {e.lineno})"]
    new = sorted(_unresolved(mutated, mutant["file"]) - _unresolved(original, mutant["file"]))
    return [f"names {', '.join(new)}, which nothing in {mutant['file']} defines"] if new else []


def _broken_line(message: str):
    """The `NameError: ...` line when a failure is one of BROKEN_TYPES, else None. pytest's message starts with the
    exception type (an assertion's with `assert`), except a SyntaxError's, which shows the source lines first."""
    lines = message.strip().splitlines() or [""]
    for line in (lines[0], lines[-1]):
        if re.match(rf"(?:{'|'.join(BROKEN_TYPES)}):", line.strip()):
            return line.strip()
    return None


def _unwrap(message: str) -> str:
    """`failed on teardown with "X: ..."` -> `X: ...`; any other message unchanged."""
    m = re.fullmatch(r'failed on (?:setup|teardown) with "(.*)"', message.strip(), re.S)
    return m.group(1) if m else message


def verdict(rc: int, junit: Path) -> str:
    """KILLED only when a test failed on something other than a broken mutant (see the module docstring)."""
    if rc == 0:
        return "SURVIVED"
    if rc != 1:
        return f"ERROR (pytest exit {rc})"
    try:
        cases = ET.parse(junit).getroot().iter("testcase")
    except (OSError, ET.ParseError) as e:
        return f"ERROR (pytest exit 1, JUnit report unreadable: {type(e).__name__}: {e})"
    # A setup or teardown error counts like a failure (conftest's guard fails a test that reached IG or the database in
    # teardown); its message wraps the exception: failed on teardown with "Failed: ...".
    messages = [_unwrap(f.get("message") or "") for c in cases for f in c.findall("failure") + c.findall("error")]
    if not messages:
        return "ERROR (pytest exit 1 but its JUnit report lists no failure or error)"
    broken = [b for b in map(_broken_line, messages) if b]
    if len(broken) < len(messages):
        return "KILLED"
    return f"FALSE KILL ({broken[0][:160]})"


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
            faults = mutant_faults(original, m)
            if faults:
                results.append((m["id"], f"BROKEN ({'; '.join(faults)})"))
                print(f"{results[-1][1]:<10} {m['id']}", flush=True)
                continue
            junit = tmp.parent / "junit.xml"
            junit.unlink(missing_ok=True)
            path.write_text(original.replace(m["find"], m["replace"]), encoding="utf-8")
            try:
                rc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                                     "-m", "not live_state", f"--junitxml={junit}", *m["tests"]], cwd=tmp, env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace").returncode
            finally:
                path.write_text(original, encoding="utf-8")
            results.append((m["id"], verdict(rc, junit)))
            print(f"{results[-1][1]:<10} {m['id']}", flush=True)
    finally:
        clean_suite.remove_tree(tmp)
    bad = [r for r in results if r[1] != "KILLED"]
    print(f"mutation_check: {len(results) - len(bad)} of {len(results)} killed"
          + "".join(f"\n  NOT KILLED: {i}: {s}" for i, s in bad))
    return 1 if bad or not results else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
