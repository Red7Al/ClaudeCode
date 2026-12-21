"""Extra pre-push cases written by the test-specialist (2026-12-21). Real git, temporary bare repos."""
import subprocess

import pytest

from test_claude_guard import BY, GIT, commit, git, needs_git, pushable, shipped  # noqa: F401  (fixture)


def remote_main(work):
    return git(work, "ls-remote", "origin", "refs/heads/main").stdout.split()[:1]


def push(work, *args):
    return git(work, "push", *args, check=False)


@needs_git
def test_root_commit_with_matching_tree_is_accepted(pushable):
    sha, _ = commit(pushable, "a.txt", shipped)
    assert git(pushable, "rev-list", "--max-parents=0", "HEAD").stdout.strip() == sha
    assert push(pushable, "origin", "main").returncode == 0


@needs_git
@pytest.mark.parametrize("variant", ["trailing_space_default_cleanup", "cr_inside_value"])
def test_benign_normalisations_are_accepted_because_the_value_is_still_the_tree(pushable, variant):
    """git commit's default cleanup strips trailing spaces; tr -d '\\r' removes a stray CR. Either way the
    value compared is exactly the 40-hex tree, so accepting is safe."""
    def trailer(tree):
        return {"trailing_space_default_cleanup": f"Ship-Tree: {tree} \n{BY}\n",
                "cr_inside_value": f"Ship-Tree: {tree[:20]}\r{tree[20:]}\n{BY}\n"}[variant]
    commit(pushable, "a.txt", trailer)
    assert push(pushable, "origin", "main").returncode == 0


@needs_git
def test_verbatim_trailing_space_is_refused(pushable):
    (pushable / "a.txt").write_text("a")
    git(pushable, "add", "a.txt")
    tree = git(pushable, "write-tree").stdout.strip()
    msg = pushable / "msg.txt"
    msg.write_bytes(f"change\n\nShip-Tree: {tree} \n{BY}\n".encode())
    git(pushable, "commit", "-q", "--cleanup=verbatim", "-F", str(msg))
    sha = git(pushable, "rev-parse", "HEAD").stdout.strip()
    result = push(pushable, "origin", "main")
    assert result.returncode != 0 and sha in result.stderr


@needs_git
@pytest.mark.parametrize("variant", ["lower", "tab_sep", "upper_hex",
                                     "short", "two_ship_by", "two_ship_tree_one_wrong", "ship_by_suffix",
                                     "ship_tree_prefix"])
def test_malformed_ship_variants_are_refused(pushable, variant):
    def trailer(tree):
        return {
            "lower": f"ship-tree: {tree}\n{BY}\n",
            "tab_sep": f"Ship-Tree:\t{tree}\n{BY}\n",
            "upper_hex": f"Ship-Tree: {tree.upper()}\n{BY}\n",
            "short": f"Ship-Tree: {tree[:39]}\n{BY}\n",
            "two_ship_by": f"Ship-Tree: {tree}\n{BY}\n{BY}\n",
            "two_ship_tree_one_wrong": f"Ship-Tree: {tree}\nShip-Tree: {'0' * 40}\n{BY}\n",
            "ship_by_suffix": f"Ship-Tree: {tree}\n{BY} (not really)\n",
            "ship_tree_prefix": f"Not-Ship-Tree: {tree}\n{BY}\n",
        }[variant]
    sha, _ = commit(pushable, "a.txt", trailer)
    result = push(pushable, "origin", "main")
    assert result.returncode != 0 and sha in result.stderr
    assert not remote_main(pushable)


@needs_git
def test_crlf_message_line_endings_are_accepted(pushable):
    """A message written with CRLF (Windows editor) carries the same trailers; tr -d '\\r' strips them."""
    (pushable / "a.txt").write_text("a")
    git(pushable, "add", "a.txt")
    tree = git(pushable, "write-tree").stdout.strip()
    msg = pushable / "msg.txt"
    msg.write_bytes(f"change\r\n\r\nShip-Tree: {tree}\r\n{BY}\r\n".encode())
    git(pushable, "-c", "core.autocrlf=false", "commit", "-q", "--cleanup=verbatim", "-F", str(msg))
    assert b"\r" in subprocess.run([GIT, "cat-file", "commit", "HEAD"], cwd=pushable,
                                   capture_output=True).stdout
    assert push(pushable, "origin", "main").returncode == 0


