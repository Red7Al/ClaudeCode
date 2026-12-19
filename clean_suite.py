"""The suite as CI runs it, from this checkout, in one command (test specialist 2026-11-30; owner: "make us much automated
as it can to reduce token cost over the long run").

Builds a clean tree in a temporary folder -- a detached `git worktree` of HEAD (tests run git) plus every modified and untracked file git does not
ignore (so the change under review is in it, and `.env`, `hvf_web/snapshot.json` and other local state are not) -- sets
the placeholder env of the pytest step in .github/workflows/trading-hvf-tests.yml, and runs
`pytest -q -m "not live_state"` there. Exits with PYTEST'S exit code (never read through a pipe).

    usage: clean_suite.py [pytest args...]        e.g. clean_suite.py test_identity_sweep.py -x
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORKFLOW = ROOT / ".github" / "workflows" / "trading-hvf-tests.yml"
# Never in a clean run: these switch on live IG / database access (db_pool.py, conftest.py).
LIVE_SWITCHES = ("HVF_LIVE", "HVF_LIVE_STATE_TESTS")


def require_interpreter(path=None) -> str:
    """The interpreter the suite tools run pytest with (sys.executable), checked to exist and to run. The one place that
    decides it; clean_suite, precheck_tests and mutation_check call it. On 2026-12-18 21:30 Scripts\\python.exe vanished from
    three venvs at once and every run failed with a generic error. Raises SystemExit naming the cause."""
    path = str(path if path is not None else sys.executable)
    rebuild = "rebuild with tools/make_test_venv.ps1"
    if not Path(path).is_file():
        raise SystemExit(f"venv launcher missing: {path}; {rebuild}")
    try:
        done = subprocess.run([path, "-c", "pass"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise SystemExit(f"venv launcher does not run: {path} ({type(e).__name__}: {e}); {rebuild}")
    if done.returncode:
        raise SystemExit(f"venv launcher does not run: {path} (exit {done.returncode}: "
                         f"{done.stderr.strip()[:200]}); {rebuild}")
    return path


def git(*a) -> str:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def ci_env() -> dict:
    """os.environ minus the live switches, plus the pytest step's placeholder env read from the workflow itself."""
    text = WORKFLOW.read_text(encoding="utf-8")
    step = re.search(r"pytest -q -m \"not live_state\"\s*\n\s*env:\s*\n((?:\s+[A-Z_]+:.*\n)+)", text)
    if not step:
        raise SystemExit(f"clean_suite: could not find the pytest step's env block in {WORKFLOW}")
    placeholders = dict(re.findall(r"([A-Z_]+):\s*(\S+)", step.group(1)))
    env = {k: v for k, v in os.environ.items() if k not in LIVE_SWITCHES and k != "HVF_WEB_TIER"}
    env.update(placeholders, PYTHONIOENCODING="utf-8")
    return env


def build_tree(dest: Path) -> list:
    """A detached git worktree of HEAD at `dest` (several tests run git) plus the working changes. Returns the overlaid
    paths (modified and untracked, not ignored). Remove it with remove_tree(dest)."""
    git("worktree", "add", "--detach", "--quiet", str(dest), "HEAD")
    changed = git("ls-files", "-m", "-o", "--exclude-standard").split("\n")
    deleted = set(git("ls-files", "-d").split("\n"))
    overlay = []
    for f in filter(None, changed):
        src = ROOT / f
        if f in deleted:
            (dest / f).unlink(missing_ok=True)
        elif src.is_file() and not f.startswith((".codegraph/", "msg")) and f != "a.claude.tmp":
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / f)
            overlay.append(f)
    return overlay


def remove_tree(dest: Path) -> None:
    """Remove the worktree build_tree made, and no other record: never `git worktree prune`, which deletes every
    record whose folder it cannot see (P-23). A failure is printed, not raised: this runs in a `finally`."""
    done = subprocess.run(["git", "worktree", "remove", "--force", str(dest)], cwd=ROOT, capture_output=True,
                          text=True)
    shutil.rmtree(dest, ignore_errors=True)
    if done.returncode:
        print(f"clean_suite: git worktree remove {dest} failed (exit {done.returncode}): {done.stderr.strip()} -- "
              f"any record of it stays in .git/worktrees", file=sys.stderr, flush=True)


def main(args) -> int:
    require_interpreter()
    tmp = Path(tempfile.mkdtemp(prefix="clean_suite_")) / "tree"
    try:
        overlay = build_tree(tmp)
        print(f"clean_suite: HEAD {git('rev-parse', '--short', 'HEAD').strip()} + {len(overlay)} working file(s): "
              f"{', '.join(overlay) or 'none'}", flush=True)
        for leak in (".env", "hvf_web/snapshot.json"):
            if (tmp / leak).exists():
                raise SystemExit(f"clean_suite: {leak} is in the clean tree; it is local state and must not be")
        rc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-m", "not live_state",
                             *args], cwd=tmp, env=ci_env()).returncode
        print(f"clean_suite: pytest exit code {rc}", flush=True)
        return rc
    finally:
        remove_tree(tmp)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
