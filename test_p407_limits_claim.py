"""P-407: a market order is never checked against the account's trading limits (trading_limits.check_limits is called
only by place_hvf_order_from_sig), so its email must not say it passed them. Test specialist 2026-12-29."""
import pytest

import ig_shim
import trading_limits
from test_p407_stored_epic_only import _run, mail, monitors, world  # noqa: F401


@pytest.mark.parametrize("path", ["open_trade", "open", "monitor", "us_monitor"])
def test_a_market_order_never_checked_against_the_limits_is_not_said_to_have_passed_them(monitors, monkeypatch, path):
    asked = []
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **k: asked.append(a))
    if path == "open_trade":
        REAL_OPEN_TRADE("u1", "LT.NS", "BUY", 2.0, 30.0, 90.0, "US_OPEN", "sig")
    else:
        _run(path)
    [(_, text, _)] = monitors
    assert asked == []
    assert "passed your limits" not in text


REAL_OPEN_TRADE = ig_shim.open_trade
