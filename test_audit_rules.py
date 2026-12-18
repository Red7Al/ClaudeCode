"""audit_rules.py (P-48): A5 change-request audit, A4 status-document audit, A7 rule-controls table. Read-only.

Fixture lines are real lines (source in each comment), copied not invented. Commit SHAs cannot be real here (CI
checks out one commit), so each test builds a throw-away git repo and formats its real-shaped lines with its SHAs.
No IG, database, network or agent. A7 has no mutant beyond deleting a row (the test-specialist found no other).
"""
import subprocess
from pathlib import Path

import pytest

import audit_rules

HERE = Path(__file__).resolve().parent
SERVER = str(HERE / "hvf_web" / "server.py")
WORKFLOW = "on:\n  push:\n    paths:\n      - '**.py'\n      - 'requirements*.txt'\n      - 'config.py'\n"

# ChangeRequests/20260627-ToDo-Claude.txt line 4: Completed, no SHA, no evidence
CR_NO_EVIDENCE = "* direction bull \\ bear [Completed]\n"
# ChangeRequests/20261101.txt P-02 line (abbreviated after the first sentence): Completed with a SHA
CR_WITH_SHA = '* P-02 INSTRUMENTS TAB: PRICE NOW BEFORE R:R -- owner 2026-11-02. DONE 4bfd56a, deployed [Completed]\n'
# 20260805-ToDo-Claude.txt line 287 shape, marker moved off the end (mutant)
CR_MARKER_MOVED = "* P-25 Data - Create a backup of supabase database [Completed] -- Claude 2026-08-02: BUILT\n"
# docs/STATUS.md line 72 shape (abbreviated)
STATUS_LINE = ("- 2026-12-05, owner approved \"A\": **P-24 safeguard 1 BUILT, committed {a}, pushed (push CI green: tests), "
               "clean suite {n} passed, not deployed.\n")
# docs/STATUS.md S2-style claim: CI green for a docs-only commit
S2_LINE = "- 2026-12-05: Docs commit {d} pushed, CI green.\n"


def git(repo, *args):
    p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, capture_output=True,
                       text=True)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def commit(repo, message):
    """Commit and return the short SHA, re-rolled until audit_rules.SHA reads it as one (only a token of letters
    alone, about 1 commit in 1,000, is still read as a word; all-digit ids are read since P-179)."""
    git(repo, "commit", "-qm", message)
    for n in range(1, 50):
        sha = git(repo, "rev-parse", "--short=7", "HEAD")
        if audit_rules.SHA.fullmatch(sha):
            return sha
        git(repo, "commit", "--amend", "-qm", message, "-m", f"re-roll {n}")
    raise AssertionError(f"no readable short SHA after 49 tries, last {sha}")


