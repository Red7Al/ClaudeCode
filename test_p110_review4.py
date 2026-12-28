"""Test-specialist 2026-12-14, fourth review of P-110 (74edfa3): the "Price units" line on the cases the developer's
tests do not reach -- a factor below 1, IG's price not read, and the pence path (baseExchangeRate) at placement."""
import pytest

import ig_shim
import notify
from test_order_emails_truthful import IN_LINE, mails  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("order_bindings")


def _ig_refuses_at(monkeypatch, price, currencies, decimals=1):
    """IG answers the order POST with HTTP 400; the market snapshot carries this price and currency block."""
    class _Sess:
        def get(self, path, *a, **k):
            return {"snapshot": {"bid": price, "offer": price, "decimalPlacesFactor": decimals},
                    "instrument": {"currencies": currencies}}

        def post(self, path, body=None, version=None):
            raise ig_shim.requests.HTTPError(response=type("R", (), {"status_code": 400, "text": "bad level"})())

    monkeypatch.setattr(ig_shim, "session", _Sess())
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: "IX.D.TEST.DAILY.IP")


def _place(entry, stop, limit, setup):
    return ig_shim.place_working_order(user_id="u1", ticker="TST", direction="BUY", size=1.0, entry_level=entry,
                                       stop_level=stop, limit_level=limit, session_name="WEB_BRIDGE",
                                       signal_summary="s", proximity_pct=5.0, watch=False, setup=setup)


def test_price_units_ig_scale_is_none_only_when_no_price_was_read():
    assert ig_shim._price_units(0, 75.0, 1.0) == {"ig_scale": None, "ig_units": False}
    assert ig_shim._price_units(75.2, 75.0, 1.0) == {"ig_scale": 1.0, "ig_units": True}
    # A x100 guess lands inside the 2x band, so the band alone must not make it "in line".
    assert ig_shim._price_units(7471.0, 7518.0, 100.0) == {"ig_scale": 100.0, "ig_units": False}
    # Band edges: exactly 2x and exactly 0.5x are NOT in line.
    assert ig_shim._price_units(100.0, 200.0, 1.0)["ig_units"] is False
    assert ig_shim._price_units(100.0, 50.0, 1.0)["ig_units"] is False


def test_a_factor_below_one_is_named_and_not_called_unconverted():
    """detect_ig_scale can return 0.01 (power of ten below 1); the email must say the levels were scaled."""
    o = {"ig_units": False, "ig_scale": 0.01}
    line = notify._price_units_line(o)
    assert line.startswith("the scanner's x0.01.") and "not converted" not in line


def test_a_factor_below_one_at_placement_reaches_the_email(monkeypatch, mails):  # noqa: F811
    _ig_refuses_at(monkeypatch, 1.1539, [{"code": "USD"}], decimals=5)
    assert _place(11538.6, 11400.0, 11900.0, {"setup": "READY", "ig_units": False, "ig_scale": None}) is None
    (_, text, _), = mails
    assert "Price units: the scanner's x0.0001." in text and IN_LINE not in text


def test_the_pence_rate_at_placement_is_applied_and_named(monkeypatch, mails):  # noqa: F811
    """Sizing read no price (ig_scale None); placement converts USD levels by IG's baseExchangeRate (127)."""
    _ig_refuses_at(monkeypatch, 12700.0, [{"code": "GBX", "baseExchangeRate": 127.0}])
    assert _place(100.0, 96.0, 120.0, {"setup": "READY", "ig_units": False, "ig_scale": None}) is None
    (_, text, _), = mails
    assert "Entry (order level): 12700" in text and "Price units: the scanner's x127." in text and IN_LINE not in text


@pytest.mark.xfail(strict=True, reason="P-110 wording gap (developer, 74edfa3): a factor read from IG's "
                                       "baseExchangeRate is described as estimated from IG's live price. "
                                       "Wording for this case is ig-integration's to give; flip when fixed.")
def test_the_pence_rate_is_not_called_an_estimate(monkeypatch, mails):  # noqa: F811
    _ig_refuses_at(monkeypatch, 12700.0, [{"code": "GBX", "baseExchangeRate": 127.0}])
    assert _place(100.0, 96.0, 120.0, {"setup": "READY", "ig_units": False, "ig_scale": None}) is None
    (_, text, _), = mails
    assert "not read from IG" not in text
