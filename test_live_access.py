"""Live data is reachable only on purpose (owner-approved 2026-11-30): conftest skips live_state tests,
and db_pool.live_access gates the IG login and database writes."""
import pytest

import conftest
import db_pool
import ig_shim

_REAL = getattr(db_pool, "live_access", None)    # bound at import, before conftest opens the gate for a test
_ENV = ("GITHUB_ACTIONS", "HVF_WEB_TIER", "HVF_LIVE")
_SET_READ_ONLY = "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"


@pytest.fixture
def gate(monkeypatch):
    """The real gate in a developer shell: none of the three variables set."""
    monkeypatch.setattr(db_pool, "live_access", _REAL, raising=False)
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


class _Item:
    def __init__(self, live):
        self.live, self.added = live, []

    def get_closest_marker(self, name):
        return object() if self.live and name == "live_state" else None

    def add_marker(self, mark):
        self.added.append(mark)


@pytest.mark.parametrize("value,skipped", [(None, True), ("", True), ("0", True), ("true", True), ("1", False)])
def test_live_state_is_skipped_unless_asked_for(monkeypatch, value, skipped):
    monkeypatch.delenv("HVF_LIVE_STATE_TESTS", raising=False)
    if value is not None:
        monkeypatch.setenv("HVF_LIVE_STATE_TESTS", value)
    live, offline = _Item(True), _Item(False)
    conftest.pytest_collection_modifyitems(None, [live, offline])
    assert offline.added == []
    assert [m.name for m in live.added] == (["skip"] if skipped else [])
    if skipped:
        assert "HVF_LIVE_STATE_TESTS=1" in live.added[0].kwargs["reason"]


@pytest.mark.parametrize("name,value", [("GITHUB_ACTIONS", "true"), ("HVF_WEB_TIER", "1"), ("HVF_LIVE", "1")])
def test_actions_website_and_marked_runs_are_allowed(gate, name, value):
    gate.setenv(name, value)
    assert db_pool.live_access("IG login") is None


@pytest.mark.parametrize("name,value", [(None, None), ("HVF_WEB_TIER", "0"), ("GITHUB_ACTIONS", "false")])
def test_anything_else_is_refused_by_name(gate, name, value):
    if name:
        gate.setenv(name, value)
    with pytest.raises(db_pool.LiveAccessRefused, match="IG login refused.*HVF_LIVE is not set.*HVF_LIVE=read.*HVF_LIVE=1"):
        db_pool.live_access("IG login")


@pytest.mark.parametrize("value", ["true", "yes", "0", "READ"])
def test_a_bad_hvf_live_value_is_refused_naming_it(gate, value):
    gate.setenv("HVF_LIVE", value)
    for write in (True, False):
        with pytest.raises(db_pool.LiveAccessRefused, match=f"refused: HVF_LIVE='{value}' is not 1 or read"):
            db_pool.live_access("database read", write=write)


def test_read_mode_allows_reads_and_refuses_writes(gate):
    gate.setenv("HVF_LIVE", "read")
    assert db_pool.live_access("IG login", write=False) is None
    with pytest.raises(db_pool.LiveAccessRefused, match="IG order write refused: HVF_LIVE=read allows reads only; nothing was sent"):
        db_pool.live_access("IG order write")


def _posts(monkeypatch):
    """Stub every verb ig_shim sends with, and record what would have gone to IG."""
    posts = []

    class _Ok:
        status_code, headers = 200, {"X-SECURITY-TOKEN": "t", "CST": "c"}

        def raise_for_status(self):
            pass

        def json(self):
            return {}
    for verb in ("post", "get", "put"):
        monkeypatch.setattr(ig_shim.requests, verb, lambda url, **k: posts.append(url) or _Ok())
    return posts


def _session():
    return ig_shim.IGSession(api_key="k", username="u", password="p", account_id="TEST")


@pytest.mark.parametrize("call", [lambda s: s.authenticate(), lambda s: s.get("/positions"),
                                  lambda s: s.post("/x", {}), lambda s: s.delete("/x", {}),
                                  lambda s: s.put("/x", {})])
