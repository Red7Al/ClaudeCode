"""Test-specialist additions for P-178 (review of dc1cd77, rebased 542907a, 2026-12-18). The developer's file
(test_public_log_p178.py) covers the gate's blocked/passed lines and the bridge's ordered/aged/failed lines; this file
covers the other masked lines one by one, the real Actions formatter, and that the private record (order page, alert
email, LAST_SIZE_ERROR) keeps what the public line drops. Each test is aimed at a mutant in mutants/public_log_p178.py.

Every test runs with GITHUB_ACTIONS=true (what log_mask.in_actions reads), as in the Order Bridge workflow. Nothing here
reaches IG, the database or email: IG, the database and alert_system_error are replaced and their calls recorded.
"""

import io
import logging

import pytest

import ig_shim
import log_mask
import trading_limits
from hvf_web import order_bridge, server
from test_bridge_report_triggers import MET_SCAN, MET_SETUP, _wire
from test_bridge_report_triggers_qa import _today
from test_create_order import _post, wired  # noqa: F401  (pytest fixture)
from test_trading_limits import _base_sig, _pass_the_earlier_gates

pytestmark = pytest.mark.usefixtures('live_search', "empty_database")

PROFILE = {"name": "Alex", "user_id": "u1"}
_REAL_PLACE = ig_shim.place_hvf_order_from_sig
_REAL_CHECK_LIMITS = trading_limits.check_limits
_REAL_ORDERED_TRIGGERS = order_bridge._ordered_triggers
_REAL_ALERT_UNACCOUNTED = order_bridge._alert_unaccounted     # conftest replaces it with a no-op in every other module


@pytest.fixture(autouse=True)
def _public_log(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(server, "_SUMMARY_DISABLED", True)


def _text(caplog, name=None):
    return "\n".join(r.getMessage() for r in caplog.records if r.name != "notify" and (name is None or r.name == name))


def _no(word, text):
    assert word not in text, f"{word!r} reached the public log:\n{text}"


# -- ig_shim: the personal-limits gate's other lines -------------------------------------------------------------------

def test_the_code_defaults_line_names_no_instrument(monkeypatch, caplog):
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
    monkeypatch.setattr(trading_limits, "user_limits", lambda name: trading_limits.limit_defaults())
    monkeypatch.setattr(ig_shim, "get_epic", lambda tk: None)
    with caplog.at_level(logging.INFO):
        _REAL_PLACE(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
    text = _text(caplog, "ig_shim")
    assert "gating on CODE DEFAULTS" in text, text
    _no("AAPL", text)


def test_an_unavailable_evidence_line_names_no_instrument_even_in_the_error(monkeypatch, caplog):
    """A real failing step: check_limits raises with the instrument in its own words; the order is refused."""
    _pass_the_earlier_gates(monkeypatch)

    def broken(*a, **kw):
        raise RuntimeError("AAPL: metric store unreadable")
    monkeypatch.setattr(trading_limits, "check_limits", broken)
    with caplog.at_level(logging.INFO):
        assert _REAL_PLACE(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0) is None
    text = _text(caplog, "ig_shim")
    assert "personal trading-limit evidence unavailable" in text and "metric store unreadable" in text, text
    _no("AAPL", text)


def test_a_blocked_order_keeps_its_reason_on_the_order_page(wired, monkeypatch, caplog):  # noqa: F811
    """The private record: the page's error is the limit refusal with its values, while the public line drops them."""
    import config_store
    import order_metrics
    monkeypatch.setattr(config_store, "monitor_enabled", lambda session_name: True)
    monkeypatch.setattr(config_store, "trade_allowed", lambda **kw: (True, ""))
    monkeypatch.setattr(order_metrics, "live_order_metrics", lambda *a, **kw: {
        "rvol": 1.8, "volume_score": 6, "above_vwap": True, "atr_expanding": True, "mcap": 248e9})
    reason = "ARM: RVOL 1.8 is below the personal floor of 9"
    # The report's own selection (server.py, passes limits=) keeps the real rule; only the engine's call refuses.
    monkeypatch.setattr(trading_limits, "check_limits",
                        lambda *a, **kw: _REAL_CHECK_LIMITS(*a, **kw) if "limits" in kw else reason)
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda profile: "Alex")
    monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", _REAL_PLACE)
    with caplog.at_level(logging.INFO):
        r = _post({"entry": 280.5, "stop": 266.1, "target": 360.2})
    # By design (P-178 evidence follow-up): the page shows the reason AND the values it was tested against.
    assert r.get_json()["error"].startswith(reason + " [rvol=1.8/1.7 "), r.get_json()
    assert wired == []
    text = _text(caplog, "ig_shim")
    assert "blocked by personal trading limits" in text
    _no("ARM", text)
    _no("1.8", text)


# -- ig_shim: sizing and the epic search -------------------------------------------------------------------------------

def test_a_size_failure_names_no_instrument_and_keeps_the_error_privately(monkeypatch, caplog):
    def down(tk):
        raise RuntimeError(f"IG timed out searching {tk}")
    monkeypatch.setattr(ig_shim, "get_epic", down)
    with caplog.at_level(logging.INFO):
        out = ig_shim.size_working_order("ABC.L", "BUY", 100.0, 95.0, 120.0, PROFILE)
    assert out["size"] == 0.0
    text = _text(caplog, "ig_shim")
    assert "Working-order size calc failed for <instrument>: IG timed out searching <instrument>" in text, text
    _no("ABC", text)
    assert "IG timed out searching ABC.L" in (out["reason"] or ""), f"the private record keeps the error: {out}"


class _EpicDb:
    def run(self, sql, **kw):
        return []

    def close(self):
        pass


def _no_markets(monkeypatch, yahoo_name):
    monkeypatch.setattr(ig_shim, "get_db", lambda: _EpicDb())
    monkeypatch.setattr(ig_shim, "_EPIC_VERIFIED_OVERRIDES", {})
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: yahoo_name)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: None)
    asked = []
    monkeypatch.setattr(ig_shim.session, "get",
                        lambda path, params=None, version=None: asked.append(params["searchTerm"]) or {"markets": []})
    return asked


