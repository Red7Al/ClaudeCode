"""P-04 check 1: a report trigger in the ordering window ends a bridge pass ordered, skipped with a recorded
reason, or too old. Anything else is emailed."""
import pathlib
import re

import pytest
from pg8000.exceptions import DatabaseError

import log_mask
from hvf_web import order_bridge

SIG = lambda t: {"ticker": t, "direction": "BUY", "trig_date": "2026-11-06", "hvf_h3_level": 10.0}


class _Db:
    def __init__(self, recorded): self.recorded = recorded
    def run(self, sql, **kw): return [(t,) for t in self.recorded if t in kw.get("t", [])]
    def close(self): pass


def _run(monkeypatch, tickers, placer, recorded=(), cap=None, working=(), ready=(), db=None):
    import ig_shim, trading_limits
    sent = []
    cands = [dict(ticker=t, _sig=SIG(t), current_price=10) for t in tickers]
    cands += [dict(ticker=t, direction='BULL', status='READY', entry=10, stop=9, target=12) for t in ready]
    monkeypatch.setattr("run_session.get_user_profile", lambda: {"name": "Owner"})
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "Alex")
    monkeypatch.setattr(order_bridge, "_candidates", lambda login=None: cands)
    monkeypatch.setattr(order_bridge, "_already_working", lambda owner=None: set(working))
    monkeypatch.setattr(order_bridge, "_ordered_triggers", lambda sigs, owner=None: set())
    monkeypatch.setattr(ig_shim, "place_hvf_order_from_sig", placer)
    monkeypatch.setattr(ig_shim, "run_let_winners_run", lambda: {})
    monkeypatch.setattr("hvf_web.server._live_vwap_atr", lambda s: {}, raising=False)
    monkeypatch.setattr("hvf_web.server._load_snapshot", lambda: {}, raising=False)
    monkeypatch.setattr("db_pool.get_db", db or (lambda: _Db(recorded)))
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: sent.append(a))
    if cap is not None:
        monkeypatch.setattr(order_bridge, "BRIDGE_MAX_PER_RUN", cap)
    order_bridge.run_bridge()
    return sent


def test_placed_trigger_is_not_alerted(monkeypatch):
    assert _run(monkeypatch, ["AAA"], lambda *a, **k: {"status": "ok"}) == []


def test_no_order_with_recorded_reason_is_not_alerted(monkeypatch):
    assert _run(monkeypatch, ["AAA"], lambda *a, **k: None, recorded=["AAA"]) == []


def test_no_order_and_no_reason_is_alerted(monkeypatch):
    sent = _run(monkeypatch, ["AAA", "BBB"], lambda *a, **k: None, recorded=["AAA"])
    assert len(sent) == 1 and "BBB" in sent[0][3] and "AAA" not in sent[0][3]


def test_exception_is_alerted_with_its_text(monkeypatch):
    def boom(*a, **k): raise RuntimeError("IG said no")
    sent = _run(monkeypatch, ["AAA"], boom)
    assert len(sent) == 1 and "IG said no" in sent[0][3]


def test_cap_deferred_trigger_is_alerted(monkeypatch):
    sent = _run(monkeypatch, ["AAA", "BBB"], lambda *a, **k: {"status": "ok"}, cap=1)
    assert len(sent) == 1 and "BBB" in sent[0][3] and "per-run cap" in sent[0][3]


def test_already_working_trigger_is_not_alerted(monkeypatch):
    assert _run(monkeypatch, ["AAA"], lambda *a, **k: None, working=["AAA"]) == []


def test_cap_does_not_alert_already_working_trigger(monkeypatch):
    sent = _run(monkeypatch, ["AAA", "BBB", "CCC"], lambda *a, **k: {"status": "ok"}, cap=1, working=["BBB"])
    assert len(sent) == 1 and "CCC" in sent[0][3] and "BBB" not in sent[0][3]


def test_ready_setup_without_order_is_not_alerted(monkeypatch):
    assert _run(monkeypatch, [], lambda *a, **k: None, ready=["RDY"]) == []


def test_database_failure_alerts_every_unordered_trigger(monkeypatch):
    def down(): raise RuntimeError("pool full")
    sent = _run(monkeypatch, ["AAA", "BBB"], lambda *a, **k: None, db=down)
    assert len(sent) == 1 and "AAA" in sent[0][3] and "BBB" in sent[0][3]


