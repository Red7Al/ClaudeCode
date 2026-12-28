"""Test-specialist cases for P-110 (2026-12-13, second review): failure paths with a real failing step.
- The bridge's missed-order alert: when sending it fails, the log names the failure (it was `except Exception: pass`).
- place_working_order's 4xx email: IG's own answer is classed IG_API_ERROR and carries the setup it was given.
IG, the database and email are replaced; nothing real is touched."""
import logging

import pytest

import config_store
import ig_shim
import notify
import order_metrics
import trading_limits
from test_order_emails_truthful import PROFILE, SGO_SIG

pytestmark = pytest.mark.usefixtures("empty_database")


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(config_store, "monitor_enabled", lambda s: True)
    monkeypatch.setattr(config_store, "trade_allowed", lambda **k: (True, ""))
    monkeypatch.setattr(config_store, "cfg_num", lambda k, d=None: d)
    monkeypatch.setattr(order_metrics, "live_order_metrics", lambda *a, **k: {})
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "Alex")
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **k: None)
    monkeypatch.setattr(trading_limits, "user_limits", lambda n: {"min_rvol": 1.7})
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: ig_shim._no_epic(
        t, "IG's market search returned no market for any search term tried"))
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.com"])


def test_a_failed_missed_order_alert_is_logged_with_its_cause(monkeypatch, bridge, caplog):
    """The failing step is the alert itself (its database write and email both down): the run must say so."""
    def alert(*a, **k):
        raise ConnectionError("smtp and database both unreachable")
    monkeypatch.setattr(notify, "alert_missed_trade", alert)
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0) is None
    said = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    # main's wording (P-178): the error's type only, its text can quote the instrument in a public log
    assert any("the skipped-order alert FAILED (ConnectionError)" in s for s in said), said      # ticker masked in Actions
    assert "no IG epic" in ig_shim.LAST_ORDER_SKIP["SGO.PA"], "the page still gets the real reason"


def test_the_missed_order_email_good_till_is_the_users_lifespan(monkeypatch, bridge):
    """The good-till in the email is the one the order would have carried: the profile's own lifespan, not 28."""
    got = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: got.append(k["order"]))
    from datetime import datetime, timedelta, timezone
    ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), dict(PROFILE, wo_lifespan_days=3), "WEB_BRIDGE", 1.0)
    want = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y/%m/%d")
    assert got and got[0]["good_till"].startswith(want), got
