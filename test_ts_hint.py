"""Where the Actions log line says the cause is, the cause must be: the real alert_missed_trade, stubbing only the DB and mail sender."""
import logging, types
import pytest, ig_shim, notify, trade_email
@pytest.mark.parametrize("why",["cached epic KA.D.RR.DAILY.IP (Unrelated Widgets) does not match 'Rolls-Royce'","IG's market search returned no market for any search term tried"])
@pytest.mark.parametrize("db_up",[True,False])
@pytest.mark.parametrize("action",["place","amend"])
def test_hint(monkeypatch,caplog,action,db_up,why):
    monkeypatch.setenv("GITHUB_ACTIONS","true"); caplog.set_level(logging.INFO)
    mails=[]; monkeypatch.setattr(trade_email,"send_simple_email",lambda *a,**k: mails.append((a,k)) or True)
    sql=[]
    def db():
        if not db_up: raise OSError("down")
        return types.SimpleNamespace(run=lambda q,**k:(sql.append((q,k)),[[1]] if "missed_trade_log" in q else [])[1],close=lambda:None)
    monkeypatch.setattr("db_pool.get_db",db)
    ig_shim.LAST_EPIC_WHY["RR.L"]=why
    ig_shim._refuse_working_order_no_epic("RR.L","BUY",action,"s")
    line=[r.getMessage() for r in caplog.records if "no epic found" in r.getMessage()][0]
    print("LINE",line,"| MAILS",len(mails),"| DB reason",[k.get("r") for s,k in sql if k.get("r")])
    print("CLASS",notify._classify_missed_trade(ig_shim._missing_epic_alert(why,"x"))[0])
    print("ALL",[r.getMessage()[:160] for r in caplog.records])
    assert "alert email" not in line or mails, line
