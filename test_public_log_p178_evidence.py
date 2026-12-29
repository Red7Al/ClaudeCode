"""P-178 follow-up (architect + security, 2026-12-18): the public log lost the audit evidence of WHY an order was placed
or refused; it now goes to private places only. Placed order: working_orders.signal_summary (the real insert, whose SQL
parameters the `empty_database` fixture records). Refused order: LAST_ORDER_SKIP (the bridge's unordered-trigger email).
Also the lines Security listed (get_epic name retry, code-defaults login, quality floor, tight stop, consensus conflict),
the two print() fallbacks, and the stale-reason clear in the bridge.

Everything runs with GITHUB_ACTIONS=true. Nothing reaches IG, the database or email: IG-facing calls are replaced and the
database is the unreachable stand-in that records each statement.
"""

import logging

import pytest

import ig_shim
import trading_limits
from hvf_web import order_bridge, server
from test_bridge_report_triggers import MET_SCAN, MET_SETUP, _wire
from test_bridge_report_triggers_qa import _today
from test_epic_identity_checks import _Db, _bar, wired  # noqa: F401  (pytest fixture)
from test_trading_limits import _base_sig, _pass_the_earlier_gates

pytestmark = pytest.mark.usefixtures('live_search', "empty_database")

PROFILE = {"name": "Alex", "user_id": "u1"}


@pytest.fixture(autouse=True)
def _public_log(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(server, "_SUMMARY_DISABLED", True)


def _text(caplog):
    return "\n".join(r.getMessage() for r in caplog.records if r.name != "notify")


def _placed(monkeypatch, caplog, executed):
    """Run place_hvf_order_from_sig to a PLACED order. place_working_order (IG) is replaced by a stand-in that calls the
    real _log_working_order_to_db with the signal_summary it was given. Returns what notify.working_order_placed got."""
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
    monkeypatch.setattr(trading_limits, "user_limits",
                        lambda name: {**trading_limits.limit_defaults(), "min_rvol": 1.8})
    monkeypatch.setattr(ig_shim, "size_working_order", lambda *a, **kw: {
        "size": 1.0, "epic": "EPIC.X", "entry": 100.0, "stop": 95.0, "target": 120.0})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **kw: None)
    sent = {}

    def fake_place(**kw):
        ig_shim._log_working_order_to_db(
            "ref", "deal", kw["user_id"], kw["ticker"], "EPIC.X", kw["direction"], kw["size"], kw["entry_level"],
            kw["stop_level"], kw["limit_level"], "STOP", kw["hvf_type"], "2026-12-20", False, kw["session_name"],
            kw["signal_summary"])
        return {"level": 100.0, "stop_level": 95.0, "limit_level": 120.0, "deal_id": "deal"}
    monkeypatch.setattr(ig_shim, "place_working_order", fake_place)
    import notify
    import trade_email
    monkeypatch.setattr(notify, "working_order_placed", lambda *a, **kw: sent.update(signal=a[9]))
    monkeypatch.setattr(trade_email, "send_trade_email", lambda *a, **kw: None)
    with caplog.at_level(logging.DEBUG):
        assert ig_shim.place_hvf_order_from_sig(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
    return sent


def _inserted_signal(executed):
    rows = [k for sql, k in executed if sql.startswith("insert into working_orders")]
    assert len(rows) == 1, executed
    return rows[0]["v_signal"]


def test_a_placed_orders_limit_evidence_is_in_the_working_orders_row_not_the_log(monkeypatch, caplog, empty_database):
    sent = _placed(monkeypatch, caplog, empty_database)
    stored = _inserted_signal(empty_database)
    assert " | limits rvol=2.0/1.8 " in stored and "above_vwap=True" in stored, stored
    assert stored.startswith("HVF BULLISH TRIGGERED") and "[WEB_BRIDGE]" in stored
    for leaked in ("rvol=", "mcap=", "above_vwap"):
        assert leaked not in _text(caplog), f"{leaked!r} reached the public log"
    assert "limits" not in sent["signal"] and "rvol" not in sent["signal"], \
        "the alerts-channel message (emailed to the global list) must not carry a personal limit"


def test_the_stored_evidence_is_capped(monkeypatch, caplog, empty_database):
    monkeypatch.setattr(ig_shim, "ORDER_EVIDENCE_MAX_CHARS", 20)
    _placed(monkeypatch, caplog, empty_database)
    stored = _inserted_signal(empty_database)
    tail = stored.split(" | limits ", 1)[1]
    assert len(tail) == 20 and tail.startswith("rvol=2.0/1.8 vs=9/"), tail


def test_a_refusal_keeps_the_reason_and_the_values_privately(monkeypatch, caplog):
    _pass_the_earlier_gates(monkeypatch)
    reason = "AAPL: RVOL 2.0 is below the personal floor of 9.0"
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: reason)
    monkeypatch.setattr(trading_limits, "user_limits", lambda name: {**trading_limits.limit_defaults(), "min_rvol": 9.0})
    with caplog.at_level(logging.INFO):
        ig_shim.place_hvf_order_from_sig(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
    kept = ig_shim.order_skip_reason("AAPL")
    assert kept.startswith(reason + " [rvol=2.0/9.0 ") and "mcap=2000000000" in kept, kept
    text = _text(caplog)
    assert "values are in the unordered-trigger email" in text
    assert "on the order page and in the alert email" not in text      # the old, misleading claim
    for leaked in ("AAPL", "rvol=", "9.0"):
        assert leaked not in text


# -- Security's lines ---------------------------------------------------------------------------------------------------

def test_the_code_defaults_line_names_no_login_or_profile(monkeypatch, caplog):
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
    monkeypatch.setattr(trading_limits, "user_limits", lambda name: trading_limits.limit_defaults())
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "SecretLogin")
    monkeypatch.setattr(ig_shim, "get_epic", lambda tk: None)
    with caplog.at_level(logging.INFO):
        ig_shim.place_hvf_order_from_sig(_base_sig(), {"name": "SecretProfile", "user_id": "u1"}, "WEB_BRIDGE", 1.0)
    text = _text(caplog)
    assert "gating on CODE DEFAULTS" in text
    for leaked in ("SecretLogin", "SecretProfile"):
        assert leaked not in text, text


