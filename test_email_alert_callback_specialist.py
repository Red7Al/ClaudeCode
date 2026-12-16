"""Test-specialist additions, 2026-12-15 (G2 merged with P-86's on_send_failure). What the author's tests leave open:
  * the claim is released BEFORE on_send_failure runs, so a callback that raises cannot leave the day's slot claimed;
  * on_send_failure runs when the release itself fails (the stuck-claim path), not only when it succeeds;
  * on_send_failure runs exactly once on a failed send, never on a success, a withhold, the cap, or no sender.
Real failing step: the sender returns False (as send_simple_email does on a Resend 4xx/5xx); the store is in memory."""
import json

import pytest

import notify


@pytest.fixture
def w(monkeypatch):
    import config_store
    import trade_email
    w = {"store": {}, "tried": [], "outcomes": [], "db_up": True, "calls": []}

    def set_value(k, v, updated_by=""):
        if w["db_up"]:
            w["store"][k] = v
        return w["db_up"]

    def send(**kw):
        w["tried"].append(kw["subject"])
        return w["outcomes"].pop(0) if w["outcomes"] else True

    monkeypatch.setattr(config_store, "get_value", lambda k, d="", **kw: w["store"].get(k, d))
    monkeypatch.setattr(config_store, "set_value", set_value)
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(trade_email, "send_simple_email", send)
    monkeypatch.setattr(notify, "_ALERTED_NO_DB", set())
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    return w


def _claims(w):
    return [s for v in w["store"].values() for s in json.loads(v)["sent"]]


def test_the_claim_is_released_before_the_failure_callback_runs(w):
    seen = []

    def cb():
        seen.append(list(_claims(w)))           # what the store holds when the caller is told
        raise RuntimeError("caller's failure handler broke")
    w["outcomes"] = [False]
    with pytest.raises(RuntimeError):
        notify._email_alert("fault", "b", on_send_failure=cb)
    assert seen == [[]] and _claims(w) == []
    assert notify._email_alert("fault", "b") is True          # the slot was released: tried again


def test_the_failure_callback_runs_when_the_release_also_fails(w, monkeypatch):
    import config_store
    writes = []
    real = config_store.set_value
    monkeypatch.setattr(config_store, "set_value", lambda *a, **k: writes.append(a) or (len(writes) == 1 and real(*a, **k)))
    w["outcomes"] = [False]
    calls = []
    assert notify._email_alert("fault", "b", on_send_failure=lambda: calls.append(1)) is False
    assert calls == [1] and len(writes) == 2


def test_the_failure_callback_runs_once_and_only_on_a_failed_send(w, monkeypatch):
    calls = []
    cb = lambda: calls.append(1)                                     # noqa: E731
    assert notify._email_alert("ok", "b", on_send_failure=cb) is True                   # sent
    assert notify._email_alert("ok", "b", on_send_failure=cb) is False                  # withheld: already sent today
    assert notify._email_alert("capped", "b", cap=1, on_send_failure=cb) is False       # withheld: cap reached
    assert calls == []
    w["outcomes"] = [False]
    assert notify._email_alert("fails", "b", on_send_failure=cb) is False
    assert calls == [1]
    monkeypatch.delenv("RESEND_API_KEY")
    for v in ("YAHOO_USER", "YAHOO_APP_PASSWORD"):
        monkeypatch.delenv(v, raising=False)
    assert notify._email_alert("no sender", "b", on_send_failure=cb) is False
    assert calls == [1]


def test_database_down_a_failed_send_calls_back_and_frees_the_outage_email(w):
    w["db_up"] = False
    w["outcomes"] = [False]
    calls = []
    assert notify._email_alert("first", "b", on_send_failure=lambda: calls.append(1)) is False
    assert calls == [1] and notify._ALERTED_NO_DB == set()
