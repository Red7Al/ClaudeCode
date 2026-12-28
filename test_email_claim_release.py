"""notify._email_alert claims the day's slot before it sends. A send that returns False releases the claim, so it is
tried again (reliability SME, 2026-12-12); and a refusal ("order NOT placed") email is sent once per ticker, direction
and day, however many bridge passes repeat it (owner 2026-12-15, P-141)."""
import json

import pytest

import notify


class _FakeDB:
    def __init__(self, occ): self.occ = occ
    def run(self, sql, **k):
        if "insert into missed_trade_email" in sql:          # P-154: the claim succeeds only on the day's first occurrence
            return [[1]] if self.occ == 1 else []
        return [[self.occ]]
    def close(self): pass


@pytest.fixture
def wired(monkeypatch):
    """The REAL _email_alert over an in-memory app_config; `outcomes` decides what each send returns."""
    w = {"store": {}, "tried": [], "outcomes": [], "db_up": True}
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)   # CI sets it; these tests read subjects in the log
    import config_store
    import trade_email

    def set_value(k, v, updated_by=""):
        if w["db_up"]:
            w["store"][k] = v
        return w["db_up"]

    def send(**kw):
        w["tried"].append(kw["subject"])
        return w["outcomes"].pop(0) if w["outcomes"] else True

    monkeypatch.setattr(config_store, "get_value", lambda k, d="": w["store"].get(k, d))
    monkeypatch.setattr(config_store, "set_value", set_value)
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(trade_email, "send_simple_email", send)
    monkeypatch.setattr(notify, "_ALERTED_NO_DB", set())
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    return w


def _claims(w):
    return [sig for v in w["store"].values() for sig in json.loads(v)["sent"]]


def test_a_failed_send_is_tried_again_and_says_so(wired, caplog):
    wired["outcomes"] = [False]
    assert notify._email_alert("fault", "b") is False
    assert _claims(wired) == [] and "it will be tried again: fault" in caplog.text
    assert notify._email_alert("fault", "b") is True
    assert wired["tried"] == ["fault", "fault"]


def test_ten_failed_sends_do_not_use_the_daily_cap(wired):
    wired["outcomes"] = [False] * notify.ALERT_EMAILS_PER_DAY
    for i in range(notify.ALERT_EMAILS_PER_DAY):
        notify._email_alert(f"failed {i}", "b")
    assert notify._email_alert("the one that matters", "b") is True


def test_database_down_a_failed_send_does_not_use_the_one_outage_email(wired):
    wired["db_up"] = False
    wired["outcomes"] = [False]
    assert notify._email_alert("first", "b") is False
    assert notify._email_alert("second", "b") is True
    assert wired["tried"] == ["first", "second"]


def test_database_down_a_failed_send_is_not_reported_as_a_stuck_claim(wired, caplog):
    wired["db_up"] = False
    wired["outcomes"] = [False]
    notify._email_alert("first", "b")
    assert "it will be tried again: first" in caplog.text and "could not be released" not in caplog.text


def test_a_claim_that_cannot_be_released_is_logged(wired, caplog, monkeypatch):
    import config_store
    real = config_store.set_value
    writes = []
    monkeypatch.setattr(config_store, "set_value", lambda *a, **k: writes.append(a) or (len(writes) == 1 and real(*a, **k)))
    wired["outcomes"] = [False]
    assert notify._email_alert("fault", "b") is False
    assert "could not be released -- it will NOT be tried again today: fault" in caplog.text


def test_guard_a_sent_email_is_still_once_a_day(wired):
    for _ in range(3):
        notify._email_alert("fault", "b")
    assert wired["tried"] == ["fault"]


def test_guard_releasing_one_claim_keeps_the_others(wired):
    notify._email_alert("earlier", "b")
    kept = _claims(wired)
    wired["outcomes"] = [False]
    notify._email_alert("fails", "b")
    assert _claims(wired) == kept and len(kept) == 1


# ---- the "order NOT placed" email on the bridge's later passes ----------------------------------------------------
GATE = "market gate failed closed: the deny-list could not be read"


def _passes(monkeypatch, occurrences):
    """alert_missed_trade once per pass, with missed_trade_log answering each occurrence number. Returns the alerts posted."""
    posted = []
    monkeypatch.setattr(notify, "_send", lambda *a, **k: posted.append(a))
    for occ in occurrences:
        monkeypatch.setattr("db_pool.get_db", lambda occ=occ: _FakeDB(occ))
        notify.alert_missed_trade("ZZQX", "BUY", GATE, email=True)
    return posted


def test_a_refusal_repeat_after_a_sent_email_sends_nothing(wired, monkeypatch):
    import trade_email
    monkeypatch.setattr(trade_email, "send_simple_email",
                        lambda subject, text, recipients=None, **k: wired["tried"].append(subject) or True)
    posted = _passes(monkeypatch, (1, 2, 3))
    assert len(wired["tried"]) == 1 and len(posted) == 1
