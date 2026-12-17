"""P-127, test-specialist cases (2026-12-14): each kills a mutant that survived test_ig_deny_page.py.
The REAL IGSession, pause code and notify._email_alert run; HTTP, clock and email are test_ig_login_pause's fakes."""
import json
import logging
import os
import subprocess
import sys
from datetime import datetime, timezone

import pytest
import requests

import ig_shim
from test_ig_deny_page import SINGLE, _answers, _at, _pause, _subjects, block  # noqa: F401
from test_ig_login_pause import ig  # noqa: F401


class _Unreadable:
    """A 403 whose body cannot be read (a dropped or undecodable answer)."""
    status_code, headers = 403, {}

    @property
    def text(self):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    def json(self):
        raise ValueError("no body")

    def raise_for_status(self):
        raise requests.HTTPError("403 Error for url: /session", response=self)


def test_an_unreadable_403_is_not_taken_as_the_block_page_and_pauses_every_job(ig, monkeypatch, caplog):
    monkeypatch.setattr(ig_shim.requests, "post", lambda url, **k: ig["posts"].append(ig["now"]) or _Unreadable())
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(ig, monkeypatch, 0, 1) == "refused"
    assert _pause(ig) is not None
    assert "ig_login_pause:ACC:deny" not in ig["store"] and SINGLE not in _subjects(ig)
    assert "IG_RUNNER_DENIED" not in os.environ
    assert any("body unreadable (UnicodeDecodeError), so not taken as IG's block page" in r.message
               for r in caplog.records)


def test_the_same_runner_refused_again_after_its_hold_does_not_pause_every_job(block, monkeypatch):
    """Two block pages on ONE runner (a host outside Actions, or a job running past its 115-minute hold) are not 'a
    second runner': only the third within 150 minutes pauses every job."""
    assert _at(block, monkeypatch, 0, 1) == "refused"
    assert _at(block, monkeypatch, 120, 1) == "refused"
    assert _pause(block) is None
    assert [d["runner"] for d in json.loads(block["store"]["ig_login_pause:ACC:deny"])["denies"]] == ["1.1.bridge"] * 2


def test_uncounted_pause_start_entries_do_not_silence_the_single_block_page_email(block, monkeypatch):
    """P-160: the day has one count. Pause-start emails are never counted (entries "~..."), so any number of them
    leaves room for the single block-page email."""
    today = f"alert_emails:{datetime.now(timezone.utc):%Y-%m-%d}"
    block["store"][today] = json.dumps({"sent": [f"~ig_allowance_emails/{i:012x}" for i in range(50)]})
    assert _at(block, monkeypatch, 0, 1) == "refused"
    assert _subjects(block) == [SINGLE]


def test_a_strict_read_raises_on_the_request_cache_path_too(monkeypatch):
    import config_store

    def broken():
        raise ConnectionError("request cache unreadable")
    monkeypatch.setattr(config_store, "_request_settings", broken)
    assert config_store.get_value("some_other_key", "d") == "d"
    with pytest.raises(config_store.ConfigUnreadable) as e:
        config_store.get_value("some_other_key", "d", strict=True)
    assert isinstance(e.value.__cause__, ConnectionError)


def test_the_deny_tests_leave_no_marker_behind_on_a_github_runner():
    """CI runs pytest with GITHUB_ACTIONS=true, and ig_shim's exit hook turns ANY process holding IG_RUNNER_DENIED
    red. A test that leaked the marker would make every CI run exit 1 whatever its result: run the deny tests as CI
    does and read pytest's own exit code."""
    here = os.path.dirname(os.path.abspath(ig_shim.__file__))
    env = {k: v for k, v in os.environ.items()
           if k not in ("IG_RUNNER_DENIED", "GITHUB_ENV", "HVF_WEB_TIER", "HVF_LIVE", "PYTEST_ADDOPTS")}
    env["GITHUB_ACTIONS"] = "true"
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_ig_deny_page.py"],
                          cwd=here, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    assert " passed" in done.stdout and "failed" not in done.stdout
