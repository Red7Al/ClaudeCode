"""P-88 (2026-12-17): a Closing Window run whose reconcile or capture step failed must not show success.

Both steps are continue-on-error so the later steps still run; run 50097355426 therefore reported success while the
reconcile step exited 1 (IGLoginBlocked). The last step's real script is run here with bash, with each outcome."""
import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

WORKFLOW = pathlib.Path(__file__).parent / ".github" / "workflows" / "trading-closing-window.yml"
BASH = next((p for p in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash")) if p and os.path.exists(p)), None)
STEPS = {"RECONCILE_OUTCOME": ("reconcile_fills.py", "Reconcile with IG failed"),
         "CAPTURE_OUTCOME": ("closing_bar_capture.py", "Capture the closing bar failed")}


def _steps():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["closing"]["steps"]


def test_the_last_step_reads_the_outcome_of_each_continue_on_error_step():
    steps = _steps()
    last = steps[-1]
    assert last.get("if") == "${{ !cancelled() }}", "it must run even when the judging step has failed"
    assert not last.get("continue-on-error")
    tolerated = [s for s in steps if s.get("continue-on-error")]
    assert len(tolerated) == len(STEPS), "a new continue-on-error step must be added to the last step too"
    for var, (script, _message) in STEPS.items():
        step = next(s for s in tolerated if script in s["run"])
        # outcome, not conclusion: continue-on-error rewrites the conclusion to success
        assert last["env"][var] == "${{ steps.%s.outcome }}" % step["id"]


@pytest.mark.skipif(BASH is None, reason="no bash")
@pytest.mark.parametrize("reconcile,capture", [("success", "success"), ("failure", "success"),
                                               ("success", "failure"), ("failure", "failure"),
                                               ("skipped", "skipped")])
def test_the_run_fails_and_names_each_failed_step(reconcile, capture):
    last = _steps()[-1]
    assert "OUTCOME" in str(last.get("env")), "no step fails the run on a tolerated failure"
    outcomes = {"RECONCILE_OUTCOME": reconcile, "CAPTURE_OUTCOME": capture}
    r = subprocess.run([BASH, "-e", "-c", last["run"]], env={**os.environ, **outcomes},
                       capture_output=True, text=True)
    assert r.returncode == (1 if "failure" in outcomes.values() else 0), r.stdout + r.stderr
    for var, (_script, message) in STEPS.items():
        assert (message in r.stdout) == (outcomes[var] == "failure"), r.stdout