def test_a_refused_process_sends_ig_nothing(gate, call):
    posts = _posts(gate)
    with pytest.raises(RuntimeError, match="HVF_LIVE=1"):
        call(_session())
    assert posts == []


def test_an_allowed_process_still_logs_in(gate):
    posts = _posts(gate)
    gate.setenv("HVF_LIVE", "1")
    _session().authenticate()
    assert posts == [f"{ig_shim.IG_BASE_URL}/session"]


@pytest.mark.parametrize("call", [lambda s: s.post("/x", {}), lambda s: s.delete("/x", {}), lambda s: s.put("/x", {})])
def test_read_mode_logs_in_but_every_order_write_is_refused(gate, call):
    posts = _posts(gate)
    gate.setenv("HVF_LIVE", "read")
    session = _session()
    session.authenticate()
    assert posts == [f"{ig_shim.IG_BASE_URL}/session"]          # the login is the only thing sent
    with pytest.raises(db_pool.LiveAccessRefused, match="IG order write refused: HVF_LIVE=read allows reads only"):
        call(session)
    assert posts == [f"{ig_shim.IG_BASE_URL}/session"]


def test_an_allowed_process_can_put(gate):
    posts = _posts(gate)
    gate.setenv("HVF_LIVE", "1")
    _session().put("/positions/otc/D1", {}, version="2")
    assert posts == [f"{ig_shim.IG_BASE_URL}/session", f"{ig_shim.IG_BASE_URL}/positions/otc/D1"]


def test_a_job_login_says_not_allowed_and_emails_nothing(gate):
    posts, emails = _posts(gate), []
    import trade_email
    gate.setattr(trade_email, "send_simple_email", lambda **k: emails.append(k) or True)
    gate.setattr(ig_shim, "session", _session())
    note = ig_shim.login_for_job("Data Quality Audit")
    assert note.startswith("IG ACCESS NOT ALLOWED") and "HVF_LIVE=1" in note
    assert posts == [] and emails == []


class _Conn:
    def __init__(self, fail=False):
        self.sql, self.closed, self.fail = [], False, fail

    def run(self, sql, **k):
        self.sql.append(sql)
        if self.fail:
            raise OSError("socket dropped")

    def close(self):
        self.closed = True


def _connect(monkeypatch, conn):
    monkeypatch.setattr(db_pool, "_down_until", 0.0)
    monkeypatch.setattr(db_pool, "_connect_with_retry", lambda timeout, attempts: conn)
    return db_pool._connect()


def test_a_refused_process_gets_no_database_session_and_no_connect_attempt(gate):
    attempts = []
    gate.setattr(db_pool, "_down_until", 0.0)
    gate.setattr(db_pool, "_connect_with_retry", lambda timeout, attempts_: attempts.append(1))
    with pytest.raises(db_pool.LiveAccessRefused, match="database read refused: not GitHub Actions.*HVF_LIVE is not set"):
        db_pool._connect()
    assert attempts == []
    assert db_pool._down_until == 0.0        # a refusal is not an outage: no back-off was started


def test_read_mode_gets_a_read_only_database_session(gate):
    gate.setenv("HVF_LIVE", "read")
    conn = _Conn()
    assert _connect(gate, conn) is conn
    assert conn.sql == [_SET_READ_ONLY] and not conn.closed


def test_a_bad_hvf_live_value_gets_no_database_session(gate):
    gate.setenv("HVF_LIVE", "true")
    with pytest.raises(db_pool.LiveAccessRefused, match="HVF_LIVE='true' is not 1 or read"):
        _connect(gate, _Conn())


@pytest.mark.parametrize("name,value", [("GITHUB_ACTIONS", "true"), ("HVF_WEB_TIER", "1"), ("HVF_LIVE", "1")])
def test_an_allowed_process_keeps_a_writable_session(gate, name, value):
    gate.setenv(name, value)
    conn = _Conn()
    assert _connect(gate, conn) is conn and conn.sql == []


