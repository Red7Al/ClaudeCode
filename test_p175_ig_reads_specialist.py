"""Test-specialist cases for P-175 (2026-12-18, Opus review of 4dc322f). The IG list reads prove "none" or raise
IGReadUnproven; these pin the edges the developer's tests leave open and the CALLERS' outcome on an unproven read:
  - reader edges: a 404 whose body is not JSON, an HTTPError with no response, IGLoginBlocked whose block status is 404,
    other 4xx, a 200 whose body is a non-empty JSON list;
  - the order-check path through the REAL get_working_orders: a /workingorders 404 is UNKNOWN, never "safe to retry";
  - every scheduled caller that judges or acts on the lists (working-order sweep, Closing Window auto-close and capture,
    trading-state audit, health_check -> run_session / commodity monitor): an unproven read ends loud, closes nothing,
    expires nothing, and never reads as "nothing held";
  - public-log safety with the REAL notify.alert_system_error in Actions mode: the unnamed epic reaches no log line.
Only requests.get (or the session) and the database are replaced. Epics are INVENTED."""
import contextlib
import json
import logging

import pytest
import requests

import ig_shim
import test_order_bridge_positions_specialist2 as s2

pytestmark = pytest.mark.usefixtures("order_bindings")

READERS = [("get_open_positions", "/positions", "positions"),
           ("get_working_orders", "/workingorders", "workingOrders")]


def _answer(monkeypatch, answers):
    """Real IGSession.get; `answers` maps a path suffix to (status, body bytes). Every acting_session is this session."""
    s2._logged_in(monkeypatch)
    monkeypatch.setattr(ig_shim, "session_for", lambda login=None: ig_shim.session)
    asked = []

    def get(url, headers=None, params=None, timeout=None):
        path = "/" + url.rsplit("/", 1)[-1]
        asked.append(path)
        status, body = answers[path]
        return s2._response(url, status, body if isinstance(body, bytes) else json.dumps(body).encode())
    monkeypatch.setattr(ig_shim.requests, "get", get)
    return asked


FLAT = {"/positions": (200, {"positions": []}), "/workingorders": (200, {"workingOrders": []})}
NF = (404, {"errorCode": "error.service.not-found"})


# ---- reader edges ----

@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_404_whose_body_is_not_json_is_unproven_with_no_error_code(monkeypatch, fn, path, key):
    _answer(monkeypatch, {path: (404, b"<html>Not Found</html>")})
    with pytest.raises(ig_shim.IGReadUnproven) as ei:
        getattr(ig_shim, fn)()
    assert f"GET {path} answered HTTP 404 (errorCode=None)" in str(ei.value)
    assert ei.value.response.status_code == 404


@pytest.mark.parametrize("fn, path, key", READERS)
def test_an_http_error_with_no_response_propagates_unchanged(monkeypatch, fn, path, key):
    err = requests.HTTPError("connection reset before a response")

    class Sess:
        def get(self, p, version=None):
            raise err
    monkeypatch.setattr(ig_shim, "session", Sess())
    with pytest.raises(requests.HTTPError) as ei:
        getattr(ig_shim, fn)()
    assert ei.value is err and not isinstance(ei.value, ig_shim.IGReadUnproven)


@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_paused_login_whose_recorded_status_is_404_is_still_the_block(monkeypatch, fn, path, key):
    """IGLoginBlocked carries IG's last refusal status; a 404 there must not turn the pause into IGReadUnproven."""
    s2._logged_in(monkeypatch)
    block = {"status": 404, "reason": "blocked", "since": "t"}

    def refuse(self, *a, **k):
        raise ig_shim.IGLoginBlocked(block)
    monkeypatch.setattr(ig_shim.IGSession, "get", refuse)
    with pytest.raises(ig_shim.IGLoginBlocked) as ei:
        getattr(ig_shim, fn)()
    assert ei.value.response.status_code == 404 and not isinstance(ei.value, ig_shim.IGReadUnproven)