def test_alert_email_failure_does_not_break_the_pass(monkeypatch):
    def bad(*a, **k): raise RuntimeError("smtp")
    monkeypatch.setattr("db_pool.get_db", lambda: _Db([]))
    monkeypatch.setattr("notify.alert_system_error", bad)
    assert order_bridge._alert_unaccounted({"AAA": "x"}, {"AAA": SIG("AAA")}) == ["AAA"]


def test_lookup_is_todays_rows_of_missed_trade_log(monkeypatch):
    seen = []
    class D(_Db):
        def run(self, sql, **kw): seen.append(" ".join(sql.split())); return []
    monkeypatch.setattr("db_pool.get_db", lambda: D([]))
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: None)
    order_bridge._alert_unaccounted({"AAA": "x"}, {"AAA": SIG("AAA")})
    assert "from missed_trade_log where trade_date = current_date and ticker = any(:t)" in seen[0]


# --- P-04 check 2: sizing sanity -------------------------------------------------------------------------------
def _sizing(monkeypatch, bal, avail, risk, rpt=0.02):
    import ig_shim
    sent = []
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: sent.append(a))
    got = ig_shim.sizing_sanity_check("AXON", {"balance": bal, "available": avail, "risk_amount": risk},
                                      {"risk_per_trade": rpt})
    return got, sent


def test_risk_far_below_the_setting_is_alerted(monkeypatch):
    got, sent = _sizing(monkeypatch, 540.0, 78.5, 1.57)        # 2026-11-09: 1.57 vs 10.80 expected
    assert got and len(sent) == 1 and "AXON" in sent[0][3] and "1.57" in sent[0][3]


def test_risk_near_the_setting_is_not_alerted(monkeypatch):
    assert _sizing(monkeypatch, 540.0, 400.0, 8.0) == (False, [])


def test_missing_balance_never_raises_or_alerts(monkeypatch):
    assert _sizing(monkeypatch, None, None, None) == (False, [])


def test_alert_subject_is_stable_across_tickers_so_the_daily_dedupe_holds(monkeypatch):
    import ig_shim
    sent = []
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: sent.append(a))
    for tk, risk in (("AXON", 1.57), ("ARM", 2.0)):
        ig_shim.sizing_sanity_check(tk, {"balance": 540.0, "available": 78.5, "risk_amount": risk}, {"risk_per_trade": 0.02})
    assert len(sent) == 2 and sent[0][2] == sent[1][2]          # same subject -> notify emails once a UTC day


def test_alert_failure_never_raises_into_the_order(monkeypatch):
    import ig_shim
    def boom(*a, **k): raise RuntimeError("x")
    monkeypatch.setattr("notify.alert_system_error", boom)
    assert ig_shim.sizing_sanity_check("AXON", {"balance": 540.0, "available": 78.5, "risk_amount": 1.57}, {}) is False