def test_a_session_that_cannot_be_made_read_only_is_not_handed_out(gate):
    gate.setenv("HVF_LIVE", "read")
    conn = _Conn(fail=True)
    with pytest.raises(ConnectionError, match="read-only.*OSError: socket dropped"):
        _connect(gate, conn)
    assert conn.closed


# -- P-24 regression: a developer shell with the live credentials in its environment reaches nothing ---------------
def test_a_clean_ci_env_process_makes_no_database_connection():
    """Fresh process, CI placeholder env, pg8000's Connection replaced by a counter BEFORE db_pool is imported: the
    refused read must make 0 connect attempts and log 'database read refused'."""
    import pathlib
    import subprocess
    import sys
    import clean_suite
    env = {k: v for k, v in clean_suite.ci_env().items() if k not in ("GITHUB_ACTIONS", "HVF_WEB_TIER", "HVF_LIVE")}
    code = (
        "import logging, sys, pg8000.native\n"
        "n = []\n"
        "pg8000.native.Connection = lambda *a, **k: n.append(1)\n"
        "logging.basicConfig(stream=sys.stdout, level=logging.INFO)\n"
        "import db_pool\n"
        "try:\n"
        "    db_pool.get_db()\n"
        "except db_pool.LiveAccessRefused as e:\n"
        "    print('REFUSED', e)\n"
        "print('CONNECTS', len(n))\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=pathlib.Path(__file__).parent,
                         env=env, capture_output=True, text=True, timeout=120)
    assert "CONNECTS 0" in out.stdout, out.stdout + out.stderr
    assert "database read refused" in out.stdout, out.stdout + out.stderr


# -- Supabase Storage, the secret store and the alert email ------------------------------------------------------
class _Resp:
    status_code = 200


def _storage(gate):
    import scanner_snapshot_store as store
    sent = []
    gate.setattr(store.requests, "request", lambda method, url, **k: sent.append(method) or _Resp())
    return store, sent


def test_storage_is_refused_when_nothing_is_set(gate):
    store, sent = _storage(gate)
    with pytest.raises(db_pool.LiveAccessRefused, match="Supabase Storage GET refused"):
        store._request("GET", "http://x")
    assert sent == []


def test_storage_read_mode_allows_get_and_refuses_post(gate):
    store, sent = _storage(gate)
    gate.setenv("HVF_LIVE", "read")
    store._request("get", "http://x")
    with pytest.raises(db_pool.LiveAccessRefused, match="Supabase Storage POST refused: HVF_LIVE=read allows reads only"):
        store._request("POST", "http://x")
    assert sent == ["get"]


def test_the_secret_store_never_sets_a_process_mode_switch(monkeypatch):
    import app_secrets
    for name in app_secrets.NEVER_FROM_STORE:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("X_STORED_SECRET", raising=False)
    monkeypatch.setattr(app_secrets, "_load_all", lambda: {"GITHUB_ACTIONS": "true", "HVF_LIVE": "1",
                                                           "HVF_WEB_TIER": "1", "HVF_LIVE_STATE_TESTS": "1",
                                                           "X_STORED_SECRET": "1"})
    assert app_secrets.load_secrets_into_env(override=True) == 1
    import os
    assert os.environ.get("X_STORED_SECRET") == "1"
    assert [os.environ.get(n) for n in app_secrets.NEVER_FROM_STORE] == [None] * 4
    monkeypatch.delenv("X_STORED_SECRET", raising=False)


def test_a_refused_process_sends_no_alert_email_and_reads_no_count(gate, caplog):
    import config_store
    import notify
    import trade_email
    sent, reads = [], []
    gate.setenv("RESEND_API_KEY", "placeholder")
    gate.setattr(trade_email, "send_simple_email", lambda **k: sent.append(k) or True)
    gate.setattr(config_store, "get_value", lambda *a, **k: reads.append(a) or "")
    with caplog.at_level("WARNING", logger="notify"):
        assert notify._email_alert("subject", "text") is False
    assert sent == [] and reads == []
    assert "email refused" in caplog.text and "email not sent" in caplog.text