def test_the_epic_search_lines_name_neither_the_ticker_nor_its_search_term(monkeypatch, caplog):
    asked = _no_markets(monkeypatch, "Abcam Holdings plc")
    with caplog.at_level(logging.INFO):
        assert ig_shim.get_epic("ABC.L") is None
    assert asked == ["ABC"], asked
    lines = [r.getMessage() for r in caplog.records if "Epic cache miss" in r.getMessage() or "No IG market" in r.getMessage()]
    assert len(lines) == 2, lines
    for line in lines:
        _no("ABC", line)
    assert "term='<instrument>'" in lines[0] and "tried ['<instrument>']" in lines[1], lines


def test_the_evidence_search_no_market_line_names_no_search_term(monkeypatch, caplog):
    """store=False goes on to the company name; when that finds nothing too, the line lists both terms -- masked."""
    asked = _no_markets(monkeypatch, "Abcam Holdings plc")
    with caplog.at_level(logging.INFO):
        assert ig_shim.get_epic("ABC.L", store=False) is None
    assert len(asked) == 2 and asked[0] == "ABC", asked
    line = [r.getMessage() for r in caplog.records if "No IG market" in r.getMessage()]
    assert len(line) == 1, [r.getMessage() for r in caplog.records]
    _no("ABC", line[0])
    _no(asked[1], line[0])


# -- order_bridge: the trigger lines not covered by the developer's file ----------------------------------------------

def _report(monkeypatch, trig, last_bar=None, today="2026-10-26"):
    placed = _wire(monkeypatch, [MET_SCAN], {"MET": [MET_SETUP]})
    _today(monkeypatch, today)
    sig = {"ticker": "MET", "direction": "BUY", "trig_date": trig, "hvf_h3_level": MET_SETUP["entry"],
           "hvf_stop_level": MET_SETUP["stop"], "hvf_target": MET_SETUP["target"]}
    monkeypatch.setattr(server, "report_order_sigs", lambda login, snap: {"MET": sig})
    monkeypatch.setattr(server, "_summary_section", lambda name, snap=None: last_bar)
    return placed


def _bridge_text(caplog):
    return _text(caplog, "order_bridge").replace("METHOD", "")


