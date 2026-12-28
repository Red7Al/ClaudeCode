"""P-398: what /api/config says about a save or a load must be true.

"Auto-close a failed open" was sent by the page and dropped by the server, so the box never held what was stored.
These drive the real /api/config handler; only the stores behind it are replaced."""

import pytest

import config_store
import notify
from hvf_web import server

KEY = "auto_close_failed_opens"


@pytest.fixture
def user(monkeypatch):
    """One signed-in login whose stored settings live in a dict."""
    stored = {"settings": {}}
    monkeypatch.setattr(server._wu, "name_for_token", lambda token: "Dana")
    monkeypatch.setattr(server._wu, "is_admin", lambda name: False)
    monkeypatch.setattr(server._wu, "get_settings", lambda name: {k: (dict(v) if isinstance(v, dict) else v)
                                                                  for k, v in stored["settings"].items()})
    monkeypatch.setattr(server._wu, "set_settings", lambda name, s: stored.__setitem__("settings", s) or True)
    monkeypatch.setattr(server._wu, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(server, "_user_has_ig_creds", lambda name: False)
    monkeypatch.setattr(config_store, "get_value", lambda key, default="", **kw: default)
    monkeypatch.setattr(config_store, "get_exec_flags", lambda: {})
    monkeypatch.setattr(config_store, "get_trade_filters", lambda: {})
    monkeypatch.setattr(config_store, "get_engine_settings", lambda: {})
    monkeypatch.setattr(config_store, "get_x_hvf_markets", lambda: [])
    monkeypatch.setattr(notify, "slack_enabled", lambda channel: False)
    return stored


def _call(method="get", **kw):
    return getattr(server.app.test_client(), method)("/api/config", headers={"X-Auth": "t"}, **kw)


def _loaded():
    response = _call()
    assert response.status_code == 200
    return response.get_json()["limits"][KEY]


@pytest.mark.parametrize("ticked", [1, 0])
def test_the_auto_close_box_is_stored_and_loads_back(user, ticked):
    user["settings"] = {"limits": {KEY: 1 - ticked, "min_quality": 40}}
    assert _call("post", json={"limits": {KEY: ticked}}).status_code == 200
    assert user["settings"]["limits"][KEY] == ticked
    assert _loaded() == ticked


@pytest.mark.parametrize("value,shown", [(1, 1), ("1", 1), (True, 1), ("true", 1), (0, 0), ("0", 0), (False, 0)])
def test_the_box_loads_what_the_auto_closer_would_act_on(user, value, shown):
    user["settings"] = {"limits": {KEY: value}}
    assert _loaded() == shown
    assert user["settings"]["limits"][KEY] is value, "a load must not rewrite the stored value"


def test_a_login_that_never_chose_loads_as_off_and_stores_nothing(user):
    assert _loaded() == 0
    assert user["settings"] == {}


def test_a_limits_save_that_does_not_carry_the_box_leaves_it_alone(user):
    user["settings"] = {"limits": {KEY: "1"}}
    assert _call("post", json={"limits": {"wallet": 5000}}).status_code == 200
    assert user["settings"]["limits"][KEY] == "1"
