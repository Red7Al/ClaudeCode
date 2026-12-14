"""P-23: clean_suite.remove_tree removes only the worktree it made.

It also ran a blanket `git worktree prune`, which deletes every record in the repository whose folder it cannot see --
including records awaiting the owner's confirmation -- and it dropped a failed remove without a word. Both are tested in
a throwaway repository under the temp folder."""
import os
import shutil
import subprocess

import pytest

import clean_suite


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A throwaway repository that clean_suite treats as its own."""
    for k in [k for k in os.environ if k.startswith("GIT_")]:     # a hook's GIT_DIR would point at the real repository
        monkeypatch.delenv(k)
    for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t"), ("GIT_COMMITTER_NAME", "t"),
                 ("GIT_COMMITTER_EMAIL", "t"), ("GIT_CONFIG_COUNT", "1"), ("GIT_CONFIG_KEY_0", "gc.auto"),
                 ("GIT_CONFIG_VALUE_0", "0"), ("GIT_CEILING_DIRECTORIES", str(tmp_path))):
        monkeypatch.setenv(k, v)
    root = tmp_path / "repo"
    root.mkdir()
    for args in (("init", "-q"), ("commit", "-q", "--allow-empty", "-m", "one")):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    monkeypatch.setattr(clean_suite, "ROOT", root)
    return root


def _records(root):
    return sorted(p.name for p in (root / ".git" / "worktrees").glob("*"))


def test_only_its_own_worktree_is_removed(repo, tmp_path, capsys):
    other, mine = tmp_path / "someone_elses", tmp_path / "mine"
    clean_suite.git("worktree", "add", "--detach", "--quiet", str(other), "HEAD")
    shutil.rmtree(other)                                          # its folder is gone: a prune would take the record
    clean_suite.git("worktree", "add", "--detach", "--quiet", str(mine), "HEAD")

    clean_suite.remove_tree(mine)

    assert _records(repo) == ["someone_elses"]
    assert not mine.exists()
    assert capsys.readouterr().err == ""


def test_a_failed_remove_is_reported_with_its_cause(repo, tmp_path, capsys):
    stray = tmp_path / "not_a_worktree"
    stray.mkdir()

    clean_suite.remove_tree(stray)                                # no raise: it runs in a `finally`

    err = capsys.readouterr().err
    assert f"git worktree remove {stray} failed (exit 128)" in err
    assert "is not a working tree" in err
    assert not stray.exists()
