"""Test specialist, P-371: what the public run log shows, a real refused connection, and records in states the
author's tests do not reach. Real check_db_size, _notify and _email_alert; the database answer and mail are fakes."""

import logging
import socket

import pytest

import log_mask
import run_cron_watch as cw
import web_store
from test_db_size_alert import KEY, MB, _at, _levels, _next_day, db, only_size  # noqa: F401
from test_email_record import _fill, mail  # noqa: F401


def test_a_real_refused_connection_names_the_cause_without_the_login(db, monkeypatch, caplog):
    """The driver's own words for a refused connection, from a closed local port (no database is involved). They carry
    the host, which is already public (db_pool.py), and the public log's mask leaves them readable."""
    import pg8000.core
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("SUPABASE_USER", "user-zzqx")
    monkeypatch.setenv("SUPABASE_DB_PASSWORD", "password-zzqx")
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: pg8000.core._make_socket(
        None, None, "127.0.0.1", port, 2, None, False, None))

    with caplog.at_level(logging.INFO):
        assert cw.check_db_size() == 1

    (sent,) = db["mail"]["sent"]
    for text in (sent["text"], log_mask.mask(caplog.text)):
        assert "InterfaceError: Can't create a connection to host 127.0.0.1" in text
        assert "zzqx" not in text
    assert db["docs"] == {}


def test_the_connection_is_closed_when_the_query_fails(db, monkeypatch):
    class Refuses:
        closed = False

        def run(self, sql, **k):
            raise RuntimeError("permission denied for database template0")

        def close(self):
            Refuses.closed = True

    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: Refuses())
    assert cw.check_db_size() == 1
    assert Refuses.closed and "permission denied" in db["mail"]["sent"][0]["text"]


def test_the_public_log_keeps_the_cause_of_a_failed_reading(db, caplog):
    db["rows"] = []
    with caplog.at_level(logging.ERROR):
        cw.check_db_size()
    line = next(r.getMessage() for r in caplog.records if "could not be read" in r.getMessage())
    assert log_mask.mask(line) == line


def test_an_unsent_higher_level_keeps_the_lower_one_told(db):
    _at(db, 475 * MB)
    db["mail"]["status"] = 403
    assert _at(db, 490 * MB) == 1
    record = db["docs"][KEY]
    assert record["told"] == [95] and record["emailed_total"] == 475 * MB and record["unsent"] is True
    db["mail"]["status"] = 200
    assert cw.check_db_size() == 0
    assert _levels(db) == [95, 98] and db["docs"][KEY]["unsent"] is False


def test_an_unsent_alert_is_dropped_when_the_size_has_fallen(db):
    db["mail"]["status"] = 403
    assert _at(db, 475 * MB) == 1
    db["mail"]["status"], db["rows"] = 200, [["postgres", 400 * MB]]
    assert cw.check_db_size() == 0
    assert db["mail"]["sent"] == [] and db["docs"][KEY]["unsent"] is False


def test_ten_alerts_already_sent_leave_it_unsent_not_told(db):
    """The daily ceiling: withheld, the run is red, and the next day it goes."""
    _fill(db["mail"], 6)
    import notify
    for i in range(4):
        assert notify._email_alert(f"reserved {i}", "b", bucket="other", reserved=True)
    db["mail"]["sent"].clear()
    assert _at(db, 500 * MB) == 1
    assert db["mail"]["sent"] == [] and db["docs"][KEY]["told"] == [] and db["docs"][KEY]["unsent"]
    _next_day(db)
    assert _at(db, 500 * MB) == 0 and _levels(db) == [100]


def test_dry_run_reads_again_and_fails_when_the_record_is_unreadable(db, caplog):
    _at(db, 400 * MB)
    before = dict(db["docs"][KEY])
    with caplog.at_level(logging.INFO):
        assert cw.check_db_size(dry_run=True) == 0
        assert len(db["connections"]) == 2 and db["docs"][KEY] == before
        db["readable"] = False
        assert cw.check_db_size(dry_run=True) == 1
    assert db["mail"]["sent"] == [] and "nothing sent or saved" in caplog.text


def test_main_dry_run_reaches_the_check_and_sends_nothing(only_size, monkeypatch):
    monkeypatch.setattr("sys.argv", ["run_cron_watch.py", "--dry-run"])
    assert cw.main() == 0
    only_size["docs"][KEY] = {"told": 7}                 # the check raises
    assert cw.main() == 1
    assert only_size["mail"]["sent"] == [] and only_size["docs"] == {KEY: {"told": 7}}


def test_the_record_survives_json(db):
    import json
    _at(db, 490 * MB)
    db["docs"][KEY] = json.loads(json.dumps(db["docs"][KEY]))
    assert _at(db, 491 * MB) == 0 and _levels(db) == [98]
    assert web_store.CHECK_KEY.format(cw.DB_SIZE_CHECK) == KEY


def test_an_unreadable_record_and_an_email_that_did_not_go_fail_the_run(db):
    db["readable"], db["mail"]["status"] = False, 403
    assert _at(db, 475 * MB) == 1
    assert db["mail"]["sent"] == [] and db["docs"] == {}
