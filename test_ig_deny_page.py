"""P-127 (owner 2026-12-14): IG's block page (HTTP 403, no errorCode, titled "Custom Deny Page for IG Sites") refuses one
runner, so other jobs carry on; every job pauses when a second runner is refused with no accepted login in between, or
on the third refusal within 150 minutes. The refused run sends no other login and exits 1. MEASURED 2026-12-14 06:01 UTC
(run 49223739257, an AWS runner): the Order Bridge's login got this page and every job was paused until 07:56, while a
login from another runner had been accepted the same second.

The REAL IGSession, pause code and notify._email_alert run; the fakes are test_ig_login_pause's (HTTP, clock, email).
The page TITLE is as that run's log printed it; the body markup around it is INVENTED (none was captured)."""
import json
import logging
import os
import subprocess
import sys
from datetime import datetime, timezone

import pytest
import requests

import ig_shim
from test_ig_login_pause import T0, _job, _login, ig  # noqa: F401

TITLE = "Custom Deny Page for IG Sites"
PAGE = f"<html><head><title>{TITLE}</title></head><body>invented body</body></html>"
KEY_CODE = "error.public-api.exceeded-api-key-allowance"
SINGLE = "IG's block page refused one job's login - that job did no IG work, other jobs carry on"
PAUSE = "IG refused the login (HTTP 403) - IG logins paused"
MIN = 60


class _Answer:
    def __init__(self, status, text):
        self.status_code, self.text = status, text
        self.headers = {"X-SECURITY-TOKEN": "t", "CST": "c"} if status == 200 else {}

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Error for url: /session", response=self)


def _answers(ig, monkeypatch, status=403, text=PAGE):
    monkeypatch.setattr(ig_shim.requests, "post",
                        lambda url, **k: ig["posts"].append(ig["now"]) or _Answer(status, text))


def _accepts(ig, monkeypatch):
    _answers(ig, monkeypatch, 200, "{}")


def _on(monkeypatch, run, account="ACC"):
    """A job on runner `run`: a new process (no marker, nothing in memory), only the shared record carries over."""
    monkeypatch.setenv("GITHUB_RUN_ID", str(run))
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("GITHUB_JOB", "bridge")
    os.environ.pop("IG_RUNNER_DENIED", None)
    s = _job()
    s._account_id = account
    return s


def _at(ig, monkeypatch, minutes, run):
    ig["now"] = T0 + minutes * MIN
    return _login(_on(monkeypatch, run))


def _subjects(ig):
    return [e["subject"] for e in ig["emails"]]


def _pause(ig):
    raw = ig["store"].get("ig_login_pause:ACC")
    rec = json.loads(raw) if raw else {}
    return rec if rec.get("last_try") else None


def _deny_record(ig):
    return json.loads(ig["store"]["ig_login_pause:ACC:deny"])


@pytest.fixture
def block(ig, monkeypatch):
    _answers(ig, monkeypatch)
    return ig


# ---- one refused runner -----------------------------------------------------------------------------------------------

def test_one_block_page_pauses_no_other_job_and_emails_what_did_no_work(block, monkeypatch):
    assert _at(block, monkeypatch, 0, 1) == "refused"
    assert _pause(block) is None
    assert _subjects(block) == [SINGLE]
    text = block["emails"][0]["text"]
    for part in ("Job: Closing Window (bridge)", "Runner: 1.1.bridge", "2026-10-19 05:00 UTC", TITLE,
                 "did no IG work", "Other jobs carry on"):
        assert part in text, part
    _accepts(block, monkeypatch)
    assert _at(block, monkeypatch, 1, 2) == "ok"


def test_the_refused_runner_sends_no_other_login_for_115_minutes(block, monkeypatch):
    s = _on(monkeypatch, 1)
    assert _login(s) == "refused"
    _accepts(block, monkeypatch)                                       # IG would accept: it is still not asked
    with pytest.raises(ig_shim.IGRunnerDenied) as e:
        s.authenticate()                                               # the same process
    assert "refused this runner's login at 2026-10-19 05:00 UTC" in str(e.value)
    assert e.value.response.status_code == 403 and e.value.response.json() == {"errorCode": None}
    assert [_at(block, monkeypatch, m, 1) for m in (1, 60, 114)] == ["blocked"] * 3       # later steps, by the record
    assert len(block["posts"]) == 1
    assert _at(block, monkeypatch, 115, 1) == "ok"