# --- P-04: every post-limit miss is mailed once a day (360.AX / AAPL 2026-11-11 were silent SIZE_ZERO rows) ------
def _miss(monkeypatch, reason, **kw):
    import notify
    mails = []
    monkeypatch.setattr("trade_email.send_simple_email", lambda subj, text, html=None, recipients=None, **k: mails.append(subj) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr("db_pool.get_db", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    notify._EMAILED_NO_DB.clear()
    notify.alert_missed_trade("AAPL", "BUY", reason, "", **kw)
    notify.alert_missed_trade("AAPL", "BUY", reason, "", **kw)      # same day again: no second mail
    return mails


NO_EPIC = ("AAPL: calculated size is 0 because no IG epic was found -- get_epic could not match this instrument "
           "to an IG market by name and price, so no order can be placed.")


def test_size_zero_miss_after_the_limits_is_mailed_once(monkeypatch):
    m = _miss(monkeypatch, NO_EPIC, email=True)
    assert len(m) == 1 and "AAPL" in m[0]


def test_size_zero_miss_from_other_callers_stays_silent(monkeypatch):
    assert _miss(monkeypatch, NO_EPIC) == []


def test_account_too_small_is_never_mailed_one_by_one(monkeypatch):
    assert _miss(monkeypatch, "AAPL: account too small for IG's minimum size", email=True) == []


# --- specialist additions: DB-up dedupe, recipients, classes, exceptions, caller wiring -------------------------
class _FakeDB:
    def __init__(self, occ): self.occ = occ
    def run(self, sql, **k):
        if "insert into missed_trade_email" in sql:          # P-154: the claim succeeds only on the day's first occurrence
            return [[1]] if self.occ == 1 else []
        return [[self.occ]]
    def close(self): pass


def _miss_db(monkeypatch, reason, occ, **kw):
    import notify
    mails = []
    monkeypatch.setattr("trade_email.send_simple_email",
                        lambda subj, text, html=None, recipients=None, **k: mails.append((subj, text, recipients)) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr("db_pool.get_db", lambda: _FakeDB(occ))
    notify._EMAILED_NO_DB.clear()
    notify.alert_missed_trade("AAPL", "BUY", reason, "", **kw)
    return mails


def test_db_up_first_occurrence_mails_repeat_does_not(monkeypatch):
    assert len(_miss_db(monkeypatch, NO_EPIC, 1, email=True)) == 1
    assert _miss_db(monkeypatch, NO_EPIC, 2, email=True) == []


def test_mail_goes_to_the_order_users_address_and_carries_the_reason(monkeypatch):
    m = _miss_db(monkeypatch, NO_EPIC, 1, email=True, recipients=["u@x.com"])
    assert m[0][2] == ["u@x.com"] and NO_EPIC in m[0][1] and "NO_EPIC" in m[0][0]


def test_insufficient_funds_and_other_do_the_documented_thing(monkeypatch):
    assert _miss_db(monkeypatch, "INSUFFICIENT_FUNDS on AAPL", 1, email=True) == []
    assert len(_miss_db(monkeypatch, "something unclassifiable", 1, email=True)) == 1      # OTHER is mailed
    assert len(_miss_db(monkeypatch, "AAPL: over the risk cap -- x", 1)) == 1              # RISK_CAP path unchanged


def test_mail_failure_never_raises_into_the_order(monkeypatch):
    import notify
    monkeypatch.setattr("trade_email.send_simple_email", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("smtp")))
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr("db_pool.get_db", lambda: _FakeDB(1))
    notify.alert_missed_trade("AAPL", "BUY", NO_EPIC, "", email=True)


def test_only_the_post_limit_caller_mails_and_never_the_manual_button():
    import ast, pathlib
    counts = {}
    for f in pathlib.Path(".").glob("*.py"):
        if f.name.startswith("test_"):
            continue
        n = 0
        for node in ast.walk(ast.parse(f.read_text(encoding="utf8", errors="ignore"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "alert_missed_trade":
                for kw in node.keywords:
                    if kw.arg == "email" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                        n += 1
        if n:
            counts[f.name] = n
    # ig_shim mails: the post-limit miss (P-04, not for the manual button) and, owner 2026-11-14, every failed order
    # request in place_working_order (IG 4xx refusal, a rejection, the unconfirmed-outcome check, a failed record write): money may be live at IG, and
    # the email carries the order so the user can place it. 2026-11-30: the WATCHING-refusal email (_promote_watching_order, order hold)
    # (once a day, deduped); P-118 (owner 2026-12-11): the market-gate fail-closed refusal (_refuse_on_gate, capped).
    # P-368: the refusal when the login/profile bindings cannot be read (not for the manual button).
    # P-407: the no-epic refusal of a market or working order (_alert_no_epic).
    # 1 + 4 + 1 + 1 + 1 + 1 = 9. Nothing else mails per occurrence.
    assert counts == {"ig_shim.py": 9}, counts
    # WEB_MANUAL ("Create an order") is shown the reason on the page: it is not also mailed.
    assert 'email=(session_name != "WEB_MANUAL")' in pathlib.Path("ig_shim.py").read_text(encoding="utf8")


# --- P-288: an ABORTED pass is emailed to the account holder (P-143 "C", P-144 "A", P-145 "B") --------------------------
HOLDER = ["holder@example.invalid"]
# What a driver can say: a host, a user and a password. None of it may reach a log, a subject or the summary.
_CRED = ('connection to server at "aws-0-eu-west-2.pooler.supabase.com" (3.8.1.2) failed: password authentication failed '
         'for user "postgres.abcdefgh" ' + "padding " * 60 + "password=hunter2")


def _wire_abort(monkeypatch, recipients=HOLDER, sends=True):
    """The real run_bridge over the real MET report trigger (test_bridge_report_triggers), the REAL duplicate guard over
    a database and an IG that the test breaks. Returns (mails, placed)."""
    import account_scope, ig_shim
    import test_bridge_report_triggers as trg
    real_working, real_ordered = order_bridge._already_working, order_bridge._ordered_triggers
    placed = trg._wire(monkeypatch, [trg.MET_SCAN], {"MET": [trg.MET_SETUP]})
    monkeypatch.setattr(order_bridge, "_already_working", real_working)
    monkeypatch.setattr(order_bridge, "_ordered_triggers", real_ordered)
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda owner=None: ["p1"])
    monkeypatch.setattr(account_scope, "row_identities", lambda owner=None: ["Alex", "p1"])
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db([]))
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda profile: recipients)
    mails = []
    monkeypatch.setattr("notify._email_alert", lambda subject, text, **k: mails.append((subject, text, k)) or sends)
    return mails, placed


def _fail(monkeypatch, target, exc):
    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(target, boom)


class _GuardDb:
    """The database fails only on the statement holding `needle`."""
    def __init__(self, needle, exc): self.needle, self.exc = needle, exc
    def run(self, sql, **kw):
        if self.needle in " ".join(sql.split()):
            raise self.exc
        return []
    def close(self): pass


def _fail_sql(monkeypatch, needle, exc):
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _GuardDb(needle, exc))


def test_an_ig_login_pause_mails_the_holder_the_met_order_and_places_nothing(monkeypatch, caplog):
    import ig_shim
    mails, placed = _wire_abort(monkeypatch)
    block = {"since": "2026-12-22 05:00 UTC", "reason": "HTTP 403", "last_try": 0, "count": 1, "status": 403}
    _fail(monkeypatch, "ig_shim.get_working_orders", ig_shim.IGLoginBlocked(block))
    with caplog.at_level("DEBUG"):
        assert order_bridge.main() == 1
    assert placed == []
    (subject, text, kw), = mails
    assert kw == {"bucket": "bridge_abort_emails", "cap": 3, "reserved": True, "kind": "order_not_placed",
                  "recipients": HOLDER}
    assert re.fullmatch(r"Order Bridge pass ABORTED -- no order placed \(IG logins paused\): 1 report trigger\(s\) -- "
                        r"MET \[[0-9a-f]{8}\]", subject), subject
    assert text.startswith("Cause: working orders guard: IG logins paused (IGLoginBlocked)\n")
    assert "check IG's working orders and positions" in text
    for line in ("Instrument: MET", "Direction: BUY", "Entry (order level): 98.449997", "Stop level: 97.464684",
                 "Take-profit (limit): 105.614998"):
        assert line in text, line
    diag, = [l for l in text.splitlines() if l.startswith(log_mask.DIAGNOSTIC_LABEL)]
    assert "IG logins paused since 2026-12-22 05:00 UTC" in diag and "next test login after" in diag
    abort_line, = [r.getMessage() for r in caplog.records if "ABORTED before placing" in r.getMessage()]
    assert abort_line == ("bridge: ABORTED before placing any order - working orders guard: IG logins paused "
                          "(IGLoginBlocked)")
    assert "paused since" not in caplog.text


_DB_ERROR = DatabaseError({"S": "FATAL", "C": "28P01", "M": _CRED})


@pytest.mark.parametrize("breaks,label,cls", [
    (lambda mp: _fail_sql(mp, "select distinct ticker from working_orders", _DB_ERROR),
     "working orders guard: database unreadable (DatabaseError, SQLSTATE 28P01)", "database unreadable"),
    (lambda mp: _fail_sql(mp, "select ticker, direction, placed_at", _DB_ERROR),
     "order history guard: database unreadable (DatabaseError, SQLSTATE 28P01)", "database unreadable"),
    (lambda mp: _fail(mp, "ig_shim.get_working_orders", ConnectionError(_CRED)),
     "working orders guard: IG unreadable (ConnectionError)", "IG unreadable"),
    (lambda mp: _fail(mp, "ig_shim.get_open_positions", ConnectionError(_CRED)),
     "positions guard: IG unreadable (ConnectionError)", "IG unreadable"),
    (lambda mp: _fail(mp, "account_scope.row_identities", RuntimeError(_CRED)),
     "duplicate guard: unexpected error (RuntimeError)", "unexpected error"),
    (lambda mp: _fail(mp, "trading_limits.login_for_profile", RuntimeError(_CRED)),
     "candidates guard: unexpected error (RuntimeError)", "unexpected error"),
    (lambda mp: _fail(mp, "hvf_web.server.report_order_sigs", DatabaseError({"C": "57014", "M": _CRED})),
     "report guard: report unreadable (DatabaseError, SQLSTATE 57014)", "report unreadable"),
], ids=["table", "history", "ig_orders", "ig_positions", "unexpected_guard", "unexpected_candidates", "report"])
def test_each_failed_guard_is_named_and_its_words_reach_only_the_email_body(monkeypatch, caplog, breaks, label, cls):
    mails, placed = _wire_abort(monkeypatch)
    breaks(monkeypatch)
    with caplog.at_level("DEBUG"):
        summary = order_bridge.run_bridge()
    assert placed == [] and summary["aborted"] == label
    (subject, text, kw), = mails
    assert f"({cls})" in subject
    diag, = [l for l in text.splitlines() if l.startswith(log_mask.DIAGNOSTIC_LABEL)]
    assert "password authentication failed" in diag and len(diag.split("): ", 1)[1]) <= 200
    for secret in ("hunter2", "supabase", "postgres.abcdefgh", "3.8.1.2"):
        assert secret not in text, secret
    public = caplog.text + str(summary)
    for word in ("password authentication", "hunter2", "supabase"):
        assert word not in public and word not in subject, word
    abort_line, = [r.getMessage() for r in caplog.records if "ABORTED before placing" in r.getMessage()]
    assert abort_line.endswith(label) and "MET" not in abort_line


@pytest.mark.parametrize("records,cls", [(None, "snapshot unreadable"), ([], "snapshot empty")])
def test_a_snapshot_abort_is_mailed_with_no_candidate_list(monkeypatch, caplog, records, cls):
    import scanner_snapshot_store
    mails, _ = _wire_abort(monkeypatch)
    if records is None:
        _fail(monkeypatch, "scanner_snapshot_store.load_snapshot", OSError(_CRED))
        monkeypatch.setattr(order_bridge, "_SNAPSHOT", "no_such_dir/snapshot.json")
    else:
        monkeypatch.setattr(scanner_snapshot_store, "load_snapshot", lambda p: {"records": records})
    with caplog.at_level("DEBUG"):
        summary = order_bridge.run_bridge()
    (subject, text, kw), = mails
    assert subject == f"Order Bridge pass ABORTED -- no order placed ({cls})"
    assert summary["aborted"].startswith(f"candidates guard: {cls} (")
    assert "No candidate list could be built" in text and "ORDER DETAILS" not in text
    assert "password authentication" not in caplog.text and "hunter2" not in caplog.text


def test_no_trading_profile_is_its_own_class(monkeypatch):
    import account_scope
    mails, _ = _wire_abort(monkeypatch)
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda owner=None: [])
    assert order_bridge.run_bridge()["aborted"] == \
        "trading profile guard: no trading profile (IdentityUnresolved)"
    assert "Diagnostic" not in mails[0][1]