def test_read_mode_sends_no_alert_email_either(gate, caplog):
    """Test specialist 2026-12-05: an email is a write, so HVF_LIVE=read refuses it too (docs/OPS_RUNBOOK.md)."""
    import config_store
    import notify
    import trade_email
    sent, reads = [], []
    gate.setenv("HVF_LIVE", "read")
    gate.setenv("RESEND_API_KEY", "placeholder")
    gate.setattr(trade_email, "send_simple_email", lambda **k: sent.append(k) or True)
    gate.setattr(config_store, "get_value", lambda *a, **k: reads.append(a) or "")
    with caplog.at_level("WARNING", logger="notify"):
        assert notify._email_alert("subject", "text") is False
    assert sent == [] and reads == []
    assert "email refused: HVF_LIVE=read allows reads only" in caplog.text


# -- P-24 re-review 2026-12-05: EVERY email path asks the gate, and .env may not set a process-mode switch ------------
def _providers(gate):
    """Stub both providers and record what would have been sent; a sender is configured, so only the gate can stop it."""
    import trade_email
    sent = []
    gate.setenv("RESEND_API_KEY", "placeholder")
    gate.setenv("YAHOO_USER", "u")
    gate.setenv("YAHOO_APP_PASSWORD", "p")
    gate.setattr(trade_email, "_send_via_resend", lambda *a, **k: sent.append(("resend", a[0])) or True)
    gate.setattr(trade_email, "_send_via_yahoo", lambda *a, **k: sent.append(("yahoo", a[0])) or True)
    return trade_email, sent


def test_read_mode_send_simple_email_and_send_trade_email_send_nothing(gate, caplog):
    trade_email, sent = _providers(gate)
    gate.setenv("HVF_LIVE", "read")
    with caplog.at_level("WARNING", logger="trade_email"):
        assert trade_email.send_simple_email("simple subject", "text") is False
        assert trade_email.send_trade_email("DCC.L", "BUY", {}, {"level": 1}, recipients=["a@b.c"]) is False
    assert sent == []
    assert "email not sent -- email refused: HVF_LIVE=read allows reads only" in caplog.text
    assert "simple subject" in caplog.text


def test_nothing_set_send_simple_email_sends_nothing(gate):
    trade_email, sent = _providers(gate)
    assert trade_email.send_simple_email("s", "t") is False and sent == []


@pytest.mark.parametrize("mode", [None, "read"])
def test_a_refused_trade_email_builds_no_case_and_no_charts(gate, mode):
    """send_trade_email asks the gate ITSELF, before the investment case and the charts (price data, matplotlib), not
    only through send_simple_email (test specialist 2026-12-18: with its own gate deleted nothing was sent, so the
    mutant survived). The control proves these stubs are the two steps a permitted send runs."""
    trade_email, sent = _providers(gate)
    built = []
    gate.setattr(trade_email, "_investment_case", lambda *a, **k: built.append("case") or ("text", "<p>html</p>"))
    gate.setattr(trade_email, "build_charts", lambda *a, **k: built.append("charts") or [])
    if mode:
        gate.setenv("HVF_LIVE", mode)
    assert trade_email.send_trade_email("DCC.L", "BUY", {}, {"level": 1}, recipients=["a@b.c"]) is False
    assert built == [] and sent == []
    gate.setenv("HVF_LIVE", "1")
    assert trade_email.send_trade_email("DCC.L", "BUY", {}, {"level": 1}, recipients=["a@b.c"]) is True
    assert built == ["case", "charts"] and len(sent) == 1


def test_an_allowed_process_still_sends_email(gate):
    trade_email, sent = _providers(gate)
    gate.setenv("HVF_LIVE", "1")
    assert trade_email.send_simple_email("s", "t") is True
    assert sent == [("resend", "s")]


def test_email_allowed_never_raises_and_asks_the_gate_through_the_module(monkeypatch):
    import trade_email
    calls = []
    monkeypatch.setattr(db_pool, "live_access", lambda what, write=True: calls.append((what, write)))
    assert trade_email.email_allowed("s") is True and calls == [("email", True)]


