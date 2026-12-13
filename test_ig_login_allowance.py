"""P-86: HTTP 403 exceeded-api-key-allowance on a login is IG's request limit, so the pause is 5 minutes; every other
refusal keeps 115. The REAL IGSession and pause code run; the fakes are test_ig_login_pause's (HTTP, clock, email)."""
import pytest

import ig_shim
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
    assert "every 5 minutes; the next after 2026-10-19 05:05 UTC" in text
    ig["now"] = T0 + 300
    assert _login(_job()) == "refused" and len(ig["posts"]) == 2
    ig["now"] = T0 + 600                                  # still 5 minutes, and no second email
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