def test_no_retry_in_the_refused_run_for_any_account_and_its_later_steps_are_told(block, monkeypatch, tmp_path):
    env_file = tmp_path / "github_env"
    monkeypatch.setenv("GITHUB_ENV", str(env_file))
    assert _at(block, monkeypatch, 0, 1) == "refused"
    assert env_file.read_text(encoding="utf-8") == f"IG_RUNNER_DENIED={T0}\n"
    _accepts(block, monkeypatch)
    block["now"] = T0 + MIN
    s = _job()                                                        # same process env, another account's session
    s._account_id = "OTHER"
    with pytest.raises(ig_shim.IGRunnerDenied):
        s.authenticate()
    assert len(block["posts"]) == 1


def test_a_github_env_file_that_cannot_be_written_is_logged_with_the_cause(block, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path))                    # a directory
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(block, monkeypatch, 0, 1) == "refused"
    assert any("later steps are NOT told (" in r.message and "Error" in r.message for r in caplog.records)
    assert _at(block, monkeypatch, 1, 1) == "blocked"                  # the shared record still holds the runner


def test_the_job_note_says_this_runner_was_refused_not_that_logins_are_paused(block, monkeypatch):
    s = _on(monkeypatch, 1)
    _login(s)
    monkeypatch.setattr(ig_shim, "session", s)
    note = ig_shim.login_for_job("price audit")
    assert note.startswith("IG REFUSED THIS RUNNER (IG's block page refused")


# ---- when every job pauses --------------------------------------------------------------------------------------------

def test_a_second_runner_refused_with_no_accepted_login_pauses_every_job(block, monkeypatch):
    _at(block, monkeypatch, 0, 1)
    assert _at(block, monkeypatch, 10, 2) == "refused"
    assert _subjects(block) == [SINGLE, PAUSE]
    text = block["emails"][1]["text"]
    assert ("Why every job is paused: a second runner was refused with no accepted login in between: Closing Window "
            "(runner 1.1.bridge, 2026-10-19 05:00 UTC) and Closing Window (runner 2.1.bridge).") in text
    assert "next after 2026-10-19 07:05 UTC" in text
    _accepts(block, monkeypatch)
    assert [_at(block, monkeypatch, m, m) for m in (11, 60, 124)] == ["blocked"] * 3
    assert _at(block, monkeypatch, 125, 9) == "ok"
    assert _subjects(block)[-1] == "IG accepting logins again - jobs resumed"


def test_an_accepted_login_between_two_refusals_pauses_nothing(block, monkeypatch):
    _at(block, monkeypatch, 0, 1)
    _accepts(block, monkeypatch)
    _at(block, monkeypatch, 5, 2)
    assert _deny_record(block)["accepted"] == T0 + 5 * MIN
    _answers(block, monkeypatch)
    assert _at(block, monkeypatch, 10, 3) == "refused"
    assert _pause(block) is None and PAUSE not in _subjects(block)


@pytest.mark.parametrize("third, paused", [(100, True), (150, True), (151, False)])
def test_the_third_refusal_within_150_minutes_pauses_whatever_was_accepted(block, monkeypatch, third, paused):
    for minute, run in ((0, 1), (50, 2)):
        _answers(block, monkeypatch)
        _at(block, monkeypatch, minute, run)
        _accepts(block, monkeypatch)
        _at(block, monkeypatch, minute + 1, run + 10)
    _answers(block, monkeypatch)
    assert _at(block, monkeypatch, third, 3) == "refused"
    assert (_pause(block) is not None) is paused
    if paused:
        assert f"block page number 3 within 150 minutes" in block["emails"][-1]["text"]


@pytest.mark.parametrize("second, paused", [(150, True), (151, False)])
def test_a_refusal_older_than_150_minutes_is_ignored(block, monkeypatch, second, paused):
    _at(block, monkeypatch, 0, 1)
    assert _at(block, monkeypatch, second, 2) == "refused"
    assert (_pause(block) is not None) is paused
    assert len(_deny_record(block)["denies"]) == (2 if paused else 1)


