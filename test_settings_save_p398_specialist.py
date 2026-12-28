"""Test-specialist cases for P-398: the setting that arms the closing of real positions, end to end.

The page's own renderConfig and saveLimits run in Node; /api/config, web_users' store and the auto-closer are real."""
import json

import pytest

import auto_close_failed_opens as ac
from hvf_web import server, web_users
from test_js_behaviour import _extract, run_js_async
from test_settings_save_p398 import KEY, _call, admin, user  # noqa: F401  (fixtures)

_PAGE = """
    global.AUTH="t"; const EL={}; global.window=global;
    const mk=id=>({id,type:id.startsWith("lim-")&&/require_|auto_close|let_winners/.test(id)?"checkbox":"number",value:"",
      checked:false,textContent:"",title:"",innerHTML:"",className:"",style:{},dataset:{},classList:{add(){},remove(){}}});
    global.$=id=>EL[id]||(EL[id]=mk(id)); global.document={querySelector:()=>null,querySelectorAll:()=>[]};
    let USER_FILTERS={},HIDDEN_TABS=[],LEVERAGE={},MY_LIMITS={},BRIDGE_ON=null,FEATURES={},TRADE_HIDE={};
    let IG_AUDIT=null,IG_TXAUDIT=null,WIN=null;
    const renderCredentials=()=>{},goldOnly=()=>true,renderTabVis=()=>{},uniq=()=>[],confShow=()=>{};
    let GET=null, POST={ok:true}; const SENT=[];
    global.fetch=(u,o)=>{ if(o&&o.method==="POST"){SENT.push(JSON.parse(o.body)); return Promise.resolve(POST);}
      return GET instanceof Error?Promise.reject(GET):Promise.resolve(GET); };
    const settle=()=>new Promise(r=>setTimeout(r,20)); const BOX="lim-auto_close_failed_opens";
"""


def _page(body):
    source = "\n".join(_extract(n) for n in ("saveStatus", "renderConfig", "saveLimits"))
    return run_js_async(_PAGE, source, "(async()=>{" + body + "})()")


def _loads(stored):
    config = {"limits": {KEY: stored, "min_quality": 40}}
    return f"GET={{ok:true,json:()=>Promise.resolve({json.dumps(config)})}}; renderConfig(); await settle();"


@pytest.mark.parametrize("stored", [0, 1])
def test_the_page_shows_the_stored_choice_and_leaves_it_alone_on_save(stored):
    out = _page(_loads(stored) + "saveLimits(); await settle(); return [$(BOX).checked, SENT[0].limits];")
    assert out[0] is bool(stored) and KEY not in out[1] and out[1]["min_quality"] == 40


@pytest.mark.parametrize("stored", [0, 1])
def test_a_change_of_the_box_is_what_is_sent(stored):
    out = _page(_loads(stored) + "$(BOX).checked=!$(BOX).checked; saveLimits(); await settle(); return SENT[0].limits;")
    assert out[KEY] == 1 - stored


@pytest.mark.parametrize("get", ["{ok:false,status:500,json:()=>Promise.resolve({})}", "new TypeError('Failed to fetch')"],
                         ids=["http-500", "network"])
def test_a_page_that_never_read_the_setting_does_not_switch_it_off(get):
    """The box is unticked because nothing was loaded, not because he unticked it: another field's save must not send it."""
    sent = _page(f"GET={get}; renderConfig(); await settle(); $('lim-min_quality').value='45';"
                 "saveLimits(); await settle(); return SENT;")
    assert not [s for s in sent if KEY in s.get("limits", {})], sent


def test_a_save_before_the_settings_have_arrived_does_not_switch_it_off():
    sent = _page("GET=new Promise(()=>{}); renderConfig(); $('lim-min_quality').value='45';"
                 "saveLimits(); await settle(); return SENT;")
    assert not [s for s in sent if KEY in s.get("limits", {})], sent


# -- the real user store, and the auto-closer reading what the page saved --------------------------------

@pytest.fixture
def store(user, monkeypatch, tmp_path):  # noqa: F811
    """web_users' own get/set_settings on a real file."""
    path = tmp_path / "users.json"
    path.write_text(json.dumps({"Dana": {"settings": {}}}), encoding="utf-8")
    monkeypatch.setattr(web_users, "_USERS_FILE", str(path))
    monkeypatch.setitem(web_users._STATE_CACHE, "users", None)
    monkeypatch.setattr(web_users, "_SEED", [])
    monkeypatch.setattr(web_users, "get_settings", _REAL_GET)
    monkeypatch.setattr(web_users, "set_settings", _REAL_SET)
    yield path
    web_users._STATE_CACHE["users"] = None


_REAL_GET, _REAL_SET = web_users.get_settings, web_users.set_settings


def _enabled(monkeypatch):
    import ig_shim
    monkeypatch.setattr(ig_shim, "session_for", lambda login: None)      # stop after the setting is read
    return ac.run(user="Dana", on_date="2026-03-02", apply=True)["enabled"]


def test_ticking_arms_the_auto_closer_and_unticking_disarms_it(store, monkeypatch):
    assert _enabled(monkeypatch) is False
    for ticked in (1, 0):
        assert _call("post", json={"limits": {KEY: ticked}}).status_code == 200
        assert json.loads(store.read_text(encoding="utf-8"))["Dana"]["settings"]["limits"][KEY] == ticked
        assert _enabled(monkeypatch) is bool(ticked)


