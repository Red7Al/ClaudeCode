"""P-368 on P-110, test specialist: what the unreadable-bindings refusal email SAYS (real notify, no IG, no mail sent)."""
import pytest

import ig_shim
from test_order_emails_truthful import PROFILE, SGO_SIG, _bridge_gates, mails  # noqa: F401  (mails is a fixture)

pytestmark = pytest.mark.usefixtures("empty_database")        # the binding read is the real failing step


def _refused(monkeypatch, sig):
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(ig_shim, "size_working_order", lambda t, d, e, s, tg, *a, **k: {
        "size": 1.5, "epic": "EC.D.SGO.DAILY.IP", "entry": e, "stop": s, "target": tg, "min_size": 0.1, "reason": ""})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: None)
    assert ig_shim.place_hvf_order_from_sig(dict(sig), PROFILE, "WEB_BRIDGE", 1.0) is None


def test_a_report_trigger_refused_on_unreadable_bindings_is_still_called_a_trigger(monkeypatch, mails):  # noqa: F811
    _refused(monkeypatch, dict(SGO_SIG, hvf_signal="TRIGGERED", trig_date="2026-12-07"))
    (subject, text, to), = mails
    print(subject + "\n" + text)
    assert to == ["holder@example.com"] and "bindings could not be read" in text
    assert "triggered on 2026-12-07 (a Scanner Report trigger)" in text
    assert "not a Scanner Report trigger" not in text


def test_a_ready_setup_refused_on_unreadable_bindings_is_called_ready(monkeypatch, mails):  # noqa: F811
    _refused(monkeypatch, SGO_SIG)
    (_, text, _), = mails
    assert "is a READY setup (not a Scanner Report trigger)" in text


def test_the_refusal_email_says_what_to_do(monkeypatch, mails):  # noqa: F811
    _refused(monkeypatch, SGO_SIG)
    (subject, text, _), = mails
    assert "(OTHER)" not in subject and "Unclassified block reason" not in text


def test_the_refusal_email_carries_the_epic_good_till_and_units_it_knows(monkeypatch, mails):  # noqa: F811
    _refused(monkeypatch, SGO_SIG)
    (subject, text, _), = mails
    assert "(BINDINGS_UNREAD)" in subject and "check IG working orders and positions" in text.replace("Check", "check")
    assert "IG epic EC.D.SGO.DAILY.IP" in text and "none confirmed" not in text
    assert "Good till: not set" not in text and "Good till: 20" in text


@pytest.mark.parametrize("switch, line", [(False, "Take-profit (limit): 97.709999"),
                                          (True, "Take-profit (limit): none -- let winners run")])
def test_the_refusal_email_follows_the_live_let_winners_run_switch(monkeypatch, mails, switch, line):  # noqa: F811
    monkeypatch.setattr(ig_shim, "LIVE_LET_WINNERS_RUN_ENABLED", switch)
    monkeypatch.setattr(ig_shim, "_lwr_cfg", lambda name: (True, None))     # the user's own setting is on
    _refused(monkeypatch, SGO_SIG)
    (_, text, _), = mails
    assert line in text and ("winners" in text) is switch
