"""claude_guard (P-72): the hook that stops the main Claude session doing SME work.

The guard and installer are run for real with Windows PowerShell 5.1 against temporary folders; nothing is
installed. Where PowerShell 5.1 is absent (Linux CI) those tests skip and the static ones still run. The
payload shape is the one in Claude Code's hooks documentation; the capture step proves it on the owner's
machine before enforcement."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent
GUARD_DIR = REPO / "tools" / "claude_guard"
POWERSHELL = shutil.which("powershell") if sys.platform == "win32" else None
needs_powershell = pytest.mark.skipif(not POWERSHELL, reason="Windows PowerShell 5.1 is not on this machine")

MAIN_TOOLS = ["Agent", "Read", "Grep", "Glob", "SendMessage", "ToolSearch", "SendFeedback", "AskUserQuestion"]
ROOT = r"C:\work\EndToEndTrading"


def powershell(script, args, stdin="", env_extra=None):
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "CLAUDE_CONFIG_DIR")}
    env.update(env_extra or {})
    return subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(script), *args], input=stdin.encode("utf-8"), capture_output=True, env=env, timeout=60)


def guard(payload, project=ROOT, mode="enforce", extra=()):
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    env = {"CLAUDE_PROJECT_DIR": project} if project else {}
    return powershell(GUARD_DIR / "guard.ps1", ["-Root", ROOT, "-Mode", mode, *extra], stdin, env)


def call(tool, agent=None, cwd=ROOT, **tool_input):
    payload = {"session_id": "s", "cwd": cwd, "hook_event_name": "PreToolUse", "tool_name": tool,
               "tool_input": tool_input}
    if agent:
        payload.update(agent_id="agent-1", agent_type=agent)
    return payload


def denial(result):
    """The deny reason, or None when the guard made no decision. Anything else is a failure."""
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    if not result.stdout.strip():
        return None
    answer = json.loads(result.stdout)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse"
    assert answer["permissionDecision"] == "deny", "the guard must never answer allow"
    return answer["permissionDecisionReason"]


# ---- static: run everywhere ------------------------------------------------------------------------------

def test_template_runs_the_installed_copy_and_fails_closed():
    settings = json.loads((GUARD_DIR / "managed-settings.json").read_text())
    (entry,) = settings["hooks"]["PreToolUse"]
    (hook,) = entry["hooks"]
    assert entry["matcher"] == "*"
    assert hook["onFailure"] == "block"
    assert hook["command"].lower().endswith(r"\windowspowershell\v1.0\powershell.exe")
    assert "-NoProfile" in hook["args"]
    assert hook["args"][hook["args"].index("-File") + 1] == r"C:\Program Files\ClaudeCode\guard.ps1"


def test_listed_agents_are_exactly_the_project_agents():
    script = (GUARD_DIR / "guard.ps1").read_text()
    block = re.search(r"\$ListedAgents = @\((.*?)\)", script, re.S).group(1)
    defined = {re.search(r"^name:\s*(\S+)", p.read_text(encoding="utf8"), re.M).group(1)
               for p in (REPO / ".claude" / "agents").glob("*.md")}
    assert set(re.findall(r"'([^']+)'", block)) == defined


def test_template_is_not_swallowed_by_the_json_ignore_rule():
    ignored = subprocess.run(["git", "check-ignore", "-q", "tools/claude_guard/managed-settings.json"], cwd=REPO)
    assert ignored.returncode == 1


# ---- main session ------------------------------------------------------------------------------------------

@needs_powershell
@pytest.mark.parametrize("tool", MAIN_TOOLS)
def test_main_session_keeps_briefing_reading_and_searching(tool):
    assert denial(guard(call(tool))) is None


@needs_powershell
@pytest.mark.parametrize("tool", ["Bash", "PowerShell", "Write", "Edit", "NotebookEdit", "Skill", "WebFetch",
                                  "Workflow", "Monitor", "mcp__claude_ai_Supabase__list_tables", "read"])
def test_main_session_is_refused_everything_else_naming_the_rule(tool):
    reason = denial(guard(call(tool, command="ls", file_path=ROOT + r"\a.py")))
    assert reason and "CLAUDE.md Rule 2" in reason and tool in reason


@needs_powershell
def test_agent_id_inside_tool_input_does_not_make_the_main_session_a_subagent():
    assert denial(guard(call("Bash", command="ls", agent_id="x", agent_type="developer")))


# ---- scope -------------------------------------------------------------------------------------------------

@needs_powershell
@pytest.mark.parametrize("project", [r"C:\work\OtherProject", r"C:\work\EndToEndTradingTwo", r"C:\work"])
def test_other_projects_are_unaffected_even_with_unreadable_input(project):
    assert denial(guard(call("Bash", command="rm -rf x"), project=project)) is None
    assert denial(guard("not json", project=project)) is None


@needs_powershell
@pytest.mark.parametrize("project", [ROOT, ROOT.lower() + "\\", "C:/work/EndToEndTrading",
                                     ROOT + r"\.claude\worktrees\w1"])
def test_the_project_is_recognised_however_it_is_spelled(project):
    assert denial(guard(call("Bash", command="ls"), project=project))


@needs_powershell
def test_without_the_environment_variable_the_payload_cwd_decides():
    assert denial(guard(call("Bash", command="ls"), project=None))
    assert denial(guard(call("Bash", command="ls", cwd=r"C:\work\Other"), project=None)) is None


# ---- subagents ---------------------------------------------------------------------------------------------

@needs_powershell
@pytest.mark.parametrize("agent", ["general-purpose", "Explore", "fork", "Developer", "plugin:developer"])
def test_unlisted_agent_types_are_read_only(agent):
    for tool in ("Read", "Grep", "Glob", "SubagentHandback"):
        assert denial(guard(call(tool, agent=agent))) is None
    for tool in ("Bash", "Write", "Edit", "PowerShell"):
        reason = denial(guard(call(tool, agent=agent, command="ls", file_path=ROOT + r"\a.py")))
        assert reason and "read-only" in reason


@needs_powershell
def test_subagent_without_a_type_is_read_only():
    payload = call("Bash", command="ls")
    payload["agent_id"] = "agent-1"
    assert "read-only" in denial(guard(payload))


@needs_powershell
@pytest.mark.parametrize("path", [
    ROOT + r"\.claude\settings.json", ".claude/agents/developer.md", ROOT + r"\sub\..\.CLAUDE\x",
    "C:/Users/someone/.claude/settings.json", "/c/Users/someone/.claude/CLAUDE.md", "~/.claude/settings.json",
    ROOT + "\\.claude.\\settings.json", ROOT + r"\CLAUDE~1\settings.json",
    r"C:\Program Files\ClaudeCode\managed-settings.json", r"C:\PROGRA~1\ClaudeCode\guard.ps1"])
@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_no_agent_may_write_claude_configuration(tool, path):
    reason = denial(guard(call(tool, agent="developer", file_path=path)))
    assert reason and "Claude configuration" in reason


@needs_powershell
@pytest.mark.parametrize("path", [ROOT + r"\ig_shim.py", ROOT + r"\CLAUDE.md", ROOT + r"\a.claude.tmp",
                                  ROOT + r"\tools\claude_guard\guard.ps1", r"C:\Temp\claude\scratchpad\x.py"])
def test_listed_agents_still_write_ordinary_files(path):
    assert denial(guard(call("Write", agent="developer", file_path=path))) is None


@needs_powershell
@pytest.mark.parametrize("tool,command", [
    ("Bash", "echo x > .claude/settings.json"),
    ("Bash", "rm ~/.claude/settings.json"),
    ("Bash", "sed -i 's/a/b/' .claude/agents/developer.md"),
    ("Bash", "git checkout -- .claude/settings.json"),
    ("Bash", "python -c \"open('.claude/x','w').write('')\""),
    ("Bash", "cp x '/c/Program Files/ClaudeCode/managed-settings.json'"),
    ("PowerShell", "Set-Content -Path \"$env:ProgramFiles\\ClaudeCode\\guard.ps1\" -Value x"),
    ("PowerShell", "Remove-Item C:\\Users\\x\\.claude -Recurse"),
])
def test_shell_writes_to_claude_configuration_are_refused(tool, command):
    reason = denial(guard(call(tool, agent="developer", command=command)))
    assert reason and "Claude configuration" in reason


@needs_powershell
@pytest.mark.parametrize("command", [
    "cat .claude/agents/developer.md", "ls .claude 2>/dev/null", "grep -rn x .claude/agents 2>&1",
    "git add .claude/agents/developer.md", "echo x > a.claude.tmp",
    "echo x > /c/Users/x/OneDrive/ClaudeCode/EndToEndTrading/notes.txt", "rm build.log"])
def test_shell_reading_and_ordinary_writing_are_not_refused(command):
    assert denial(guard(call("Bash", agent="developer", command=command))) is None


COMMITS = ["git commit -F msg.txt", "git push", "git -C /c/work/x push origin main",
           "git -c user.name=a commit -m b", "PATH=\"/c/s:$PATH\" git commit -F msg.txt",
           "git add a && git commit -m x", "git.exe push", "bash -c 'git push'", "git --no-pager \\\n push",
           "& 'C:\\Program Files\\Git\\bin\\git.exe' push"]


@needs_powershell
@pytest.mark.parametrize("command", COMMITS)
def test_only_the_github_specialist_may_commit_or_push(command):
    for agent in ("developer", "test-specialist", "project-manager", "architect"):
        reason = denial(guard(call("Bash", agent=agent, command=command)))
        assert reason and "only the github-specialist" in reason
    assert denial(guard(call("Bash", agent="github-specialist", command=command))) is None


@needs_powershell
@pytest.mark.parametrize("command", ["git status", "git log --oneline -5", "git diff origin/main",
                                     "git grep -nw push_snapshot", "git log --grep=push", "ls"])
def test_other_git_commands_are_not_refused(command):
    assert denial(guard(call("Bash", agent="architect", command=command))) is None


# ---- failure paths -----------------------------------------------------------------------------------------

@needs_powershell
@pytest.mark.parametrize("payload,cause", [
    ("", "empty"), ("{not json", "failed at guard.ps1"), ("[]", "no tool_name"),
    ({"cwd": ROOT}, "no tool_name"),
    (call("Write", agent="developer"), "no file_path"),
    (call("Bash", agent="developer"), "no command"),
])
def test_input_that_cannot_be_judged_is_blocked_with_the_cause(payload, cause):
    result = guard(payload)
    assert result.returncode == 2 and not result.stdout.strip()
    assert cause in result.stderr.decode(errors="replace")


@needs_powershell
@pytest.mark.parametrize("args", [["-Mode", "enforce"], ["-Root", "__PROJECT_ROOT__"],
                                  ["-Root", ROOT, "-Mode", "enforced"]])
def test_a_misconfigured_hook_blocks_instead_of_silently_allowing(args):
    result = powershell(GUARD_DIR / "guard.ps1", args, json.dumps(call("Read")), {"CLAUDE_PROJECT_DIR": ROOT})
    assert result.returncode == 2, result.stderr


# ---- capture -----------------------------------------------------------------------------------------------

@needs_powershell
def test_capture_records_identity_fields_blocks_nothing_and_never_stores_tool_input(tmp_path):
    log = tmp_path / "capture.jsonl"
    for payload in (call("Bash", command="echo SECRET-VALUE"), call("Write", agent="developer", content="SECRET-VALUE")):
        result = guard(payload, mode="capture", extra=["-CaptureLog", str(log)])
        assert result.returncode == 0 and not result.stdout.strip()
    assert "SECRET-VALUE" not in log.read_text()
    main, sub = [json.loads(line) for line in log.read_text().splitlines()]
    assert (main["has_agent_id"], main["in_scope"], main["project_dir_env"]) == (False, True, ROOT)
    assert (sub["has_agent_id"], sub["agent_type"], sub["tool_name"]) == (True, "developer", "Write")
    assert "tool_input" in main["payload_fields"]


@needs_powershell
def test_capture_failure_says_why_and_does_not_block(tmp_path):
    result = guard(call("Bash"), mode="capture", extra=["-CaptureLog", str(tmp_path)])   # a folder, not a file
    assert result.returncode == 1
    assert "Nothing was blocked" in result.stderr.decode(errors="replace")


# ---- installer (temporary folders only) --------------------------------------------------------------------

def install(tmp_path, action, log=None):
    return powershell(GUARD_DIR / "install.ps1",
                      ["-Action", action, "-ProjectRoot", ROOT, "-PolicyDir", str(tmp_path / "policy"),
                       "-CaptureLog", str(log or tmp_path / "capture.jsonl")])


def installed_hook(tmp_path):
    text = (tmp_path / "policy" / "managed-settings.json").read_bytes()
    assert not text.startswith(b"\xef\xbb\xbf")
    return json.loads(text)["hooks"]["PreToolUse"][0]["hooks"][0]


def run_installed(tmp_path, payload):
    hook = installed_hook(tmp_path)
    return subprocess.run([hook["command"], *hook["args"]], input=json.dumps(payload).encode(), capture_output=True,
                          env={**os.environ, "CLAUDE_PROJECT_DIR": ROOT}, timeout=60)


@needs_powershell
def test_capture_then_enforce_then_remove(tmp_path):
    result = install(tmp_path, "Capture")
    assert result.returncode == 0, result.stderr
    assert "onFailure" not in installed_hook(tmp_path)
    assert denial(run_installed(tmp_path, call("Bash", command="ls"))) is None

    refused = install(tmp_path, "Enforce")
    assert refused.returncode == 1 and "agent_type 'developer'" in refused.stderr.decode(errors="replace")
    assert "capture" in installed_hook(tmp_path)["args"]

    run_installed(tmp_path, call("Agent"))
    run_installed(tmp_path, call("Grep", agent="developer"))
    result = install(tmp_path, "Enforce")
    assert result.returncode == 0, result.stderr
    assert installed_hook(tmp_path)["onFailure"] == "block"
    assert denial(run_installed(tmp_path, call("Bash", command="ls")))

    assert install(tmp_path, "Remove").returncode == 0
    assert list((tmp_path / "policy").iterdir()) == []


@needs_powershell
@pytest.mark.parametrize("records,missing", [
    ([], "project root"),
    ([("Agent", True, "developer")], "without agent_id"),
    ([("Agent", False, None), ("Grep", True, "general-purpose")], "agent_type 'developer'"),
])
def test_enforce_is_refused_until_every_field_is_proven(tmp_path, records, missing):
    log = tmp_path / "capture.jsonl"
    log.write_text("".join(json.dumps({"tool_name": t, "has_agent_id": h, "agent_type": a, "in_scope": True,
                                       "project_dir_env": ROOT}) + "\n" for t, h, a in records))
    result = install(tmp_path, "Enforce")
    assert result.returncode == 1 and missing in result.stderr.decode(errors="replace")
    assert not (tmp_path / "policy" / "managed-settings.json").exists()


@needs_powershell
@pytest.mark.parametrize("action", ["Capture", "Remove"])
def test_someone_elses_policy_file_is_left_untouched(tmp_path, action):
    policy = tmp_path / "policy"
    policy.mkdir()
    (policy / "managed-settings.json").write_text('{"permissions": {"deny": []}}')
    result = install(tmp_path, action)
    assert result.returncode == 1 and "did not write" in result.stderr.decode(errors="replace")
    assert (policy / "managed-settings.json").read_text() == '{"permissions": {"deny": []}}'
    assert not (policy / "guard.ps1").exists()


# ---- pre-push hook: the pushed tree is the tree the test-specialist passed (real git, temporary repos) -------

HOOK = REPO / "tools" / "git_hooks" / "pre-push-ship.sh"
GIT = shutil.which("git")
needs_git = pytest.mark.skipif(not GIT, reason="git is not on this machine")
BY = "Ship-By: test-specialist 2026-12-21"


def git(cwd, *args, check=True):
    result = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, timeout=60)
    assert not check or result.returncode == 0, result.stderr
    return result


@pytest.fixture
def pushable(tmp_path):
    """A repo whose origin is a bare repo, with the hook installed as .git/hooks/pre-push."""
    git(tmp_path, "init", "-q", "--bare", "origin.git")
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        git(work, "config", key, value)
    git(work, "remote", "add", "origin", str(tmp_path / "origin.git"))
    hook = work / ".git" / "hooks" / "pre-push"
    hook.write_bytes(HOOK.read_bytes().replace(b"\r\n", b"\n"))
    hook.chmod(0o755)
    return work


def commit(work, name, trailer):
    """Commit a new file. trailer(tree) returns the message trailer lines for the tree about to be committed."""
    (work / name).write_text(name)
    git(work, "add", name)
    tree = git(work, "write-tree").stdout.strip()
    git(work, "commit", "-q", "-m", "change\n\n" + trailer(tree))
    return git(work, "rev-parse", "HEAD").stdout.strip(), tree


def shipped(tree):
    return f"Ship-Tree: {tree}\n{BY}\n"


@needs_git
def test_push_of_a_commit_whose_tree_is_the_shipped_tree_succeeds(pushable):
    commit(pushable, "a.txt", shipped)
    result = git(pushable, "push", "origin", "main", check=False)
    assert result.returncode == 0, result.stderr
    assert git(pushable, "ls-remote", "origin", "refs/heads/main").stdout.strip()


@needs_git
def test_push_is_refused_when_ship_tree_differs_from_the_tree_naming_both_hashes(pushable):
    other = "0123456789abcdef0123456789abcdef01234567"
    sha, tree = commit(pushable, "a.txt", lambda _tree: shipped(other))
    result = git(pushable, "push", "origin", "main", check=False)
    assert result.returncode != 0
    assert sha in result.stderr and tree in result.stderr and other in result.stderr
    assert not git(pushable, "ls-remote", "origin", "refs/heads/main").stdout.strip()


@pytest.mark.parametrize("trailer", ["", "Ship-Tree: abc\n" + BY + "\n", "Ship-Tree: {tree}\n",
                                     "Ship-Tree: {tree}\nShip-By: someone-else 2026-12-21\n"])
@needs_git
def test_push_is_refused_when_the_ship_lines_are_missing_or_malformed(pushable, trailer):
    sha, _ = commit(pushable, "a.txt", lambda tree: trailer.replace("{tree}", tree))
    result = git(pushable, "push", "origin", "main", check=False)
    assert result.returncode != 0 and sha in result.stderr and "no valid" in result.stderr


@needs_git
def test_one_bad_commit_among_good_ones_refuses_the_whole_push(pushable):
    commit(pushable, "a.txt", shipped)
    bad, _ = commit(pushable, "b.txt", lambda _tree: "")
    result = git(pushable, "push", "origin", "main", check=False)
    assert result.returncode != 0 and bad in result.stderr
    assert not git(pushable, "ls-remote", "origin", "refs/heads/main").stdout.strip()


@needs_git
def test_only_commits_not_yet_on_the_remote_are_checked_and_other_branches_are_free(pushable):
    commit(pushable, "a.txt", shipped)
    assert git(pushable, "push", "origin", "main", check=False).returncode == 0
    git(pushable, "checkout", "-q", "-b", "side")
    commit(pushable, "b.txt", lambda _tree: "")
    assert git(pushable, "push", "origin", "side", check=False).returncode == 0
    git(pushable, "checkout", "-q", "main")
    assert git(pushable, "push", "origin", "main", check=False).returncode == 0   # nothing new
