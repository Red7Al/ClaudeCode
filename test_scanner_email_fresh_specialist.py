"""P-410, test specialist: the report job's install and gate steps RUN in bash (fake ssh that runs the real remote
command on a throwaway "host", fake curl), and the gaps the author's tests left in the email's refusal."""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import notify
import run_scanner_report_email as rse
import scanner_snapshot_store as store
import web_store
from test_scanner_email_fresh import EVENING, MORNING, _snap, run  # noqa: F401  (run is a fixture)

ROOT = Path(__file__).resolve().parent
INSTALL = "Install this run's snapshot on IONOS"
GATE = "Fail if HVF fallback was required but not live"


def _bash():
    for cand in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash")):
        if cand and os.path.isfile(cand) and "system32" not in cand.lower():
            return cand
    pytest.skip("no bash")


def _steps(name):
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    return next(iter(doc["jobs"].values()))["steps"]


def _step(name):
    return next(s for s in _steps("trading-hvf-report.yml") if s.get("name") == name)


@pytest.mark.parametrize("required,outcome,code,warns", [
    ("abc123", "success", 0, False),
    ("abc123", "failure", 1, False),   # Storage refused AND IONOS failed
    ("abc123", "skipped", 1, False),
    ("", "success", 0, False),
    ("", "failure", 0, True),          # Supabase has it: later jobs run, the run says so
    ("", "skipped", 0, False),
])
def test_the_gate_fails_the_run_only_when_no_copy_is_live(tmp_path, required, outcome, code, warns):
    (tmp_path / "gate.sh").write_text(_step(GATE)["run"], encoding="utf-8", newline="\n")
    r = subprocess.run([_bash(), "-e", "gate.sh"], cwd=tmp_path, capture_output=True, text=True,
                       env=dict(os.environ, FALLBACK_REQUIRED=required, IONOS_OUTCOME=outcome))
    assert r.returncode == code, r.stdout + r.stderr
    assert ("::warning::" in r.stdout) is warns


def test_the_gate_reads_the_outcome_and_always_runs():
    gate = _step(GATE)
    assert gate["if"] == "always()" and not gate.get("continue-on-error")
    assert gate["env"]["IONOS_OUTCOME"] == "${{ steps.ionos_fallback.outcome }}", "conclusion is success under c-o-e"
    assert gate["env"]["FALLBACK_REQUIRED"] == "${{ hashFiles('hvf_web/.ionos-fallback-required') }}"


FAKE_SSH = """#!/usr/bin/env bash
if [ "${FAKE_SSH_FAIL:-}" = cut ]; then   # half the file arrives, then the connection drops
  head -c 40 | bash -c "${@: -1}"; echo "ssh: connection reset" >&2; exit 255
fi
if [ -n "${FAKE_SSH_FAIL:-}" ]; then echo "ssh: connect timed out" >&2; exit 255; fi
exec bash -c "${@: -1}"
"""
FAKE_CURL = """#!/usr/bin/env bash
cat "$FAKE_STATUS"
"""


def _install(tmp_path, *, built=MORNING, served=None, upload=None, ssh_fail="", drop=()):
    """Run the install step. The host's site folder is ./site; returns (result, host snapshot, site dir)."""
    work, fake, temp = tmp_path / "work", tmp_path / "bin", tmp_path / "temp"
    web, site = work / "hvf_web", work / "site" / "hvf_web"
    for d in (web, site, fake, temp):
        d.mkdir(parents=True)
    (web / "snapshot.json").write_text(upload if upload is not None else json.dumps(_snap(built)), encoding="utf-8")
    (site / "snapshot.json").write_text(json.dumps(_snap(EVENING)), encoding="utf-8")
    (tmp_path / "status.json").write_text(json.dumps({"generated_utc": served or built}), encoding="utf-8")
    py = Path(sys.executable).as_posix()
    for name, body in (("ssh", FAKE_SSH), ("curl", FAKE_CURL),
                       ("python", f'#!/usr/bin/env bash\nexec "{py}" "$@"\n'),
                       ("python3", f'#!/usr/bin/env bash\nexec "{py}" "$@"\n')):
        (fake / name).write_text(body, encoding="utf-8", newline="\n")
        (fake / name).chmod(0o755)
    (work / "step.sh").write_text(_step(INSTALL)["run"], encoding="utf-8", newline="\n")
    env = dict(os.environ, IONOS_HOST="h", IONOS_USER="u", IONOS_DIR="site", IONOS_PORT="22",
               IONOS_SSH_KEY="k", IONOS_SITE="https://example.invalid", GITHUB_RUN_ID="7",
               RUNNER_TEMP=temp.as_posix(), FAKE_SSH_FAIL=ssh_fail, FAKE_STATUS=(tmp_path / "status.json").as_posix())
    for k in drop:
        env[k] = ""
    cmd = f'export PATH="$(cygpath -u "{fake}" 2>/dev/null || echo "{fake}"):$PATH"; bash step.sh'
    r = subprocess.run([_bash(), "-c", cmd], cwd=work, env=env, capture_output=True, text=True)
    return r, json.loads((site / "snapshot.json").read_text(encoding="utf-8")), site


