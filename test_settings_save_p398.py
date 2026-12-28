"""P-398: what /api/config says about a save or a load must be true.

"Auto-close a failed open" was sent by the page and dropped by the server, so the box never held what was stored.
These drive the real /api/config handler; only the stores behind it are replaced."""

import pathlib

import pytest

import config_store
import notify
from hvf_web import server
from test_js_behaviour import _extract, run_js_async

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


# -- a write config_store refuses (set_value returns False) -----------------------------------------------

@pytest.fixture
def admin(user, monkeypatch):
    """The same login as an admin with IG credentials and Gold; `refuse` names the keys the store will not write."""
    state = {"refuse": set(), "written": {}, "events": []}

    def set_value(key, value, updated_by=""):
        if key in state["refuse"]:
            return False
        state["written"][key] = value
        return True
    monkeypatch.setattr(config_store, "set_value", set_value)
    monkeypatch.setattr(server._wu, "is_admin", lambda name: True)
    monkeypatch.setattr(server._wu, "get_subscription", lambda name: "gold")
    monkeypatch.setattr(server._wu, "log_event", lambda name, event: state["events"].append(event))
    monkeypatch.setattr(server, "_user_has_ig_creds", lambda name: True)
    monkeypatch.setattr(server, "_OWNER", "Dana")
    return state


_SOURCE = config_store.EXEC_SOURCES[0]
_ENGINE = list(config_store.APP_ENGINE_KEYS)[:2]
_TRADE = list(config_store.TRADE_FILTER_KEYS.values())[0]


@pytest.mark.parametrize("body,key,success_event", [
    ({"trade": {"directions": ["BULL"]}}, _TRADE, None),
    ({"markets_disabled": ["NSE"]}, "markets_disabled", "Saved disabled markets"),
    ({"x_hvf_markets": ["NSE"]}, "x_hvf_markets", "Saved X HVF tweet markets"),
    ({"features": {"xposts": True}}, "feature_xposts", "Saved feature toggles"),
    ({"slack_channel": {"name": "alerts", "on": True}}, "slack_ch_alerts", "ENABLED"),
    ({"engine": {_ENGINE[0]: 3}}, _ENGINE[0], "Saved engine settings"),
    ({"exec": {_SOURCE: False}}, f"exec_{_SOURCE}", "switched OFF"),
    ({"bridge": False}, "exec_WEB_BRIDGE", "switched OFF"),
])
def test_a_refused_write_is_named_and_not_reported_as_saved(admin, body, key, success_event):
    admin["refuse"] = {key}
    response = _call("post", json=body)
    assert response.status_code == 500
    answer = response.get_json()
    assert answer["ok"] is False and answer["failed"] == [key] and key in answer["error"]
    assert any(e.startswith("NOT saved") and key in e for e in admin["events"])
    if success_event:
        assert not [e for e in admin["events"] if success_event in e], admin["events"]


def test_one_refused_key_does_not_stop_or_hide_the_others(admin):
    admin["refuse"] = {_ENGINE[0]}
    response = _call("post", json={"engine": {_ENGINE[0]: 3, _ENGINE[1]: 4}, "x_hvf_markets": ["NSE"]})
    assert response.status_code == 500
    assert response.get_json()["failed"] == [_ENGINE[0]]
    assert admin["written"] == {_ENGINE[1]: "4", "x_hvf_markets": "NSE"}
    assert "Saved X HVF tweet markets: NSE" in admin["events"]


def test_a_write_the_store_accepts_still_answers_ok(admin):
    response = _call("post", json={"bridge": True})
    assert response.status_code == 200 and response.get_json() == {"ok": True}
    assert admin["events"] == ["Squeeze bridge execution switched ON"]


# -- the page shows the server's words (the real client functions, executed in Node) ----------------------

_PAGE = """
    global.AUTH="t"; const EL={}; global.$=id=>EL[id]||(EL[id]={id,value:"3",checked:false,textContent:"",style:{},dataset:{}});
    const BOX=[{dataset:{s:"X",g:"directions",v:"BULL"},checked:false}];
    global.document={querySelectorAll:()=>BOX}; global.window=global; let ALERTED="";
    global.alert=m=>{ALERTED=m}; let BRIDGE_ON=null, TRADE_HIDE={}, SLACK_CHANNELS={};
    const MARKETS_DISABLED=new Set(), MARKETS_OFF=new Set(); const paintBridgeBadge=()=>{};
    const render=()=>{}, renderPreorders=()=>{}, renderMarkets=()=>{};
    let ANSWER=null;
    global.fetch=()=>ANSWER===null?Promise.reject(new TypeError("Failed to fetch"))
      :Promise.resolve({ok:false,status:500,json:()=>Promise.resolve(ANSWER)});
    const settle=()=>new Promise(r=>setTimeout(r,20));
"""

_SAVES = {"saveEngine()": "eng-msg", "saveXPub()": "xpub-msg", "saveExec()": "cfg-msg2",
          "saveTradeFilters()": "cfg-msg", "saveSlackChannel('alerts',true)": "cred-msg-Slack",
          "saveBridge()": "bridge-msg", "mkToggle('NSE','app',false)": None}


APP = (pathlib.Path(__file__).parent / "hvf_web" / "app.js").read_text(encoding="utf-8")


def _page(body):
    names = ["saveStatus"] + [c.split("(")[0] for c in _SAVES]
    src = "\n".join(_extract(n) for n in names + (["saveRefused"] if "function saveRefused(" in APP else []))
    return run_js_async(_PAGE, src, "(async()=>{" + body + "})()")


@pytest.mark.parametrize("call,line", _SAVES.items(), ids=[c.split("(")[0] for c in _SAVES])
def test_the_page_shows_which_setting_the_server_could_not_save(call, line):
    shown = f"$('{line}').textContent" if line else "ALERTED"
    out = _page(f"ANSWER={{error:'Not saved: exec_X. reason'}}; {call}; await settle(); return {shown};")
    assert out == "Not saved: exec_X. reason"


@pytest.mark.parametrize("was_on", [True, False])
def test_a_refused_bridge_save_puts_the_box_back(was_on):
    want = "false" if was_on else "true"
    for answer in ("{error:'no'}", "null"):
        out = _page(f"$('cfg-bridge').checked={want}; ANSWER={answer}; saveBridge(); await settle();"
                    " return $('cfg-bridge').checked;")
        assert out is was_on, answer