def test_every_raise_site_in_the_source_has_a_class():
    src = pathlib.Path("hvf_web/order_bridge.py").read_text(encoding="utf8")
    sites = re.findall(r'raise IdentityUnresolved\(\s*f?"([^"]{12,}?)["{]', src)
    assert len(sites) >= 8, sites
    for message in sites:
        assert order_bridge._abort_class(message)[0] != "unclassified", message


def _ready_and_triggers(monkeypatch, triggers):
    """_candidates returns the given (ticker, direction) triggers and two READY setups; the guard then fails."""
    cands = [dict(ticker=t, _sig=dict(SIG(t), direction=d), current_price=10) for t, d in triggers]
    cands += [dict(ticker=t, direction="BULL", status="READY", entry=10, stop=9, target=12) for t in ("RDY1", "RDY2")]
    monkeypatch.setattr(order_bridge, "_candidates", lambda login=None: cands)


def _subject_for(monkeypatch, triggers):
    mails, _ = _wire_abort(monkeypatch)
    _ready_and_triggers(monkeypatch, triggers)
    _fail(monkeypatch, "ig_shim.get_working_orders", ConnectionError("x"))
    order_bridge.run_bridge()
    (subject, text, _), = mails
    return subject, text


def test_only_report_triggers_are_listed_and_ready_setups_are_counted(monkeypatch):
    subject, text = _subject_for(monkeypatch, [("AAA", "BUY")])
    assert "Instrument: AAA" in text and "RDY" not in text + subject
    assert ("2 READY setup(s) not listed: not Scanner Report triggers; your limits and Markets Admin were not "
            "checked") in text


