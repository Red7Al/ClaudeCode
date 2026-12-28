"""P-160 (owner 2026-12-17: "the inbox is alerts from tihs system so the logs should contain all that ops need"): every
email, sent or not, leaves one public log line and one email_log row; a withheld alert logs its body; one daily count
with places kept back for reserved alerts; a Cron Watch alert that did not go is tried again. The REAL senders,
record_email, _email_alert and run_cron_watch.check run; only the network, the database and app_config are fakes."""
import ast
import datetime as dt
import json
import logging
import pathlib
import types

import pytest

import log_mask
import notify
import run_cron_watch as cw
import trade_email

_REAL_ALLOWED = trade_email.email_allowed
_REAL_STORE = getattr(trade_email, "_store_email_log", None)   # before conftest's in-memory one replaces it
ROOT = pathlib.Path(__file__).parent
HOLDER = "holder@example.invalid"
SECRET = "SECRET-SUBJECT ZZQX"


class _Answer:
    def __init__(self, status):
        self.status_code, self.text = status, "the domain is not verified" if status == 403 else "{}"


@pytest.fixture
def mail(monkeypatch):
    """The real send path: Resend's HTTP answer is `mail["status"]`, there is no Yahoo login, app_config is a dict."""
    import config_store
    w = {"status": 200, "sent": [], "store": {}, "db_up": True}

    def post(url, **k):
        if w["status"] < 300:
            w["sent"].append(k["json"])
        return _Answer(w["status"])

    def set_value(key, value, updated_by=""):
        if w["db_up"]:
            w["store"][key] = value
        return w["db_up"]

    monkeypatch.setattr(trade_email.requests, "post", post)
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(config_store, "get_value", lambda k, d="", **kw: w["store"].get(k, d))
    monkeypatch.setattr(config_store, "set_value", set_value)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: False)          # Slack
    monkeypatch.setattr(notify, "_ALERTED_NO_DB", set())
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    for name in ("YAHOO_USER", "YAHOO_APP_PASSWORD", "GITHUB_WORKFLOW", "GITHUB_ACTIONS"):    # CI sets the last two
        monkeypatch.delenv(name, raising=False)
    return w


def _subjects(w):
    return [p["subject"] for p in w["sent"]]


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("email ")]


def _fill(w, n, bucket="alert_emails"):
    for i in range(n):
        assert notify._email_alert(f"ordinary {bucket} {i}", "b", bucket=bucket) is True


# ---- every exit is recorded ------------------------------------------------------------------------------------------

def test_a_sent_email_leaves_one_public_line_without_subject_or_address_and_one_row(mail, email_rows, caplog,
                                                                                   monkeypatch):
    monkeypatch.setenv("GITHUB_WORKFLOW", "Order Bridge")
    with caplog.at_level(logging.INFO):
        assert trade_email.send_simple_email(SECRET, "body", recipients=[HOLDER], kind="order_not_placed") is True
    (row,) = email_rows
    (line,) = _lines(caplog)
    assert line == f"email sent kind=order_not_placed job=Order Bridge to=account holder ref={row['ref']}"
    assert len(row["ref"]) == 8 and int(row["ref"], 16) >= 0
    assert (row["outcome"], row["subject"], row["cause"], row["rcpt_class"]) == ("sent", SECRET, "", "account holder")
    assert SECRET not in caplog.text and HOLDER not in caplog.text
    assert log_mask.mask(line) == line, "the public log's mask leaves the line readable"


def test_a_refused_send_by_resend_is_recorded_failed_with_its_cause(mail, email_rows, caplog):
    mail["status"] = 403
    with caplog.at_level(logging.INFO):
        assert trade_email.send_simple_email("s", "t", kind="data_quality") is False
    (row,) = email_rows
    assert row["outcome"] == "failed" and "Resend API 403: the domain is not verified" in row["cause"]
    assert _lines(caplog) == [f"email failed kind=data_quality job=website to=owner list ref={row['ref']}"]
    assert "No email sender configured" not in caplog.text, "a sender is configured: the cause is its refusal"