@pytest.mark.parametrize("trig", ["2026-10-2", "2026-13-45"])
def test_an_unreadable_trigger_date_line_names_no_instrument(monkeypatch, caplog, trig):
    placed = _report(monkeypatch, trig)
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    assert placed == []
    text = _bridge_text(caplog)
    assert "unreadable trigger date" in text, text
    _no("MET", text)


def test_a_trigger_aged_by_its_bars_names_no_instrument(monkeypatch, caplog):
    placed = _report(monkeypatch, "2026-10-23", last_bar={"MET": "2026-10-26"})
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    assert placed == []
    text = _bridge_text(caplog)
    assert "past their trigger day" in text and "(bar 2026-10-26)" in text, text
    _no("MET", text)


def test_a_trigger_judged_by_weekdays_names_no_instrument(monkeypatch, caplog):
    placed = _report(monkeypatch, "2026-10-23", last_bar={})
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    assert [s["ticker"] for s, kw in placed] == ["MET"]
    text = _bridge_text(caplog)
    assert "judged by weekdays" in text and "-> order engine" in text, text
    _no("MET", text)
    _no(str(MET_SETUP["entry"]), text)


def test_an_already_ordered_trigger_line_names_no_instrument(monkeypatch, caplog):
    import datetime
    placed = _report(monkeypatch, "2026-10-23", last_bar={})

    class _Db:
        def run(self, sql, **k):
            return [["MET", "BUY", datetime.datetime(2026, 10, 24, 14, 0, tzinfo=datetime.timezone.utc), None]]

        def close(self):
            pass
    monkeypatch.setattr("db_pool.get_db", lambda: _Db())
    monkeypatch.setattr(order_bridge.account_scope, "row_identities", lambda owner=None: ["u1"])
    monkeypatch.setattr(order_bridge, "_ordered_triggers", _REAL_ORDERED_TRIGGERS)
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    assert placed == []
    text = _bridge_text(caplog)
    assert "already ordered" in text, text
    _no("MET", text)


def test_the_unaccounted_email_carries_what_the_public_line_drops(monkeypatch, caplog):
    sent = []

    class _Db:
        def run(self, sql, **k):
            return []                          # nothing recorded in missed_trade_log

        def close(self):
            pass
    monkeypatch.setattr("db_pool.get_db", lambda: _Db())
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: sent.append(a))
    caplog.set_level(logging.INFO)
    bad = _REAL_ALERT_UNACCOUNTED({"MET": "MET: RVOL 2.0 is below the personal floor of 9.0"},
                                          {"MET": {"direction": "BUY", "trig_date": "2026-10-23"}})
    assert bad == ["MET"]
    text = _bridge_text(caplog)
    assert "1 report trigger(s) with no order and no recorded reason" in text, text
    _no("MET", text)
    _no("RVOL", text)
    assert len(sent) == 1 and "MET BUY triggered 2026-10-23: MET: RVOL 2.0 is below the personal floor of 9.0" in sent[0][3]


def test_a_raised_order_keeps_its_instrument_in_the_private_email_text(monkeypatch, caplog):
    seen = {}
    _wire(monkeypatch, [MET_SCAN], {"MET": [MET_SETUP]})
    _today(monkeypatch, "2026-10-26")
    monkeypatch.setattr(order_bridge, "_alert_unaccounted", lambda unordered, sigs: seen.update(unordered) or [])

    def boom(sig, *a, **kw):
        raise RuntimeError(f"IG refused {sig['ticker']}")
    monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", boom)
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    assert seen == {"MET": "raised: IG refused MET"}
    text = _bridge_text(caplog)
    assert "failed: IG refused <instrument>" in text, text


# -- the real Actions formatter ----------------------------------------------------------------------------------------