def test_a_changed_trigger_set_has_a_new_subject_so_it_is_not_dropped_as_a_duplicate(monkeypatch):
    base = [("AAA", "BUY"), ("BBB", "BUY"), ("CCC", "BUY"), ("DDD", "BUY")]
    first = _subject_for(monkeypatch, base)[0]
    assert _subject_for(monkeypatch, list(reversed(base)))[0] == first, "the same set must be the same subject"
    assert _subject_for(monkeypatch, base[:3] + [("EEE", "BUY")])[0] != first
    assert _subject_for(monkeypatch, base[:3] + [("DDD", "SELL")])[0] != first
    assert "4 report trigger(s) -- AAA, BBB, CCC +1 more [" in first


def test_the_subject_is_cut_at_200_and_keeps_the_set_hash(monkeypatch):
    long_ = [(c * 100, "BUY") for c in "ABC"]
    a, b = _subject_for(monkeypatch, long_)[0], _subject_for(monkeypatch, long_ + [("D", "BUY")])[0]
    assert len(a) == 200 and len(b) == 200 and a != b and re.search(r" \[[0-9a-f]{8}\]$", a)


def test_with_no_holder_address_the_error_words_are_left_out_and_it_says_so(monkeypatch):
    mails, _ = _wire_abort(monkeypatch, recipients=None)
    _fail(monkeypatch, "ig_shim.get_working_orders", ConnectionError(_CRED))
    order_bridge.run_bridge()
    (subject, text, kw), = mails
    assert kw["recipients"] is None and "password authentication" not in text
    assert "The error's own words are left out" in text and "Instrument: MET" in text


