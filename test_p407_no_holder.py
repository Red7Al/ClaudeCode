"""P-407, security's decision 2026-12-29: when no address can be resolved for the account holder
(_profile_recipients gives None), the global list gets no deal reference, size, price, epic or money figure. IG, the
database and the sender are stand-ins: nothing real is touched."""
import re

import pytest

import ig_shim
import notify
from test_order_emails_truthful import PROFILE, SGO_SIG, _bridge_gates
from test_p407_stored_epic_only import (HOLDER, WHY, _place, _run, closure, mail, monitors, world)  # noqa: F401

OWNER = ["owner@example.invalid"]
CLOSING = ("No email address could be resolved for the account holder, so the order details are not included. "
           "Check the holder's IG account. Account holder reference (first 8 characters of our user id): u1")
SECRET = "UD.D.SECRET.DAILY.IP risk £40.00 cap £20.00 balance £12.34 deal DIAAAA1 at 7518.0"


@pytest.fixture
def unresolved(monkeypatch):
    import config
    monkeypatch.setattr(config, "EMAIL_RECIPIENTS", list(OWNER))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: None)


def _only(sent):
    [(subject, text, to)] = sent
    assert to == OWNER
    assert "ORDER DETAILS" not in text and "Signals" not in text
    for leak in ("UD.D.", "KA.D.", "EC.D.", "£40", "£20", "£12", "DIAAAA1", "7518", "3600", "3400", "4100", "Size:", "3500", "D1:"):
        assert leak not in text and leak not in subject, (leak, subject, text)
    return subject, text


@pytest.mark.usefixtures("order_bindings")
@pytest.mark.parametrize("path", ["market", "working"])
def test_a_no_epic_refusal_quotes_the_cause_and_nothing_of_the_order(mail, world, monkeypatch, unresolved, path):
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    if path == "market":
        ig_shim.open_trade("u1", "LT.NS", "BUY", 2.0, 30.0, 90.0, "US_OPEN", "sig")
    else:
        _place(recipients=None)
    subject, text = _only(mail)
    assert subject == "Order NOT placed: LT.NS BUY (NO_EPIC)"
    assert WHY in text and CLOSING in text and "30.0 points" not in text


@pytest.mark.parametrize("which", ["open", "monitor", "us_monitor"])
def test_any_other_cause_is_named_by_its_class_only(monitors, monkeypatch, unresolved, which):
    monkeypatch.setattr(ig_shim, "describe_size_skip", lambda t, e: f"{t}: calculated size is 0 {SECRET}")
    _run(which)
    subject, text = _only(monitors)
    assert "Cause: SIZE_ZERO. The detail behind it is not included." in text
    assert "Account holder reference" in text


@pytest.mark.parametrize("reason,quoted", [
    (f"LT.NS: calculated size is 0 {SECRET}", "Cause: SIZE_ZERO. The detail behind it is not included."),
    (f"LT.NS: over the risk cap {SECRET}", "Cause: RISK_CAP. The detail behind it is not included."),
])
def test_the_sizing_refusal_of_a_bridge_order(mail, monkeypatch, unresolved, reason, quoted):
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(ig_shim, "size_working_order", lambda *a, **k: {
        "size": 0.0, "epic": "UD.D.SECRET.DAILY.IP", "entry": 7518.0, "stop": 7277.0, "target": 9771.0,
        "reason": reason})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: None)
    ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0)
    _, text = _only(mail)
    assert quoted in text and "may remain live at IG" in text and "Account holder reference" in text


def test_the_sizing_refusal_to_a_resolved_holder_is_unchanged(mail, world, monkeypatch):
    _bridge_gates(monkeypatch)
    ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0)
    [(_, text, to)] = mail
    assert to == HOLDER and "ORDER DETAILS" in text and WHY in text and "could be resolved" not in text


def test_missed_trade_log_and_the_class_keep_the_real_reason(monkeypatch, mail):
    stored = []

    class _Log:
        def run(self, sql, **kw):
            if "insert into missed_trade_log" in " ".join(sql.split()):
                stored.append((kw["c"], kw["r"]))
                return [[1]]
            raise RuntimeError("no claim")

        def close(self):
            pass

    import db_pool
    monkeypatch.setattr(db_pool, "get_db", lambda: _Log())
    notify.alert_missed_trade("LT.NS", "BUY", "calculated size is 0 REAL", email=True, recipients=OWNER,
                              email_reason="SAFE")
    assert stored == [("SIZE_ZERO", "calculated size is 0 REAL")]
    assert "SAFE" in mail[0][1] and "REAL" not in mail[0][1]


@pytest.mark.parametrize("user_id,ref", [("u1", "u1"), (None, "none recorded"),
                                         ("11111111-2222-3333-4444-555555555555", "11111111")])
def test_an_unrecorded_close_with_no_resolved_holder(closure, monkeypatch, unresolved, user_id, ref):
    import run_session
    from test_p407_stored_epic_only import _RunDb
    monkeypatch.setattr(run_session, "_pool_get_db", lambda: _RunDb([
        ("D1", "LT.NS", "BUY", 3500.0, 2.0, None, 3400.0, 4100.0, "", user_id)]))
    _run("monitor")
    [(args, kw)] = closure["alerts"]
    assert not kw.get("recipients")
    assert args[2] == f"LT.NS: closed at IG but not recorded (no close price); account holder not resolved ({ref})"
    assert args[3].startswith("LT.NS is no longer listed in IG's open positions")
    assert args[3].endswith(f"Account holder reference (first 8 characters of our user id): {ref}")
    for leak in ("D1", "3500", "3400", "4100", "BUY", "KA.D.", "£"):
        assert leak not in args[2] + args[3].replace(ref, ""), leak
