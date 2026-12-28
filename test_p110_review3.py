"""Test-specialist 2026-12-14, third review of P-110 (fa8188d). Each case kills a mutant the developer's tests let live:
the wrong-instrument heading, the price-units claim when IG's price is read but the levels could not be matched to it,
"let winners run" on place_working_order's own failure email, and the working-order lifespan when its config read fails
(a real failing step). IG, the database and email are replaced; nothing real is touched."""
import logging

import pytest

import ig_shim
import notify
from test_order_emails_truthful import PROFILE, SGO_IG, mails  # noqa: F401  (mails is a fixture)

pytestmark = pytest.mark.usefixtures("empty_database", "order_bindings")


@pytest.fixture(autouse=True)
def _a_job_not_the_website(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


def test_a_wrong_instrument_email_does_not_invite_placing_it_on_the_stored_epic(mails):
    notify.alert_missed_trade("SGO.PA", "BUY", "SGO.PA: calculated size is 0 because no IG epic was found -- identity "
                              "check: IG returned markets but none matches the company name Yahoo gives. No order can be "
                              "placed.", "", email=True,
                              order={"ticker": "SGO.PA", "epic": None, "direction": "BUY", "setup": "READY"})
    subject, text, _ = mails[0]
    assert "(WRONG_INSTRUMENT)" in subject
    assert "ORDER DETAILS (instrument not confirmed -- find it on IG by name, then check IG working orders " in text
    assert "to place it yourself" not in text


def test_levels_ig_could_not_be_matched_to_are_not_called_igs(monkeypatch):
    """IG's price IS read (1500) but no unit factor maps the scanner's 75.18 onto it (ratio 20): the email must not say
    the levels were matched to IG's price."""
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: SGO_IG["epic"])
    monkeypatch.setattr(ig_shim, "get_snapshot", lambda e: {"bid": 1500.0, "offer": 1500.0})
    monkeypatch.setattr(ig_shim, "get_account_balance", lambda: {"balance": 100.0, "available": 100.0})
    monkeypatch.setattr(ig_shim, "calculate_position_size", lambda e, d, r, **k: (0.0, d))
    out = ig_shim.size_working_order("SGO.PA", "BUY", 75.18, 72.774158, 97.709999, PROFILE)
    assert out["entry"] == pytest.approx(75.18), "the factor changed: this case no longer tests an unmatched price"
    assert out["ig_units"] is False


def test_place_working_orders_own_failure_email_says_let_winners_run_only_when_it_is(monkeypatch, mails):
    class _Sess:
        def get(self, path, version=None):
            return {"snapshot": {"bid": 7469.0, "offer": 7471.0, "decimalPlacesFactor": 1},
                    "instrument": {"currencies": [{"code": "EUR"}]}}

        def post(self, path, body=None, version=None):
            assert "limitLevel" not in body, "let winners run must send no take-profit"
            raise ig_shim.requests.HTTPError(response=type("R", (), {"status_code": 400, "text": "bad level"})())

    monkeypatch.setattr(ig_shim, "LIVE_LET_WINNERS_RUN_ENABLED", True)
    monkeypatch.setattr(ig_shim, "session", _Sess())
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: SGO_IG["epic"])
    assert ig_shim.place_working_order(user_id="u1", ticker="SGO.PA", direction="BUY", size=1.0, entry_level=7518.0,
                                       stop_level=7277.4, limit_level=9771.0, session_name="WEB_BRIDGE",
                                       signal_summary="s", proximity_pct=5.0, watch=False, let_run=True,
                                       setup={"trig_date": None, "setup": "READY"}) is None
    assert "Take-profit (limit): none -- let winners run (target 9771.0)" in mails[0][1]


def test_a_failed_lifespan_read_falls_back_to_28_days_and_says_so(monkeypatch, caplog):
    import config_store

    def broken(*a, **k):
        raise ConnectionError("config table unreachable")
    monkeypatch.setattr(config_store, "cfg_num", broken)
    with caplog.at_level(logging.WARNING, logger="ig_shim"):
        assert ig_shim._wo_lifespan_days(None) == 28
    assert any("wo_lifespan_days could not be read (ConnectionError: config table unreachable); using 28" in r.getMessage()
               for r in caplog.records)
    assert ig_shim._wo_lifespan_days(3) == 3
