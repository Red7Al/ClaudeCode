"""P-175 (2026-12-18): the IG list reads prove "none" or they raise. GET /positions and GET /workingorders were read as
an empty list on an HTTP 404 and on a 200 whose body had no list, so the duplicate-order guard could place a second
order (owner 2026-11-14: check it is not there first). Reader cases go through the REAL IGSession.get with only
requests.get stubbed (the harness of test_order_bridge_positions_specialist2); the bridge cases drive the real
_already_working. IG's 200-with-empty-list for a flat account (the only proof of "none") is the control."""
import json
import logging

import pytest
import requests

import ig_shim
import test_order_bridge_positions_specialist2 as s2
from hvf_web import order_bridge

pytestmark = pytest.mark.usefixtures("order_bindings")

READERS = [("get_open_positions", "/positions", "positions"),
           ("get_working_orders", "/workingorders", "workingOrders")]


def _answer(monkeypatch, status, body):
    s2._logged_in(monkeypatch)
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    monkeypatch.setattr(ig_shim.requests, "get", lambda url, headers=None, params=None, timeout=None:
                        s2._response(url, status, raw))


@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_200_with_an_empty_list_is_a_flat_account(monkeypatch, fn, path, key):
    _answer(monkeypatch, 200, {key: []})
    assert getattr(ig_shim, fn)() == []


@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_200_list_is_returned(monkeypatch, fn, path, key):
    _answer(monkeypatch, 200, {key: [{"x": 1}]})
    assert getattr(ig_shim, fn)() == [{"x": 1}]


@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_404_raises_unproven_keeping_the_response(monkeypatch, fn, path, key):
    _answer(monkeypatch, 404, {"errorCode": "error.service.not-found"})
    with pytest.raises(ig_shim.IGReadUnproven) as ei:
        getattr(ig_shim, fn)()
    assert isinstance(ei.value, requests.HTTPError) and ei.value.response.status_code == 404
    assert f"GET {path} answered HTTP 404 (errorCode=error.service.not-found)" in str(ei.value)
    assert '"none" is not proven' in str(ei.value)


@pytest.mark.parametrize("body, keys", [({}, "[]"), ({"errorCode": "e"}, "['errorCode']"),
                                        (None, "not a JSON object: NoneType"),
                                        ({"POSITIONS": 1}, "['POSITIONS']"),
                                        ([], "not a JSON object: list")])
@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_200_without_the_list_raises_naming_the_key(monkeypatch, fn, path, key, body, keys):
    _answer(monkeypatch, 200, body)
    with pytest.raises(ig_shim.IGReadUnproven) as ei:
        getattr(ig_shim, fn)()
    assert f"GET {path} answered 200 without a '{key}' list (keys: {keys})" in str(ei.value)


@pytest.mark.parametrize("value", [None, {}, "x", 0])
@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_200_whose_value_is_not_a_list_raises(monkeypatch, fn, path, key, value):
    _answer(monkeypatch, 200, {key: value})
    with pytest.raises(ig_shim.IGReadUnproven, match=f"without a '{key}' list"):
        getattr(ig_shim, fn)()


@pytest.mark.parametrize("fn, path, key", READERS)
def test_other_errors_are_unchanged_plain_http_errors(monkeypatch, fn, path, key):
    _answer(monkeypatch, 503, {"errorCode": "error.service.unavailable"})
    with pytest.raises(requests.HTTPError) as ei:
        getattr(ig_shim, fn)()
    assert not isinstance(ei.value, ig_shim.IGReadUnproven) and ei.value.response.status_code == 503


@pytest.mark.parametrize("fn, path, key", READERS)
def test_a_paused_login_still_raises_the_block_not_unproven(monkeypatch, fn, path, key):
    s2._logged_in(monkeypatch)
    block = {"status": 403, "reason": "blocked", "since": "t"}

    def refuse(self, *a, **k):
        raise ig_shim.IGLoginBlocked(block)
    monkeypatch.setattr(ig_shim.IGSession, "get", refuse)
    with pytest.raises(ig_shim.IGLoginBlocked) as ei:
        getattr(ig_shim, fn)()
    assert not isinstance(ei.value, ig_shim.IGReadUnproven)


# ---- the order-check path: an unproven positions list is UNKNOWN, never "safe to retry" ----

def _positions_404(monkeypatch):
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    _answer(monkeypatch, 404, {"errorCode": "error.service.not-found"})


def test_check_ig_for_order_is_unknown_when_positions_answer_404(monkeypatch):
    _positions_404(monkeypatch)
    state, cause = ig_shim.check_ig_for_order("EP.D.X.DAILY.IP", "BUY", 100.0, 1.0)
    assert state == "UNKNOWN"
    assert cause.startswith("IGReadUnproven: GET /positions answered HTTP 404")


