"""Test-specialist cases for f4c7d44 (2026-12-17): the open-position half of order_bridge._already_working fails CLOSED.

The author's tests stub get_open_positions to raise. These drive the REAL failing steps instead:
  - IG answers 503 through the real IGSession.get / raise_for_status / ig_shim.get_open_positions;
  - IG answers, but the epic_lookup read that names the held tickers fails (it failed open too before the fix).
They also check the refusal text carries no account id or session token (the Order Bridge log is a PUBLIC Actions log).
"""
import pytest
import requests

import account_scope
import ig_shim
from hvf_web import order_bridge

_ACCOUNT = "ZZACCT9876"
_TOKEN = "tok-SECRET-cst-5555"


def _profile(monkeypatch):
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda owner=None: ["p1"])
    monkeypatch.setattr(account_scope, "row_identities", lambda owner=None: ["Alex", "p1"])


class _Db:
    """working_orders reads fine and holds nothing; epic_lookup fails when `epic_fails`."""

    def __init__(self, epic_fails=False):
        self.epic_fails = epic_fails

    def run(self, sql, **k):
        if "from working_orders" in sql:
            return []
        if "from epic_lookup" in sql:
            if self.epic_fails:
                raise ConnectionError("pool exhausted")
            return []
        raise AssertionError(sql)

    def close(self):
        pass


def test_a_real_ig_503_on_positions_refuses_the_pass_and_leaks_no_account_data(monkeypatch):
    _profile(monkeypatch)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(), raising=False)
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    sess = ig_shim.session
    monkeypatch.setattr(sess, "ensure_authenticated", lambda: None)
    monkeypatch.setattr(sess, "_account_id", _ACCOUNT)
    monkeypatch.setattr(sess, "_token", _TOKEN)
    monkeypatch.setattr(sess, "_cst", _TOKEN)

    def fake_get(url, headers=None, params=None, timeout=None):
        assert url.endswith("/positions"), url
        r = requests.Response()
        r.status_code = 503
        r.reason = "Service Unavailable"
        r.url = url
        r._content = b'{"errorCode":"error.service.unavailable"}'
        return r

    monkeypatch.setattr(ig_shim.requests, "get", fake_get)

    with pytest.raises(order_bridge.IdentityUnresolved) as ei:
        order_bridge._already_working("Alex")
    msg = str(ei.value)
    assert "IG open positions could not be read (HTTPError: 503 Server Error" in msg, msg
    assert "refusing to place" in msg
    assert _ACCOUNT not in msg and _TOKEN not in msg, msg


def test_an_unreadable_epic_lookup_for_held_positions_refuses_the_pass(monkeypatch):
    """IG lists a position but its ticker cannot be named: 'not held' is not proven, so nothing is placed."""
    _profile(monkeypatch)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(epic_fails=True), raising=False)
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [{"market": {"epic": "KA.D.HELD.DAILY.IP"}}])

    with pytest.raises(order_bridge.IdentityUnresolved,
                       match=r"IG open positions could not be read \(ConnectionError: pool exhausted\)"):
        order_bridge._already_working("Alex")


def test_a_flat_account_still_places(monkeypatch):
    """The fail-closed change must not refuse a readable, empty account (200 with no positions)."""
    _profile(monkeypatch)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(), raising=False)
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])

    assert order_bridge._already_working("Alex") == set()