@pytest.fixture()
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "trading-hvf-tests.yml").write_text(WORKFLOW, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "code.py").write_text("x = 1\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    code = commit(tmp_path, "code commit\n\nclean suite 2956 passed")
    (tmp_path / "docs" / "note.md").write_text("n\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    docs = commit(tmp_path, "Docs only")
    return tmp_path, code, docs


def write_docs(root, status="", claude=""):
    (root / "CLAUDE.md").write_text(claude, encoding="utf-8")
    (root / "docs" / "STATUS.md").write_text(status, encoding="utf-8")


def a4(root, allow=None):
    return audit_rules.check_a4(str(root), allow={} if allow is None else allow)


# ---- A5 ----
def crdir(tmp_path, text):
    d = tmp_path / "ChangeRequests"
    d.mkdir(exist_ok=True)
    (d / "20261101.txt").write_text(text, encoding="utf-8")
    return str(d)


def test_a5_completed_without_evidence_fails_with_sha_passes(tmp_path):
    assert audit_rules.check_a5(crdir(tmp_path, CR_WITH_SHA), SERVER) == []
    found = audit_rules.check_a5(crdir(tmp_path, CR_NO_EVIDENCE), SERVER)
    assert len(found) == 1 and "no commit SHA" in found[0][2] and found[0][1] == "20261101.txt:1"


def test_a5_marker_not_last_token_fails(tmp_path):                      # mutant: marker moved off the end
    found = audit_rules.check_a5(crdir(tmp_path, CR_MARKER_MOVED), SERVER)
    assert [f[2].split(" (")[0] for f in found] == ["status marker is not the last token"]


def test_a5_marker_last_passes_and_in_progress_needs_no_evidence(tmp_path):
    line = CR_MARKER_MOVED.replace("[Completed] -- Claude 2026-08-02: BUILT", "-- Claude 2026-08-02: BUILT [In Progress]")
    assert audit_rules.check_a5(crdir(tmp_path, line), SERVER) == []


def test_a5_unreadable_parser_is_named(tmp_path):
    with pytest.raises(RuntimeError, match="_cr_parse"):
        (tmp_path / "s.py").write_text("x = 1\n", encoding="utf-8")
        audit_rules.check_a5(crdir(tmp_path, CR_WITH_SHA), str(tmp_path / "s.py"))


# ---- A4 ----
def test_a4_clean_docs_pass(repo):
    root, code, _ = repo
    write_docs(root, STATUS_LINE.format(a=code, n=2956).replace("push CI green: tests", "pushed"))
    assert a4(root) == []


def test_a4_unknown_sha_fails(repo):                                    # mutant: SHA that is not a commit
    root, code, _ = repo
    write_docs(root, STATUS_LINE.format(a="deadbe1", n=2956).replace("push CI green: tests", "pushed"))
    found = a4(root)
    assert len(found) == 1 and "deadbe1 is not a commit" in found[0][2]


def test_a4_stale_count_fails_and_allowlist_names_it(repo):
    # CLAUDE.md line 191 shape: a current-suite count older than the newest log figure (P-45)
    root, _, _ = repo
    line = './.venv/Scripts/python.exe -m pytest -q -m "not live_state"     # 1,457 passed, 17 skipped\n'
    (root / "CLAUDE.md").write_text(line, encoding="utf-8")
    (root / "docs" / "STATUS.md").write_text("", encoding="utf-8")
    git(root, "commit", "-qam", "older\n\n1,457 passed", "--allow-empty")
    git(root, "commit", "-qm", "newer\n\nclean 2956 passed", "--allow-empty")
    found = a4(root)
    assert len(found) == 1 and "newest git log message says 2956" in found[0][2]
    allow = {("CLAUDE.md", "1,457"): "P-45"}
    assert a4(root, allow) == []
    assert "matches nothing" in a4(repo[0], {**allow, ("CLAUDE.md", "9,999"): "gone"})[0][2]


def test_a4_unlogged_count_fails(repo):
    root, code, _ = repo
    write_docs(root, STATUS_LINE.format(a=code, n=1234).replace("push CI green: tests", "pushed"))
    assert "'1234 passed' appears in no git log" in a4(root)[0][2]


def test_a4_S2_ci_green_for_commit_with_no_run_of_its_own(repo):
    root, code, docs = repo
    write_docs(root, S2_LINE.format(d=docs))
    found = a4(root)
    assert len(found) == 1
    assert "claims CI green" in found[0][2] and docs in found[0][2] and "Docs only" in found[0][2]
    write_docs(root, S2_LINE.format(d=code))                            # same claim for a .py commit: has a run
    assert a4(root) == []


def test_a4_git_failure_names_cause(tmp_path):
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    with pytest.raises(RuntimeError, match="git log"):
        audit_rules.check_a4(str(tmp_path))


# ---- A7 ----
def test_a7_every_rule_needs_a_row(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "CLAUDE.md").write_text("see Rule 2a and rule 12.\n", encoding="utf-8")
    (tmp_path / "docs" / "RULE_CONTROLS.md").write_text("| Rule 2a | x | text only | |\n", encoding="utf-8")
    found = audit_rules.check_a7(str(tmp_path))
    assert [f[2] for f in found] == ["Rule 12 has no row in docs/RULE_CONTROLS.md"]
    (tmp_path / "docs" / "RULE_CONTROLS.md").write_text("| Rule 2a | x | text only | |\n| Rule 12 | y | z | |\n", encoding="utf-8")
    assert audit_rules.check_a7(str(tmp_path)) == []


def test_a7_missing_table_is_named(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("rule 1\n", encoding="utf-8")
    assert "does not exist" in audit_rules.check_a7(str(tmp_path))[0][2]


def test_a7_real_claude_md_is_covered_by_the_real_table():
    assert audit_rules.check_a7(str(HERE)) == []


# ---- CLI ----
def test_main_exit_codes(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(audit_rules, "ALLOW", {})
    root, code, docs = repo
    write_docs(root, S2_LINE.format(d=docs))
    assert audit_rules.main(["--root", str(root), "--checks", "A4"]) == 1
    write_docs(root, "")
    assert audit_rules.main(["--root", str(root), "--checks", "A4"]) == 0
    assert audit_rules.main(["--checks", "A1"]) == 2
    assert "A1 is not built" in capsys.readouterr().err


# ---- P-179: an all-digit short commit id is a SHA too (about 1 commit in 27) ----
def digit_commit(repo):
    """Commit until the short id is all digits (a real all-digit id, as 6690746 in docs/STATUS.md is)."""
    git(repo, "commit", "-qm", "digit commit\n\nclean 2956 passed")
    for n in range(1, 400):
        sha = git(repo, "rev-parse", "--short=7", "HEAD")
        if sha.isdigit():
            return sha
        git(repo, "commit", "--amend", "-qm", "digit commit\n\nclean 2956 passed", "-m", f"re-roll {n}")
    raise AssertionError("no all-digit short SHA in 399 tries")


@pytest.fixture()
def digit_repo(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "trading-hvf-tests.yml").write_text(WORKFLOW, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "code.py").write_text("x = 1\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    return tmp_path, digit_commit(tmp_path)


def test_all_digit_sha_is_read_but_dates_and_file_names_are_not():
    assert audit_rules.SHA.findall("pushed 6690746)") == ["6690746"]
    assert audit_rules.SHA.findall("see `20261101.txt` and /20261201. and 20261101 and 33554432-x and v-33554432 and 1,23456789") == []


def test_a4_all_digit_sha_is_checked_real_passes_unknown_fails(digit_repo):
    root, sha = digit_repo
    write_docs(root, STATUS_LINE.format(a=sha, n=2956).replace("push CI green: tests", "pushed"))
    assert a4(root) == []
    write_docs(root, STATUS_LINE.format(a="1234567", n=2956).replace("push CI green: tests", "pushed"))
    found = a4(root)
    assert len(found) == 1 and "1234567 is not a commit" in found[0][2]


def test_a5_completed_with_all_digit_sha_passes(tmp_path):
    line = "* P-02 INSTRUMENTS TAB: PRICE NOW BEFORE R:R -- owner 2026-11-02. DONE 6690746, deployed [Completed]\n"
    assert audit_rules.check_a5(crdir(tmp_path, line), SERVER) == []