def test_no_sender_and_refused_are_recorded(mail, email_rows, monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY")
    assert trade_email.send_simple_email("s", "t") is False
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: False)
    assert trade_email.send_simple_email("s", "t") is False
    assert trade_email.send_trade_email("IWG.L", "BUY", {}, {"level": 1}) is False
    assert [(r["kind"], r["outcome"]) for r in email_rows] == [
        ("unclassified", "no-sender"), ("unclassified", "refused"), ("trade", "refused")]


def test_a_send_that_raises_is_recorded_failed_with_the_exception(mail, email_rows, monkeypatch):
    def down(*a, **k):
        raise ConnectionError("no route to Resend")
    monkeypatch.setattr(trade_email.requests, "post", down)
    assert trade_email.send_simple_email("s", "t") is False
    assert email_rows[0]["outcome"] == "failed" and "ConnectionError: no route to Resend" in email_rows[0]["cause"]


def test_the_trade_email_goes_through_the_one_sender_with_its_charts(mail, email_rows, monkeypatch, caplog):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(trade_email, "_investment_case", lambda *a, **k: ("text", "<p>case</p>"))
    monkeypatch.setattr(trade_email, "build_charts", lambda *a: [("c1", "price.png", b"png")])
    with caplog.at_level(logging.INFO):
        assert trade_email.send_trade_email("IWG.L", "BUY", {}, {"level": 7}, recipients=[HOLDER]) is True
    (payload,) = mail["sent"]
    assert [a["filename"] for a in payload["attachments"]] == ["price.png"] and "cid:c1" in payload["html"]
    assert [(r["kind"], r["outcome"]) for r in email_rows] == [("trade", "sent")]
    assert HOLDER not in caplog.text


def test_a_log_row_that_cannot_be_written_never_stops_the_send(mail, monkeypatch, caplog):
    import db_pool
    asked = []

    def get_db(**k):
        asked.append(k)
        raise ConnectionError("Supabase is down")
    monkeypatch.setattr(trade_email, "_store_email_log", _REAL_STORE)
    monkeypatch.setattr(db_pool, "get_db", get_db)
    with caplog.at_level(logging.WARNING):
        assert trade_email.send_simple_email("s", "t", kind="bounce") is True
    assert asked == [{"timeout": 5, "attempts": 1}]
    assert "email_log row not written" in caplog.text and "ConnectionError: Supabase is down" in caplog.text


@pytest.mark.parametrize("web", [False, True])
def test_the_row_goes_into_a_private_table_the_website_never_creates(mail, monkeypatch, web):
    import db_pool
    import schema_once
    run, ensured = [], []
    db = types.SimpleNamespace(run=lambda sql, **k: run.append((sql, k)), close=lambda: None)
    monkeypatch.setattr(trade_email, "_store_email_log", _REAL_STORE)
    monkeypatch.setattr(db_pool, "get_db", lambda **k: db)
    monkeypatch.setattr(schema_once, "ensure", lambda d, name, ddl: ensured.extend(ddl))
    monkeypatch.setenv("HVF_WEB_TIER", "1" if web else "0")
    ref = trade_email.record_email("reset_code", "subj", [HOLDER], "sent")
    (sql, row), = run
    assert sql.startswith("insert into email_log ")
    assert row == {"ref": ref, "kind": "reset_code", "job": "website", "rcpt_class": "user", "outcome": "sent",
                   "subject": "subj", "cause": "", "body": ""}
    if web:
        assert ensured == []
    else:
        assert ensured[0].startswith("create table if not exists email_log")
        assert "alter table email_log enable row level security" in ensured


def test_one_connect_attempt_does_not_wait_out_a_full_pool(monkeypatch):
    import db_pool
    tries, waits = [], []

    def full(**k):
        tries.append(1)
        raise RuntimeError("EMAXCONNSESSION max clients reached")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("SUPABASE_USER", "u")
    monkeypatch.setenv("SUPABASE_DB_PASSWORD", "p")
    monkeypatch.setattr(db_pool.pg8000.native, "Connection", full)
    monkeypatch.setattr(db_pool.time, "sleep", waits.append)
    monkeypatch.setattr(db_pool.time, "monotonic", lambda: 100.0 + len(tries))
    with pytest.raises(RuntimeError):
        db_pool._connect_with_retry(5, 1)
    assert len(tries) == 1 and waits == []


