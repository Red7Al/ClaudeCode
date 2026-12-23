"""Test-specialist cases, 2026-12-18 (independent review of P-194, bee242c): other ways the duplicate guard's reads can
come back wrong, driven through the REAL order_bridge.main / run_bridge / _already_working / IGSession.get /
ig_shim readers. Only the HTTP call, the database and the order engine are replaced (the harness of
test_order_bridge_positions_specialist2). MET is the owner's report trigger of 2026-10-30 (test_bridge_report_triggers).

Fail CLOSED today (each must abort, place nothing, exit 1, name the cause):
  - the working_orders read answers with a malformed row (no ticker column);
  - the working_orders read fails part-way through its rows (one row read, then the connection drops);
  - the working_orders read succeeds but closing the connection fails;
  - the working_orders read raises and the pass never reaches IG (no read, no login).
Fail CLOSED since P-175 (2026-12-18; were strict-xfail findings, fixed by ig_shim.IGReadUnproven):
  - IG answers 404 to GET /positions (or /workingorders): read as "no positions" (no working orders), MET is placed;
  - IG answers 200 with a body that has no "positions" ("workingOrders") key: read as empty, MET is placed."""
import logging

import pytest

import test_order_bridge_positions_specialist2 as s2
from hvf_web import order_bridge


class _RowsDb:
    """working_orders answers with `rows` (a list, or a callable that yields); epic_lookup names nothing."""

    def __init__(self, rows, close_fails=False):
        self.rows, self.close_fails = rows, close_fails

    def run(self, sql, **k):
        if "from working_orders" in sql:
            return self.rows() if callable(self.rows) else self.rows
        if "from epic_lookup" in sql:
            return []
        raise AssertionError(sql)

    def close(self):
        if self.close_fails:
            raise ConnectionError("server closed the connection unexpectedly")


def _flat(url):
    return s2._response(url, 200, b'{"positions": []}')


def _run(monkeypatch, caplog, db, positions=_flat):
    placed, asked = s2._bridge(monkeypatch, positions)
    s2._logged_in(monkeypatch)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: db)
    with caplog.at_level(logging.ERROR):
        rc = order_bridge.main()
    return rc, placed, asked


def _spy(monkeypatch):
    """What stopped the pass: the log carries only its type (P-145); its words are on .diagnostic, for the email body."""
    seen, real = [], order_bridge._abort
    monkeypatch.setattr(order_bridge, "_abort", lambda exc, c, p: seen.append(exc) or real(exc, c, p))
    return seen


def test_the_control_a_readable_empty_table_and_flat_account_places_met(monkeypatch, caplog):
    """Without this, every abort below could be the harness failing rather than the guard refusing."""
    rc, placed, asked = _run(monkeypatch, caplog, _RowsDb([]))
    assert rc == 0 and [sig["ticker"] for sig, _ in placed] == ["MET"]
    assert asked == ["workingorders", "positions"]


def test_a_malformed_working_orders_row_refuses_the_pass(monkeypatch, caplog):
    rc, placed, asked = _run(monkeypatch, caplog, _RowsDb([()]))
    assert rc == 1 and placed == []
    assert asked == [], "the table half refused, so IG must not be asked"
    assert "ABORTED before placing any order - working orders guard: database unreadable (IndexError)" in caplog.text


def test_a_working_orders_read_that_drops_part_way_refuses_the_pass(monkeypatch, caplog):
    def partial():
        yield ("AAPL",)
        raise ConnectionError("connection reset after 1 row")
    seen = _spy(monkeypatch)
    rc, placed, _ = _run(monkeypatch, caplog, _RowsDb(partial))
    assert rc == 1 and placed == []
    assert "working orders guard: database unreadable (ConnectionError)" in caplog.text
    assert seen[0].diagnostic == "ConnectionError: connection reset after 1 row"


def test_a_failed_close_after_a_good_read_refuses_the_pass(monkeypatch, caplog):
    """Conservative on purpose: the finally's error is not swallowed, so the pass aborts and names it."""
    seen = _spy(monkeypatch)
    rc, placed, _ = _run(monkeypatch, caplog, _RowsDb([], close_fails=True))
    assert rc == 1 and placed == []
    assert "working orders guard: database unreadable (ConnectionError)" in caplog.text
    assert seen[0].diagnostic == "ConnectionError: server closed the connection unexpectedly"


# ---- FINDINGS: IG answers that are read as "nothing held" ----

def _missing_key(url):
    return s2._response(url, 200, b'{"errorCode": "error.public-api.failure"}')


def _not_found(url):
    return s2._response(url, 404, b'{"errorCode": "error.service.not-found"}')


@pytest.mark.parametrize("answer, cause", [
    (_not_found, "IGReadUnproven: GET /positions answered HTTP 404"),
    (_missing_key, "IGReadUnproven: GET /positions answered 200 without a 'positions' list")],
    ids=["404", "no_positions_key"])
def test_an_open_positions_answer_that_is_not_a_positions_list_refuses_the_pass(monkeypatch, caplog, answer, cause):
    seen = _spy(monkeypatch)
    rc, placed, asked = _run(monkeypatch, caplog, _RowsDb([]), positions=answer)
    assert asked == ["workingorders", "positions"]
    assert placed == [] and rc == 1, "IG did not say the account is flat; 'not held' is not proven"
    assert "positions guard: IG unreadable (IGReadUnproven)" in caplog.text
    assert seen[0].diagnostic.startswith(cause), seen[0].diagnostic


@pytest.mark.parametrize("status,body,cause", [
    (404, b'{"errorCode": "error.service.not-found"}', "IGReadUnproven: GET /workingorders answered HTTP 404"),
    (200, b'{"errorCode": "error.public-api.failure"}',
     "IGReadUnproven: GET /workingorders answered 200 without a 'workingOrders' list")],
    ids=["404", "no_workingOrders_key"])
def test_a_working_orders_answer_that_is_not_an_order_list_refuses_the_pass(monkeypatch, caplog, status, body, cause):
    placed, asked = s2._bridge(monkeypatch, _flat)
    s2._logged_in(monkeypatch)
    import ig_shim

    def get(url, headers=None, params=None, timeout=None):
        asked.append(url.rsplit("/", 1)[-1])
        if url.endswith("/workingorders"):
            return s2._response(url, status, body)
        return _flat(url)
    monkeypatch.setattr(ig_shim.requests, "get", get)
    seen = _spy(monkeypatch)
    with caplog.at_level(logging.ERROR):
        rc = order_bridge.main()
    assert asked == ["workingorders"], "the pass aborts at the working-orders read, before /positions"
    assert placed == [] and rc == 1, "IG did not say it holds no working order; 'not there' is not proven"
    assert "working orders guard: IG unreadable (IGReadUnproven)" in caplog.text
    assert seen[0].diagnostic.startswith(cause), seen[0].diagnostic
