"""Test-specialist, P-110: the alert key covers EVERY recipient and still the subject."""
import notify
from test_alert_dedup_per_holder import A, B, wired  # noqa: F401  (wired is a fixture)


def test_a_list_that_only_shares_its_first_holder_is_another_alert(wired):
    store, sent = wired
    assert notify._email_alert("s", "t", recipients=[A]) is True
    assert notify._email_alert("s", "t", recipients=[A, B]) is True
    assert notify._email_alert("s", "t", recipients=[A, B]) is False


def test_the_same_holder_still_gets_an_alert_about_another_order(wired):
    store, sent = wired
    assert notify._email_alert("one", "t", recipients=[A]) is True
    assert notify._email_alert("two", "t", recipients=[A]) is True
