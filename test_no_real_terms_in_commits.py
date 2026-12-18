"""Ratchet (P-204, Security 2026-12-18): no real ticker, company name or IG epic from the local evidence rows may enter
this branch's diff, its new files or its commit messages (HEAD and any p204* branch; other developers' branches
are not this change's). The repository is public and history is permanent.

SKIPPED unless the environment variable P204_SRC names the local directory holding the two evidence result files, so CI
and every other machine skip it. The real terms are read into memory only: nothing here prints, stores or hashes them, and
a hit is reported as file path, line number and a count, never the term. A term already in origin/main is not new (it
was public before this branch) and is not reported. P204_SCAN_FILES (paths separated by os.pathsep) adds files to
scan, e.g. the commit message file before committing.

Run it before every commit, and again after (it reads the branch's commits):
    P204_SRC=<local dir> P204_SCAN_FILES=<message file> pytest test_no_real_terms_in_commits.py
"""
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest

SRC = os.environ.get("P204_SRC")
pytestmark = pytest.mark.skipif(not SRC, reason="P204_SRC is not set: the local evidence rows are not on this machine")
REPO = Path(__file__).parent
BASE_REF = "origin/main"
MINE = ["HEAD", "--branches=p204*"]       # this change's own commits; sibling branches already carry real tickers in tests


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=True).stdout


def _rows() -> list:
    out = []
    for name in ("dq_failing_rows.result.txt", "dq_proven_sample.result.txt"):
        text = json.loads(Path(SRC, name).read_text(encoding="utf-8"))["result"]
        out += json.loads(re.search(r"\[\{.*\}\]", text, re.S).group(0))
    return out


def _terms() -> list:
    """Every real ticker (3+ characters), epic and company name (8+) in the rows, in memory only."""
    found = set()
    for row in _rows():
        for key, floor in (("ticker", 3), ("epic", 8), ("ig_name", 8), ("our_name", 8)):
            value = (row.get(key) or "").strip()
            if len(value) >= floor:
                found.add(value)
    return sorted(found, key=len, reverse=True)


def _finder(terms: list):
    """text -> the terms it holds. Codes are matched as whole tokens (a set lookup), names as substrings."""
    names = [t for t in terms if " " in t or not re.fullmatch(r"[A-Za-z0-9.&\-]+", t)]
    codes = set(terms) - set(names)

    def find(text):
        tokens = {t.rstrip(".-&") for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9.&\-]*", text)}
        return sorted((tokens & codes) | {n for n in names if n in text})
    return find


def _base_text() -> str:
    """Every tracked file of origin/main as one string (one git process: a `git show` per file takes minutes here)."""
    tar = subprocess.run(["git", "archive", "--format=tar", BASE_REF], cwd=REPO, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        return "\n".join(archive.extractfile(m).read().decode("utf-8", "replace") for m in archive if m.isfile())


def _added_lines():
    """(path, line number, text): added lines of the net diff against origin/main, of every unpushed commit, and the
    whole of each new untracked file, each commit message, and any file named in P204_SCAN_FILES."""
    def parse(diff, label):
        path, line = label, 0
        for raw in diff.splitlines():
            if raw.startswith("+++ "):
                path = raw[6:] if raw.startswith("+++ b/") else raw[4:]
            elif raw.startswith("@@"):
                line = int(re.search(r"\+(\d+)", raw).group(1)) - 1
            elif raw.startswith("+"):
                line += 1
                yield path, line, raw[1:]
    yield from parse(_git("diff", "-U0", BASE_REF), "diff")
    yield from parse(_git("log", *MINE, "--not", BASE_REF, "-p", "-U0", "--format=%x00%B"), "log")
    for i, line in enumerate(_git("log", *MINE, "--not", BASE_REF, "--format=%B").splitlines(), 1):
        yield "commit message", i, line
    for name in _git("ls-files", "--others", "--exclude-standard").split("\n"):
        if name and not name.startswith("msg"):
            yield from ((name, i, t) for i, t in enumerate((REPO / name).read_text("utf-8", "replace").splitlines(), 1))
    for name in filter(None, os.environ.get("P204_SCAN_FILES", "").split(os.pathsep)):
        yield from ((Path(name).name, i, t) for i, t in enumerate(Path(name).read_text("utf-8", "replace").splitlines(), 1))


def test_no_real_ticker_name_or_epic_is_in_the_branch():
    find = _finder(_terms())
    suspects = [(path, line, found) for path, line, text in _added_lines() if (found := find(text))]
    if suspects:
        base = _base_text()
        suspects = [(p, n, [t for t in found if t not in base]) for p, n, found in suspects]
    hits = sorted({(p, n, len(new)) for p, n, new in suspects if new})
    assert not hits, f"{len(hits)} line(s) hold a real term not already in {BASE_REF} (path, line, count): {hits}"


def test_the_matcher_finds_a_planted_term(tmp_path, monkeypatch):
    """The scan works: a made-up term in a made-up line is found, and reported without being printed."""
    find = _finder(["Zorblaxia Holdings", "ZQXV.L", "ZQ.D.ZQXVLN.DAILY.IP", "ZQY"])
    assert find("a line with Zorblaxia Holdings in it") and find("(ZQXV.L, 1)") and find("x = 'ZQ.D.ZQXVLN.DAILY.IP'")
    assert find("ZQXV.L.") and find("a ZQY, b")
    assert not find("ZQXV.LX") and not find("xZQXV.L") and not find("ZQYX") and not find("")