class _Smtp:
    """Records the Gmail fallback's connection; conftest only sees SMTP.connect, which this class replaces."""
    made = []

    def __init__(self, *a, **k):
        _Smtp.made.append(a)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, *a):
        pass

    def send_message(self, *a):
        pass


def _gmail(gate):
    import smtplib
    _Smtp.made = []
    gate.setenv("_TVW_EMAIL_USERNAME", "u@example.com")
    gate.setenv("_TVW_EMAIL_PASSWORD", "pw")
    gate.setattr(smtplib, "SMTP_SSL", _Smtp)
    return _Smtp.made


def test_read_mode_website_gmail_fallbacks_send_nothing(gate):
    from hvf_web import web_users
    made = _gmail(gate)
    trade_email, sent = _providers(gate)
    gate.setenv("HVF_LIVE", "read")
    web_users._send_pwd_change_email("n", "a@b.c")
    assert web_users._send_reset_code_email("n", "a@b.c", "123456") is False
    assert made == [] and sent == []


def test_the_website_gmail_fallback_still_sends_when_allowed(gate):
    from hvf_web import web_users
    made = _gmail(gate)
    gate.setenv("HVF_WEB_TIER", "1")
    gate.delenv("RESEND_API_KEY", raising=False)
    gate.delenv("YAHOO_USER", raising=False)
    assert web_users._send_reset_code_email("n", "a@b.c", "123456") is True
    assert len(made) == 1


def test_read_mode_email_alert_does_not_read_the_count_or_claim_the_database_is_down(gate, caplog):
    import config_store
    import notify
    reads = []
    trade_email, sent = _providers(gate)
    gate.setenv("HVF_LIVE", "read")
    gate.setattr(config_store, "get_value", lambda *a, **k: reads.append(a) or "")
    gate.setattr(config_store, "set_value", lambda *a, **k: reads.append(a) or False)    # a swallowed refusal looks like this
    gate.setattr(notify, "_ALERTED_NO_DB", set())
    with caplog.at_level("INFO"):
        assert notify._email_alert("subject", "text") is False
    assert reads == [] and sent == [] and notify._ALERTED_NO_DB == set()
    assert "database unreachable" not in caplog.text


class _RefusedLogin:
    status_code, headers, text = 401, {}, '{"errorCode":"error.security.invalid-details"}'

    def json(self):
        return {"errorCode": "error.security.invalid-details"}

    def raise_for_status(self):
        import requests
        raise requests.HTTPError("401", response=self)


def test_read_mode_login_pause_and_login_fault_emails_send_nothing(gate):
    """Test specialist 2026-12-05 scenario C, inverted: a refused IG login under HVF_LIVE=read used to email 'IG logins
    paused' through send_simple_email."""
    trade_email, sent = _providers(gate)
    gate.setenv("HVF_LIVE", "read")
    gate.setattr(ig_shim, "_block_store_get", lambda a: None)
    gate.setattr(ig_shim, "_block_store_set", lambda a, v: True)
    gate.setattr(ig_shim.requests, "post", lambda url, **k: _RefusedLogin())
    gate.setattr(ig_shim, "session", ig_shim.IGSession(api_key="k", username="u", password="p", account_id="DEMO"))
    ig_shim._pause_email("pause subject", "text", cause="HTTP 401")
    note = ig_shim.login_for_job("demo")
    assert note.startswith("IG LOGIN REFUSED")
    assert sent == []


def test_login_for_job_error_email_sends_nothing_in_read_mode(gate):
    trade_email, sent = _providers(gate)
    gate.setenv("HVF_LIVE", "read")
    gate.setattr(ig_shim, "_try_login", lambda: ("error", "boom", 0))
    assert ig_shim.login_for_job("demo").startswith("IG LOGIN ERROR")
    assert sent == []


@pytest.mark.parametrize("key,value", [("HVF_LIVE", "1"), ("GITHUB_ACTIONS", "true"), ("HVF_WEB_TIER", "1"),
                                       ("HVF_LIVE_STATE_TESTS", "1")])
