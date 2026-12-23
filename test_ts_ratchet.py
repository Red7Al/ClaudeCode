"""P-308 ratchet, stricter than _bare: in a log call that hides anything, the error text, epic, reason and joined names are hidden too."""
import ast, pathlib
FILES=("ig_shim.py","intraday_signals.py","quality_report.py","run_data_quality_audit.py")
RAW={"e","exc","_e","epic","why","tickers","ticker","tk","t","d","y","filename","name_term","y_name","cached_epic","cached_desc","_pin","_term"}
SAFE_CALLS={"hide","hide_in","_said_why","_said_of_removed","type","len"}
def raw(n):
    if isinstance(n,ast.Call) and getattr(n.func,"id","") in SAFE_CALLS: return []
    if isinstance(n,ast.IfExp) and getattr(getattr(n.test,"func",None),"id","")=="in_actions": return raw(n.body)
    if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=="get" and n.args and getattr(n.args[0],"value","") in("epic","instrumentName"): return [ast.unparse(n)]
    if isinstance(n,ast.Name): return [n.id] if n.id in RAW else []
    return [x for c in ast.iter_child_nodes(n) for x in raw(c)]
def test_a_hiding_log_call_hides_everything():
    bad=[]
    for f in FILES:
        for c in ast.walk(ast.parse((pathlib.Path(__file__).parent/f).read_text(encoding="utf-8"))):
            if any(s in ast.unparse(c) for s in ("is shared by","could not check — ")): continue
            if isinstance(c,ast.Call) and isinstance(c.func,ast.Attribute) and getattr(c.func.value,"id","")=="log" and {"hide","_said_why"} & {getattr(x.func,"id","") for x in ast.walk(c) if isinstance(x,ast.Call)}:
                bad+=[f"{f}:{c.lineno} {x}" for a in c.args for x in raw(a)]
    # Known and safe: tickers_for_epics logs an epic (the formatter masks it); the audit masks `why` before the call.
    assert bad==[]
