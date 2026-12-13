"""The bars file's reads of price_history get a longer socket timeout than get_db's 15 s default. Run 48131117799
(2026-12-08) failed at bars_file.py:126 with "TimeoutError: The read operation timed out".

pg8000 sets the socket timeout once, at connect, and db_pool's import leaves a 15 s connection in the pool (the
app_secrets bootstrap). So asking get_db for 120 s is not enough: these tests go through the REAL get_db with that
connection already pooled, and look at the timeout of the connection that actually ran each read."""
import datetime as dt
import threading

import pytest

import bars_file
import db_pool
import price_store
from test_bars_file import ROWS, UTC, FakeDB

pytestmark = pytest.mark.real_db_pool

NOW = dt.datetime(2026, 10, 21, 12, 0, tzinfo=UTC)


class Conn:
    """A connection to the in-memory price_history that remembers the socket timeout it was opened with."""

    _transaction_status = b"I"

    def __init__(self, table, timeout, log):
        self.table, self.timeout, self.log, self.closed = table, timeout, log, False

    def run(self, sql, **p):
        if "price_history" in sql:
            self.log.append(self.timeout)
        if sql == "select 1":
            return [[1]]
        return self.table.run(sql, **p)

    def close(self):
        self.closed = True


@pytest.fixture(params=["true", ""], ids=["actions_job", "run_by_hand"])
def pool(request, monkeypatch):
    """Both pools of db_pool, empty, with pg8000 connects replaced."""
    monkeypatch.setenv("GITHUB_ACTIONS", request.param)
    monkeypatch.delenv("DB_POOL_DISABLED", raising=False)
    monkeypatch.setattr(db_pool, "_pool_local", threading.local())
    monkeypatch.setattr(db_pool, "_web_idle", [])
    monkeypatch.setattr(db_pool, "_web_slots", threading.BoundedSemaphore(db_pool._WEB_MAX_CONN))
    monkeypatch.setattr(price_store, "ensure_schema", lambda db=None: None)
    table, made, reads = FakeDB(ROWS, now=NOW), [], []

    def connect(timeout=15, attempts=3):
        made.append(Conn(table, timeout, reads))
        return made[-1]

    monkeypatch.setattr(db_pool, "_connect", connect)
    db_pool.get_db().close()                 # what db_pool's own import does: a 15 s connection, returned to the pool
    return made, reads


def test_seed_update_and_verify_never_read_on_the_pooled_15s_connection(pool, tmp_path):
    made, reads = pool
    assert made[0].timeout == 15
    bars_file.build(str(tmp_path / "seed"))
    db_pool.get_db().close()                 # a default caller in between leaves a 15 s connection pooled again
    bars_file.build(str(tmp_path / "upd"), prev_dir=str(tmp_path / "seed"))
    db_pool.get_db().close()
    assert bars_file.verify(str(tmp_path / "upd")) == []
    assert reads == [120, 120, 120], f"socket timeouts of the three price_history reads: {reads}"


def test_a_default_caller_does_not_inherit_the_long_timeout(pool):
    made, _ = pool
    db_pool.get_db(timeout=120).close()
    db = db_pool.get_db()
    assert db.timeout == 15
    db.close()
    assert made[1].closed, "the 120 s connection was replaced, so it must be closed, not left holding a pooler slot"


def test_the_same_timeout_is_still_reused(pool):
    made, _ = pool
    for _ in range(3):
        db_pool.get_db(timeout=120).close()
    assert [c.timeout for c in made] == [15, 120]


@pytest.mark.parametrize("step, what", [("seed", "seed read"), ("update", "update read"), ("verify", "verify read")])
def test_a_failed_read_names_the_step_the_timeout_and_the_cause(tmp_path, monkeypatch, step, what):
    monkeypatch.setattr(price_store, "ensure_schema", lambda db=None: None)

    class Slow(FakeDB):
        fail = False

        def run(self, sql, **p):
            if self.fail and "price_history" in sql:
                raise TimeoutError("The read operation timed out")      # what run 48131117799 raised
            return super().run(sql, **p)

    db = Slow(ROWS, now=NOW)
    bars_file.build(str(tmp_path / "seed"), db=db)
    db.fail = True
    with pytest.raises(RuntimeError) as err:
        if step == "seed":
            bars_file.build(str(tmp_path / "out"), db=db)
        elif step == "update":
            bars_file.build(str(tmp_path / "out"), prev_dir=str(tmp_path / "seed"), db=db)
        else:
            bars_file.verify(str(tmp_path / "seed"), db=db)
    msg = str(err.value)
    assert what in msg and "price_history" in msg and "120s" in msg
    assert "TimeoutError: The read operation timed out" in msg
    assert isinstance(err.value.__cause__, TimeoutError)
    assert not (tmp_path / "out").exists(), "a failed read must not leave a file behind"
