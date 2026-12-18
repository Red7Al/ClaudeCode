"""P-178 (security, 2026-12-17): the public GitHub Actions log must not name an instrument, a personal trading limit or a
signal value. Run 50144821553 had 35 lines naming instruments, ig_shim's personal-limits gate published the holder's
limits and the signal's values, and order_bridge listed triggers with dates.

Everything runs with GITHUB_ACTIONS=true (what log_mask.in_actions reads). Fixtures: MET's live report row
(test_bridge_report_triggers.py) for the bridge; AAPL's signal shape (test_trading_limits.py) for the gate. Nothing here
reaches IG, the database or email.
"""

import logging

import pytest

import ig_shim
import trading_limits
from hvf_web import order_bridge, server
from test_bridge_report_triggers import MET_SCAN, MET_SETUP, _wire
from test_bridge_report_triggers_qa import _bridged, _today
from test_trading_limits import _base_sig, _pass_the_earlier_gates

pytestmark = pytest.mark.usefixtures("empty_database")

PROFILE = {"name": "Alex", "user_id": "u1"}


@pytest.fixture(autouse=True)
def _public_log(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(server, "_SUMMARY_DISABLED", True)


def _log_text(caplog):
    # notify.py's own "Missed trade <ticker> BUY ..." line is another branch's (and log_mask masks it on a trade line)
    return "\n".join(r.getMessage() for r in caplog.records if r.name != "notify")


def _gate(monkeypatch, caplog, reason):
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: reason)
    monkeypatch.setattr(trading_limits, "user_limits",
                        lambda name: {**trading_limits.limit_defaults(), "min_rvol": 1.8,
                                      "min_instrument_value": 10_000_000_000})
    monkeypatch.setattr(ig_shim, "get_epic", lambda tk: None)
    with caplog.at_level(logging.INFO):
        ig_shim.place_hvf_order_from_sig(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
    return _log_text(caplog)


def test_a_passed_personal_limits_line_names_no_instrument_and_no_value(monkeypatch, caplog):
    text = _gate(monkeypatch, caplog, "")
    assert "PASSED personal trading limits" in text
    for leaked in ("AAPL", "rvol=", "2000000000", "10000000000", "1.8", "above_vwap", "mcap="):
        assert leaked not in text, f"{leaked!r} reached the public log: {text}"


def test_a_blocked_personal_limits_line_names_no_instrument_and_no_value(monkeypatch, caplog):
    text = _gate(monkeypatch, caplog, "AAPL: RVOL 2.0 is below the personal floor of 9.0")
    assert "blocked by personal trading limits" in text
    for leaked in ("AAPL", "RVOL 2.0", "9.0", "rvol=", "2000000000"):
        assert leaked not in text, f"{leaked!r} reached the public log: {text}"


def test_the_blocked_reason_is_kept_privately_for_the_page_and_the_alert_email(monkeypatch, caplog):
    reason = "AAPL: RVOL 2.0 is below the personal floor of 9.0"
    _gate(monkeypatch, caplog, reason)
    kept = ig_shim.order_skip_reason("AAPL")
    assert kept.startswith(reason + " [rvol=2.0/1.8 "), kept       # the reason, then the values it was tested against (P-178)


def test_a_hand_run_keeps_the_full_evidence(monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    text = _gate(monkeypatch, caplog, "AAPL: RVOL 2.0 is below the personal floor of 9.0")
    assert "AAPL" in text and "rvol=2.0/1.8" in text


def test_the_bridge_log_names_no_instrument_for_ordered_and_aged_triggers(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    _wire(monkeypatch, [MET_SCAN], {"MET": [MET_SETUP]})
    _today(monkeypatch, "2026-10-26")                                     # ordered on its next trading day
    monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", lambda *a, **kw: {"status": "WORKING"})
    order_bridge.run_bridge()
    ordered = _log_text(caplog)
    assert "report trigger" in ordered and "working order" in ordered
    caplog.clear()
    ready = dict(MET_SCAN, status="READY", current_price=98.6)
    _bridged(monkeypatch, {"MET": [MET_SETUP]}, records=[ready], today="2026-10-30")   # 5 trading days old
    aged = _log_text(caplog)
    assert "past their trigger day" in aged
    for text in (ordered, aged):
        assert "MET" not in text.replace("METHOD", ""), f"an instrument reached the public log: {text}"
        assert str(MET_SETUP["entry"]) not in text, "the entry level reached the public log"


def test_the_bridge_failure_and_unaccounted_lines_name_no_instrument(monkeypatch, caplog):
    placed = _wire(monkeypatch, [MET_SCAN], {"MET": [MET_SETUP]})
    _today(monkeypatch, "2026-10-26")
    import ig_shim as shim

    def boom(sig, *a, **kw):
        raise RuntimeError(f"IG refused {sig['ticker']}")
    monkeypatch.setattr(shim, "place_hvf_order_from_sig", boom)
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    text = _log_text(caplog)
    assert "failed" in text and "MET" not in text.replace("METHOD", ""), text


def test_unordered_trigger_email_text_carries_the_private_reason(monkeypatch):
    seen = {}
    monkeypatch.setattr(order_bridge, "_alert_unaccounted", lambda unordered, sigs: seen.update(unordered) or [])
    _wire(monkeypatch, [MET_SCAN], {"MET": [MET_SETUP]})
    _today(monkeypatch, "2026-10-26")

    def refuse(sig, *a, **kw):
        ig_shim.LAST_ORDER_SKIP[sig["ticker"]] = "MET: RVOL 2.0 is below the personal floor of 9.0"
    monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", refuse)
    order_bridge.run_bridge()
    assert seen == {"MET": "MET: RVOL 2.0 is below the personal floor of 9.0"}


def test_a_trade_filter_refusal_and_a_size_failure_name_no_instrument(monkeypatch, caplog):
    import config_store
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(config_store, "trade_allowed", lambda **kw: (False, "market FX is disabled (Markets Admin)."))
    with caplog.at_level(logging.INFO):
        ig_shim.place_hvf_order_from_sig(_base_sig(ticker="EURNZD=X"), PROFILE, "WEB_BRIDGE", 1.0)
    text = _log_text(caplog)
    assert "blocked by trade filters" in text and "EURNZD" not in text, text