def test_the_install_puts_this_runs_snapshot_on_the_host(tmp_path):
    r, host, site = _install(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host["generated_utc"] == MORNING
    assert [p.name for p in site.iterdir()] == ["snapshot.json"]


@pytest.mark.parametrize("kw", [{"ssh_fail": "1"}, {"ssh_fail": "cut"}, {"upload": '{"generated_utc": "2026-'}, {"upload": ""},
                                {"drop": ("IONOS_SSH_KEY",)}, {"drop": ("IONOS_DIR",)}])
def test_a_failed_install_fails_the_step_and_leaves_the_hosts_copy_alone(tmp_path, kw):
    r, host, _ = _install(tmp_path, **kw)
    assert r.returncode != 0, r.stdout + r.stderr
    assert host["generated_utc"] == EVENING


def test_a_site_still_serving_the_old_build_fails_the_step(tmp_path):
    r, _, _ = _install(tmp_path, served=EVENING)
    assert r.returncode != 0 and "snapshot mismatch" in r.stderr


def test_the_email_fetches_the_same_folder_the_report_job_installs_into():
    seed = next(s for s in _steps("trading-scanner-report-email.yml") if s.get("id") == "seed")
    assert seed["env"]["IONOS_SRC_DIR"] == "${{ secrets.IONOS_DIR }}/hvf_web"
    assert 'target="${IONOS_DIR}/hvf_web/snapshot.json"' in _step(INSTALL)["run"]


def test_the_refusal_alert_is_emailed(run, monkeypatch):  # noqa: F811
    kwargs = []
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: kwargs.append(k))
    assert run["go"](_snap(EVENING)) == 1
    assert kwargs and kwargs[0].get("email", True) is True


def test_a_batch_log_that_raises_still_fails_the_job(run, monkeypatch):  # noqa: F811
    def boom(*a, **k):
        raise RuntimeError("no database")
    monkeypatch.setattr(web_store, "append_batch", boom)
    assert run["go"](_snap(EVENING)) == 1
    assert run["sent"] == [] and len(run["alerts"]) == 1


def test_today_is_the_utc_day_not_the_machines(monkeypatch):
    class _Date(dt.date):
        @classmethod
        def today(cls):
            raise AssertionError("the machine's own day was used")
    monkeypatch.setattr(dt, "date", _Date)
    monkeypatch.setattr(store, "current_metadata", lambda: None)
    assert rse.stale_reason(_snap(dt.datetime.now(dt.timezone.utc).isoformat())) is None


# What the website serves after the install. The installed file is run_hvf_report's own (indented), so it never has
# the digest Supabase records, and the evening's sidecar is still beside it.
def _full(generated):
    return {"generated_utc": generated, "count": 1, "records": [{"ticker": "X"}]}


@pytest.mark.parametrize("remote,download_fails,served", [
    (MORNING, False, MORNING),    # Storage has the same build
    (MORNING, True, MORNING),     # recorded, but Storage refuses the download
    (EVENING, False, MORNING),    # Storage refused the morning upload: its newest is the evening's
    (None, False, MORNING),       # nothing recorded
    ("2026-12-29T19:15:00+00:00", False, "2026-12-29T19:15:00+00:00"),   # a later build still replaces it
])
def test_the_website_serves_the_installed_build_and_never_an_older_one(tmp_path, monkeypatch, remote, download_fails,
                                                                      served):
    path = tmp_path / "snapshot.json"
    evening = store._encoded(_full(EVENING))
    path.write_bytes(evening)
    store._sidecar_path(path).write_text(json.dumps({"sha256": store._digest(evening), "object_path": EVENING,
                                                     "checked_epoch": store.time.time()}), encoding="utf-8")
    path.write_text(json.dumps(_full(MORNING), indent=2), encoding="utf-8")          # the install
    data = store._encoded(_full(remote)) if remote else b""
    meta = {"generated_utc": remote, "object_path": remote, "sha256": store._digest(data), "record_count": 1}

    def download(m=None, purpose="read"):
        if download_fails:
            raise store.SnapshotStoreError("snapshot download failed (402)")
        return json.loads(data), meta, data
    monkeypatch.setattr(store, "storage_configured", lambda purpose="read": True)
    monkeypatch.setattr(store, "current_metadata", lambda: meta if remote else None)
    monkeypatch.setattr(store, "download_snapshot", download)
    for _ in range(2):            # the second read uses what the first one wrote
        assert store.load_snapshot(path)["generated_utc"] == served
        assert json.loads(path.read_text(encoding="utf-8"))["generated_utc"] == served
