"""P-407, test specialist 2026-12-29: the no-resolved-holder emails, one case per mutant the author's file let live
(mutants/p407_no_holder_specialist.py). Above all the alert that says the email itself did NOT go: it carries the same
text, so it must withhold the same details. Nothing real is read or sent."""
import pytest

import ig_shim
import notify
import trade_email
from test_order_emails_truthful import PROFILE, SGO_SIG, _bridge_gates
from test_p407_no_holder import SECRET, unresolved  # noqa: F401  (a fixture)
from test_p407_stored_epic_only import mail, world  # noqa: F401  (fixtures)

UID = "11111111-2222-3333-4444-555555555555"


def _refuse(reason, user_id=UID):
    ig_shim._alert_refused_order("LT.NS", "BUY", reason, "sig", None, {"ticker": "LT.NS", "size": 7518.0}, user_id)


@pytest.mark.parametrize("reason,cls", [
    (ig_shim._HOLD + "2026-11-30: stored IG epic not confirmed as this instrument", "ORDER_HOLD"),
    ("LT.NS: order size could not be calculated because a step FAILED -- IG epic lookup raised OSError: x -- the order "
     "hold could not be read, so this ticker may be on hold. No order placed.", "HOLD_UNREAD")])
def test_a_hold_is_quoted_in_full(mail, unresolved, reason, cls):
    _refuse(reason)
    [(subject, text, _)] = mail
    assert f"({cls})" in subject and reason in text and "Cause: " not in text


@pytest.mark.parametrize("user_id,ref", [(UID, "11111111"), ("", "none recorded"), (None, "none recorded")])
def test_the_holder_reference_is_eight_characters_or_says_there_is_none(mail, unresolved, user_id, ref):
    _refuse("No IG epic found -- x.", user_id)
    text = mail[0][1]
    assert f"(first 8 characters of our user id): {ref}\n" in text and UID not in text


def test_the_bridge_refusal_names_its_own_account(mail, world, monkeypatch, unresolved):
    _bridge_gates(monkeypatch)
    ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), dict(PROFILE, user_id=UID), "WEB_BRIDGE", 1.0)
    assert "our user id): 11111111\n" in mail[0][1]


@pytest.mark.parametrize("how", ["refused", "raised"])
def test_the_alert_that_the_email_did_not_go_withholds_the_same_details(mail, monkeypatch, unresolved, how):
    def sender(*a, **k):
        if how == "raised":
            raise RuntimeError("smtp down")
        return False

    alerts = []
    monkeypatch.setattr(trade_email, "send_simple_email", sender)
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: alerts.append((a, k)))
    _refuse(f"LT.NS: calculated size is 0 {SECRET}")
    [(args, kw)] = alerts
    said = " ".join(map(str, args)) + kw["detail"]
    assert "Cause: SIZE_ZERO. The detail behind it is not included." in said
    for leak in ("SECRET", "£", "DIAAAA1", "7518", "ORDER DETAILS", UID):
        assert leak not in said, leak