@pytest.mark.parametrize("status, text", [
    (401, PAGE),
    (403, PAGE.replace(TITLE, "Access Denied")),
    (403, PAGE.replace(TITLE, TITLE + " - maintenance")),
    (403, ""),
    (403, json.dumps({"errorCode": "error.security.account-locked"})),
    (403, json.dumps({"errorCode": "error.security.account-locked", "page": f"<title>{TITLE}</title>"})),
])
def test_any_other_refusal_pauses_every_job_at_once(ig, monkeypatch, status, text):
    _answers(ig, monkeypatch, status, text)
    assert _at(ig, monkeypatch, 0, 1) == "refused"
    assert _pause(ig) is not None
    assert "ig_login_pause:ACC:deny" not in ig["store"] and SINGLE not in _subjects(ig)
    assert "IG_RUNNER_DENIED" not in os.environ


def test_the_title_is_matched_with_its_spaces_collapsed(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, PAGE.replace(TITLE, "\n  Custom Deny\n  Page for IG Sites  "))
    _at(ig, monkeypatch, 0, 1)
    assert _pause(ig) is None


# ---- a pause already in force -----------------------------------------------------------------------------------------

def test_a_block_page_on_the_test_login_never_shortens_a_115_minute_pause(ig, monkeypatch):
    _answers(ig, monkeypatch, 401, json.dumps({"errorCode": "error.security.invalid-details"}))
    _at(ig, monkeypatch, 0, 1)
    before = _pause(ig)
    _answers(ig, monkeypatch)
    assert _at(ig, monkeypatch, 115, 2) == "refused"
    after = _pause(ig)
    assert {k: after[k] for k in ("since", "reason", "status", "job")} == {k: before[k] for k in
                                                                          ("since", "reason", "status", "job")}
    assert after["last_try"] == T0 + 115 * MIN
    assert _at(ig, monkeypatch, 229, 3) == "blocked" and len(ig["posts"]) == 2
    assert SINGLE not in _subjects(ig) and len(ig["emails"]) == 1


def test_block_pages_climb_the_request_limit_ladder_and_reach_the_long_pause_email(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, json.dumps({"errorCode": KEY_CODE}))
    _at(ig, monkeypatch, 0, 1)
    _answers(ig, monkeypatch)
    minute = 0
    for run, (wait, count) in enumerate(zip((5, 10, 20, 30, 30, 30), range(2, 8)), start=2):
        minute += wait
        assert _at(ig, monkeypatch, minute - 1, 100 + run) == "blocked", count
        assert _at(ig, monkeypatch, minute, run) == "refused", count
        rec = _pause(ig)
        assert (rec["count"], rec["reason"], rec["status"]) == (count, KEY_CODE, 403)
        assert "other_refusal" not in rec
    assert _subjects(ig)[-1] == "IG logins still paused after more than 2 hours"
    assert len(ig["emails"]) == 2
    text = ig["emails"][-1]["text"]
    assert f"({KEY_CODE})" in text and "The latest refusal was IG's block page" in text


@pytest.mark.parametrize("every_minute_on_a_new_runner", [True, False])
def test_refusals_stay_bounded_when_every_login_is_refused(block, monkeypatch, every_minute_on_a_new_runner):
    for minute in range(0, 600):
        _at(block, monkeypatch, minute, minute if every_minute_on_a_new_runner else 1)
    sent = [(t - T0) / MIN for t in block["posts"]]
    worst = max(sum(1 for t in sent if start <= t < start + 150) for start in sent)
    assert worst <= (3 if every_minute_on_a_new_runner else 2), sent


