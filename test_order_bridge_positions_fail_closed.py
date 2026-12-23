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
    assert "IG open positions could not be read" in msg and msg.endswith("[HTTPError]"), msg
    assert "refusing to place" in msg and "503 Server Error" in ei.value.diagnostic, ei.value.diagnostic
    for text in (msg, ei.value.diagnostic):
        assert _ACCOUNT not in text and _TOKEN not in text, text


def test_an_unreadable_epic_lookup_for_held_positions_refuses_the_pass(monkeypatch):
    """IG lists a position but its ticker cannot be named: 'not held' is not proven, so nothing is placed."""
    _profile(monkeypatch)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(epic_fails=True), raising=False)
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [{"market": {"epic": "KA.D.HELD.DAILY.IP"}}])

    with pytest.raises(order_bridge.IdentityUnresolved,
                       match=r"IG open positions could not be read;.*\[ConnectionError\]"):
        order_bridge._already_working("Alex")


def test_a_flat_account_still_places(monkeypatch):
    """The fail-closed change must not refuse a readable, empty account (200 with no positions)."""
    _profile(monkeypatch)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db(), raising=False)
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])

    assert order_bridge._already_working("Alex") == set()


def test_an_unreadable_working_orders_table_refuses_the_pass_places_nothing_and_never_calls_ig(monkeypatch, caplog):
    """P-194: the real run_bridge over the real MET report trigger with the real duplicate guard. The step that fails is
    the working_orders read (the database raises). The pass must REFUSE on its own account -- nothing placed, the pass
    aborted with the cause named, exit 1, and no IG call at all -- so the mutant `table_fail_open` dies by this
    assertion and not by conftest's 'reached the outside world' teardown guard."""
    import test_bridge_report_triggers as trg
    real_working = order_bridge._already_working
    placed = trg._wire(monkeypatch, [trg.MET_SCAN], {"MET": [trg.MET_SETUP]})
    monkeypatch.setattr(order_bridge, "_already_working", real_working)
    _profile(monkeypatch)
    ig_calls = []
    for name in ("get_working_orders", "get_open_positions"):
        monkeypatch.setattr(ig_shim, name, lambda *a, _n=name, **k: ig_calls.append(_n) or [])
    for verb in ("get", "post", "put", "delete", "request"):
        monkeypatch.setattr(ig_shim.requests, verb, lambda *a, _v=verb, **k: ig_calls.append("requests." + _v))

    class _DeadDb:
        def run(self, sql, **k):
            assert "from working_orders" in sql, sql
            raise ConnectionError("pool exhausted")

        def close(self):
            pass

    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _DeadDb())

    summary = order_bridge.run_bridge()

    assert placed == [], "an order went to the engine although the working_orders table was never read"
    assert summary.get("placed") == 0 and summary.get("attempted") == 0, summary
    assert summary.get("aborted") == "working orders guard: database unreadable (ConnectionError)", summary
    assert "ABORTED before placing any order - working orders guard: database unreadable (ConnectionError)" in caplog.text
    assert "pool exhausted" not in caplog.text, "an error's words reached the public log"
    assert ig_calls == [], f"the refused pass still talked to IG: {ig_calls}"
    assert order_bridge.main() == 1
