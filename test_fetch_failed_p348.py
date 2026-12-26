#!/usr/bin/env python3
# ======================================================================================================================
# File:         test_fetch_failed_p348.py
# Created:      2026-12-26
#
# P-348: run 51796276779 (2026-12-25 14:00 UTC) could not reach IONOS over SSH ("Network is unreachable"), said "no
# evening snapshot", did not retry and emailed nobody. Covers the fetch script (run for real in bash against a fake
# ssh that runs the real remote command), the workflow's steps, and the failure email including with the database down.
# Hosts, users and paths below are invented markers: they stand for secrets that must never be printed.
# ======================================================================================================================

import datetime as dt
import json
import os
import shutil
import subprocess
import sys

import pytest
import yaml

from hvf_web import order_bridge

REAL_ABORT = order_bridge._abort        # before conftest's offline wrapper replaces it
ROOT = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(ROOT, ".github", "scripts", "fetch_ionos_evening.sh")
SECRETS = ("SECRETHOST", "SECRETUSER", "SECRETKEY", "SECRETDIR")
UNREACHABLE = "ssh: connect to host SECRETHOST port 22: Network is unreachable"

FAKE_SSH = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_LOG"
n=$(wc -l < "$FAKE_LOG")
if [ "$n" -le "${FAKE_FAILS:-0}" ]; then echo "$FAKE_STDERR" >&2; exit 255; fi
if [ -n "${FAKE_RC:-}" ]; then echo "cat: SECRETDIR: Permission denied" >&2; exit "$FAKE_RC"; fi
exec bash -c "${@: -1}"
"""


def _bash():
    for cand in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash")):
        if cand and os.path.isfile(cand) and "system32" not in cand.lower():
            return cand
    pytest.skip("no bash")


def _run(tmp_path, script_text, *, fails=0, stderr=UNREACHABLE, rc="", content='{"ok": 1}', extra=None):
    """Run `script_text` with bash -e from a throwaway checkout. Returns (result, ssh calls, outputs, dest)."""
    bash = _bash()
    fake, work, temp = tmp_path / "bin", tmp_path / "work", tmp_path / "temp"
    src = tmp_path / "SECRETDIR"
    for d in (fake, work / ".github" / "scripts", work / "hvf_web", temp, src):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copy(SCRIPT, work / ".github" / "scripts")
    (fake / "ssh").write_text(FAKE_SSH, encoding="utf-8", newline="\n")
    (fake / "ssh").chmod(0o755)
    if content is not None:
        (src / "snapshot.json").write_text(content, encoding="utf-8")
    (work / "step.sh").write_text(script_text, encoding="utf-8", newline="\n")
    log, out = tmp_path / "ssh.log", tmp_path / "output.txt"
    env = dict(os.environ, IONOS_SSH_KEY="SECRETKEY", IONOS_USER="SECRETUSER", IONOS_HOST="SECRETHOST",
               IONOS_SRC_DIR=src.as_posix(), RUNNER_TEMP=temp.as_posix(), IONOS_RETRY_SLEEP="0",
               FAKE_LOG=log.as_posix(), FAKE_FAILS=str(fails), FAKE_STDERR=stderr, FAKE_RC=rc,
               GITHUB_OUTPUT=out.as_posix(), **(extra or {}))
    cmd = (f'export PATH="$(cygpath -u "{fake}" 2>/dev/null || echo "{fake}"):'
           f'$(cygpath -u "{os.path.dirname(sys.executable)}" 2>/dev/null || echo "{os.path.dirname(sys.executable)}")'
           f':$PATH"; bash -e step.sh')
    r = subprocess.run([bash, "-c", cmd], cwd=work, env=env, capture_output=True, text=True)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    outputs = dict(l.split("=", 1) for l in out.read_text(encoding="utf-8").splitlines()) if out.exists() else {}
    assert list(temp.iterdir()) == [], "the key file and ssh's words are deleted on every exit"
    assert not (work / "hvf_web" / "snapshot.json.new").exists()
    return r, calls, outputs, work / "hvf_web"


def _fetch(tmp_path, **kw):
    return _run(tmp_path, "bash .github/scripts/fetch_ionos_evening.sh snapshot.json hvf_web\n", **kw)


def _no_secrets(*texts):
    for text in texts:
        for s in SECRETS:
            assert s not in text, (s, text)


def test_an_ssh_failure_is_retried_and_a_later_attempt_succeeds(tmp_path):
    r, calls, outputs, dest = _fetch(tmp_path, fails=2)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(calls) == 3 and all("ConnectTimeout=20" in c for c in calls)
    assert json.loads((dest / "snapshot.json").read_text(encoding="utf-8")) == {"ok": 1}
    assert "fetch_cause" not in outputs
    _no_secrets(r.stdout, r.stderr)


@pytest.mark.parametrize("stderr,cause", [
    (UNREACHABLE, "network unreachable"),
    ("ssh: connect to host SECRETHOST port 22: Connection timed out", "connection timed out"),
    ("ssh: connect to host SECRETHOST port 22: Connection refused", "connection refused"),
    ("ssh: Could not resolve hostname SECRETHOST: Name or service not known", "host name did not resolve"),
    ("SECRETUSER@SECRETHOST: Permission denied (publickey,password).", "login or key refused"),
    ("Host key verification failed.", "host key check failed"),
    ("Connection closed by 192.0.2.1 port 22", "connection closed by the server"),
    ("something new about SECRETHOST", "cause not recognised"),
])
def test_three_ssh_failures_exit_4_naming_a_fixed_cause(tmp_path, stderr, cause):
    r, calls, outputs, dest = _fetch(tmp_path, fails=99, stderr=stderr)
    assert r.returncode == 4, r.stdout + r.stderr
    assert len(calls) == 3
    assert f"after 3 attempts ({cause})" in outputs["fetch_cause"]
    assert "::error::" + outputs["fetch_cause"] in r.stdout
    assert "not on IONOS" not in r.stdout and not (dest / "snapshot.json").exists()
    _no_secrets(r.stdout, r.stderr, outputs["fetch_cause"])


@pytest.mark.parametrize("kw,code,words", [
    (dict(content=None), 3, "is not on IONOS. Run Scanner Snapshot Publish."),
    (dict(rc="1"), 5, "could not be read on IONOS (remote exit 1)"),
    (dict(content="{half"), 6, "is not valid JSON"),
])
def test_other_failures_have_their_own_code_and_are_not_retried(tmp_path, kw, code, words):
    r, calls, outputs, dest = _fetch(tmp_path, **kw)
    assert r.returncode == code, r.stdout + r.stderr
    assert len(calls) == 1
    assert words in outputs["fetch_cause"]
    assert not (dest / "snapshot.json").exists()
    _no_secrets(r.stdout, r.stderr, outputs["fetch_cause"])


def test_a_best_effort_caller_gets_a_warning_not_an_error(tmp_path):
    r, *_ = _fetch(tmp_path, content=None, extra={"IONOS_FETCH_LEVEL": "warning"})
    assert "::warning::snapshot.json is not on IONOS" in r.stdout and "::error::" not in r.stdout


def _steps():
    with open(os.path.join(ROOT, ".github", "workflows", "trading-order-bridge.yml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)["jobs"]["bridge"]["steps"]


def _email_step():
    return next(s for s in _steps() if "--fetch-failed" in str(s.get("run", "")))


@pytest.mark.parametrize("kw,code", [(dict(fails=99), "4"), (dict(content=None), "3")])
def test_the_workflows_fetch_step_records_the_exit_code_and_cause(tmp_path, kw, code):
    step = next(s for s in _steps() if s.get("id") == "snapshot")
    r, _calls, outputs, _dest = _run(tmp_path, step["run"], **kw)
    assert r.returncode == 1, r.stdout + r.stderr
    assert outputs["fetch_rc"] == code and outputs["fetch_cause"]
    assert "no evening snapshot" not in r.stdout
    _no_secrets(r.stdout, r.stderr)


def test_the_email_step_runs_only_on_a_failed_fetch_and_cannot_reach_ig():
    steps, step = _steps(), _email_step()
    assert step["if"] == "failure() && steps.snapshot.outputs.fetch_rc != ''"
    ig = {k: v for k, v in step["env"].items() if k.startswith("IG_")}
    assert set(ig) == {"IG_API_KEY", "IG_USERNAME", "IG_PASSWORD", "IG_ACCOUNT_ID"}
    assert set(ig.values()) == {"no-ig-in-this-step"}, "literal words, never an IG secret"
    assert set(step["env"]) - set(ig) == {"FETCH_RC", "FETCH_CAUSE", "SUPABASE_USER", "SUPABASE_DB_PASSWORD",
                                          "RESEND_API_KEY", "YAHOO_USER", "YAHOO_APP_PASSWORD",
                                          "DB_POOL_FULL_PATIENCE_SECS"}
    assert step["env"]["DB_POOL_FULL_PATIENCE_SECS"] == "30"
    assert step["env"]["FETCH_CAUSE"] == "${{ steps.snapshot.outputs.fetch_cause }}"
    assert step["env"]["FETCH_RC"] == "${{ steps.snapshot.outputs.fetch_rc }}"
    assert step["run"] == "python -m hvf_web.order_bridge --fetch-failed"
    assert not step.get("continue-on-error")
    ids = [s.get("id") for s in steps]
    order = [i for i, s in enumerate(steps) if "python -m hvf_web.order_bridge" == str(s.get("run", ""))]
    assert ids.index("snapshot") < order[0] < steps.index(step), "a failed fetch skips the order step"
    assert "if" not in steps[order[0]]


# -- the email ---------------------------------------------------------------------------------------------------------
HOLDER = ["holder@example.invalid"]
CAUSE = "SSH to IONOS failed after 3 attempts (network unreachable): snapshot.json was not fetched, and may well be there"


def _clock(monkeypatch, hour):
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 12, 25, hour, 0, tzinfo=tz)
    monkeypatch.setattr(order_bridge, "datetime", Clock)


@pytest.fixture
def outbox(monkeypatch):
    """The real _abort and the real _email_alert (dedupe and cap), over an in-memory app_config and a fake sender."""
    store, sent = {}, []
    monkeypatch.setattr(order_bridge, "_abort", REAL_ABORT)
    monkeypatch.setattr("run_session.get_user_profile", lambda *a, **k: {"name": "Owner"})
    monkeypatch.setattr("ig_shim._profile_recipients", lambda profile: HOLDER)
    monkeypatch.setattr("config_store.get_value", lambda k, d="", **kw: store.get(k, d))
    monkeypatch.setattr("config_store.set_value", lambda k, v, updated_by="": store.__setitem__(k, v) or True)
    monkeypatch.setattr("trade_email.send_simple_email", lambda **k: sent.append(k) or True)
    monkeypatch.setattr("trade_email.record_email", lambda *a, **k: "ref")
    monkeypatch.setenv("RESEND_API_KEY", "x")
    for forbidden in ("ig_shim.place_hvf_order_from_sig", "ig_shim.get_working_orders", "ig_shim.get_open_positions"):
        monkeypatch.setattr(forbidden, lambda *a, **k: pytest.fail("the failure step reached IG"))
    monkeypatch.setenv("FETCH_CAUSE", CAUSE)
    monkeypatch.setenv("FETCH_RC", "4")
    return sent


def test_the_holder_is_emailed_the_real_cause_and_that_candidates_are_unknown(monkeypatch, outbox):
    _clock(monkeypatch, 14)
    assert order_bridge.main(["--fetch-failed"]) == 0
    mail, = outbox
    assert mail["recipients"] == HOLDER and mail["kind"] == "order_not_placed"
    assert mail["subject"] == ("Order Bridge pass ABORTED -- no order placed (snapshot not fetched), "
                               "pass of 14:00 UTC")
    assert CAUSE in mail["text"] and "No order was placed this pass." in mail["text"]
    assert "candidates are unknown, so no order list is available" in mail["text"]


def test_later_lost_passes_are_emailed_too_up_to_the_cap_of_three(monkeypatch, outbox):
    for hour in (8, 10, 12, 14):
        _clock(monkeypatch, hour)
        order_bridge.main(["--fetch-failed"])
    assert [m["subject"][-9:] for m in outbox] == ["08:00 UTC", "10:00 UTC", "12:00 UTC"]


def test_a_step_that_recorded_no_cause_says_so(monkeypatch, outbox):
    monkeypatch.setenv("FETCH_CAUSE", "")
    monkeypatch.setenv("FETCH_RC", "1")
    order_bridge.main(["--fetch-failed"])
    assert "the fetch step failed (exit 1) without recording a cause" in outbox[0]["text"]


DOWN = r"""
import os, socket, sys
import dotenv; dotenv.load_dotenv = lambda *a, **k: False      # no .env: nothing real can be reached
def refuse(*a, **k): raise OSError("network blocked by the test")
socket.socket.connect = refuse; socket.create_connection = refuse; socket.getaddrinfo = refuse
sys.path.insert(0, os.getcwd())
import db_pool
def down(*a, **k): raise db_pool.DatabaseUnavailable("database down (test)")
db_pool.get_db = down
import trade_email
def resend(subject, text, html, charts, rcpts, **k):
    print("SENT", len(rcpts)); print("SUBJECT", subject); print(text); return True
trade_email._send_via_resend = resend
import runpy
sys.argv = ["order_bridge", "--fetch-failed"]
runpy.run_module("hvf_web.order_bridge", run_name="__main__")
"""


def test_with_the_database_down_the_email_still_goes(tmp_path):
    """The workflow's command in a fresh process with exactly the step's own environment names: the secrets faked,
    the literal words kept. A name the step lacks is a KeyError here, as it would be on the runner."""
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA")
           if k in os.environ}
    env.update({k: ("x" if "${{" in str(v) else str(v)) for k, v in _email_step()["env"].items()})
    env.update(GITHUB_ACTIONS="true", FETCH_CAUSE=CAUSE, FETCH_RC="4", PYTHONIOENCODING="utf-8")
    env.pop("YAHOO_USER"); env.pop("YAHOO_APP_PASSWORD")        # one sender: the stubbed Resend
    r = subprocess.run([sys.executable, "-c", DOWN], cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    assert r.stdout.count("SENT ") == 1, r.stdout + r.stderr[-3000:]
    assert "snapshot not fetched" in r.stdout and "candidates are unknown" in r.stdout
    assert "ABORTED before placing any order - candidates guard: snapshot not fetched" in r.stderr
    assert "@" not in r.stderr, "no recipient in the public log"
