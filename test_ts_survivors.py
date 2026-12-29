"""P-308 specialist cases killing the mutants the author's tests let live."""
import logging, types, pytest, ig_shim, web_store, run_data_quality_audit as dqa

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)
T,E,N="RR.L","KA.D.RR.DAILY.IP","Rolls-Royce Holdings plc"
@pytest.fixture(params=["true",""],ids=["actions","elsewhere"])
def act(request,monkeypatch,caplog):
    monkeypatch.setenv("GITHUB_ACTIONS",request.param); caplog.set_level(logging.DEBUG); return request.param=="true"
def check(caplog,act,private=(T,E)):
    assert caplog.records
    if act: assert [p for p in private if p in caplog.text]==[],caplog.text
    else: assert [p for p in private if p not in caplog.text]==[],caplog.text
def boom(*a,**k): raise OSError(f"404 for url https://x/markets/{E} {T}")
def test_exit_message_masked_and_website_text_not(act,monkeypatch,caplog):
    kept=[]
    def sweep(): raise dqa.IdentitySweepFailed(f"canary {T} ({E}) came out OK",[],"canary <instrument> (<instrument>) came out OK" if act else "")
    monkeypatch.setattr(dqa.sys,"argv",["x","0"]); monkeypatch.setattr(dqa,"_identity_sweep_all_cached",sweep)
    for n,v in (("_pick_batch",[]),("_pin_sweep",[]),("_absurd_outcomes",[]),("_audit_field_coverage",None),("_audit_generated_tables",None),("_audit_current_instrument_metrics",None)): monkeypatch.setattr(dqa,n,lambda *a,_v=v,**k:_v)
    monkeypatch.setattr(ig_shim,"login_for_job",lambda j:None); monkeypatch.setattr(web_store,"append_batch",lambda *a,**k:kept.append(str(a)))
    with pytest.raises(SystemExit) as x: dqa.main()
    assert "identity sweep FAILED: canary" in str(x.value) and (T in str(x.value)) is not act and (E in str(x.value)) is not act
    assert T in kept[0] and E in kept[0]
@pytest.mark.parametrize("ok",[True,False])
def test_heuristic(act,monkeypatch,caplog,ok):
    monkeypatch.setattr(ig_shim,"_HEURISTIC_VALIDATED",{}); monkeypatch.setattr(ig_shim,"session",types.SimpleNamespace(get=(lambda *a,**k:{}) if ok else boom))
    import re,inspect
    ig_shim._heuristic_epic("EURUSD=X"); e=next(iter(ig_shim._HEURISTIC_VALIDATED)); check(caplog,act,("EURUSD=X",e))
@pytest.mark.parametrize("auto",[True,False])
def test_hold_lines(act,monkeypatch,caplog,auto):
    monkeypatch.setattr(ig_shim,"IDENTITY_AUTO_HOLD",auto); monkeypatch.setattr(ig_shim,"get_db",lambda:types.SimpleNamespace(run=lambda *a,**k:[],close=lambda:None))
    ig_shim.hold_wrong_identity(T,E,f"epic is not {N}"); check(caplog,act,(T,E,N))
def test_live_check_error(act,monkeypatch,caplog):
    import notify; monkeypatch.setattr(notify,"alert_system_error",lambda *a,**k:None); monkeypatch.setattr(ig_shim,"live_tickers",boom)
    ig_shim._epic_alert(T,"s"); check(caplog,act,(T,))
def test_removed_row_text(act,monkeypatch,caplog):
    monkeypatch.setattr(ig_shim,"_EPIC_VERIFIED_OVERRIDES",{}); monkeypatch.setattr(ig_shim,"_heuristic_epic",lambda t:None); monkeypatch.setattr(ig_shim,"_epic_row",lambda t:([],"")); monkeypatch.setattr(ig_shim,"_epic_alert",lambda *a,**k:None)
    monkeypatch.setattr(ig_shim,"_yahoo_name",lambda t:N)
    monkeypatch.setattr(ig_shim,"_removed_epic_refusal",lambda t:f"removed {E}: wrong company {N}")
    ig_shim.get_epic(T); check(caplog,act,(T,E,N))
def test_shared_epic(act,monkeypatch,caplog):
    monkeypatch.setattr("db_pool.get_db",lambda:types.SimpleNamespace(run=lambda *a,**k:[("USDCAD",E),("LDO",E)],close=lambda:None))
    ig_shim.tickers_for_epics([E],every=True); check(caplog,act,("USDCAD","LDO"))