def test_every_caller_of_the_one_sender_says_what_the_email_is():
    bad = []
    for path in list(ROOT.glob("*.py")) + list((ROOT / "hvf_web").glob("*.py")):
        if path.name.startswith("test_") or path.name == "conftest.py":
            continue
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "send_simple_email":
                kind = [k.value for k in n.keywords if k.arg == "kind"]
                literal = kind and isinstance(kind[0], ast.Constant)
                passed_down = path.name == "notify.py" and kind and isinstance(kind[0], ast.Name)
                if not (literal or passed_down):
                    bad.append(f"{path.name}:{n.lineno}")
    assert bad == []


# ---- the day's one count ---------------------------------------------------------------------------------------------

def test_six_ordinary_then_a_reserved_alert_still_goes_and_ten_is_the_end(mail, email_rows):
    _fill(mail, 3)
    _fill(mail, 3, bucket="channel_alert_emails")
    assert notify._email_alert("seventh ordinary", "b", bucket="snapshot_emails") is False
    for i in range(4):
        assert notify._email_alert(f"reserved {i}", "b", reserved=True) is True
    assert notify._email_alert("reserved too many", "b", reserved=True) is False
    assert len(mail["sent"]) == notify.ALERT_EMAILS_PER_DAY == 10
    (key,) = mail["store"]
    assert key == f"alert_emails:{dt.datetime.now(dt.timezone.utc):%Y-%m-%d}"
    assert [r["outcome"] for r in email_rows].count("capped") == 2


def test_a_bucket_still_has_its_own_cap(mail):
    assert notify._email_alert("a", "b", bucket="x", cap=1) is True
    assert notify._email_alert("b", "b", bucket="x", cap=1, reserved=True) is False
    assert notify._email_alert("b", "b", bucket="y", cap=1) is True


def test_a_pause_start_is_once_a_day_but_never_capped_or_counted(mail, monkeypatch):
    import ig_shim
    _fill(mail, 6)
    for _ in range(2):
        ig_shim._pause_email("IG logins paused", "t", "HTTP 403", once_a_day=True, counted=False)
    assert _subjects(mail).count("IG logins paused") == 1
    assert notify._email_alert("reserved", "b", reserved=True) is True, "7 counted so far, not 8"


def test_outside_actions_a_withheld_alert_logs_its_subject_and_body_and_stores_them(mail, email_rows, caplog):
    _fill(mail, 6)
    body = "Job failed\nZZQX BUY at entry 12.5\n" + "x" * 9000
    with caplog.at_level(logging.INFO):
        assert notify._email_alert("ordinary alert_emails 0", "b", kind="system_alert") is False
        assert notify._email_alert("new one", body, kind="system_alert") is False
    assert [r["outcome"] for r in email_rows[-2:]] == ["duplicate", "capped"]
    assert email_rows[-1]["body"] == body[:8000] and email_rows[-1]["subject"] == "new one"
    assert f": new one (kind=system_alert ref={email_rows[-1]['ref']})\nalert body (not sent):\nJob failed" in caplog.text
    assert "ZZQX BUY at entry 12.5" in caplog.text


def test_only_a_withheld_alert_stores_a_body(mail, email_rows):
    assert notify._email_alert("goes", "BODY") is True
    mail["status"] = 500
    assert notify._email_alert("fails", "BODY") is False
    assert [r.get("body") for r in email_rows] == ["", ""]


BUCKETS = ("alert_emails", "channel_alert_emails", "cron_watch_emails", "snapshot_emails", "ig_login_fault_emails",
           "ig_allowance_emails", "ig_deny_emails")


