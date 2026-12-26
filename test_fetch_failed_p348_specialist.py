#!/usr/bin/env python3
"""P-348, test specialist 2026-12-26: the cases the author's file leaves out.
  * the failure email as a whole process with the database UP: who is written to, contacted and changed (the literal IG
    words must never reach IG, an IG login pause record, or the stored users);
  * the same with every connection refused because the pool is full: the email must leave inside the step's own limit;
  * the script: a download cut half way, the wait between attempts, a cancelled run, and the other two callers."""
import json
import os
import subprocess
import sys

import pytest
import yaml

import app_secrets
from test_fetch_failed_p348 import CAUSE, ROOT, UNREACHABLE, _email_step, _fetch, _no_secrets, _run, _steps

CALL = "bash .github/scripts/fetch_ionos_evening.sh snapshot.json hvf_web\n"

JOURNEY = r"""
import json, os, socket, sys, time
import dotenv; dotenv.load_dotenv = lambda *a, **k: False
sys.path.insert(0, os.getcwd())
clock = [0.0]
time.monotonic = lambda: clock[0]
time.sleep = lambda s: clock.__setitem__(0, clock[0] + s)
def refuse(*a, **k): raise OSError("network blocked by the test")
socket.socket.connect = refuse; socket.create_connection = refuse; socket.getaddrinfo = refuse
import pg8000.native, requests
seen = {"http": [], "to": [], "writes": [], "sent_at": None}
def http(self, method, url, **k):
    seen["http"].append(url)
    if url != "https://api.resend.com/emails": raise requests.ConnectionError("blocked")
    seen["to"].append(k["json"]["to"]); seen["sent_at"] = clock[0]
    r = requests.Response(); r.status_code = 200; r._content = b"{}"; return r
requests.Session.request = http
user = lambda email: {"salt": "00", "pwd_hash": "x", "email": email, "secrets": {}, "admin": True, "subscription": "gold",
                      "enabled": True}
USERS = {"Alex": user("holder@example.invalid"), "Rich": user("other@example.invalid")}
class Db:
    def __init__(self, *a, **k):
        if os.environ["DB_MODE"] == "full": raise Exception("(EMAXCONNSESSION) max clients reached in session mode")
    def run(self, sql, **k):
        q = " ".join(sql.split()).lower()
        if q.startswith(("insert", "update", "delete")): seen["writes"].append([q.split("(")[0].strip(), str(k.get("k"))])
        if "from user_profiles" in q: return [["Owner", 2.0, 3.0, 5, False]]
        if q.startswith("select payload, revision from web_json_store") and k["k"] == "web_users": return [[USERS, 7]]
        return []
    def close(self): pass
pg8000.native.Connection = Db
import runpy
sys.argv = ["order_bridge", "--fetch-failed"]
try: runpy.run_module("hvf_web.order_bridge", run_name="__main__")
except SystemExit as e: seen["exit"] = e.code
seen["ig_env"] = sorted({v for k, v in os.environ.items() if k.startswith("IG_")})
print("SEEN " + json.dumps(seen))
"""


