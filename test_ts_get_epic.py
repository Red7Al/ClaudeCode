"""P-308 specialist cases: every get_epic branch that logs, driven with a real failing step, names nothing private in Actions and keeps the names outside."""
import logging, types
import pytest, ig_shim

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)
T,E,N="RR.L","KA.D.RR.DAILY.IP","Rolls-Royce Holdings plc"
TERM="rolls-royce"
M=dict(epic=E,instrumentName="Rolls-Royce Holdings PLC",bid=100,offer=101,instrumentType="SHARES",expiry="DFB",marketStatus="TRADEABLE")
W=dict(M,epic="KA.D.ZZ.DAILY.IP",instrumentName="Unrelated Widgets")
def boom(*a,**k): raise OSError(f"403 for url: https://x/markets?searchTerm={TERM}")
CASES={ # name: (state, words that must be in some line)
 "pin":(dict(pin=1),"verified override"), "unchecked":(dict(row=[(E,"Rolls-Royce Holdings PLC")],name=""),"used UNCHECKED"),
 "no_name":(dict(name=""),"not in the cache and"), "removed":(dict(blocked=f"removed row {E} {N}"),"refused|uncleared|removed row"),
 "name_search_fails":(dict(search=[{"markets":[W]},boom]),"name search"),
 "resolved_by_name":(dict(search=[{"markets":[W]},{"markets":[M]}],close=100),"resolved via company-name"),
 "no_close":(dict(search=[{"markets":[M]}]*9,close=None),"no stored close"), "close_error":(dict(search=[{"markets":[M]}]*9,close=boom),"could not read the stored closes"),
 "bad_price":(dict(search=[{"markets":[M]}]*9,close=5000),"is not at the last close"),
 "hold_write_fails":(dict(row=[(E,"Unrelated Widgets")],hold_write=boom),"order hold could not be written"),
}
@pytest.mark.parametrize("mode",["true",""],ids=["actions","elsewhere"])
@pytest.mark.parametrize("case",CASES)
def test_branch(monkeypatch,caplog,case,mode):
    st,words=CASES[case]; monkeypatch.setenv("GITHUB_ACTIONS",mode); monkeypatch.delenv("HVF_WEB_TIER",raising=False); caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(ig_shim,"_EPIC_VERIFIED_OVERRIDES",{T:E} if st.get("pin") else {})
    monkeypatch.setattr(ig_shim,"_heuristic_epic",lambda t:None); monkeypatch.setattr(ig_shim,"_yahoo_name",lambda t:st.get("name",N))
    monkeypatch.setattr(ig_shim,"_YNAME_WHY",{T:f"Yahoo gave no name for {T}"}); monkeypatch.setattr(ig_shim,"_epic_row",lambda t:(st.get("row",[]),""))
    monkeypatch.setattr(ig_shim,"_epic_alert",lambda *a,**k:None); monkeypatch.setattr(ig_shim,"_removed_epic_refusal",lambda t:st.get("blocked"))
    if "hold_write" in st: monkeypatch.setattr(ig_shim,"hold_wrong_identity",st["hold_write"])
    todo=list(st.get("search",[]))
    def get(*a,**k):
        x=todo.pop(0) if todo else {"markets":[]}
        return x() if callable(x) else x
    monkeypatch.setattr(ig_shim,"session",types.SimpleNamespace(get=get))
    c=st.get("close",100); closer=[n for n in dir(ig_shim) if n in("_stored_close","_last_close","_recent_close","_last_stored_close")]
    assert closer,"close reader"; monkeypatch.setattr(ig_shim,closer[0],c if callable(c) else lambda *a,**k:c)
    monkeypatch.setattr(ig_shim,"get_db",lambda:types.SimpleNamespace(run=lambda *a,**k:[[1]],close=lambda:None))
    ig_shim.get_epic(T)
    msgs=[r.getMessage() for r in caplog.records]
    import re; hit=[m for m in msgs if re.search(words,m)]; assert hit,msgs
    leak=[m for m in msgs if any(p in m for p in(T,E,TERM,"Rolls","Widgets","KA.D"))]
    print(case,mode or "outside",hit[0][:260])
    assert (leak==[]) if mode else T in " ".join(hit),leak
