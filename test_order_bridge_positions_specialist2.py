"""Test-specialist cases, 2026-12-17 (second review, for the SHIP record of P-162 and P-127 on the order path).

End-to-end journeys through the REAL order_bridge.main / run_bridge / _already_working / ig_shim readers; only the HTTP
call, the database and the order engine are replaced:
  - IG answers the working-orders read but 503s (or times out on) the open-positions read: nothing is placed, exit 1;
  - IG lists an open position on the trigger's instrument: that trigger is not ordered, and the pass is not an abort;
  - a flat, readable account still gets its order (the control for the two above);
  - IG's block page (P-127) refuses the Order Bridge's login: nothing is placed, exit 1, every job is NOT paused, and a
    second pass in the same process sends no second login;
  - IG logins are paused: nothing is placed, exit 1, no login is sent.
MET is the owner's report trigger of 2026-10-30 (test_bridge_report_triggers); the epic below is INVENTED."""
import logging

import pytest
import requests

import account_scope
import ig_shim
import test_bridge_report_triggers as trg
from hvf_web import order_bridge
from test_ig_deny_page import PAGE, SINGLE, _Answer
from test_ig_login_pause import T0, ig  # noqa: F401

_REAL_ALREADY_WORKING = order_bridge._already_working
MET_EPIC = "UA.D.METUS.DAILY.IP"


class _Db:
    """working_orders holds nothing; epic_lookup names MET for MET_EPIC."""

    def run(self, sql, **k):
        if "from working_orders" in sql:
            return []
        if "from epic_lookup" in sql:
            return [("MET", e) for e in k["e"] if e == MET_EPIC]
        raise AssertionError(sql)

    def close(self):
        pass


def _response(url, status, body):
    r = requests.Response()
    r.status_code, r.url, r._content = status, url, body
    r.reason = {200: "OK", 503: "Service Unavailable"}.get(status, "")
    return r


def _bridge(monkeypatch, positions):
    """The real pass over MET with the real duplicate guard. `positions(url)` answers GET /positions."""
    placed = trg._wire(monkeypatch, [trg.MET_SCAN], {"MET": [trg.MET_SETUP]})
    monkeypatch.setattr(order_bridge, "_already_working", _REAL_ALREADY_WORKING)
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda owner=None: ["u1"])
    monkeypatch.setattr(account_scope, "row_identities", lambda owner=None: ["Alex", "u1"])
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db())
    asked = []

    def get(url, headers=None, params=None, timeout=None):
        asked.append(url.rsplit("/", 1)[-1])
        if url.endswith("/workingorders"):
            return _response(url, 200, b'{"workingOrders": []}')
        assert url.endswith("/positions"), url
        return positions(url)

    monkeypatch.setattr(ig_shim.requests, "get", get)
    return placed, asked


def _logged_in(monkeypatch):
    s = ig_shim.IGSession(api_key="k", username="u", password="p", account_id="ACC")
    monkeypatch.setattr(s, "ensure_authenticated", lambda: None)
    monkeypatch.setattr(ig_shim, "session", s)


def test_a_flat_readable_account_gets_its_order(monkeypatch):
    """The control: with both IG reads answered and nothing held, MET reaches the order engine and the run is green."""
    placed, asked = _bridge(monkeypatch, lambda url: _response(url, 200, b'{"positions": []}'))
    _logged_in(monkeypatch)
    assert order_bridge.main() == 0
    assert [sig["ticker"] for sig, _ in placed] == ["MET"]
    assert asked == ["workingorders", "positions"], "both halves must be read at IG before anything is placed"


def test_a_real_503_on_positions_after_a_good_working_orders_read_places_nothing_and_exits_1(monkeypatch, caplog):
    placed, asked = _bridge(monkeypatch, lambda url: _response(url, 503, b'{"errorCode":"error.service.unavailable"}'))
    _logged_in(monkeypatch)
    with caplog.at_level(logging.ERROR):
        assert order_bridge.main() == 1
    assert placed == [], "an order went to the engine although the open positions were never read"
    assert asked == ["workingorders", "positions"]
    assert "ABORTED before placing any order - IG open positions could not be read (HTTPError: 503" in caplog.text


