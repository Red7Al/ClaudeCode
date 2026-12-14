"""P-86: HTTP 403 exceeded-api-key-allowance on a login is IG's request limit, so the wait after refusal 1 to 6 in a row
is 5, 10, 20, 30, 30, 30 minutes, then 115; every other refusal keeps 115. Its start and lift emails go at most once per
UTC day each, except the first different refusal and the 7th refusal in a row. The REAL IGSession, pause code and notify._email_alert run; the fakes are test_ig_login_pause's (HTTP,
clock, email)."""
import json
import logging
from datetime import datetime, timezone

import pytest

import ig_shim
import notify
from test_ig_login_pause import INVALID, T0, _Resp, _job, _login, ig  # noqa: F401

KEY_CODE = "error.public-api.exceeded-api-key-allowance"
ACCOUNT_CODE = "error.public-api.exceeded-account-allowance"


def _answers(ig, monkeypatch, status, code):
    monkeypatch.setattr(ig_shim.requests, "post",
                        lambda url, **k: ig["posts"].append(ig["now"]) or _Resp(status, code))


def test_the_api_key_allowance_refusal_pauses_five_minutes(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    assert _login(_job()) == "refused"
    ig["now"] = T0 + 299
    assert _login(_job()) == "blocked" and len(ig["posts"]) == 1
    text = ig["emails"][0]["text"]
    assert "next test login is after 2026-10-19 05:05 UTC" in text
    ig["now"] = T0 + 300
    assert _login(_job()) == "refused" and len(ig["posts"]) == 2
    ig["now"] = T0 + 900                                  # 10 minutes after the second, and no second email
    assert _login(_job()) == "refused" and len(ig["posts"]) == 3 and len(ig["emails"]) == 1


@pytest.mark.parametrize("status, code", [(401, INVALID), (403, ACCOUNT_CODE), (403, INVALID), (401, KEY_CODE)])
def test_every_other_refusal_keeps_115_minutes(ig, monkeypatch, status, code):
    _answers(ig, monkeypatch, status, code)
    assert _login(_job()) == "refused"
    ig["now"] = T0 + 115 * 60 - 1
    assert _login(_job()) == "blocked" and len(ig["posts"]) == 1
    assert "every 115 minutes" in ig["emails"][0]["text"]
    ig["now"] = T0 + 115 * 60
    assert _login(_job()) == "refused" and len(ig["posts"]) == 2


def test_another_refusal_after_the_allowance_moves_the_pause_to_115_minutes(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _login(_job())
    _answers(ig, monkeypatch, 401, INVALID)
    ig["now"] = T0 + 300
    assert _login(_job()) == "refused"
    ig["now"] = T0 + 600
    assert _login(_job()) == "blocked" and len(ig["posts"]) == 2


def test_a_115_minute_pause_moves_to_five_when_igs_latest_refusal_is_the_allowance(ig, monkeypatch):
    """The wait follows IG's LATEST refusal, in this direction too (docs/OPS_RUNBOOK.md)."""
    _answers(ig, monkeypatch, 401, INVALID)
    assert _login(_job()) == "refused"
    _answers(ig, monkeypatch, 403, KEY_CODE)
    ig["now"] = T0 + 115 * 60
    assert _login(_job()) == "refused" and len(ig["posts"]) == 2 and len(ig["emails"]) == 1
    ig["now"] = T0 + 120 * 60 - 1
    assert _login(_job()) == "blocked" and len(ig["posts"]) == 2
    ig["now"] = T0 + 120 * 60
    assert _login(_job()) == "refused" and len(ig["posts"]) == 3


def test_an_accepted_login_five_minutes_on_lifts_the_pause_with_the_second_email(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    assert _login(_job()) == "refused"
    _answers(ig, monkeypatch, 200, None)
    ig["now"] = T0 + 300
    assert _login(_job()) == "ok"
    assert [e["subject"] for e in ig["emails"]][1] == "IG accepting logins again - jobs resumed"
    ig["now"] = T0 + 301                                  # lifted: the next job logs in at once
    assert _login(_job()) == "ok" and len(ig["posts"]) == 3


def test_the_blocked_error_names_the_five_minute_due_time(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _login(_job())
    ig["now"] = T0 + 60
    with pytest.raises(ig_shim.IGLoginBlocked) as e:
        _job().authenticate()
    assert "next test login after 2026-10-19 05:05 UTC" in str(e.value)
    assert e.value.response.status_code == 403 and e.value.response.json() == {"errorCode": KEY_CODE}


@pytest.mark.parametrize("status, code", [(403, None), (429, KEY_CODE), (403, KEY_CODE + ".x"),
                                          (403, "error.public-api.exceeded-api-key-allowances")])
def test_near_misses_of_the_allowance_refusal_keep_115_minutes(ig, monkeypatch, status, code):
    """Only the exact code on HTTP 403 shortens the pause: a 403 with no errorCode, a 429, a longer code."""
    _answers(ig, monkeypatch, status, code)
    assert _login(_job()) == "refused"
    ig["now"] = T0 + 300
    assert _login(_job()) == "blocked" and len(ig["posts"]) == 1


# ---- the growing wait and the once-a-day emails (reliability's rule, 2026-12-14) ------------------------------------

WAITS_MIN = [5, 10, 20, 30, 30, 30, 115, 115]
LIFTED = "IG accepting logins again - jobs resumed"
STARTED = f"IG refused the login ({KEY_CODE}) - IG logins paused"
LONG = "IG logins still paused after more than 2 hours"
CHANGED = f"IG login refusal changed ({INVALID}) - IG logins still paused"


def _record(ig):
    return json.loads(ig["store"]["ig_login_pause:ACC"])


def _refused_after(ig, minutes):
    """One second early nothing is sent to IG; at `minutes` after the last login sent, exactly one is, and refused."""
    last = ig["posts"][-1]
    sent = len(ig["posts"])
    ig["now"] = last + minutes * 60 - 1
    assert _login(_job()) == "blocked" and len(ig["posts"]) == sent
    ig["now"] = last + minutes * 60
    assert _login(_job()) == "refused" and len(ig["posts"]) == sent + 1


def _accepted_after(ig, monkeypatch, seconds):
    _answers(ig, monkeypatch, 200, None)
    ig["now"] += seconds
    assert _login(_job()) == "ok"


def test_the_whole_sequence_of_waits(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    assert _login(_job()) == "refused"
    for n, minutes in enumerate(WAITS_MIN, start=1):
        assert _record(ig)["count"] == n
        _refused_after(ig, minutes)
    assert [e["subject"] for e in ig["emails"]] == [STARTED, LONG]


def test_an_accepted_login_starts_the_count_again(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _login(_job())
    _refused_after(ig, 5)
    _refused_after(ig, 10)
    _accepted_after(ig, monkeypatch, 20 * 60)
    _answers(ig, monkeypatch, 403, KEY_CODE)
    ig["now"] += 60
    assert _login(_job()) == "refused" and _record(ig)["count"] == 1
    _refused_after(ig, 5)


def test_any_other_refusal_starts_the_count_again(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _login(_job())
    _refused_after(ig, 5)
    _answers(ig, monkeypatch, 403, ACCOUNT_CODE)
    _refused_after(ig, 10)
    assert "count" not in _record(ig)
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _refused_after(ig, 115)
    assert _record(ig)["count"] == 1
    _refused_after(ig, 5)
    _refused_after(ig, 10)


def test_a_record_with_no_count_is_one(ig, monkeypatch):
    """The record 8209aab writes: an allowance refusal, no count."""
    ig["store"]["ig_login_pause:ACC"] = json.dumps(
        {"since": "2026-10-19 05:00 UTC", "last_try": T0, "reason": KEY_CODE, "status": 403, "job": "Closing Window"})
    ig["posts"].append(T0)
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _refused_after(ig, 5)
    assert _record(ig)["count"] == 2
    _refused_after(ig, 10)


def _utc_day_follows_the_clock(ig, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(ig["now"], tz or timezone.utc)
    monkeypatch.setattr(notify, "datetime", Clock)


def _pause_and_lift(ig, monkeypatch, status=403, code=KEY_CODE):
    _answers(ig, monkeypatch, status, code)
    ig["now"] += 60
    assert _login(_job()) == "refused"
    _accepted_after(ig, monkeypatch, 115 * 60)


def test_allowance_pause_emails_go_once_a_day_each_and_the_rest_are_logged(ig, monkeypatch, caplog):
    _utc_day_follows_the_clock(ig, monkeypatch)
    _pause_and_lift(ig, monkeypatch)
    with caplog.at_level(logging.WARNING):
        _pause_and_lift(ig, monkeypatch)
        _pause_and_lift(ig, monkeypatch)
    assert [e["subject"] for e in ig["emails"]] == [STARTED, LIFTED]
    unsent = [r.getMessage() for r in caplog.records if r.getMessage().startswith("IG login pause email not sent")]
    assert len(unsent) == 4 and all(f"HTTP 403 {KEY_CODE}" in m for m in unsent)
    assert sum(STARTED in m for m in unsent) == 2 and sum(LIFTED in m for m in unsent) == 2
    ig["now"] += 24 * 3600                                # the next UTC day
    _pause_and_lift(ig, monkeypatch)
    assert [e["subject"] for e in ig["emails"]] == [STARTED, LIFTED, STARTED, LIFTED]


def test_other_refusals_email_every_pause_as_before(ig, monkeypatch):
    _utc_day_follows_the_clock(ig, monkeypatch)
    _pause_and_lift(ig, monkeypatch)
    for _ in range(2):
        _pause_and_lift(ig, monkeypatch, 401, INVALID)
    other = f"IG refused the login ({INVALID}) - IG logins paused"
    assert [e["subject"] for e in ig["emails"]] == [STARTED, LIFTED, other, LIFTED, other, LIFTED]


@pytest.mark.parametrize("first, second", [((401, INVALID), (403, KEY_CODE)), ((403, KEY_CODE), (401, INVALID))])
def test_a_pause_with_any_other_refusal_in_it_sends_its_lift_email(ig, monkeypatch, first, second):
    """The day's allowance lift email is already used; a pause that also had another refusal still says it is over."""
    _utc_day_follows_the_clock(ig, monkeypatch)
    _pause_and_lift(ig, monkeypatch)
    _answers(ig, monkeypatch, *first)
    ig["now"] += 60
    assert _login(_job()) == "refused"
    _answers(ig, monkeypatch, *second)
    ig["now"] += 115 * 60
    assert _login(_job()) == "refused"
    _accepted_after(ig, monkeypatch, 115 * 60)
    assert [e["subject"] for e in ig["emails"]].count(LIFTED) == 2


def test_the_allowance_start_email_states_the_waits_and_the_limit(ig, monkeypatch):
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _login(_job())
    text = ig["emails"][0]["text"]
    assert "5, 10, 20, 30, 30, 30 minutes, then 115 minutes" in text
    assert "at most once a day (UTC)" in text and "you get a second email" not in text


def test_no_email_sender_is_logged_with_the_pause_cause(ig, monkeypatch, caplog):
    for name in ("RESEND_API_KEY", "YAHOO_USER", "YAHOO_APP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    _answers(ig, monkeypatch, 403, KEY_CODE)
    with caplog.at_level(logging.WARNING):
        assert _login(_job()) == "refused"
    said = [r.getMessage() for r in caplog.records]
    assert any("no email sender configured" in m for m in said)
    assert any("email not sent" in m and KEY_CODE in m for m in said) and ig["emails"] == []


def _subjects(ig):
    return [e["subject"] for e in ig["emails"]]


def test_a_different_refusal_is_emailed_once_with_the_daily_email_used_up(ig, monkeypatch):
    _utc_day_follows_the_clock(ig, monkeypatch)
    _pause_and_lift(ig, monkeypatch)                      # uses the day's start and lift emails
    _answers(ig, monkeypatch, 403, KEY_CODE)
    ig["now"] += 60
    assert _login(_job()) == "refused" and len(ig["emails"]) == 2
    _answers(ig, monkeypatch, 401, INVALID)
    _refused_after(ig, 5)
    assert _subjects(ig)[2:] == [CHANGED]
    text = ig["emails"][2]["text"]
    due = datetime.fromtimestamp(ig["now"] + 115 * 60, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    assert f"HTTP 401, errorCode {INVALID}" in text and f"next test login is after {due}" in text
    _refused_after(ig, 115)                               # the same refusal again: nothing more
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _refused_after(ig, 115)                               # back to the request limit: nothing
    _answers(ig, monkeypatch, 401, INVALID)
    _refused_after(ig, 5)                                 # and different again in the same pause: still nothing
    assert len(ig["emails"]) == 3


def test_the_seventh_refusal_is_emailed_and_so_is_that_pauses_lift(ig, monkeypatch):
    _utc_day_follows_the_clock(ig, monkeypatch)
    _pause_and_lift(ig, monkeypatch)
    _answers(ig, monkeypatch, 403, KEY_CODE)
    ig["now"] += 60
    assert _login(_job()) == "refused"
    started = ig["now"]
    for minutes in WAITS_MIN[:5]:                         # refusals 2 to 6: nothing sent
        _refused_after(ig, minutes)
    assert len(ig["emails"]) == 2
    _refused_after(ig, WAITS_MIN[5])                      # the 7th
    assert _record(ig)["count"] == 7 and _subjects(ig)[2:] == [LONG]
    assert ig["now"] - started > 2 * 3600
    assert "7 request-limit refusals in a row" in ig["emails"][2]["text"]
    _refused_after(ig, 115)                               # the 8th
    assert len(ig["emails"]) == 3
    _accepted_after(ig, monkeypatch, 115 * 60)
    assert _subjects(ig)[2:] == [LONG, LIFTED]


def test_a_pause_lifted_before_the_seventh_refusal_keeps_the_daily_limit(ig, monkeypatch):
    _utc_day_follows_the_clock(ig, monkeypatch)
    _pause_and_lift(ig, monkeypatch)
    _answers(ig, monkeypatch, 403, KEY_CODE)
    ig["now"] += 60
    assert _login(_job()) == "refused"
    for minutes in WAITS_MIN[:5]:
        _refused_after(ig, minutes)
    assert _record(ig)["count"] == 6
    _accepted_after(ig, monkeypatch, 30 * 60)
    assert _subjects(ig) == [STARTED, LIFTED]


def test_a_mixed_pause_reaching_seven_sends_no_long_pause_email(ig, monkeypatch):
    _answers(ig, monkeypatch, 401, INVALID)
    assert _login(_job()) == "refused"
    _answers(ig, monkeypatch, 403, KEY_CODE)
    _refused_after(ig, 115)
    for minutes in WAITS_MIN[:6]:
        _refused_after(ig, minutes)
    assert _record(ig)["count"] == 7 and len(ig["emails"]) == 1