@pytest.mark.usefixtures("empty_database")
def test_an_unconfirmed_order_email_says_unknown_not_safe_to_retry(monkeypatch):
    """The real get_open_positions over a session whose /positions answers 404 (working orders read flat)."""
    import test_working_order_unconfirmed as u

    class Sess(u._Sess):
        def get(self, path, version=None):
            if path == "/positions":
                raise requests.HTTPError("404", response=s2._response("/positions", 404, b'{"errorCode": "x"}'))
            return super().get(path, version)
    r, alerts, rows = u._run(monkeypatch, Sess(post_exc=TimeoutError("read timed out")), [])
    assert r is None
    assert "UNKNOWN" in alerts[0] and "IGReadUnproven: GET /positions answered HTTP 404" in alerts[0]
    assert "safe to retry" not in alerts[0] and "NOT PLACED" not in alerts[0]


# ---- item C: a position or working order epic_lookup cannot name ----

def _held(monkeypatch, caplog, positions=(), orders=(), epic_rows=()):
    emails = []
    from test_order_bridge import _stub_db
    _stub_db(monkeypatch, [("PENDING.L",)], list(epic_rows))
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: list(positions))
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: list(orders))
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: emails.append((a, k)))
    with caplog.at_level(logging.INFO):
        skip = order_bridge._already_working()
    return skip, emails


def test_an_unnamed_position_is_emailed_with_counts_only_in_the_log(monkeypatch, caplog):
    skip, emails = _held(monkeypatch, caplog, positions=[
        {"market": {"epic": "XX.D.NOPE.IP", "instrumentName": "Nope Plc"}}])
    assert skip == {"PENDING.L"}, "the pass goes on: the working-order half still applies"
    assert len(emails) == 1
    (session, component, summary, detail), _ = emails[0]
    assert (session, component) == ("WEB_BRIDGE", "Duplicate guard")
    assert "1 of 1" in summary and "not named" in summary
    assert "XX.D.NOPE.IP" in detail and "Nope Plc" in detail
    line = next(r.getMessage() for r in caplog.records if "not named" in r.getMessage())
    assert line == "bridge: IG listed 1 open position(s), 0 named through epic_lookup; 1 not named (details emailed)"
    assert "XX.D.NOPE" not in caplog.text and "Nope" not in caplog.text


def test_a_position_with_no_market_key_is_counted_unnamed(monkeypatch, caplog):
    skip, emails = _held(monkeypatch, caplog, positions=[{"position": {"dealId": "D1"}}])
    assert len(emails) == 1 and "1 of 1" in emails[0][0][2]
    assert "bridge: IG listed 1 open position(s), 0 named through epic_lookup; 1 not named" in caplog.text
    assert "D1" not in caplog.text


def test_a_named_and_an_unnamed_position_count_one_of_two(monkeypatch, caplog):
    skip, emails = _held(monkeypatch, caplog, epic_rows=[("HELD.L", "KA.D.HELD.IP")], positions=[
        {"market": {"epic": "KA.D.HELD.IP"}}, {"market": {"epic": "XX.D.NOPE.IP"}}])
    assert skip == {"PENDING.L", "HELD.L"} and len(emails) == 1 and "1 of 2" in emails[0][0][2]
    assert "IG listed 2 open position(s), 1 named through epic_lookup; 1 not named" in caplog.text


def test_an_unnamed_working_order_is_emailed_too(monkeypatch, caplog):
    skip, emails = _held(monkeypatch, caplog, orders=[
        {"workingOrderData": {"epic": "XX.D.NOPE.IP"}, "marketData": {"instrumentName": "Nope Plc"}}])
    assert len(emails) == 1 and "working order" in emails[0][0][2] and "Nope Plc" in emails[0][0][3]
    assert "bridge: IG listed 1 working order(s), 0 named through epic_lookup; 1 not named (details emailed)" in caplog.text


def test_everything_named_sends_nothing(monkeypatch, caplog):
    skip, emails = _held(monkeypatch, caplog, epic_rows=[("HELD.L", "KA.D.HELD.IP")],
                         positions=[{"market": {"epic": "KA.D.HELD.IP"}}])
    assert emails == [] and "not named" not in caplog.text


def test_a_failing_alert_does_not_abort_the_pass_and_says_why(monkeypatch, caplog):
    from test_order_bridge import _stub_db
    _stub_db(monkeypatch, [], [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [{"market": {"epic": "XX.D.NOPE.IP"}}])

    def boom(*a, **k):
        raise OSError("smtp down")
    monkeypatch.setattr("notify.alert_system_error", boom)
    with caplog.at_level(logging.WARNING):
        assert order_bridge._already_working() == set()
    assert "unnamed-open position email failed (OSError: smtp down)" in caplog.text


# ---- item D: no result set is not "no rows" ----

def test_a_working_orders_read_with_no_result_set_aborts_the_pass(monkeypatch, caplog):
    import test_order_bridge_positions_specialist3 as s3
    from hvf_web import order_bridge
    seen, abort = [], order_bridge._abort
    monkeypatch.setattr(order_bridge, "_abort", lambda exc, c, p: seen.append(exc) or abort(exc, c, p))
    rc, placed, asked = s3._run(monkeypatch, caplog, s3._RowsDb(None))
    assert rc == 1 and placed == [] and asked == []
    exc, = seen
    assert "working_orders lookup failed; refusing to place this pass [RuntimeError]" == str(exc)
    # P-202 P3: the refusal is stated once, not wrapped inside itself
    assert exc.diagnostic == "RuntimeError: working_orders read returned no result set"