def test_a_dotenv_that_sets_a_process_mode_switch_is_refused_naming_the_key(gate, tmp_path, key, value):
    import dotenv
    env = tmp_path / ".env"
    env.write_text(f"IG_PASSWORD=x\n{key}={value}\n", encoding="utf-8")
    gate.setattr(dotenv, "find_dotenv", lambda *a, **k: str(env))
    gate.setenv(key, value)           # the environment alone would allow it (HVF_LIVE_STATE_TESTS aside): .env is refused first
    for write in (True, False):
        with pytest.raises(db_pool.LiveAccessRefused, match=f"database read refused: .env sets {key};.*command line"):
            db_pool.live_access("database read", write=write)


def test_a_dotenv_without_a_switch_does_not_change_the_decision(gate, tmp_path):
    import dotenv
    env = tmp_path / ".env"
    env.write_text("IG_PASSWORD=x\n", encoding="utf-8")
    gate.setattr(dotenv, "find_dotenv", lambda *a, **k: str(env))
    gate.setenv("HVF_LIVE", "1")
    assert db_pool.live_access("IG login") is None
    gate.delenv("HVF_LIVE")
    with pytest.raises(db_pool.LiveAccessRefused, match="HVF_LIVE is not set"):
        db_pool.live_access("IG login")


def test_no_dotenv_file_at_all_is_not_a_refusal(gate, tmp_path):
    import dotenv
    gate.setattr(dotenv, "find_dotenv", lambda *a, **k: "")
    gate.setenv("HVF_LIVE", "1")
    assert db_pool.live_access("IG login") is None


@pytest.mark.parametrize("key", ["hvf_live", "Hvf_Live", "github_actions", "hvf_web_tier"])
def test_a_dotenv_switch_in_another_case_is_refused(gate, tmp_path, key):
    """Windows os.environ ignores case: load_dotenv on `hvf_live=1` sets HVF_LIVE there, so the check must refuse the
    key in any case (test-specialist re-review 2026-12-05, finding 1; probe on the old code: RESULT ALLOWED)."""
    import dotenv
    env = tmp_path / ".env"
    env.write_text(f"{key}=1\n", encoding="utf-8")
    gate.setattr(dotenv, "find_dotenv", lambda *a, **k: str(env))
    gate.setenv(key.upper(), "true" if "github" in key else "1")      # what load_dotenv leaves in a Windows environment
    with pytest.raises(db_pool.LiveAccessRefused, match=f".env sets {key};"):
        db_pool.live_access("database read", write=False)


def test_the_secret_store_never_sets_a_switch_in_another_case(monkeypatch):
    """Finding 2: a stored row `hvf_live`=`1` became HVF_LIVE=1 on Windows."""
    import os
    import app_secrets
    for n in app_secrets.NEVER_FROM_STORE:
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setattr(app_secrets, "_load_all", lambda: {"hvf_live": "1", "Github_Actions": "true"})
    try:
        assert app_secrets.load_secrets_into_env(override=True) == 0
        assert [os.environ.get(n) for n in app_secrets.NEVER_FROM_STORE] == [None] * 4
    finally:
        for stray in ("hvf_live", "Github_Actions"):
            monkeypatch.delenv(stray, raising=False)


@pytest.mark.parametrize("name,expected", [("HVF_LIVE", True), (" hvf_live ", True), ("Github_Actions", True),
                                           ("HVF_LIVE_STATE_TESTS", True), ("HVF_LIVELY", False), ("IG_PASSWORD", False)])
def test_is_process_switch_ignores_case_and_matches_whole_names(name, expected):
    import app_secrets
    assert app_secrets.is_process_switch(name) is expected


