"""Test-specialist, P-370: the claim is per holder only if every caller that emails says whose order it was. Without the id both
holders claim under '' and the second gets no email, exactly the fault P-370 fixes; no other test failed when it was dropped."""
import ast
from pathlib import Path

import pytest

import ig_shim
import notify
from test_order_emails_truthful import PROFILE, SGO_SIG, _bridge_gates
from test_p110_email_referents import TIMEOUT, _ig, _place, _refused

pytestmark = pytest.mark.usefixtures("empty_database", "order_bindings")


@pytest.fixture
def holders(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: got.append(k.get("user_id")))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.invalid"])
    return got


@pytest.mark.parametrize("post,kw", [
    (TIMEOUT, {}),
    (_refused(400, "bad level"), {}),
    ({"dealReference": "R1"}, {"confirm": {"dealStatus": "REJECTED", "reason": "MARKET_CLOSED"}}),
    ({"dealReference": "R1"}, {"confirm": {"dealStatus": "ACCEPTED", "dealId": "DIAAAA1"}, "write": "OSError: pool"}),
], ids=["outcome-unknown", "ig-refuses", "ig-rejects", "record-not-written"])
def test_an_order_that_failed_at_ig_names_its_holder(monkeypatch, holders, post, kw):
    _ig(monkeypatch, post, **kw)
    _place()
    assert holders == ["u1"]


def _open_trade():
    ig_shim.open_trade(user_id="u1", ticker="SGO.PA", direction="BUY", size=1.0, stop_distance=1.0, limit_distance=2.0,
                       session_name="UK_OPEN", signal_summary="s")


def _bridge():
    ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0)


def _watching():
    ig_shim._promote_watching_order(("W1", "W1", "u1", "SGO.PA", "EC.D.SGO.DAILY.IP", "BUY", 0.5, 7518.0, 7277.0, 9771.0,
                                     "STOP", "WEB_BRIDGE", "s", None, "BULLISH", False))


@pytest.mark.parametrize("run", [_open_trade, _bridge, _watching])
def test_a_market_gate_refusal_names_its_holder(monkeypatch, holders, run):
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(ig_shim, "_order_gate", lambda *a, **k: "market gate failed closed: OSError")
    run()
    assert holders == ["u1"]


def test_every_run_session_refusal_names_its_holder():
    """The two calls sit inside whole-session functions; each passes the account holder's user id (P-407: through
    ig_shim.alert_market_order_not_placed, whose sixth argument it is)."""
    tree = ast.parse((Path(ig_shim.__file__).parent / "run_session.py").read_text(encoding="utf-8"))
    names = [getattr(c.func, "id", "") for c in ast.walk(tree) if isinstance(c, ast.Call)]
    calls = [c for c in ast.walk(tree)
             if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "alert_market_order_not_placed"]
    assert "alert_missed_trade" not in names and len(calls) == 2
    assert all(ast.unparse(c.args[5]) == "profile['user_id']" for c in calls)