def _journey(db_mode):
    """The workflow's failure step in a fresh process, with exactly that step's environment names."""
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA")
           if k in os.environ}
    env.update({k: ("x" if "${{" in str(v) else str(v)) for k, v in _email_step()["env"].items()})
    env.update(GITHUB_ACTIONS="true", FETCH_CAUSE=CAUSE, FETCH_RC="4", PYTHONIOENCODING="utf-8", DB_MODE=db_mode)
    env.pop("YAHOO_USER"); env.pop("YAHOO_APP_PASSWORD")
    r = subprocess.run([sys.executable, "-c", JOURNEY], cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    line = next((l for l in r.stdout.splitlines() if l.startswith("SEEN ")), None)
    assert line, r.stdout + r.stderr[-3000:]
    return json.loads(line[5:]), r.stderr


def test_with_the_database_up_only_the_holder_is_emailed_and_nothing_of_igs_is_touched():
    seen, err = _journey("up")
    assert seen["exit"] == 0 and seen["to"] == [["holder@example.invalid"]], err[-3000:]
    assert seen["http"] == ["https://api.resend.com/emails"], "the step contacts the mail sender and nothing else"
    assert seen["ig_env"] == ["no-ig-in-this-step"]
    keys = [k for _sql, k in seen["writes"]]
    assert not [k for k in keys if "ig_login_pause" in k], "no IG login pause is recorded"
    assert "web_users" not in keys, "the stored users are read, never written, by this step"
    assert any(k.startswith("alert_emails:") for k in keys), "the send is counted"
    assert {sql for sql, _k in seen["writes"]} <= {"insert into schema_migrations", "insert into app_config",
                                                   "insert into email_log"}
    assert "@" not in err


def test_with_the_connection_pool_full_the_email_leaves_before_the_step_is_killed():
    """db_pool waits up to DB_POOL_FULL_PATIENCE_SECS (120 s by default) for a free slot on EACH read, and there are five
    before the send."""
    seen, err = _journey("full")
    limit = _email_step()["timeout-minutes"] * 60
    assert len(seen["to"]) == 1, err[-3000:]
    assert seen["sent_at"] < limit - 60, f"sent {seen['sent_at']:.0f} s into a step killed at {limit} s"


def test_a_stored_secret_never_replaces_the_literal_ig_words(monkeypatch):
    names = [k for k in _email_step()["env"] if k.startswith("IG_")]
    for k in names:
        monkeypatch.setenv(k, "no-ig-in-this-step")
    monkeypatch.setattr(app_secrets, "_load_all", lambda: {k: "a-real-login" for k in names})
    app_secrets.load_secrets_into_env()
    assert {os.environ[k] for k in names} == {"no-ig-in-this-step"}


# -- the script --------------------------------------------------------------------------------------------------------
def _with_ssh(tmp_path, body, script=CALL, **kw):
    """Put another fake ssh in front of the author's."""
    own = tmp_path / "ownbin"
    own.mkdir()
    (own / "ssh").write_text("#!/usr/bin/env bash\necho x >> \"$FAKE_LOG\"\n" + body, encoding="utf-8", newline="\n")
    (own / "ssh").chmod(0o755)
    return _run(tmp_path, 'export PATH="$(cd ../ownbin && pwd):$PATH"\n' + script, **kw)


def test_a_download_cut_half_way_is_read_again_from_the_start(tmp_path):
    r, calls, _outputs, dest = _with_ssh(tmp_path, """printf '{"ok":'
if [ "$(wc -l < "$FAKE_LOG")" -lt 2 ]; then echo 'Connection closed by remote host' >&2; exit 255; fi
printf ' 2}'
""")
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(calls) == 2 and json.loads((dest / "snapshot.json").read_text(encoding="utf-8")) == {"ok": 2}


def test_a_failed_fetch_leaves_the_file_that_was_already_there(tmp_path):
    r, *_rest, dest = _run(tmp_path, "echo '{\"old\": 1}' > hvf_web/snapshot.json\n" + CALL, content="{half")
    assert r.returncode == 6
    assert json.loads((dest / "snapshot.json").read_text(encoding="utf-8")) == {"old": 1}


def test_the_wait_is_15_seconds_between_attempts_and_none_after_the_last(tmp_path):
    waits = tmp_path / "waits"
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "sleep").write_text(f'#!/usr/bin/env bash\necho "$1" >> "{waits.as_posix()}"\n',
                                            encoding="utf-8", newline="\n")
    (tmp_path / "bin" / "sleep").chmod(0o755)
    r, *_ = _run(tmp_path, "unset IONOS_RETRY_SLEEP\n" + CALL, fails=99)
    assert r.returncode == 4 and waits.read_text(encoding="utf-8").split() == ["15", "15"]


def test_a_cancelled_run_deletes_the_key(tmp_path):
    """_run asserts that the temp folder is empty afterwards."""
    r, *_ = _with_ssh(tmp_path, "sleep 3\nexit 255\n", script=CALL.strip() + """ &
pid=$!
for _ in $(seq 100); do [ -s "$FAKE_LOG" ] && break; sleep 0.1; done
[ -s "$RUNNER_TEMP/ionos_evening_key" ] && echo KEY-WAS-THERE
kill -TERM "$pid"; wait "$pid" || echo "ended $?"
""")
    assert "KEY-WAS-THERE" in r.stdout and "ended 143" in r.stdout, r.stdout + r.stderr


# -- the callers -------------------------------------------------------------------------------------------------------
def test_a_stale_snapshot_is_not_reported_as_a_failed_fetch(tmp_path):
    step = next(s for s in _steps() if s.get("id") == "snapshot")
    old = '{"count": 0, "records": [], "generated_utc": "2026-01-01T00:00:00+00:00"}'
    r, _calls, outputs, _dest = _run(tmp_path, step["run"], content=old)
    assert r.returncode != 0 and "refusing to place orders on stale prices" in r.stderr
    assert "fetch_rc" not in outputs and "fetch_cause" not in outputs


def test_a_missing_summary_never_stops_the_bridge(tmp_path):
    step = next(s for s in _steps() if s.get("name") == "Fetch the report summary")
    assert step["env"]["IONOS_FETCH_LEVEL"] == "warning"
    r, calls, _outputs, _dest = _run(tmp_path, step["run"], fails=99, extra={"IONOS_FETCH_LEVEL": "warning"})
    assert r.returncode == 0 and len(calls) == 3
    assert "::warning::SSH to IONOS failed" in r.stdout and "::error::" not in r.stdout
    _no_secrets(r.stdout, r.stderr)


@pytest.mark.parametrize("kw,code", [(dict(fails=99), 4), (dict(content=None), 3)])
def test_the_thread_precompute_stops_on_a_failed_fetch(tmp_path, kw, code):
    with open(os.path.join(ROOT, ".github", "workflows", "trading-thread-precompute.yml"), encoding="utf-8") as fh:
        steps = next(iter(yaml.safe_load(fh)["jobs"].values()))["steps"]
    step = next(s for s in steps if "fetch_ionos_evening.sh" in str(s.get("run")))
    r, _calls, outputs, _dest = _run(tmp_path, step["run"], **kw)
    assert r.returncode == code and "seeded" not in r.stdout
    assert "::error::" + outputs["fetch_cause"] in r.stdout
    _no_secrets(r.stdout, r.stderr)


def test_no_private_word_is_printed_when_a_later_attempt_fails_differently(tmp_path):
    r, *_ = _fetch(tmp_path, fails=1, stderr=UNREACHABLE, rc="1")
    assert r.returncode == 5
    _no_secrets(r.stdout, r.stderr)