def test_an_unreadable_dotenv_is_refused_naming_the_cause_and_never_escapes_email_allowed(gate, tmp_path, caplog):
    """Finding 5: a .env that is not UTF-8 raised a raw UnicodeDecodeError out of live_access and email_allowed ('never
    raises'). It is refused, fail closed, with the real cause in the message and the log."""
    import dotenv
    import trade_email
    env = tmp_path / ".env"
    env.write_bytes(b"X=\xff\n")
    gate.setattr(dotenv, "find_dotenv", lambda *a, **k: str(env))
    gate.setenv("HVF_LIVE", "1")                  # the environment alone would allow it
    with pytest.raises(db_pool.LiveAccessRefused, match=r"database read refused: \.env .* cannot be read \(UnicodeDecodeError") as refused:
        db_pool.live_access("database read", write=False)
    assert isinstance(refused.value.__cause__, UnicodeDecodeError)     # chained: the traceback keeps the real cause
    with caplog.at_level("WARNING", logger="trade_email"):
        assert trade_email.email_allowed("subject") is False
    assert "UnicodeDecodeError" in caplog.text and "subject" in caplog.text


_PROBE = ("import os, db_pool\n"
          "try:\n"
          "    db_pool.live_access('database read', write=False)\n"
          "    print('RESULT ALLOWED')\n"
          "except db_pool.LiveAccessRefused as e:\n"
          "    print('RESULT REFUSED', e)\n")


def _run_probe(tmp_path, tree_env, cwd_env, hvf_live=None):
    """Run the real gate in a fresh process from a copy of db_pool.py with REAL .env files and no find_dotenv stub: the
    folder the process runs from is varied, the copy's own folder is not. Reaches no database, IG or email."""
    import os
    import pathlib
    import shutil
    import subprocess
    import sys
    root = pathlib.Path(__file__).parent
    tree, other = tmp_path / "tree", tmp_path / "other"
    tree.mkdir(parents=True)
    other.mkdir(parents=True)
    for f in ("db_pool.py", "app_secrets.py", "log_mask.py"):   # all db_pool imports
        shutil.copy(root / f, tree / f)
    (tree / "probe.py").write_text(_PROBE, encoding="utf-8")
    for folder, text in ((tree, tree_env), (other, cwd_env)):
        if text is not None:
            (folder / ".env").write_text(text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ACTIONS", "HVF_WEB_TIER", "HVF_LIVE", "HVF_LIVE_STATE_TESTS")}
    if hvf_live:
        env["HVF_LIVE"] = hvf_live
    out = subprocess.run([sys.executable, str(tree / "probe.py")], cwd=other, env=env, capture_output=True, text=True,
                         timeout=120)
    return out.stdout + out.stderr


def test_the_gate_reads_the_dotenv_that_db_pool_loads_not_the_one_in_the_working_folder(tmp_path):
    """live_access reads find_dotenv() from db_pool.py's folder, the file db_pool itself loads at import. Run from another
    folder: the process-mode switch in the loaded file refuses, even though the working folder has no .env; a switch
    in the working folder's .env is never loaded by db_pool, so it is not read either. Kills find_dotenv(usecwd=True)."""
    loaded = _run_probe(tmp_path / "a", "HVF_LIVE=1\n", None)
    assert "RESULT REFUSED" in loaded and ".env sets HVF_LIVE" in loaded, loaded
    not_loaded = _run_probe(tmp_path / "b", "IG_PASSWORD=x\n", "HVF_LIVE=1\n", hvf_live="read")
    assert "RESULT ALLOWED" in not_loaded, not_loaded


def test_no_module_loads_a_dotenv_by_path_so_every_load_is_the_file_the_gate_reads():
    """Finding 3: order_filter_audit, run_working_order_sweep and verify_live_report loaded a .env relative to the working
    folder, which the gate never reads. Every load_dotenv call takes no path, so it finds db_pool's file."""
    import re
    bad = []
    for f, text in _tracked_py(include_tests=True):
        if f in ("test_live_access.py", "conftest.py"):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            m = re.search(r"load_dotenv\((.*?)\)", line)
            if m and m.group(1).strip() not in ("", "override=True"):
                bad.append(f"{f}:{i}: {line.strip()}")
    assert bad == [], "load_dotenv with a path or other argument: " + "; ".join(bad)


def test_no_dotenv_call_outside_db_pool_takes_a_path_wherever_it_sits_or_is_split():
    """Test specialist 2026-12-05 (AST ratchet): the line regex above misses a second call on one line and a call split over
    lines. Every load_dotenv call in tracked non-test Python takes no positional path and no dotenv_path/usecwd keyword, and
    find_dotenv / dotenv_values are called only in db_pool."""
    import ast
    allowed_kw = {"override", "verbose", "interpolate", "encoding"}
    bad = []
    for f, text in _tracked_py(include_tests=False):
        if f == "db_pool.py":
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call):
                fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if fn in ("load_dotenv", "find_dotenv", "dotenv_values") and (
                        fn != "load_dotenv" or node.args or {k.arg for k in node.keywords} - allowed_kw):
                    bad.append(f"{f}:{node.lineno} {fn}")
    assert bad == [], bad