def test_the_installed_actions_formatter_writes_no_instrument_limit_or_value(monkeypatch):
    """What a job's log FILE gets: log_mask.install() wraps Formatter.format as db_pool does in Actions (it skips under
    pytest, so it is called here and restored by monkeypatch). The masked lines still say what happened."""
    monkeypatch.setattr(logging.Formatter, "format", logging.Formatter.format)
    log_mask.install()
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s %(funcName)s %(message)s"))
    handler.setLevel(logging.INFO)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        _pass_the_earlier_gates(monkeypatch)
        monkeypatch.setattr(trading_limits, "user_limits",
                            lambda name: {**trading_limits.limit_defaults(), "min_rvol": 1.8,
                                          "min_instrument_value": 10_000_000_000})
        monkeypatch.setattr(ig_shim, "get_epic", lambda tk: None)
        monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
        _REAL_PLACE(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
        monkeypatch.setattr(trading_limits, "check_limits",
                            lambda *a, **kw: "AAPL: RVOL 2.0 is below the personal floor of 9.0")
        _REAL_PLACE(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
        monkeypatch.setattr(trading_limits, "check_limits", _REAL_CHECK_LIMITS)   # the report's own gate must pass MET
        _wire(monkeypatch, [MET_SCAN], {"MET": [MET_SETUP]})
        _today(monkeypatch, "2026-10-26")
        monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", lambda *a, **kw: {"status": "WORKING"})
        order_bridge.run_bridge()
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    out = "\n".join(line for line in buf.getvalue().splitlines() if " notify " not in line)
    for said in ("PASSED personal trading limits", "blocked by personal trading limits", "-> order engine",
                 "-> working order"):
        assert said in out, f"{said!r} missing:\n{out}"
    for leaked in ("AAPL", "MET ", "MET:", "rvol=", "RVOL 2.0", "9.0", "1.8", "2000000000", "10000000000",
                   str(MET_SETUP["entry"])):
        _no(leaked, out)


def test_a_hand_run_passed_line_keeps_its_evidence(monkeypatch, caplog):
    """The other side of the switch: off Actions (the website, a hand run) the 2026-09-04 audit line keeps the values."""
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    _pass_the_earlier_gates(monkeypatch)
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **kw: "")
    monkeypatch.setattr(trading_limits, "user_limits",
                        lambda name: {**trading_limits.limit_defaults(), "min_rvol": 1.8})
    monkeypatch.setattr(ig_shim, "get_epic", lambda tk: None)
    with caplog.at_level(logging.INFO):
        _REAL_PLACE(_base_sig(), PROFILE, "WEB_BRIDGE", 1.0)
    assert "AAPL: PASSED personal trading limits [rvol=2.0/1.8 " in _text(caplog, "ig_shim")


# -- ig_shim._refuse_on_gate: a no-market refusal quotes the instrument in its own reason (security, 2026-12-18) -------

def _no_market_refusal(monkeypatch, caplog, session="WEB_MANUAL"):
    """The REAL gate and the REAL config_store.no_market_reason: only the market lookup is stubbed (no market known)."""
    import config_store
    import notify
    mails = []
    monkeypatch.setattr(config_store, "monitor_enabled", lambda session_name: True)
    monkeypatch.setattr(config_store, "market_of_ticker", lambda tk: None)
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **kw: mails.append((a, kw)))
    ig_shim.order_skip_reason("ZZQX.L")
    with caplog.at_level(logging.INFO):
        out = ig_shim.place_hvf_order_from_sig(_base_sig(ticker="ZZQX.L", index=None), PROFILE, session, 1.0)
    return out, _text(caplog, "ig_shim"), mails


def test_a_no_market_refusal_line_names_no_instrument_even_inside_its_reason(monkeypatch, caplog):
    out, text, _ = _no_market_refusal(monkeypatch, caplog)
    assert out is None
    assert "not in any scanned market" in text, text      # the cause is still in the public line
    _no("ZZQX", text)
    # the private record (order page) keeps the instrument
    assert "ZZQX.L" in (ig_shim.order_skip_reason("ZZQX.L") or "")


def test_a_no_market_refusal_email_keeps_the_instrument(monkeypatch, caplog):
    out, text, mails = _no_market_refusal(monkeypatch, caplog, session="WEB_BRIDGE")
    assert out is None and len(mails) == 1, mails
    (tk, _dir, why, *_), _kw = mails[0]
    assert tk == "ZZQX.L" and "ZZQX.L" in why       # the account holder's email names it
    _no("ZZQX", text)


def test_a_hand_run_no_market_line_keeps_the_instrument(monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    _, text, _ = _no_market_refusal(monkeypatch, caplog)
    assert "ZZQX.L: market of ZZQX.L unknown" in text, text