def test_a_save_the_user_store_refuses_is_not_answered_ok(store, monkeypatch):
    monkeypatch.setattr(web_users.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    server.app.config["PROPAGATE_EXCEPTIONS"] = False
    try:
        response = _call("post", json={"limits": {KEY: 1}})
    finally:
        server.app.config["PROPAGATE_EXCEPTIONS"] = None
    assert response.status_code == 500
    assert _enabled(monkeypatch) is False


@pytest.mark.parametrize("junk", ["1", None, -1, [1], {"on": 1}])
def test_a_value_the_page_never_sends_does_not_arm_it(user, junk):  # noqa: F811
    assert _call("post", json={"limits": {KEY: junk}}).status_code == 200
    assert KEY not in user["settings"]["limits"]


def test_every_refused_key_is_named(admin, monkeypatch):  # noqa: F811
    import config_store
    keys = list(config_store.APP_ENGINE_KEYS)[:2]
    admin["refuse"] = {*keys, "x_hvf_markets"}
    answer = _call("post", json={"engine": dict.fromkeys(keys, 3), "x_hvf_markets": ["NSE"]}).get_json()
    assert sorted(answer["failed"]) == sorted(admin["refuse"]) and all(k in answer["error"] for k in admin["refuse"])


def test_the_two_default_sets_and_the_box_start_off(user):  # noqa: F811
    assert server._limit_defaults()[KEY] == 0


def test_a_tick_the_page_could_not_send_is_not_reported_as_saved():
    out = _page("GET={ok:false,status:500,json:()=>Promise.resolve({})}; renderConfig(); await settle();"
                "$(BOX).checked=true; saveLimits(); await settle(); return [SENT, $('lim-msg').textContent];")
    assert [s for s in out[0] if s["limits"].get(KEY) == 1] or not out[1].startswith("Saved"), out


@pytest.mark.parametrize("on,stored", [(True, "true"), (False, "false")])
def test_an_execution_switch_is_written_the_way_it_was_set(admin, on, stored):  # noqa: F811
    import config_store
    source = config_store.EXEC_SOURCES[0]
    assert _call("post", json={"exec": {source: on}}).status_code == 200
    assert admin["written"] == {f"exec_{source}": stored}


def test_a_refused_write_reaches_the_server_log(admin, caplog):  # noqa: F811
    admin["refuse"] = {"exec_WEB_BRIDGE"}
    _call("post", json={"bridge": False})
    assert [r for r in caplog.records if r.levelname == "ERROR" and "exec_WEB_BRIDGE" in r.getMessage()]


@pytest.mark.parametrize("ticked", [True, False])
def test_an_accepted_bridge_save_shows_the_badge_as_chosen(ticked):
    source = _extract("saveStatus") + "\n" + _extract("saveBridge")
    out = run_js_async(_PAGE + "const paintBridgeBadge=()=>{}; POST={ok:true,json:()=>Promise.resolve({ok:true})};", source,
                       f"(async()=>{{$('cfg-bridge').checked={json.dumps(ticked)}; saveBridge(); await settle();"
                       " return [BRIDGE_ON, $('cfg-bridge').checked, SENT[0].bridge];})()")
    assert out == [ticked, ticked, ticked]


# -- the key is sent only when he changed the box --------------------------------------------------------

_SAVE = "saveLimits(); await settle();"
_SENT = "return SENT.map(s=>KEY in s.limits?s.limits[KEY]:null);".replace("KEY", "'auto_close_failed_opens'")


def test_a_stale_tab_does_not_resend_its_old_tick_on_another_fields_save():
    out = _page(_loads(1) + "$('lim-min_quality').value='45';" + _SAVE + _SAVE + _SENT)
    assert out == [None, None]


def test_after_a_confirmed_change_later_saves_leave_the_box_out():
    out = _page(_loads(0) + "$(BOX).checked=true;" + _SAVE + _SAVE + _SENT)
    assert out == [1, None]


def test_unticking_before_the_tick_is_confirmed_is_still_sent():
    """MY_LIMITS still says off while the tick is in flight; dropping the untick would leave auto-close armed."""
    out = _page(_loads(0) + "$(BOX).checked=true; saveLimits(); $(BOX).checked=false; saveLimits(); await settle();"
                + _SENT)
    assert out == [1, 0]


@pytest.mark.parametrize("failure", ["POST={ok:false};", "global.fetch=((f)=>(u,o)=>{f(u,o);"
                                     "return Promise.reject(new TypeError('x'));})(global.fetch);"],
                         ids=["refused", "network"])
def test_after_a_save_that_failed_the_box_is_sent_again_even_when_put_back(failure):
    """A failed answer does not prove nothing was stored, so the next save states what the box shows."""
    out = _page(_loads(0) + failure + "$(BOX).checked=true;" + _SAVE + "$(BOX).checked=false;" + _SAVE + _SENT)
    assert out == [1, 0]


def test_a_page_that_never_read_the_settings_saves_nothing_at_all():
    """VWAP, ATR and the email recipients are blank on that page too, so no field may be sent, and he is told."""
    out = _page("GET={ok:false,status:500,json:()=>Promise.resolve({})}; renderConfig(); await settle();"
                "$('lim-min_quality').value='45';" + _SAVE + "return [SENT, $('lim-msg').textContent];")
    assert out[0] == [] and out[1].startswith("Not saved: your settings have not loaded"), out


def test_a_re_tick_while_the_untick_is_still_unconfirmed_is_sent():
    """Tick, untick, only the tick is answered, tick again: the untick may yet be stored, so the last tick must go."""
    out = _page(_loads(0) + "const answers=[]; const real=global.fetch; global.fetch=(u,o)=>{real(u,o);"
                "return new Promise(r=>answers.push(()=>r({ok:true})));};"
                "$(BOX).checked=true; saveLimits(); $(BOX).checked=false; saveLimits(); answers[0](); await settle();"
                "$(BOX).checked=true; saveLimits(); await settle();" + _SENT)
    assert out == [1, 0, 1]