def test_the_thirteen_refusals_measured_would_have_paused_no_job(block, monkeypatch):
    """The times ig-integration measured (2026-11-18 to 12-11), replayed with no accepted login between them."""
    times = ["11-18 22:01", "11-20 16:21", "11-27 13:41", "11-30 08:32", "11-30 17:51", "12-01 08:51",
             "12-03 12:21", "12-03 19:11", "12-07 10:01", "12-10 11:11", "12-11 06:01", "12-11 09:01",
             "12-11 15:01"]
    for run, when in enumerate(times):
        block["now"] = datetime.strptime(f"2026-{when}", "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
        assert _login(_on(monkeypatch, run)) == "refused", when
        assert _pause(block) is None, when
    assert len(block["posts"]) == 13


# ---- the record cannot be trusted: today's pause, naming the cause ----------------------------------------------------

def _paused_because(block, cause):
    assert _pause(block) is not None
    assert _subjects(block) == [PAUSE]
    assert f"Why every job is paused: {cause}" in block["emails"][0]["text"]


def test_an_unreadable_record_pauses_every_job(block, monkeypatch, caplog):
    import config_store
    real = config_store.get_value

    def get_value(key, default="", strict=False):
        if key.endswith(":deny"):
            if strict:
                raise ConnectionError("database gone")
            return default
        return real(key, default, strict)
    monkeypatch.setattr(config_store, "get_value", get_value)
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(block, monkeypatch, 0, 1) == "refused"
    _paused_because(block, "the record of earlier block pages could not be read (ConnectionError: database gone)")
    assert any("database gone" in r.message for r in caplog.records)


@pytest.mark.parametrize("bad", ["{not json", "[1]", json.dumps({"denies": [{"t": "soon"}]})])
def test_a_corrupt_record_pauses_every_job_and_is_replaced(block, monkeypatch, bad):
    block["store"]["ig_login_pause:ACC:deny"] = bad
    assert _at(block, monkeypatch, 0, 1) == "refused"                  # the pre-login read only warns
    _paused_because(block, "the record of earlier block pages could not be read (")
    assert [d["runner"] for d in _deny_record(block)["denies"]] == ["1.1.bridge"]


@pytest.mark.parametrize("raises", [False, True])
def test_a_record_that_cannot_be_written_pauses_every_job(block, monkeypatch, caplog, raises):
    import config_store
    real = config_store.set_value

    def set_value(key, value, updated_by=""):
        if key.endswith(":deny"):
            if raises:
                raise ConnectionError("write lost")
            return False
        return real(key, value, updated_by)
    monkeypatch.setattr(config_store, "set_value", set_value)
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(block, monkeypatch, 0, 1) == "refused"
    _paused_because(block, "this block page could not be recorded for the other jobs")
    assert any("block-page record NOT written" in r.message and ("write lost" in r.message) is raises
               for r in caplog.records)


def test_config_store_strict_read_raises_and_the_ordinary_read_does_not(monkeypatch):
    import config_store
    import db_pool

    def gone():
        raise ConnectionError("no database")
    monkeypatch.setattr(db_pool, "get_db", gone)
    assert config_store.get_value("some_other_key", "d") == "d"
    with pytest.raises(config_store.ConfigUnreadable) as e:
        config_store.get_value("some_other_key", "d", strict=True)
    assert isinstance(e.value.__cause__, ConnectionError)


# ---- emails -----------------------------------------------------------------------------------------------------------

def test_a_single_refusal_is_emailed_at_most_once_a_day_and_later_ones_are_logged(block, monkeypatch, caplog):
    for minute, run in ((0, 1), (200, 2), (400, 3)):
        with caplog.at_level(logging.WARNING, logger="ig_shim"):
            assert _at(block, monkeypatch, minute, run) == "refused"
    assert _subjects(block) == [SINGLE] and _pause(block) is None
    assert sum("IG login pause email not sent: " + SINGLE in r.message for r in caplog.records) == 2


def test_a_single_refusal_email_that_fails_to_send_is_an_error_naming_the_cause(block, monkeypatch, caplog):
    import trade_email
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **k: False)
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        _at(block, monkeypatch, 0, 1)
    assert any("FAILED to send: " + SINGLE in r.message and "HTTP 403" in r.message for r in caplog.records)


# ---- the refused run shows as failed ----------------------------------------------------------------------------------

