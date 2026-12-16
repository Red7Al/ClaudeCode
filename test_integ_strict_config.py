"""Test-specialist, 2026-12-16: P-118 and P-127 merged. Both added get_value(strict=True); the merge kept P-118's, which
raises config_store.ConfigUnreadable instead of re-raising the raw error (P-127's). These cases run the REAL get_value
with a really failing database step (db_pool.get_db raising), not a stub of get_value, through each strict caller:
  * P-127: an unreadable block-page record pauses every job, the email naming ConfigUnreadable and the real cause;
  * P-127: the pre-login read is NOT strict: a database that is down does not stop a login on its own;
  * P-118: the market gate refuses with GATE_FAIL_CLOSED naming the error's type (the log has the cause in full), and a
    missing key is still a normal read.
No test reaches IG (requests.post is faked by test_ig_login_pause's fixture) or the database (get_db raises)."""
import logging

import pytest

import config_store
import db_pool
from test_ig_deny_page import _accepts, _at, _pause, _paused_because, block  # noqa: F401
from test_ig_login_pause import ig  # noqa: F401

# The real get_value, taken at import: conftest's autouse fixture replaces config_store.get_value during each test.
_REAL_GET = config_store.get_value


def _db_down(monkeypatch):
    def gone():
        raise ConnectionError("database gone")
    monkeypatch.setattr(db_pool, "get_db", gone)


def _deny_key_reads_the_database(monkeypatch):
    """The block-page record (and only it) goes through the real get_value; the rest stays in conftest's memory store."""
    kept = config_store.get_value

    def get_value(key, default="", **kw):
        return _REAL_GET(key, default, **kw) if key.endswith(":deny") else kept(key, default, **kw)
    monkeypatch.setattr(config_store, "get_value", get_value)


def test_a_database_that_is_down_pauses_every_job_naming_configunreadable_and_the_cause(block, monkeypatch, caplog):
    _deny_key_reads_the_database(monkeypatch)
    _db_down(monkeypatch)
    with caplog.at_level(logging.ERROR, logger="ig_shim"):
        assert _at(block, monkeypatch, 0, 1) == "refused"
    _paused_because(block, "the record of earlier block pages could not be read (ConfigUnreadable: app_config "
                           "'ig_login_pause:ACC:deny' unreadable: ConnectionError: database gone)")
    assert any("IG block page:" in r.getMessage() and "database gone" in r.getMessage() for r in caplog.records)


def test_the_pre_login_read_is_not_strict_so_a_down_database_alone_does_not_stop_a_login(block, monkeypatch):
    _deny_key_reads_the_database(monkeypatch)
    _db_down(monkeypatch)
    _accepts(block, monkeypatch)
    assert _at(block, monkeypatch, 0, 1) == "ok"
    assert _pause(block) is None and block["emails"] == []


def test_the_market_gate_on_a_down_database_names_the_type_and_logs_the_cause(monkeypatch, caplog):
    monkeypatch.setattr(config_store, "get_value", _REAL_GET)
    _db_down(monkeypatch)
    ok, why = config_store.trade_allowed(direction="BULL", market="FTSE 100", location="UK")
    assert not ok
    assert why.startswith(config_store.GATE_FAIL_CLOSED)
    assert "(ConnectionError)" in why and "database gone" not in why
    log = [r.getMessage() for r in caplog.records if r.name == "config_store" and r.levelno == logging.ERROR]
    assert len(log) == 1 and "ConfigUnreadable" in log[0] and "ConnectionError: database gone" in log[0]


def test_strict_missing_key_is_a_normal_read_and_unreadable_is_an_exception_subclass(monkeypatch):
    monkeypatch.setattr(config_store, "get_value", _REAL_GET)

    class _Db:
        def run(self, sql, **k):
            return []

        def close(self):
            pass
    monkeypatch.setattr(db_pool, "get_db", lambda: _Db())
    monkeypatch.setattr(config_store, "_ensure", lambda db: None)
    assert config_store.get_value("markets_disabled", "dflt", strict=True) == "dflt"
    assert issubclass(config_store.ConfigUnreadable, Exception)       # every `except Exception` caller still catches it
    _db_down(monkeypatch)
    with pytest.raises(config_store.ConfigUnreadable):
        config_store.get_value("markets_disabled", "", strict=True)
