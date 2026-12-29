"""In Actions, where can the hidden instrument still be found? (reliability gaps 1 and 2, and get_epic(store=False))"""
import datetime, logging, types, pytest, ig_shim, web_store, run_data_quality_audit as dqa

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)
T,E="RR.L","KA.D.RR.DAILY.IP"
def test_unchecked_row_is_named_somewhere(monkeypatch,caplog):
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    monkeypatch.setattr("db_pool.get_db",lambda:types.SimpleNamespace(run=lambda *a,**k:[(T,E,"x","")],close=lambda:None))
    def boom(t): raise OSError(f"bad {t}")
    monkeypatch.setattr(ig_shim,"_yahoo_name",boom); monkeypatch.setattr(web_store,"read_json_store",lambda k:(True,None)); monkeypatch.setattr(web_store,"save_json_store",lambda k,v:True)
    with pytest.raises(dqa.IdentitySweepFailed) as r: dqa._identity_sweep_all_cached()
    assert T in str(r.value), (str(r.value), r.value.findings)
def test_absurd_outcome_is_named_somewhere(monkeypatch,caplog):
    monkeypatch.setenv("GITHUB_ACTIONS","true"); caplog.set_level(logging.INFO); kept=[]
    row={"ticker":T,"market":"FTSE 100","triggered_date":datetime.date.today().isoformat(),"outcome":"STOPPED","faults":["stop 0.20% from entry"]}
    monkeypatch.setattr(dqa.sys,"argv",["x","0"])
    for n,v in {"_pick_batch":[],"_identity_sweep_all_cached":[],"_pin_sweep":[],"_absurd_outcomes":[row],"_audit_field_coverage":None,"_audit_generated_tables":None,"_audit_current_instrument_metrics":None}.items(): monkeypatch.setattr(dqa,n,lambda *a,_v=v,**k:list(_v) if isinstance(_v,list) else _v)
    monkeypatch.setattr(ig_shim,"login_for_job",lambda j:None)
    monkeypatch.setattr(web_store,"append_batch",lambda *a,**k:kept.append(str(a))); monkeypatch.setattr(dqa,"_save",lambda r:kept.append(str(r)))
    import notify,trade_email; monkeypatch.setattr(notify,"slack_enabled",lambda c:False)
    monkeypatch.setattr(trade_email,"send_simple_email",lambda *a,**k:kept.append(str((a,k))) or True)
    dqa.main(); assert T in " ".join(kept)+caplog.text, kept
def test_store_false_mismatch_line_does_not_promise_an_email(monkeypatch,caplog):
    monkeypatch.setenv("GITHUB_ACTIONS","true"); sent=[]
    monkeypatch.setattr(ig_shim,"_EPIC_VERIFIED_OVERRIDES",{}); monkeypatch.setattr(ig_shim,"_heuristic_epic",lambda t:None)
    monkeypatch.setattr(ig_shim,"_yahoo_name",lambda t:"Rolls-Royce Holdings plc"); monkeypatch.setattr(ig_shim,"_epic_row",lambda t:([(E,"Unrelated Widgets")],""))
    monkeypatch.setattr(ig_shim,"_epic_alert",lambda *a,**k:sent.append(a))
    ig_shim.get_epic(T,store=False)
    assert "alert email" not in caplog.text or sent, caplog.text