@pytest.mark.parametrize("status", [400, 401, 403, 500])
@pytest.mark.parametrize("fn, path, key", READERS)
def test_other_refusals_stay_plain_http_errors(monkeypatch, fn, path, key, status):
    _answer(monkeypatch, {path: (status, {"errorCode": "x"})})
    with pytest.raises(requests.HTTPError) as ei:
        getattr(ig_shim, fn)()
    assert not isinstance(ei.value, ig_shim.IGReadUnproven) and ei.value.response.status_code == status


@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_200_whose_body_is_a_non_empty_list_is_unproven(monkeypatch, fn, path, key):
    _answer(monkeypatch, {path: (200, [{key: []}])})
    with pytest.raises(ig_shim.IGReadUnproven, match=r"keys: not a JSON object: list"):
        getattr(ig_shim, fn)()


# ---- the order-check path through the real get_working_orders ----

def test_check_ig_for_order_is_unknown_on_a_working_orders_404_and_positions_are_not_asked(monkeypatch):
    asked = _answer(monkeypatch, {**FLAT, "/workingorders": NF})
    state, cause = ig_shim.check_ig_for_order("XX.D.INVENTED.IP", "BUY", 100.0, 1.0)
    assert state == "UNKNOWN" and cause.startswith("IGReadUnproven: GET /workingorders answered HTTP 404")
    assert asked == ["/workingorders"]


def test_check_ig_for_order_is_absent_only_when_both_lists_are_200_empty(monkeypatch):
    _answer(monkeypatch, FLAT)
    assert ig_shim.check_ig_for_order("XX.D.INVENTED.IP", "BUY", 100.0, 1.0) == ("ABSENT", None)


@pytest.mark.usefixtures("empty_database")
def test_an_unconfirmed_order_with_a_working_orders_404_is_unknown_never_safe_to_retry(monkeypatch):
    import test_working_order_unconfirmed as u
    real_get_working_orders = ig_shim.get_working_orders

    class Sess(u._Sess):
        def get(self, path, version=None):
            if path == "/workingorders":
                raise requests.HTTPError("404", response=s2._response(path, 404, b'{"errorCode": "x"}'))
            return super().get(path, version)
    r, alerts, rows = u._run(monkeypatch, Sess(post_exc=TimeoutError("read timed out")),
                             lambda: real_get_working_orders())
    assert r is None and rows == []
    assert alerts[0].startswith("UNKNOWN") or "UNKNOWN --" in alerts[0]
    assert "IGReadUnproven: GET /workingorders answered HTTP 404" in alerts[0]
    assert "safe to retry" not in alerts[0] and "NOT PLACED" not in alerts[0]


# ---- callers: an unproven read is loud and acts on nothing ----

@pytest.mark.parametrize("answers, failing", [({**FLAT, "/workingorders": NF}, "working"),
                                              ({**FLAT, "/positions": (200, {"errorCode": "e"})}, "positions")])
def test_the_working_order_sweep_expires_nothing_on_an_unproven_read(monkeypatch, caplog, answers, failing):
    import run_working_order_sweep as sw
    _answer(monkeypatch, answers)
    monkeypatch.setattr(sw, "open_rows", lambda owner=None: [
        (1, "DIAAAA1", "TST", "PENDING", None, None, "XX.D.INVENTED.IP", "BUY", 1.0, "u1")])

    def no_db(*a, **k):
        raise AssertionError("the sweep must not reach the database after an unproven IG read")
    monkeypatch.setattr("db_pool.get_db", no_db)
    if failing == "working":
        with caplog.at_level(logging.ERROR):
            assert sw.sweep(apply_changes=True, owner="Alex") == 1
        assert "refusing to sweep" in caplog.text
        assert "GET /workingorders answered HTTP 404" in caplog.text
    else:
        with pytest.raises(ig_shim.IGReadUnproven, match="without a 'positions' list"):
            sw.sweep(apply_changes=True, owner="Alex")


def _auto_close_world(monkeypatch, answers):
    import auto_close_failed_opens as ac
    from hvf_web import web_users
    _answer(monkeypatch, answers)
    monkeypatch.setattr(web_users, "get_settings", lambda user: {"limits": {ac.SETTING: "1"}})
    closes = []
    monkeypatch.setattr(ig_shim, "close_trade", lambda *a, **k: closes.append(a) or True)
    return ac, closes


