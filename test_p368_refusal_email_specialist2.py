"""P-368 on P-110, test specialist, third review: the refusal email's heading and let-winners-run cases, and that the
epic in an ordinary failure email is the one IG was asked with."""
import pytest

import ig_shim
from test_order_emails_truthful import SGO_SIG, mails  # noqa: F401  (mails is a fixture)
from test_p110_review4 import _ig_refuses_at, _place
from test_p368_refusal_email_specialist import _refused

pytestmark = pytest.mark.usefixtures("empty_database")


def test_the_heading_says_place_it_only_after_checking_ig(monkeypatch, mails):  # noqa: F811
    _refused(monkeypatch, SGO_SIG)
    (_, text, _), = mails
    assert "ORDER DETAILS (place it ONLY after checking IG does not already hold it)" in text


def test_a_user_with_the_setting_off_is_told_the_take_profit_when_the_live_switch_is_on(monkeypatch, mails):  # noqa: F811
    monkeypatch.setattr(ig_shim, "LIVE_LET_WINNERS_RUN_ENABLED", True)
    monkeypatch.setattr(ig_shim, "_lwr_cfg", lambda name: (False, None))
    _refused(monkeypatch, SGO_SIG)
    (_, text, _), = mails
    assert "Take-profit (limit): 97.709999" in text and "winners" not in text


def test_let_winners_run_still_names_the_target(monkeypatch, mails):  # noqa: F811
    monkeypatch.setattr(ig_shim, "LIVE_LET_WINNERS_RUN_ENABLED", True)
    monkeypatch.setattr(ig_shim, "_lwr_cfg", lambda name: (True, None))
    _refused(monkeypatch, SGO_SIG)
    (_, text, _), = mails
    assert "none -- let winners run (target 97.709999)" in text


def test_an_order_ig_refused_is_mailed_with_the_epic_ig_was_sent_not_the_sizing_one(monkeypatch, mails, order_bindings):  # noqa: F811
    """Sizing and placement each look the epic up; if the two differ, the email must name the one the order used."""
    _ig_refuses_at(monkeypatch, 99.0, [{"code": "GBP"}])
    assert _place(100.0, 95.0, 130.0, {"setup": "READY", "epic": "IX.D.SIZING.DAILY.IP"}) is None
    (_, text, _), = mails
    assert "IG epic IX.D.TEST.DAILY.IP" in text and "SIZING" not in text