def test_a_withheld_abort_email_is_an_error_naming_the_count_and_no_ticker(monkeypatch, caplog):
    mails, _ = _wire_abort(monkeypatch, sends=False)
    _fail(monkeypatch, "ig_shim.get_working_orders", ConnectionError("x"))
    with caplog.at_level("INFO"):
        assert order_bridge.main() == 1
    line, = [r for r in caplog.records if "was not sent" in r.getMessage()]
    assert line.levelname == "ERROR" and "1 report trigger(s) unordered" in line.getMessage()
    assert "MET" not in line.getMessage()


def test_a_failed_abort_email_is_logged_by_type_and_the_pass_still_exits_1(monkeypatch, caplog):
    _wire_abort(monkeypatch)
    _fail(monkeypatch, "ig_shim.get_working_orders", ConnectionError("x"))
    _fail(monkeypatch, "notify._email_alert", RuntimeError("smtp password=hunter2"))
    assert order_bridge.main() == 1
    assert ("the ABORTED-pass email failed (RuntimeError) -- 1 report trigger(s) unordered; cause was: "
            "working orders guard: IG unreadable (ConnectionError)") in caplog.text
    assert "hunter2" not in caplog.text


@pytest.mark.parametrize("in_actions", [False, True])
def test_a_withheld_alert_never_prints_the_diagnostic_but_keeps_it_in_email_log(monkeypatch, caplog, in_actions):
    """P-145 "never in a log" (security 1b): the real _email_alert with no sender, so the alert is withheld."""
    import notify, trade_email
    kept = []
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: kept.append(k["body"]) or "ref1")
    monkeypatch.setattr(log_mask, "in_actions", lambda: in_actions)
    for name in ("RESEND_API_KEY", "YAHOO_USER", "YAHOO_APP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    body = f"Cause: x\n\n{log_mask.DIAGNOSTIC_LABEL}: RuntimeError: secretwords\nInstrument: AAA\n"
    with caplog.at_level("DEBUG"):
        assert notify._email_alert("S", body) is False
    assert "secretwords" not in caplog.text and kept == [body]
    assert ("Instrument: AAA" in caplog.text) is (not in_actions)
