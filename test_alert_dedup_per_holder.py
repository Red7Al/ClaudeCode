"""P-110 (Security): notify._email_alert's once-a-day record was keyed by subject only, so two account holders whose
alerts carry the same subject (the unsent order email: ticker, direction, class) got ONE email between them. The
recipient is now part of the key. Addresses here are placeholders."""
import hashlib
import json

import pytest

import notify

A, B = "holder-a@example.invalid", "holder-b@example.invalid"


@pytest.fixture
def wired(monkeypatch):
    store, sent = {}, []
    import config_store
    import trade_email
    monkeypatch.setattr(config_store, "get_value", lambda k, d="": store.get(k, d))
    monkeypatch.setattr(config_store, "set_value", lambda k, v, updated_by="": store.__setitem__(k, v) or True)
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **k: sent.append(k) or True)
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: "ref")
    monkeypatch.setattr(trade_email, "last_send_cause", lambda: "failed: HTTP 503")
    monkeypatch.setattr(notify, "_send", lambda *a, **k: False)                  # Slack
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    return store, sent


def test_the_unsent_order_alert_reaches_each_holder_once(wired):
    store, sent = wired
    for who in (A, B, A, B):
        notify._missed_email_not_sent("ZZQ.L", "BUY", "NO_EPIC", "", None, None,
                                      about=("no IG epic", "place it by hand", [who], None))
    assert [s["recipients"] for s in sent] == [[A], [B]]
    assert sent[0]["subject"] == sent[1]["subject"]          # the same subject: only the holder tells them apart


def test_the_same_holders_in_another_order_or_case_are_the_same_alert(wired):
    store, sent = wired
    assert notify._email_alert("s", "t", recipients=[A, B]) is True
    assert notify._email_alert("s", "t", recipients=[B.upper(), f" {A} "]) is False
    assert len(sent) == 1


def test_an_alert_to_the_general_list_keeps_its_subject_only_key_and_no_address_is_stored(wired):
    """No recipients: the entry is what was recorded before this change, so today's entries still deduplicate."""
    store, sent = wired
    assert notify._email_alert("s", "t") is True
    assert notify._email_alert("s", "t", recipients=[A]) is True
    entries = json.loads(next(iter(store.values())))["sent"]
    assert entries[0] == "alert_emails/" + hashlib.sha1(b"s").hexdigest()[:12]
    assert "@" not in "".join(entries)
