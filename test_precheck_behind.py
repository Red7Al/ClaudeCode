"""P-281 (2026-12-22): precheck_tests refuses to run in a checkout behind origin/main. Real git repositories in tmp_path."""
import os
import subprocess

import pytest

import precheck_tests


def _git(*a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                           "-c", "core.hooksPath=no-hooks", *a], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # A git hook exports GIT_DIR and friends: left set, the commands below would act on the real repository.
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(precheck_tests, "BASE", "origin/main")
    _git("init", "-q")
    _git("commit", "-q", "--allow-empty", "-m", "first")
    _git("update-ref", "refs/remotes/origin/main", "HEAD")
    return tmp_path


def _refusal():
    with pytest.raises(SystemExit) as e:
        precheck_tests.main()
    return str(e.value)


def test_behind_origin_main_is_refused_with_the_count(repo, monkeypatch):
    first = _git("rev-parse", "HEAD").strip()
    for n in range(3):
        _git("commit", "-q", "--allow-empty", "-m", f"upstream {n}")
    _git("update-ref", "refs/remotes/origin/main", "HEAD")
    _git("reset", "-q", "--hard", first)
    assert _refusal().startswith("precheck refused: HEAD is 3 commit(s) behind origin/main;")
    monkeypatch.setattr(precheck_tests, "BASE", "HEAD")  # another BASE does not switch the check off
    assert "3 commit(s) behind origin/main" in _refusal()


@pytest.mark.parametrize("ahead", [0, 2])
def test_level_or_ahead_of_origin_main_runs(repo, ahead):
    for n in range(ahead):
        _git("commit", "-q", "--allow-empty", "-m", f"local {n}")
    assert precheck_tests.main() == 0


def test_no_origin_main_is_named(repo):
    _git("update-ref", "-d", "refs/remotes/origin/main")
    message = _refusal()
    assert message.startswith("precheck refused: could not count the commits HEAD is behind origin/main (git exit 128: ")
    assert "origin/main" in message.split("git exit 128: ")[1]


def test_git_unavailable_is_named(repo, monkeypatch):
    monkeypatch.setattr(precheck_tests.clean_suite, "require_interpreter", lambda: None)
    monkeypatch.setenv("PATH", str(repo / "empty"))
    message = _refusal()
    assert message.startswith("precheck refused: git could not be run, so HEAD was not compared with origin/main: ")


@pytest.mark.parametrize("ahead", [0, 1])
def test_one_commit_behind_is_refused_also_when_diverged(repo, ahead):
    first = _git("rev-parse", "HEAD").strip()
    _git("commit", "-q", "--allow-empty", "-m", "upstream")
    _git("update-ref", "refs/remotes/origin/main", "HEAD")
    _git("reset", "-q", "--hard", first)
    for n in range(ahead):
        _git("commit", "-q", "--allow-empty", "-m", f"local {n}")
    assert _refusal().startswith("precheck refused: HEAD is 1 commit(s) behind origin/main;")