def test_runner_identity(monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    monkeypatch.setenv("GITHUB_JOB", "closing")
    assert ig_shim._runner_id() == "7.2.closing"
    monkeypatch.delenv("GITHUB_RUN_ID")
    monkeypatch.setattr(ig_shim.socket, "gethostname", lambda: "somehost")
    assert ig_shim._runner_id() == "somehost"


def _exit_code(env, body=""):
    """A real process: a job that catches whatever went wrong and ends successfully."""
    code = f"import os, sys\nimport ig_shim\n{body}\nsys.exit(0)\n"
    base = {k: v for k, v in os.environ.items() if k not in ("IG_RUNNER_DENIED", "GITHUB_ACTIONS", "GITHUB_ENV")}
    done = subprocess.run([sys.executable, "-c", code], env={**base, **env}, capture_output=True, text=True,
                          cwd=os.path.dirname(os.path.abspath(ig_shim.__file__)), timeout=120)
    return done.returncode, done.stderr


@pytest.mark.parametrize("env, body, expected", [
    ({"GITHUB_ACTIONS": "true", "IG_RUNNER_DENIED": "1.0"}, "", 1),
    ({"GITHUB_ACTIONS": "true"}, "os.environ['IG_RUNNER_DENIED'] = '1.0'", 1),        # refused during the run
    ({"GITHUB_ACTIONS": "true", "IG_RUNNER_DENIED": "1.0"}, "ig_shim.DENY_FAILS_RUN = False", 0),
    ({"GITHUB_ACTIONS": "true"}, "", 0),
    ({"IG_RUNNER_DENIED": "1.0"}, "", 0),                                            # not a GitHub job
])
def test_a_refused_github_job_exits_1_even_when_its_code_carried_on(env, body, expected):
    code, stderr = _exit_code({"SUPABASE_USER": "x", "SUPABASE_DB_PASSWORD": "x", **env}, body)
    assert code == expected, stderr


def test_the_price_audit_does_not_fail_on_a_refusal(monkeypatch):
    """Its step is what the Morning Chain's report jobs need; the cross-check is optional."""
    import price_audit
    monkeypatch.setattr(ig_shim, "DENY_FAILS_RUN", True)
    monkeypatch.setattr(price_audit, "_universe", lambda: {"AAPL": "AAPL"})
    seen = []

    def login(job):
        seen.append(ig_shim.DENY_FAILS_RUN)
        raise SystemExit("stop here")
    monkeypatch.setattr(ig_shim, "login_for_job", login)
    with pytest.raises(SystemExit):
        price_audit.run("daily", 5, "YF", use_ig=True)
    assert seen == [False]


def test_auto_close_goes_red_when_its_runner_was_refused(monkeypatch):
    import auto_close_failed_opens as ac
    from test_auto_close_failed_opens import _drive_run

    def refused():
        raise ig_shim.IGRunnerDenied(T0)
    _drive_run(monkeypatch, close_returns=True)
    monkeypatch.setattr(ig_shim, "get_open_positions", refused)
    summary = ac.run(user="Alex", on_date="2026-11-11", apply=True)
    assert "refused this runner's login" in summary.get("error", "") and not summary.get("paused")
    assert ac.exit_code(summary) == 1


def test_the_shared_pause_log_line_names_why_every_job_is_paused(block, monkeypatch, caplog):
    """A public Actions log carries only the log line (the email is not in it): it must say why the pause was written."""
    assert _at(block, monkeypatch, 0, 1) == "refused"
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(block, monkeypatch, 1, 2) == "refused"
    line = [r.getMessage() for r in caplog.records if "IG logins paused" in r.getMessage()]
    assert len(line) == 1 and "why every job is paused: a second runner was refused with no accepted login in between" in line[0], line


def test_a_pause_with_no_shared_reason_logs_no_why(block, monkeypatch, caplog):
    """Test-specialist (rule 12): an ordinary refusal (not the block page) has no shared reason, so its log line must not
    say 'why every job is paused: None'."""
    _answers(block, monkeypatch, 401, json.dumps({"errorCode": "error.security.invalid-details"}))
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(block, monkeypatch, 0, 1) == "refused"
    lines = [r.getMessage() for r in caplog.records if "IG logins paused" in r.getMessage()]
    assert len(lines) == 1 and "why every job is paused" not in lines[0] and "None" not in lines[0], lines


def test_the_third_block_page_log_line_names_its_count(block, monkeypatch, caplog):
    """Test-specialist (rule 12): the count reason (third block page within 150 minutes) reaches the log line too."""
    for minute, run in ((0, 1), (50, 2)):
        _answers(block, monkeypatch)
        _at(block, monkeypatch, minute, run)
        _accepts(block, monkeypatch)
        _at(block, monkeypatch, minute + 1, run + 10)
    _answers(block, monkeypatch)
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(block, monkeypatch, 100, 3) == "refused"
    lines = [r.getMessage() for r in caplog.records if "IG logins paused" in r.getMessage()]
    assert len(lines) == 1 and "why every job is paused: block page number 3 within 150 minutes" in lines[0], lines