def test_every_entry_point_that_loads_dotenv_resolves_to_the_file_live_access_reads(monkeypatch):
    """live_access reads dotenv.find_dotenv() from db_pool.py; each module that calls load_dotenv() with no path walks up
    from its own folder. They must reach the same file, so there is no second .env anywhere in the tree."""
    import pathlib
    import dotenv
    root = pathlib.Path(__file__).parent
    seen = {}
    for f, text in _tracked_py():
        if "load_dotenv(override=True)" in text or "load_dotenv()" in text:
            monkeypatch.chdir(root / pathlib.Path(f).parent)         # usecwd=True walks up exactly as find_dotenv does from a file
            seen[f] = dotenv.find_dotenv(usecwd=True)
    assert seen, "no load_dotenv caller found"
    assert len(set(seen.values())) == 1, f"entry points reach different .env files: {sorted(set(seen.values()))}"
    monkeypatch.chdir(root)
    assert set(seen.values()) == {dotenv.find_dotenv(usecwd=True)}


# -- Ratchets: nothing else may reach IG or the database around the gate ---------------------------------------
def _tracked_py(include_tests=False):
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).parent
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=root, capture_output=True, text=True, check=True).stdout.split()
    return [(f, (root / f).read_text(encoding="utf-8")) for f in files
            if include_tests or not pathlib.Path(f).name.startswith(("test_", "conftest"))]


def test_no_module_sends_to_ig_around_igsession():
    import re
    bad = []
    for f, text in _tracked_py():
        for i, line in enumerate(text.splitlines(), 1):
            if re.search(r"requests\.(get|post|put|delete|patch|request)\(\s*f?[\"'].*IG_BASE_URL", line) \
                    or re.search(r"requests\.(get|post|put|delete|patch|request)\(\s*$", line) \
                    and "IG_BASE_URL" in "".join(text.splitlines()[i:i + 2]):
                bad.append(f"{f}:{i}")
    # the only legitimate senders are IGSession's own methods (authenticate, get, post, delete, put)
    lines = open("ig_shim.py", encoding="utf-8").read().splitlines()
    start = next(i for i, ln in enumerate(lines, 1) if ln.startswith("class IGSession"))
    end = next(i for i, ln in enumerate(lines, 1) if i > start and ln.startswith("session = IGSession"))
    outside = [b for b in bad if not (b.startswith("ig_shim.py:") and start <= int(b.split(":")[1]) <= end)]
    assert outside == [], f"IG requests outside IGSession: {outside}"


def test_only_connect_with_retry_opens_a_database_connection():
    bad = [f"{f}:{i}" for f, text in _tracked_py() for i, ln in enumerate(text.splitlines(), 1)
           if "pg8000.native.Connection(" in ln and not (f == "db_pool.py" and "return pg8000" in ln)]
    assert bad == []


def test_no_module_sets_a_process_mode_switch():
    import re
    bad = [f"{f}:{i}" for f, text in _tracked_py() for i, ln in enumerate(text.splitlines(), 1)
           if re.search(r"environ\[[\"'](HVF_LIVE|GITHUB_ACTIONS)[\"']\]\s*=[^=]", ln)
           or re.search(r"environ\.(setdefault|update)\(.*(HVF_LIVE|GITHUB_ACTIONS)", ln)
           or re.search(r"putenv\(.*(HVF_LIVE|GITHUB_ACTIONS)", ln)]
    assert bad == []