def test_a_hand_run_keeps_the_login_in_the_code_defaults_line(monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
    monkeypatch.setattr(trading_limits, "user_limits", lambda name: trading_limits.limit_defaults())
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "SecretLogin")
    monkeypatch.setattr(ig_shim, "get_epic", lambda tk: None)
    with caplog.at_level(logging.INFO):
        ig_shim.place_hvf_order_from_sig(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
    assert "SecretLogin" in _text(caplog)


def test_the_quality_floor_line_names_no_instrument_and_keeps_the_cause(monkeypatch, caplog):
    _pass_the_earlier_gates(monkeypatch)
    with caplog.at_level(logging.INFO):
        assert ig_shim.place_hvf_order_from_sig(_base_sig(hvf_quality=10), PROFILE, "WEB_BRIDGE", 1.0) is None
    text = _text(caplog)
    assert "quality floor" in text and "AAPL" not in text and "10" not in text, text
    assert "AAPL: HVF quality 10 not >" in ig_shim.order_skip_reason("AAPL")


def test_the_tight_stop_line_names_no_instrument_and_keeps_the_cause(monkeypatch, caplog):
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
    sig = _base_sig(hvf_tight_stop_intraday=True, hvf_stop_pct=0.098)
    with caplog.at_level(logging.INFO):
        assert ig_shim.place_hvf_order_from_sig(sig, PROFILE, "WEB_BRIDGE", 1.0) is None
    text = _text(caplog)
    assert "too tight" in text and "AAPL" not in text and "0.098" not in text, text
    assert "AAPL: HVF stop too tight" in ig_shim.order_skip_reason("AAPL")


def test_the_consensus_conflict_line_names_no_instrument_and_keeps_the_cause(monkeypatch, caplog):
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
    with caplog.at_level(logging.INFO):
        assert ig_shim.place_hvf_order_from_sig(_base_sig(direction="SELL"), PROFILE, "WEB_BRIDGE", 1.0) is None
    text = _text(caplog)
    assert "conflicts with the consensus" in text and "AAPL" not in text, text
    assert "AAPL: HVF BULLISH conflicts with consensus SELL" in ig_shim.order_skip_reason("AAPL")


def test_the_get_epic_name_retry_line_names_neither_ticker_nor_company(monkeypatch, wired, caplog):
    """A real two-search run (test_epic_identity_checks' Shift4 case): the ticker search finds nothing by name, so the
    company-name search runs and logs its line."""
    first = {"epic": "UA.D.FOURUS.DAILY.IP", "instrumentName": "Four Seasons Ltd", "expiry": "DFB",
             "instrumentType": "SHARES", "bid": 100.0, "offer": 100.2}
    db = _Db(bars=_bar(100.0))
    wired(db, [first], "Shift4 Payments, Inc.")
    monkeypatch.setattr(ig_shim, "_EPIC_VERIFIED_OVERRIDES", {})
    calls = []

    def get(path, params=None, version=None):
        calls.append((params or {}).get("searchTerm"))
        return {"markets": [first]}
    monkeypatch.setattr(ig_shim.session, "get", get)
    with caplog.at_level(logging.INFO):
        ig_shim.get_epic("FOUR")
    assert len(calls) == 2
    # only the retry line: get_epic's refusal line below it ("no candidate matches Yahoo name ...") is another, still
    # unmasked line (P-178 remaining list), so the whole log is not asserted.
    lines = [r.getMessage() for r in caplog.records if "retrying IG search by name" in r.getMessage()]
    assert len(lines) == 1, lines
    for leaked in ("FOUR", "Shift4"):
        assert leaked.lower() not in lines[0].lower(), lines[0]


def test_a_hand_run_keeps_the_name_retry_detail(monkeypatch, wired, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    first = {"epic": "UA.D.FOURUS.DAILY.IP", "instrumentName": "Four Seasons Ltd", "expiry": "DFB",
             "instrumentType": "SHARES", "bid": 100.0, "offer": 100.2}
    db = _Db(bars=_bar(100.0))
    wired(db, [first], "Shift4 Payments, Inc.")
    monkeypatch.setattr(ig_shim, "_EPIC_VERIFIED_OVERRIDES", {})
    monkeypatch.setattr(ig_shim.session, "get", lambda path, params=None, version=None: {"markets": [first]})
    with caplog.at_level(logging.INFO):
        ig_shim.get_epic("FOUR")
    assert "get_epic FOUR: no ticker-name match" in _text(caplog)


# -- the two print() fallbacks, and the bridge's stale reason -------------------------------------------------------------

def test_the_daily_report_fallback_prints_nothing_in_actions_and_says_why(monkeypatch, capsys, caplog):
    import run_daily_report as r
    _daily_report_wired(monkeypatch, r)
    with caplog.at_level(logging.INFO):
        r.main()
    assert "SECRET REPORT BODY" not in capsys.readouterr().out
    assert "not printed" in _text(caplog)


def test_the_daily_report_fallback_still_prints_on_a_hand_run(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    import run_daily_report as r
    _daily_report_wired(monkeypatch, r)
    r.main()
    assert "SECRET REPORT BODY" in capsys.readouterr().out


def _daily_report_wired(monkeypatch, r):
    class Db:
        def close(self):
            pass
    monkeypatch.setattr(r, "get_db", lambda: Db())
    for fn in ("fetch_macro_snapshot", "fetch_todays_trades", "fetch_todays_closes", "fetch_open_positions",
               "fetch_daily_pnl", "fetch_signal_log"):
        monkeypatch.setattr(r, fn, lambda *a, **kw: [])
    monkeypatch.setattr(r, "fetch_company_names", lambda *a, **kw: {})
    monkeypatch.setattr(r, "get_intraday_move_and_volume", lambda t: {})
    monkeypatch.setattr(r, "get_tomorrows_events", lambda: [])
    monkeypatch.setattr(r, "build_report", lambda *a, **kw: "SECRET REPORT BODY")
    monkeypatch.setattr(r, "SLACK_URL", "")
    monkeypatch.setattr(r, "append_batch", lambda *a, **kw: None, raising=False)
    import web_store
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **kw: None)


def test_the_uk_morning_brief_fallback_prints_nothing_in_actions(monkeypatch, capsys, caplog):
    import run_uk_morning_brief as b
    monkeypatch.setattr(b, "SLACK_URL", "")
    blocks = [{"type": "section", "text": {"text": "SECRET BRIEF BODY"}}]
    with caplog.at_level(logging.INFO):
        b.post_slack(blocks)
    assert "SECRET BRIEF BODY" not in capsys.readouterr().out
    assert "not printed" in _text(caplog)


def test_the_uk_morning_brief_fallback_still_prints_on_a_hand_run(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    import run_uk_morning_brief as b
    monkeypatch.setattr(b, "SLACK_URL", "")
    b.post_slack([{"type": "section", "text": {"text": "SECRET BRIEF BODY"}}])
    assert "SECRET BRIEF BODY" in capsys.readouterr().out


def test_a_stale_refusal_from_an_earlier_trigger_is_not_reported_for_a_later_one(monkeypatch, empty_database):
    """The bridge reads order_skip_reason after a refusal; a reason left by an earlier run on this thread for the same
    ticker must not be reported when this order returns None without recording one."""
    seen = {}
    monkeypatch.setattr(order_bridge, "_alert_unaccounted", lambda unordered, sigs: seen.update(unordered) or [])
    _wire(monkeypatch, [MET_SCAN], {"MET": [MET_SETUP]})
    _today(monkeypatch, "2026-10-26")
    ig_shim.LAST_ORDER_SKIP["MET"] = "STALE reason from an earlier order"
    monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", lambda *a, **kw: None)
    order_bridge.run_bridge()
    assert seen == {"MET": "no order placed"}
