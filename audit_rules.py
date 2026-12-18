"""Internal-audit checks (ChangeRequests P-48, owner 2026-12-06). READ-ONLY: local files and the local git repo only.

No database, no IG, no network, no writes. Output to stdout; exit 0 if every check passes, 1 if any fails,
2 if a check could not run (the cause is named).

  A5  change requests: a [Completed] item must carry a commit SHA or evidence; a status marker must be the last
      token of its line (judged by the live _CR_TAIL parser, lifted by cr_triage.load_parser; no second parser).
  A4  CLAUDE.md and docs/STATUS.md: every commit SHA exists (git cat-file -e); every 'N passed' figure appears in
      a git log message; a line claiming 'CI green' for a commit that touched no CI-triggering path is flagged (S2).
  A7  every 'Rule N' CLAUDE.md names is a row of docs/RULE_CONTROLS.md.
  A1 (baseline cut-off) is NOT built: nobody owns the cut-off date.

Usage: ./.venv/Scripts/python.exe audit_rules.py [--root .] [--checks A5,A4,A7]
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

import cr_triage

HERE = os.path.dirname(os.path.abspath(__file__))
# A short commit id: 7-10 hex with a digit and a letter, OR (P-179) 7-10 digits alone (about 1 commit in 27 has an
# all-digit short id and was skipped). An all-digit token is not read when it is a YYYYMMDD date or sits in a
# file name / path / decimal (the neighbour is . - / ,): measured 2026-12-18, CLAUDE.md and docs/STATUS.md then hold
# only real commits among such tokens.
_DATE8 = r"20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?![0-9])"
SHA = re.compile(r"(?<![0-9A-Za-z])(?:(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,10}"
                 r"|(?<![.\-/,])(?!" + _DATE8 + r")[0-9]{7,10}(?![.\-/,]?[0-9A-Za-z]))(?![0-9A-Za-z])")
EVIDENCE = re.compile(r"MEASURED|verified|evidence|SHIP|commit", re.I)
MARKER_ANY = re.compile(r"\[(?:completed|in[\s-]?progress|not[\s-]?started|cancelled|canceled|requested|deferred)\b[^\]]*\]", re.I)
PASSED = re.compile(r"(?<![\d,])(\d{1,3}(?:,\d{3})+|\d{3,6}) passed")
CI_GREEN = re.compile(r"\bCI (?:green|passed)\b", re.I)
RULE_REF = re.compile(r"\brule (\d+[a-z]?)\b", re.I)
RULE_ROW = re.compile(r"^\|\s*Rule (\d+[a-z]?)\s*\|", re.I)
# Known, already-tracked findings: (file, token) -> reason. A stale entry (matching nothing) is itself a finding.
ALLOW = {
    ("CLAUDE.md", "1,457"): "P-45: the '1,457 passed' line is the 2026-10-08 figure, tracked for correction",
    ("docs/STATUS.md", "4741b93d"): "a cron-job.org id ('cron 4741b93d'), not a commit",
}
DOCS = ("CLAUDE.md", "docs/STATUS.md")


def _git(root, *args):
    """Run git in root. Returns stdout; raises RuntimeError naming the real cause."""
    try:
        p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as ex:
        raise RuntimeError(f"cannot run git in {root}: {type(ex).__name__}: {ex}")
    if p.returncode and args[0] != "cat-file":
        raise RuntimeError(f"git {' '.join(args)} failed in {root}: {p.stderr.strip()}")
    return p if args[0] == "cat-file" else p.stdout


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError as ex:
        raise RuntimeError(f"cannot read {path}: {type(ex).__name__}: {ex}")


def check_a5(cr_dir, server_path):
    """Findings for change-request files: Completed without SHA/evidence; marker not the last token."""
    parse = cr_triage.load_parser(server_path)
    tail = parse.__globals__["_CR_TAIL"]
    items, _ = cr_triage.collect(cr_dir, parse)
    out = []
    for i in items:
        t = i["text"] + " " + i["note"]
        if i["st"] == "Completed" and not (SHA.search(t) or EVIDENCE.search(t)):
            out.append(("A5", f"{i['f']}:{i['ln']}", "Completed with no commit SHA and no evidence word: " + i["text"][:70]))
    for name in sorted(os.listdir(cr_dir)):
        if not name.endswith(".txt"):
            continue
        for n, line in enumerate(_read(os.path.join(cr_dir, name)), 1):
            s = line.strip()
            if s.startswith("*") and MARKER_ANY.search(s) and not tail.search(s):
                out.append(("A5", f"{name}:{n}", "status marker is not the last token (read as Not Started): " + s[:70]))
    return out


def _ci_patterns(workflow_path):
    """The push 'paths:' globs of the test workflow."""
    pats, on = [], False
    for line in _read(workflow_path):
        if re.match(r"\s+paths:\s*$", line):
            on = True
        elif on and (m := re.match(r"\s+-\s+'([^']+)'", line)):
            pats.append(m.group(1))
        elif on:
            break
    if not pats:
        raise RuntimeError(f"no push 'paths:' list found in {workflow_path}")
    return pats


def _triggers_ci(path, pats):
    return any(fnmatch.fnmatch(path, p.replace("**.", "*.")) or fnmatch.fnmatch(path, p) for p in pats)


def check_a4(root, files=DOCS, allow=None, workflow=".github/workflows/trading-hvf-tests.yml"):
    """Findings for SHAs, 'N passed' figures and 'CI green' claims in the status documents."""
    log = _git(root, "log", "--all", "--format=%B%x00")
    figures = [m.replace(",", "") for m in re.findall(r"([\d,]+) passed", log)]    # newest commit first
    allow = ALLOW if allow is None else allow
    logged, newest = set(figures), (figures[0] if figures else None)
    pats = _ci_patterns(os.path.join(root, workflow))
    out, used = [], set()
    for f in files:
        for n, line in enumerate(_read(os.path.join(root, f)), 1):
            where = f"{f}:{n}"
            for m in SHA.finditer(line):
                tok = m.group()
                if _git(root, "cat-file", "-e", tok + "^{commit}").returncode == 0:
                    continue
                if (f, tok) in allow:
                    used.add((f, tok))
                else:
                    out.append(("A4", where, f"SHA {tok} is not a commit in this repository"))
            for m in PASSED.finditer(line):
                tok = m.group(1)
                num = tok.replace(",", "")
                if num not in logged:
                    why = f"'{tok} passed' appears in no git log message"
                elif "pytest" in line and num != newest:
                    why = f"'{tok} passed' is the current-suite count but the newest git log message says {newest} passed"
                else:
                    continue
                if (f, tok) in allow:
                    used.add((f, tok))
                else:
                    out.append(("A4", where, why))
            if CI_GREEN.search(line):
                out += _ci_claim(root, where, line, pats)
    for key, why in allow.items():
        if key[0] in files and key not in used:
            out.append(("A4", key[0], f"allowlist entry {key[1]} ({why}) matches nothing now; remove it"))
    return out


def _ci_claim(root, where, line, pats):
    out = []
    for m in SHA.finditer(line):
        if _git(root, "cat-file", "-e", m.group() + "^{commit}").returncode:
            continue                                      # unknown SHA already reported
        files = _git(root, "show", "--name-only", "--format=", m.group()).split()
        if not any(_triggers_ci(p, pats) for p in files):
            subject = _git(root, "log", "-1", "--format=%s", m.group()).strip()
            out.append(("A4", where, f"claims CI green for {m.group()} but git log shows it changed no CI-triggering "
                        f"path ({', '.join(files)}), so it has no run of its own: {subject}"))
    return out


def check_a7(root, claude="CLAUDE.md", table="docs/RULE_CONTROLS.md"):
    """Findings: a 'Rule N' CLAUDE.md names that has no row in the controls table."""
    path = os.path.join(root, table)
    if not os.path.exists(path):
        return [("A7", table, "controls table does not exist")]
    rows = {m.group(1).lower() for l in _read(path) if (m := RULE_ROW.match(l))}
    out = []
    for n, line in enumerate(_read(os.path.join(root, claude)), 1):
        for m in RULE_REF.finditer(line):
            r = m.group(1).lower()
            if r not in rows:
                out.append(("A7", f"{claude}:{n}", f"Rule {r} has no row in {table}"))
                rows.add(r)                                # one finding per rule
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only internal-audit checks (P-48)")
    ap.add_argument("--root", default=HERE)
    ap.add_argument("--checks", default="A5,A4,A7")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # findings quote real lines with any character
    sel = [c.strip().upper() for c in a.checks.split(",")]
    runs = {"A5": lambda: check_a5(os.path.join(a.root, "ChangeRequests"), os.path.join(a.root, "hvf_web", "server.py")),
            "A4": lambda: check_a4(a.root), "A7": lambda: check_a7(a.root)}
    bad = [c for c in sel if c not in runs]
    if bad:
        print(f"audit_rules: unknown check {', '.join(bad)} (A1 is not built)", file=sys.stderr)
        return 2
    fails = 0
    for c in sel:
        try:
            found = runs[c]()
        except (RuntimeError, OSError) as ex:
            print(f"{c} COULD NOT RUN: {ex}", file=sys.stderr)
            return 2
        print(f"{c} {'FAIL' if found else 'PASS'} ({len(found)} findings)")
        for _c, where, msg in found:
            print(f"  {where}: {msg}")
        fails += bool(found)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