def test_auto_close_on_a_positions_404_closes_nothing_and_exits_1(monkeypatch):
    ac, closes = _auto_close_world(monkeypatch, {"/positions": NF})
    summary = ac.run(user="Alex", apply=True)
    assert closes == [] and ac.exit_code(summary) == 1
    assert "GET /positions answered HTTP 404" in summary["error"] and "paused" not in summary


def test_the_closing_bar_capture_on_an_unproven_read_goes_red_naming_it(monkeypatch):
    import closing_bar_capture as cbc
    _answer(monkeypatch, {"/positions": (200, {})})
    summary = cbc.run(user="Alex")
    assert summary["error"].startswith("IGReadUnproven: GET /positions answered 200 without a 'positions' list")
    monkeypatch.setattr(cbc, "run", lambda **k: summary)
    assert cbc.main([]) == 1


def test_the_trading_state_audit_reports_an_unproven_read_as_a_failure(monkeypatch):
    import audit_trading_state as ats
    _answer(monkeypatch, {"/positions": NF})
    res = ats.run(user="Alex", alert=False)
    assert len(res["findings"]) == 1
    assert res["findings"][0].startswith("AUDIT FAILED before it could check anything: GET /positions answered HTTP 404")


def test_health_check_is_an_error_not_ok_with_zero_positions(monkeypatch):
    """run_session.run_monitor and run_commodity_monitor gate on this: ERROR alerts and stops, never 'flat'."""
    _answer(monkeypatch, {"/positions": NF})
    monkeypatch.setattr(ig_shim, "get_account_balance",
                        lambda: {"balance": 1, "available": 1, "currency": "GBP"})
    hc = ig_shim.health_check()
    assert hc["status"] == "ERROR" and "GET /positions answered HTTP 404" in hc["error"]


# ---- public-log safety with the real alert path ----

def test_the_unnamed_epic_reaches_no_log_line_in_actions(monkeypatch, caplog):
    """The REAL notify.alert_system_error in a GitHub Actions run with no email sender: the epic and IG's name stay in
    the (unsent, recorded) email body; no log line carries them."""
    from hvf_web import order_bridge
    from test_order_bridge import _stub_db
    import trade_email
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    for k in ("RESEND_API_KEY", "YAHOO_USER", "YAHOO_APP_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    recorded = []
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: recorded.append((a, k)) or "ref1")
    _stub_db(monkeypatch, [], [])
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions",
                        lambda: [{"market": {"epic": "ZZ.D.SECRETEPIC.IP", "instrumentName": "Secretname Plc"}}])
    with caplog.at_level(logging.DEBUG):
        assert order_bridge._already_working() == set()
    assert "not named" in caplog.text
    assert "SECRETEPIC" not in caplog.text and "Secretname" not in caplog.text
    assert recorded and any("ZZ.D.SECRETEPIC.IP" in str(k.get("body", "")) for _, k in recorded)


# ---- tickers_for_epics: the count is over distinct real epics ----

def test_the_missing_epic_count_ignores_duplicates_and_blanks(monkeypatch, caplog):
    class Db:
        def run(self, sql, **k):
            return [("VOD.L", "EPIC1")]

        def close(self):
            pass
    monkeypatch.setattr("db_pool.get_db", lambda: Db())
    with caplog.at_level(logging.WARNING):
        ig_shim.tickers_for_epics(["EPIC1", "EPIC1", "EPIC9", "EPIC9", None, ""])
    assert "epic_lookup: 1 of 2 epic(s) asked for are not in epic_lookup" in caplog.text


def test_the_unnamed_epic_alert_uses_the_reserved_places(monkeypatch, caplog):
    """Kept reserved (test-specialist 2026-12-18): a held instrument the duplicate guard cannot skip is a possible second
    order on live money, the same class as the reserved unaccounted-trigger alert; ordinary noise must not crowd it out."""
    from hvf_web import order_bridge
    from test_order_bridge import _stub_db
    calls = []
    _stub_db(monkeypatch, [], [])
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [{"market": {"epic": "ZZ.D.INVENTED.IP"}}])
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: calls.append(k))
    order_bridge._already_working()
    assert calls == [{"reserved": True}]