@pytest.mark.parametrize("bucket", BUCKETS)
def test_in_actions_no_outcome_of_any_bucket_logs_a_subject_or_a_body(mail, email_rows, caplog, monkeypatch, bucket):
    """Security 2026-12-17: the Actions log is public. Every outcome and every outage path of one bucket."""
    import config_store
    import db_pool
    import ig_shim
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    subject, body = "SUBJ-ZZQX {}", "BODYLINE Zzqx plc closed, deal DIAAAAAAAAAA1"

    def alert(n, **kw):
        kw.setdefault("bucket", bucket)
        return notify._email_alert(subject.format(n), body, recipients=kw.pop("recipients", None), **kw)

    def pause(n):          # ig_shim's own two log lines about an email that did not go
        ig_shim._pause_email(subject.format(n), body, "HTTP 403", once_a_day=True, bucket=bucket)

    with caplog.at_level(logging.DEBUG):
        assert alert("sent") is True
        assert alert("sent") is False                                     # duplicate
        assert alert("capped", cap=1) is False                            # capped
        mail["status"] = 500
        assert alert("failed", recipients=[HOLDER]) is False              # failed, claim released
        pause("pause-failed")
        pause("sent")                                                     # pause withheld
        real_set, writes = config_store.set_value, []
        monkeypatch.setattr(config_store, "set_value",
                            lambda *a, **k: writes.append(1) or (len(writes) == 1 and real_set(*a, **k)))
        assert alert("stuck") is False                                    # claim cannot be released
        mail["status"] = 200
        mail["db_up"] = False
        monkeypatch.setattr(config_store, "set_value", real_set)
        assert alert("outage") is True                                    # sending anyway
        assert alert("outage-second") is False                            # one per process
        monkeypatch.delenv("RESEND_API_KEY")
        assert alert("no-sender") is False
        monkeypatch.setenv("RESEND_API_KEY", "re_test")
        monkeypatch.setattr(trade_email, "email_allowed", _REAL_ALLOWED)

        def refuse(*a, **k):
            raise db_pool.LiveAccessRefused("email refused: test")
        monkeypatch.setattr(db_pool, "live_access", refuse)
        assert alert("refused") is False
        assert trade_email.send_simple_email(subject.format("direct"), body) is False
    assert {r["outcome"] for r in email_rows} == {"sent", "duplicate", "capped", "failed", "no-sender", "refused"}
    for secret in ("SUBJ", "ZZQX", "Zzqx", "BODYLINE", "DIAAAAAAAAAA1", HOLDER):
        assert secret not in caplog.text, secret
    withheld = [r for r in email_rows if r["body"]]
    assert withheld and all(r["body"] == body and r["subject"].startswith("SUBJ") for r in withheld)
    for r in withheld:
        assert f"(kind={r['kind']} ref={r['ref']})" in caplog.text


def test_a_database_error_that_quotes_the_row_is_not_copied_into_the_log(mail, monkeypatch, caplog):
    def reject(row):
        raise ValueError({"C": "23502", "M": "null value in column", "D": f"Failing row contains ({row['body']})"})
    monkeypatch.setattr(trade_email, "_store_email_log", reject)
    with caplog.at_level(logging.WARNING):
        trade_email.record_email("alert", "s", None, "capped", "why", body="BODYLINE")
    assert "23502 null value in column" in caplog.text and "BODYLINE" not in caplog.text


def test_the_order_not_placed_email_is_never_capped_and_a_failed_one_is_said(mail, email_rows, monkeypatch, caplog):
    import db_pool
    db = types.SimpleNamespace(run=lambda *a, **k: [[1]], close=lambda: None)
    monkeypatch.setattr(db_pool, "get_db", lambda *a, **k: db)
    _fill(mail, 6)
    mail["status"] = 500
    with caplog.at_level(logging.ERROR):
        notify.alert_missed_trade("ZZQX", "BUY", "no IG epic", recipients=[HOLDER], email=True)
    # P-154: one row for the order email (attempts joined in its cause), then one system alert naming the cause
    row = [r for r in email_rows if r["kind"] == "order_not_placed"][-1]
    assert row["outcome"] == "failed" and row["cause"].count("attempt") == 2
    assert email_rows[-1]["kind"] == "system_alert"
    assert "order-not-placed email NOT sent for ZZQX BUY" in caplog.text


# ---- Cron Watch ------------------------------------------------------------------------------------------------------

def _job(title, status, age_days=0.0):
    when = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=age_days)
    return {"raw_title": title, "title": title, "last_status": status, "workflow": "w.yml", "cron": "30 3 * * 1-6",
            "last_time": when.strftime("%Y-%m-%dT%H:%M:%SZ")}