def test_a_timeout_on_positions_places_nothing_and_names_the_timeout(monkeypatch, caplog):
    def timed_out(url):
        raise requests.ReadTimeout("HTTPSConnectionPool(host='api.ig.com'): Read timed out. (read timeout=15)")
    placed, _ = _bridge(monkeypatch, timed_out)
    _logged_in(monkeypatch)
    with caplog.at_level(logging.ERROR):
        assert order_bridge.main() == 1
    assert placed == []
    assert "IG open positions could not be read (ReadTimeout: " in caplog.text


def test_a_position_ig_already_holds_is_not_ordered_again_and_the_pass_is_not_an_abort(monkeypatch):
    body = ('{"positions": [{"market": {"epic": "%s"}, "position": {"dealId": "D1"}}]}' % MET_EPIC).encode()
    placed, _ = _bridge(monkeypatch, lambda url: _response(url, 200, body))
    _logged_in(monkeypatch)
    assert order_bridge.main() == 0
    assert placed == [], "MET is already held at IG: a second order doubles the risk"


def test_igs_block_page_on_the_bridge_login_places_nothing_exits_1_and_pauses_no_other_job(ig, monkeypatch, caplog):
    """P-127 on the order path: the refused runner's pass is lost (red run); other jobs are not paused; the same
    process does not log in a second time."""
    placed, asked = _bridge(monkeypatch, lambda url: _response(url, 200, b'{"positions": []}'))
    monkeypatch.setenv("GITHUB_RUN_ID", "501")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("GITHUB_JOB", "bridge")
    monkeypatch.setattr(ig_shim.requests, "post", lambda url, **k: ig["posts"].append(ig["now"]) or _Answer(403, PAGE))
    ig_shim._LOCAL_BLOCKS.clear()
    monkeypatch.setattr(ig_shim, "session", ig_shim.IGSession(api_key="k", username="u", password="p", account_id="ACC"))

    with caplog.at_level(logging.ERROR):
        assert order_bridge.main() == 1
    assert placed == [] and asked == [], "nothing may be asked of IG, or placed, on a login IG refused"
    assert "ABORTED before placing any order - IG working orders could not be read (HTTPError: 403" in caplog.text
    assert "ig_login_pause:ACC" not in ig["store"], "one block page must not pause every job"
    assert [e["subject"] for e in ig["emails"]] == [SINGLE]

    ig["now"] = T0 + 60
    monkeypatch.setattr(ig_shim.requests, "post",
                        lambda url, **k: ig["posts"].append(ig["now"]) or _Answer(200, "{}"))   # IG would accept now
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        assert order_bridge.main() == 1
    assert placed == [] and len(ig["posts"]) == 1, "the refused runner must send no other login"
    assert "IG working orders could not be read (IGRunnerDenied: IG's block page refused this runner's login" in caplog.text


def test_paused_ig_logins_place_nothing_exit_1_and_send_no_login(ig, monkeypatch, caplog):
    placed, asked = _bridge(monkeypatch, lambda url: _response(url, 200, b'{"positions": []}'))
    ig_shim._LOCAL_BLOCKS.clear()
    first = ig_shim.IGSession(api_key="k", username="u", password="p", account_id="ACC")
    with pytest.raises(requests.HTTPError):
        first.authenticate()                                           # 401 invalid-details: every job is paused
    ig_shim._LOCAL_BLOCKS.clear()
    monkeypatch.setattr(ig_shim, "session", ig_shim.IGSession(api_key="k", username="u", password="p", account_id="ACC"))
    ig["now"] = T0 + 600

    with caplog.at_level(logging.ERROR):
        assert order_bridge.main() == 1
    assert placed == [] and asked == [] and len(ig["posts"]) == 1
    assert "IG working orders could not be read (IGLoginBlocked: " in caplog.text


def test_no_trading_profile_refuses_even_when_every_source_reads_clean(monkeypatch):
    """Kills no_profile_places (2026-09-13 guard): test_order_bridge_identity_guard's case passes without the profile
    check, because another half happens to raise there. Here the table, IG's working orders and IG's positions all
    read and are empty, so only the profile check can refuse."""
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda owner=None: [])
    monkeypatch.setattr(account_scope, "row_identities", lambda owner=None: ["Nobody"])
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db())
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    with pytest.raises(order_bridge.IdentityUnresolved, match="no trading profile bound for owner='Nobody'"):
        order_bridge._already_working("Nobody")
