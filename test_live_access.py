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


@pytest.mark.parametrize("name,value", [(None, None), ("HVF_LIVE", "0"), ("HVF_WEB_TIER", "0"),
                                        ("GITHUB_ACTIONS", "false")])
def test_anything_else_is_refused_by_name(gate, name, value):
    if name:
        gate.setenv(name, value)
    with pytest.raises(db_pool.LiveAccessRefused, match="IG login refused.*HVF_LIVE=1"):
        db_pool.live_access("IG login")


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
                                  lambda s: s.post("/x", {}), lambda s: s.delete("/x", {})])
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


def test_a_refused_process_gets_a_read_only_session(gate):
    conn = _Conn()
    assert _connect(gate, conn) is conn
    assert conn.sql == [_SET_READ_ONLY] and not conn.closed


@pytest.mark.parametrize("name,value", [("GITHUB_ACTIONS", "true"), ("HVF_WEB_TIER", "1"), ("HVF_LIVE", "1")])
def test_an_allowed_process_keeps_a_writable_session(gate, name, value):
    gate.setenv(name, value)
    conn = _Conn()
    assert _connect(gate, conn) is conn and conn.sql == []


def test_a_session_that_cannot_be_made_read_only_is_not_handed_out(gate):
    conn = _Conn(fail=True)
    with pytest.raises(ConnectionError, match="read-only.*OSError: socket dropped"):
        _connect(gate, conn)
    assert conn.closed