@pytest.fixture
def cron(mail, monkeypatch):
    """The real check() over a job list and a saved state held in memory."""
    import hvf_web
    w = {"jobs": [], "state": {"statuses": {}, "stale": []}}
    mod = types.ModuleType("hvf_web.scheduled_jobs")
    mod.get_jobs = lambda force=False: {"jobs": w["jobs"]}
    monkeypatch.setattr(hvf_web, "scheduled_jobs", mod, raising=False)
    monkeypatch.setattr(cw, "_enabled_titles", lambda: None)
    monkeypatch.setattr(cw, "_state", lambda: dict(w["state"]["statuses"]))
    monkeypatch.setattr(cw, "_stale_titles", lambda: set(w["state"]["stale"]))
    monkeypatch.setattr(cw, "_save_state",
                        lambda statuses, stale=None: w.__setitem__("state", {"statuses": statuses,
                                                                            "stale": sorted(stale or ())}) or True)
    monkeypatch.setattr(notify, "alert_system_error", lambda **k: None)
    return w


def test_a_second_different_failing_job_the_same_day_sends(mail, cron):
    cron["jobs"] = [_job("Morning Chain", "failure")]
    cw.check()
    cron["jobs"] = [_job("Morning Chain", "failure"), _job("Order Bridge", "failure")]
    cw.check()
    assert _subjects(mail) == ["⚠ Scheduled jobs FAILING: Morning Chain", "⚠ Scheduled jobs FAILING: Order Bridge"]


def test_failing_and_stopped_are_one_email_naming_the_jobs_sorted(mail, cron):
    cron["jobs"] = [_job("Zeta", "failure"), _job("Alpha", "failure"), _job("Audit", "success", age_days=30)]
    cw.check()
    assert _subjects(mail) == ["⚠ Scheduled jobs FAILING: Alpha, Zeta; STOPPED RUNNING: Audit"]
    text = mail["sent"][0]["text"]
    assert "started failing" in text and "have not run recently enough" in text


def test_long_subjects_are_cut_and_still_differ():
    a, b = cw._subject("x" * 250 + "a"), cw._subject("x" * 250 + "b")
    assert len(a) <= 200 and a != b and cw._subject("short") == "short"


def test_cron_watch_is_reserved_so_it_goes_after_six_ordinary_alerts(mail, cron):
    _fill(mail, 6)
    cron["jobs"] = [_job("Morning Chain", "failure")]
    cw.check()
    assert _subjects(mail)[-1] == "⚠ Scheduled jobs FAILING: Morning Chain"


def test_a_withheld_cron_alert_is_tried_again(mail, cron):
    cron["jobs"] = [_job("Morning Chain", "failure"), _job("Audit", "success", age_days=30)]
    cron["state"]["statuses"] = {"Morning Chain": "success"}
    mail["status"] = 500
    cw.check()
    assert cron["state"] == {"statuses": {"Morning Chain": "success", "Audit": "success"}, "stale": []}
    mail["status"] = 200
    cw.check()
    assert _subjects(mail) == ["⚠ Scheduled jobs FAILING: Morning Chain; STOPPED RUNNING: Audit"]
    assert cron["state"] == {"statuses": {"Morning Chain": "failure", "Audit": "success"}, "stale": ["Audit"]}


def test_a_withheld_recovery_is_tried_again_without_losing_the_failure_told(mail, cron):
    cron["state"]["statuses"] = {"Morning Chain": "failure"}
    cron["jobs"] = [_job("Morning Chain", "success"), _job("Order Bridge", "failure")]
    _fill(mail, 6)                                       # ordinary places used: the recovery is withheld
    cw.check()
    assert cron["state"]["statuses"] == {"Morning Chain": "failure", "Order Bridge": "failure"}
    assert not any("RECOVERED" in s for s in _subjects(mail))


def test_with_the_database_down_the_one_email_carries_failing_and_stopped(mail, cron):
    mail["db_up"] = False
    cron["jobs"] = [_job("Morning Chain", "failure"), _job("Audit", "success", age_days=30)]
    cw.check()
    assert _subjects(mail) == ["⚠ Scheduled jobs FAILING: Morning Chain; STOPPED RUNNING: Audit"]


