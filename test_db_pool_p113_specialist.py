"""Test-specialist cases for P-113 (2026-12-13) that test_bars_file_timeout.py does not cover: the web pool's slot is given
back when a connection with the wrong timeout is discarded, and a failed bars read still returns its lease so the next
borrower is pooled, not handed a separate session. Through the REAL get_db; pg8000's connect is replaced."""
import datetime as dt
import threading

import pytest

import bars_file
import db_pool
import price_store
from test_bars_file import ROWS, UTC, FakeDB
from test_bars_file_timeout import Conn

pytestmark = pytest.mark.real_db_pool

NOW = dt.datetime(2026, 10, 21, 12, 0, tzinfo=UTC)


@pytest.fixture
def web_pool(monkeypatch):
    """The website's pool (not an Actions job), empty, with pg8000 connects replaced."""
    monkeypatch.setenv("GITHUB_ACTIONS", "")
    monkeypatch.delenv("DB_POOL_DISABLED", raising=False)
    monkeypatch.setattr(db_pool, "_web_idle", [])
    monkeypatch.setattr(db_pool, "_web_slots", threading.BoundedSemaphore(db_pool._WEB_MAX_CONN))
    monkeypatch.setattr(db_pool, "_WEB_SLOT_WAIT", 0.3)
    made = []

    def connect(timeout=15, attempts=3):
        made.append(Conn(FakeDB(ROWS, now=NOW), timeout, []))
        return made[-1]

    monkeypatch.setattr(db_pool, "_connect", connect)
    return made


def test_alternating_timeouts_never_run_the_web_pool_out_of_slots(web_pool):
    """Each mismatch closes the idle connection; its slot must come back, or the third borrower waits and fails."""
    for i in range(3 * db_pool._WEB_MAX_CONN + 1):
        db = db_pool.get_db(timeout=120 if i % 2 else 15)
        db.close()
    assert sum(not c.closed for c in web_pool) == 1, "only the last connection may still be open"


@pytest.fixture
def batch_pool(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv("DB_POOL_DISABLED", raising=False)
    monkeypatch.setattr(db_pool, "_pool_local", threading.local())
    monkeypatch.setattr(price_store, "ensure_schema", lambda db=None: None)
    made = []

    class Failing(Conn):
        def run(self, sql, **p):
            if "price_history" in sql:
                raise TimeoutError("The read operation timed out")
            return super().run(sql, **p)

    def connect(timeout=15, attempts=3):
        made.append(Failing(FakeDB(ROWS, now=NOW), timeout, []))
        return made[-1]

    monkeypatch.setattr(db_pool, "_connect", connect)
    return made


def test_a_failed_bars_read_returns_its_lease(batch_pool, tmp_path):
    with pytest.raises(RuntimeError, match="seed read"):
        bars_file.build(str(tmp_path / "seed"))
    assert not getattr(db_pool._pool_local, "leased", False), "the failed build kept its lease"
    db_pool.get_db(timeout=120).close()
    assert len(batch_pool) == 1, "the next 120 s borrower got a new session instead of the pooled one"
