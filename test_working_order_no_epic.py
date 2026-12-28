"""Security finding 2026-12-01: with the removed-row block live, get_epic returns None for a removed ticker.
update_working_order must not PUT Yahoo-unit levels to IG, and a direction flip must not delete the old order
when the replacement cannot be placed. Fixture shape follows _get_pending_working_order rows."""
import pytest

import ig_shim

pytestmark = pytest.mark.usefixtures("order_bindings")

EXISTING = {"deal_id": "DIAAAA1", "direction": "BUY", "entry_level": 100.0, "stop_level": 90.0,
            "limit_level": 120.0, "otype": "STOP", "good_till": None}


class _Db:
    def run(self, sql, **kw):
        return []

    def close(self):
        pass


@pytest.fixture
def blocked(monkeypatch):
    calls = {"put": [], "delete": [], "alerts": []}
    monkeypatch.setattr(ig_shim, "get_epic", lambda t, store=True: None)
    monkeypatch.setattr(ig_shim, "epic_missing_why", lambda t: "removed-row block, row not cleared")
    monkeypatch.setattr(ig_shim, "get_db", lambda: _Db())
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: dict(EXISTING))
    monkeypatch.setattr(ig_shim, "delete_working_order", lambda *a, **k: calls["delete"].append(a) or True)
    monkeypatch.setattr(ig_shim.requests, "put", lambda *a, **k: calls["put"].append(a) or pytest.fail("PUT sent"))
    monkeypatch.setattr(ig_shim.session, "ensure_authenticated", lambda: None)
    import notify
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: calls["alerts"].append(a))
    return calls


def test_update_without_an_epic_sends_nothing_and_names_the_cause(blocked, caplog, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # what a run outside Actions logs; Actions hides names (P-308)
    out = ig_shim.update_working_order("DIAAAA1", "SHOP", "BUY", 110.0, 99.0, 130.0, dict(EXISTING), "s", "u")
    assert out is None and blocked["put"] == []
    assert "removed-row block" in caplog.text
    assert blocked["alerts"] and "removed-row block" in blocked["alerts"][0][2]


def test_direction_flip_without_an_epic_keeps_the_old_order(blocked, caplog):
    out = ig_shim.place_working_order("u", "SHOP", "SELL", 1, 110.0, 120.0, 90.0, "s", "sig", good_till_days=28, proximity_pct=1.0)
    assert out is None and blocked["delete"] == [] and blocked["put"] == []
    assert "not deleted or amended without an epic" in caplog.text
    assert blocked["alerts"]


def test_moved_levels_without_an_epic_do_not_amend(blocked):
    out = ig_shim.place_working_order("u", "SHOP", "BUY", 1, 110.0, 99.0, 130.0, "s", "sig", good_till_days=28, proximity_pct=1.0)
    assert out is None and blocked["put"] == [] and blocked["delete"] == []