def test_a_stopped_reconciler_that_was_not_emailed_is_not_marked_told(mail, monkeypatch):
    import reconcile_fills
    import web_store
    store = {}
    monkeypatch.setattr(web_store, "read_json_store", lambda k: (True, None))
    monkeypatch.setattr(web_store, "load_json_store", lambda k: store.get(k))
    monkeypatch.setattr(web_store, "save_json_store", lambda k, v: store.__setitem__(k, v) or True)
    monkeypatch.setattr(reconcile_fills, "LIVE_FROM", "2000-01-01T00:00:00")
    monkeypatch.setattr(notify, "alert_system_error", lambda **k: None)
    _fill(mail, 6)
    mail["status"] = 500
    assert cw.check_reconcile() == 1 and store == {}
    mail["status"] = 200
    assert cw.check_reconcile() == 1                     # reserved: goes past the six
    assert store[cw.RECONCILE_STATE_KEY]["told"] is True
    assert cw.check_reconcile() == 0


def test_the_run_log_names_the_reconciler_apart_from_the_jobs(monkeypatch, caplog):
    monkeypatch.setattr(cw, "check", lambda **k: 0)
    monkeypatch.setattr(cw, "check_account_requests", lambda dry_run=False: 0)
    monkeypatch.setattr(cw, "check_reconcile", lambda dry_run=False: 1)
    monkeypatch.setattr(cw, "check_db_size", lambda dry_run=False: 0)
    monkeypatch.setattr("sys.argv", ["run_cron_watch.py"])
    with caplog.at_level(logging.ERROR):
        assert cw.main() == 1
    assert "IG reconciliation (not a scheduled job)" in caplog.text and "job(s) NEWLY" not in caplog.text


# ---- the other reserved alerts ---------------------------------------------------------------------------------------

def test_a_stale_snapshot_is_reserved_and_its_recovery_is_not(mail, monkeypatch):
    import check_snapshot_publication as chk
    monkeypatch.setattr(notify, "alert_system_error", lambda **k: None)
    _fill(mail, 6)
    chk._tell("recovered", "d", True)
    chk._tell("stale", "d", True, reserved=True)
    assert _subjects(mail)[6:] == ["stale"]


def test_an_ig_login_code_fault_is_reserved_and_recorded(mail, email_rows, monkeypatch):
    import ig_shim
    monkeypatch.setattr(ig_shim, "_try_login", lambda: ("error", "KeyError: 'x'", 0))
    _fill(mail, 6)
    assert ig_shim.login_for_job("price audit").startswith("IG LOGIN ERROR")
    assert _subjects(mail)[-1] == "IG login fault - price audit"
    assert email_rows[-1]["kind"] == "ig_login_fault"


def test_an_ig_login_fault_email_that_did_not_go_is_said(mail, monkeypatch, caplog):
    import ig_shim
    monkeypatch.setattr(ig_shim, "_try_login", lambda: ("error", "KeyError: 'x'", 0))
    mail["status"] = 500
    with caplog.at_level(logging.ERROR):
        ig_shim.login_for_job("price audit")
    assert "IG login fault email not sent for price audit: KeyError: 'x'" in caplog.text


def test_unaccounted_triggers_and_audit_findings_are_reserved():
    for path in ("hvf_web/order_bridge.py", "audit_trading_state.py"):    # conftest stubs the bridge's sender
        calls = [n for n in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8")))
                 if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "alert_system_error"]
        assert calls and all(any(k.arg == "reserved" and k.value.value is True for k in c.keywords) for c in calls), path


def test_a_paused_ig_login_is_a_warning_in_diagnostics_not_a_failure(monkeypatch):
    import ig_shim
    import run_diagnostics

    def paused():
        raise ig_shim.IGLoginBlocked({"since": "2026-12-17 05:00 UTC", "reason": "HTTP 403", "last_try": 0})
    monkeypatch.setattr(ig_shim, "get_account_balance", paused)
    r = ig_shim.health_check()
    assert r["status"] == "PAUSED" and r["error"]
    got = run_diagnostics.test_ig_health()
    assert got == run_diagnostics.warn("IG health", "IG logins are paused, so IG was not contacted", r["error"])