@needs_git
def test_ship_lines_in_the_body_not_the_trailer_block_are_accepted_documented_behaviour(pushable):
    """The hook greps every line, not git interpret-trailers' last paragraph. Recorded as behaviour: safe,
    because the tree must still match; a stricter hook would refuse this."""
    sha, tree = commit(pushable, "a.txt", lambda t: f"Ship-Tree: {t}\n{BY}\n\nmore text after\n")
    parsed = git(pushable, "log", "-1", "--format=%(trailers:key=Ship-Tree,valueonly)").stdout.strip()
    assert parsed == ""            # git does not see it as a trailer
    assert push(pushable, "origin", "main").returncode == 0


@needs_git
def test_merge_commit_without_trailers_is_refused(pushable):
    commit(pushable, "a.txt", shipped)
    assert push(pushable, "origin", "main").returncode == 0
    git(pushable, "checkout", "-q", "-b", "side")
    commit(pushable, "b.txt", shipped)
    git(pushable, "checkout", "-q", "main")
    commit(pushable, "c.txt", shipped)
    git(pushable, "merge", "-q", "--no-ff", "--no-edit", "side")
    merge = git(pushable, "rev-parse", "HEAD").stdout.strip()
    result = push(pushable, "origin", "main")
    assert result.returncode != 0 and merge in result.stderr


@needs_git
def test_push_of_an_unshipped_side_branch_onto_main_refspec_is_refused(pushable):
    commit(pushable, "a.txt", shipped)
    git(pushable, "checkout", "-q", "-b", "side")
    bad, _ = commit(pushable, "b.txt", lambda t: "")
    result = push(pushable, "origin", "side:main")
    assert result.returncode != 0 and bad in result.stderr


@needs_git
def test_new_branch_other_than_main_is_not_checked(pushable):
    commit(pushable, "a.txt", lambda t: "")
    assert push(pushable, "origin", "main:feature").returncode == 0


@needs_git
def test_tag_push_is_not_checked(pushable):
    commit(pushable, "a.txt", lambda t: "")
    git(pushable, "tag", "v1")
    assert push(pushable, "origin", "v1").returncode == 0


@needs_git
def test_delete_of_main_is_not_refused_survivor(pushable):
    """SURVIVOR (limit): deleting refs/heads/main passes the hook (lsha all-zero -> continue)."""
    commit(pushable, "a.txt", shipped)
    assert push(pushable, "origin", "main").returncode == 0
    assert push(pushable, "origin", ":main").returncode == 0
    assert not remote_main(pushable)


@needs_git
def test_force_push_rewinding_main_is_not_refused_survivor(pushable):
    """SURVIVOR (limit): a force push to an older commit has an empty rsha..lsha, so nothing is checked."""
    first, _ = commit(pushable, "a.txt", shipped)
    commit(pushable, "b.txt", shipped)
    assert push(pushable, "origin", "main").returncode == 0
    assert push(pushable, "--force", "origin", f"{first}:refs/heads/main").returncode == 0
    assert remote_main(pushable) == [first]


@needs_git
def test_force_push_replacing_main_with_unshipped_history_is_refused(pushable):
    commit(pushable, "a.txt", shipped)
    assert push(pushable, "origin", "main").returncode == 0
    git(pushable, "reset", "-q", "--hard", "HEAD")
    git(pushable, "commit", "-q", "--amend", "-m", "rewritten, no trailers")
    bad = git(pushable, "rev-parse", "HEAD").stdout.strip()
    result = push(pushable, "--force", "origin", "main")
    assert result.returncode != 0 and bad in result.stderr


@needs_git
def test_remote_tip_unknown_locally_refuses_with_the_cause(pushable, tmp_path):
    """The 'cannot list commits' branch: the remote moved on and this clone does not have its tip."""
    commit(pushable, "a.txt", shipped)
    assert push(pushable, "origin", "main").returncode == 0
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "main", str(tmp_path / "origin.git"), str(other))
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid")):
        git(other, "config", key, value)
    commit(other, "x.txt", shipped)
    git(other, "push", "-q", "--no-verify", "origin", "main")
    commit(pushable, "b.txt", shipped)
    # --force so git itself does not reject as non-fast-forward before the hook; the hook must refuse.
    result = push(pushable, "--force", "origin", "main")
    assert result.returncode != 0 and "could not list the commits" in result.stderr
