"""Regression coverage for the bridge's guarded Let Winners Run hand-off."""

import pytest


@pytest.mark.usefixtures("empty_database")
def test_bridge_runs_guarded_stop_management_when_no_new_candidates(monkeypatch):
    """Existing positions still need a review even on a pass with no new signal candidates."""
    from hvf_web import order_bridge
    import ig_shim

    monkeypatch.setattr(order_bridge, "_candidates", lambda login=None: [])
    monkeypatch.setattr("run_session.get_user_profile", lambda: {"name": "Owner", "user_id": "u1"})
    monkeypatch.setattr(ig_shim, "run_let_winners_run", lambda: {"disabled": True, "checked": 0})

    summary = order_bridge.run_bridge()

    assert summary["candidates"] == 0
    assert summary["let_winners_run"] == {"disabled": True, "checked": 0}


# ======================================================================================================
# The duplicate guard must cover OPEN POSITIONS, not just working orders (2026-09-04).
#
# THE BUG THIS PREVENTS. _already_working() read working_orders in PENDING/WATCHING only. Nothing had
# reconciled that table since the session monitors were switched off, so filled orders sat there as
# PENDING for ever -- and those stale rows were the only thing keeping the bridge off instruments the
# account already held. Clearing 89 phantom rows removed 12 covering live holdings and exposed it:
# measured that day, none of the 14 open positions appeared on the skip-list.
# ======================================================================================================

def _stub_db(monkeypatch, wo_rows, epic_rows):
    class _Db:
        def run(self, sql, **k):
            if "from working_orders" in sql:
                return wo_rows
            if "from epic_lookup" in sql:
                return epic_rows
            raise AssertionError(sql)

        def close(self):
            pass

    monkeypatch.setattr("db_pool.get_db", lambda: _Db(), raising=False)
    import ig_shim
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])   # IG's own list; tests may not contact IG


def test_an_instrument_already_held_is_not_ordered_again(monkeypatch):
    from hvf_web import order_bridge
    import ig_shim

    _stub_db(monkeypatch, [("PENDING.L",)], [("HELD.L", "KA.D.HELD.DAILY.IP")])
    monkeypatch.setattr(ig_shim, "get_open_positions",
                        lambda: [{"market": {"epic": "KA.D.HELD.DAILY.IP"}}])

    skip = order_bridge._already_working()

    assert "HELD.L" in skip, "an open position is a stronger reason not to re-order than a pending one"
    assert "PENDING.L" in skip, "the working-order half must still apply"


def test_unreadable_ig_open_positions_refuse_the_pass_naming_the_cause(monkeypatch):
    """2026-12-17: this half failed open, so a second order could be placed on a position already held."""
    from hvf_web import order_bridge
    import ig_shim

    _stub_db(monkeypatch, [("PENDING.L",)], [])
    monkeypatch.setattr(ig_shim, "get_open_positions",
                        lambda: (_ for _ in ()).throw(RuntimeError("IG unavailable")))

    with pytest.raises(order_bridge.IdentityUnresolved) as ei:
        order_bridge._already_working()
    assert "IG open positions could not be read" in str(ei.value) and str(ei.value).endswith("[RuntimeError]")
    assert ei.value.diagnostic == "RuntimeError: IG unavailable"
    assert "refusing to place" in str(ei.value)


def test_a_position_whose_epic_is_unknown_is_not_silently_dropped_from_the_db_half(monkeypatch, caplog):
    """An epic missing from epic_lookup cannot be resolved to a ticker, so it cannot be skipped -- it must not take the
    working-order half down with it, and (P-175 item C) it is no longer silent: one email, counts only in the log."""
    import logging
    from hvf_web import order_bridge
    import ig_shim

    _stub_db(monkeypatch, [("PENDING.L",)], [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [{"market": {"epic": "XX.D.NOPE.IP"}}])
    alerts = []
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: alerts.append(a))

    with caplog.at_level(logging.INFO):
        assert order_bridge._already_working() == {"PENDING.L"}
    assert len(alerts) == 1 and "1 of 1" in alerts[0][2] and "not named" in alerts[0][2]
    assert "XX.D.NOPE.IP" in alerts[0][3]
    assert "IG listed 1 open position(s), 0 named through epic_lookup; 1 not named (details emailed)" in caplog.text
    assert "XX.D.NOPE.IP" not in caplog.text


# ---- 2026-11-14: the bridge asks IG itself for working orders before placing (an order IG holds that our table never recorded) ----
def test_an_order_ig_holds_that_our_table_does_not_show_is_not_ordered_again(monkeypatch):
    from hvf_web import order_bridge
    import ig_shim

    _stub_db(monkeypatch, [], [("UNRECORDED.L", "KA.D.UNREC.DAILY.IP")])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, "get_working_orders",
                        lambda: [{"workingOrderData": {"epic": "KA.D.UNREC.DAILY.IP", "dealId": "D1"}}])

    assert "UNRECORDED.L" in order_bridge._already_working()


def test_unreadable_ig_working_orders_refuse_the_pass_naming_the_cause(monkeypatch):
    """Fails CLOSED: unlike the open-positions half, 'IG holds no order' is not proven when IG cannot be read."""
    import pytest
    from hvf_web import order_bridge
    import ig_shim

    _stub_db(monkeypatch, [], [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: (_ for _ in ()).throw(ConnectionError("IG 403")))

    with pytest.raises(order_bridge.IdentityUnresolved) as ei:
        order_bridge._already_working()
    assert str(ei.value).endswith("[ConnectionError]") and "refusing to place" in str(ei.value)
    assert ei.value.diagnostic == "ConnectionError: IG 403"


# ---- 2026-11-29: an epic held by several tickers skips ALL of them (rows as read from epic_lookup, ctid order) ----
_SHARED_ROWS = [("USDCAD", "CS.D.USDCAD.TODAY.IP"), ("LDO", "CS.D.USDCAD.TODAY.IP")]


@pytest.mark.parametrize("getter, item", [
    ("get_open_positions", {"market": {"epic": "CS.D.USDCAD.TODAY.IP"}}),
    ("get_working_orders", {"workingOrderData": {"epic": "CS.D.USDCAD.TODAY.IP"}}),
])
def test_every_ticker_on_a_shared_epic_is_skipped(monkeypatch, caplog, getter, item):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # what a run outside Actions logs; Actions hides names (P-308)
    from hvf_web import order_bridge
    import ig_shim

    _stub_db(monkeypatch, [], _SHARED_ROWS)
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, getter, lambda: [item])

    assert order_bridge._already_working() == {"USDCAD", "LDO"}
    assert "CS.D.USDCAD.TODAY.IP is shared by LDO, USDCAD" in caplog.text
