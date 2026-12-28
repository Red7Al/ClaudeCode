"""The database size alert in Cron Watch (P-371). The real check_db_size, _notify, _email_alert and record_check run;
only the database connection, the stored documents, app_config and Resend's HTTP answer are fakes."""

import datetime as dt
import logging

import pytest

import config
import run_cron_watch as cw
import web_store
from test_email_record import _fill, mail  # noqa: F401

# `select datname, pg_database_size(datname) from pg_database`, read from the live database 2026-12-28 (read only).
LIVE = [["postgres", 479579283], ["template1", 7752851], ["template0", 7520783]]
KEY = "check:db_size"
MB = 1_000_000


class _Db:
    def __init__(self, rows):
        self.rows, self.closed = rows, False

    def run(self, sql, **k):
        assert "pg_database_size" in sql and "from pg_database" in sql
        return self.rows

    def close(self):
        self.closed = True


def _rows(total):
    """The live three databases with the project one sized so that the sum is `total`."""
    return [["postgres", total - LIVE[1][1] - LIVE[2][1]], LIVE[1], LIVE[2]]


@pytest.fixture
def db(mail, monkeypatch):
    """world["total"] / world["rows"] is what the database answers; world["docs"] is web_json_store."""
    w = {"rows": None, "docs": {}, "readable": True, "writable": True, "connections": [], "mail": mail}

    def get_db(*a, **k):
        w["connections"].append(_Db(w["rows"]))
        return w["connections"][-1]

    def save(key, payload):
        if w["writable"]:
            w["docs"][key] = payload
        return w["writable"]

    monkeypatch.setattr("db_pool.get_db", get_db)
    monkeypatch.setattr(web_store, "read_json_store",
                        lambda key: (True, w["docs"].get(key)) if w["readable"] else (False, None))
    monkeypatch.setattr(web_store, "save_json_store", save)
    w["rows"] = LIVE
    return w


def _yesterday(db):
    """Age the stored reading, so the next call is a new day's."""
    if "at" in db["docs"].get(KEY, {}):
        db["docs"][KEY] = {**db["docs"][KEY], "at": "2000-01-01T00:00:00+00:00"}


def _at(db, total, **kw):
    """The next day's reading of `total`."""
    _yesterday(db)
    db["rows"] = _rows(total)
    return cw.check_db_size(**kw)


def _next_day(db):
    db["mail"]["store"].clear()          # app_config: the once-a-day record of subjects


def _levels(db):
    return [int(p["subject"].split("reached ")[1].split("%")[0]) for p in db["mail"]["sent"]]


def test_the_limit_is_500_million_bytes():
    assert config.DB_SIZE_LIMIT_BYTES == 500_000_000


def test_todays_live_sizes_email_98_per_cent_once_with_every_figure(db):
    assert cw.check_db_size() == 0
    _yesterday(db)
    assert cw.check_db_size() == 0

    (sent,) = db["mail"]["sent"]
    assert sent["subject"] == "⚠ Database size has reached 98% of its limit"
    for figure in ("postgres: 479,579,283 bytes", "template1: 7,752,851 bytes", "template0: 7,520,783 bytes",
                   "Total: 494,852,917 bytes, 98.97% of the 500,000,000 byte limit",
                   "500 MB = 500,000,000 bytes: 5,147,083 bytes left",
                   "500 MiB = 524,288,000 bytes: 29,435,083 bytes left",
                   "no earlier size email is recorded"):
        assert figure in sent["text"], figure
    record = db["docs"][KEY]
    assert record["told"] == [95, 98] and record["emailed_total"] == record["total"] == 494_852_917
    assert dt.datetime.fromisoformat(record["at"]).tzinfo is not None
    assert all(c.closed for c in db["connections"])


def test_the_size_is_read_once_a_day(db, caplog):
    _at(db, 400 * MB)
    db["rows"] = _rows(501 * MB)
    with caplog.at_level(logging.INFO):
        assert cw.check_db_size() == 0
    assert len(db["connections"]) == 1 and db["mail"]["sent"] == []
    assert "already read today" in caplog.text and "400000000 bytes" in caplog.text

    _yesterday(db)
    assert cw.check_db_size() == 0
    assert len(db["connections"]) == 2 and _levels(db) == [100]


def test_a_failed_reading_is_tried_again_the_same_day(db):
    db["rows"] = []
    assert cw.check_db_size() == 1
    db["rows"] = _rows(475 * MB)
    assert cw.check_db_size() == 0
    assert db["docs"][KEY]["total"] == 475 * MB


@pytest.mark.parametrize("total, level", [
    (475 * MB - 1, None), (475 * MB, 95), (490 * MB - 1, 95), (490 * MB, 98), (500 * MB - 1, 98), (500 * MB, 100),
])
def test_each_level_starts_exactly_at_its_edge(db, total, level):
    assert _at(db, total) == 0
    assert _levels(db) == ([level] if level else [])
    assert db["docs"][KEY]["told"] == [n for n in (95, 98, 100) if level and n <= level]


@pytest.mark.parametrize("level", [95, 98, 100])
def test_a_level_is_told_again_only_after_falling_one_point_below(db, level):
    edge, rearm = 5 * MB * level, 5 * MB * (level - 1)
    _at(db, edge)
    _next_day(db)

    _at(db, rearm + 1)                    # not a full point down: still told
    _at(db, edge)
    assert _levels(db) == [level]

    _at(db, rearm)                        # one point down: re-armed, and nothing to send
    assert level not in db["docs"][KEY]["told"]
    _next_day(db)
    _at(db, edge)
    assert _levels(db) == [level, level]


def test_the_next_email_says_the_change_since_the_last_one(db):
    _at(db, 475 * MB)
    _at(db, 480 * MB)                     # no email: the change is still measured from the emailed size
    _at(db, 490 * MB)

    assert _levels(db) == [95, 98]
    stamp = db["docs"][KEY]["emailed_at"]
    assert f"Change since last email ({stamp}): +15,000,000 bytes" in db["mail"]["sent"][-1]["text"]


def test_over_the_limit_says_over_by_how_much(db):
    _at(db, 501 * MB)
    text = db["mail"]["sent"][0]["text"]
    assert "500 MB = 500,000,000 bytes: OVER by 1,000,000 bytes" in text
    assert "500 MiB = 524,288,000 bytes: 23,288,000 bytes left" in text


@pytest.mark.parametrize("rows, cause", [
    (ConnectionError("pool full"), "ConnectionError: pool full"),
    ([], "RuntimeError: pg_database returned no rows"),
    ([["postgres", None]], "TypeError"),
])
def test_a_failed_size_read_emails_its_cause_and_fails(db, monkeypatch, caplog, rows, cause):
    if isinstance(rows, Exception):
        def refused(*a, **k):
            raise rows
        monkeypatch.setattr("db_pool.get_db", refused)
    else:
        db["rows"] = rows

    with caplog.at_level(logging.INFO):
        assert cw.check_db_size() == 1

    (sent,) = db["mail"]["sent"]
    assert sent["subject"] == "⚠ Database size could not be checked"
    assert cause in sent["text"] and "UNKNOWN" in sent["text"]
    assert cause in caplog.text and "% of the limit" not in caplog.text
    assert db["docs"] == {}


def test_a_failed_send_fails_the_run_and_is_tried_again(db):
    db["mail"]["status"] = 403
    assert _at(db, 475 * MB) == 1
    assert db["docs"][KEY]["told"] == [] and "emailed_total" not in db["docs"][KEY]

    db["mail"]["status"] = 200
    assert cw.check_db_size() == 0          # the same day: an unsent email is not left until tomorrow
    assert _levels(db) == [95] and db["docs"][KEY]["told"] == [95]


def test_the_alert_uses_a_reserved_place(db):
    _fill(db["mail"], 6)
    db["mail"]["sent"].clear()
    assert _at(db, 475 * MB) == 0
    assert _levels(db) == [95]


@pytest.mark.parametrize("total, rc, subject", [
    (475 * MB, 0, "reached 95%"),
    (400 * MB, 1, "check is incomplete"),
])
def test_an_unreadable_record_is_never_fine_and_never_overwritten(db, caplog, total, rc, subject):
    db["docs"][KEY] = {"told": [95, 98], "emailed_total": 1}
    db["readable"] = False

    with caplog.at_level(logging.ERROR):
        assert _at(db, total) == rc

    (sent,) = db["mail"]["sent"]
    assert subject in sent["subject"] and "record of it could not be read" in sent["text"]
    assert "could not be read" in caplog.text
    assert db["docs"][KEY] == {"told": [95, 98], "emailed_total": 1}


def test_a_record_that_cannot_be_saved_is_logged(db, caplog):
    db["writable"] = False
    with caplog.at_level(logging.ERROR):
        assert _at(db, 475 * MB) == 0
    assert "the result was not recorded" in caplog.text and _levels(db) == [95]


def test_a_dry_run_sends_and_saves_nothing(db, monkeypatch, caplog):
    with caplog.at_level(logging.INFO):
        assert cw.check_db_size(dry_run=True) == 0
    assert "alert due at 98%" in caplog.text and "Total: 494,852,917 bytes" in caplog.text
    db["rows"] = []
    assert cw.check_db_size(dry_run=True) == 1
    assert db["mail"]["sent"] == [] and db["docs"] == {}


def test_record_check_says_when_it_was_not_stored(db):
    assert web_store.record_check("db_size", {"total": 1}) is True
    assert db["docs"][KEY]["total"] == 1 and db["docs"][KEY]["at"]
    db["writable"] = False
    assert web_store.record_check("db_size", {"total": 2}) is False


# ── main() ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def only_size(db, monkeypatch):
    monkeypatch.setattr(cw, "check", lambda **k: 0)
    monkeypatch.setattr(cw, "check_account_requests", lambda dry_run=False: 0)
    monkeypatch.setattr(cw, "check_reconcile", lambda dry_run=False: 0)
    monkeypatch.setattr("sys.argv", ["run_cron_watch.py"])
    return db


def test_main_runs_the_size_check_and_exits_0_once_the_email_has_gone(only_size):
    assert cw.main() == 0
    assert _levels(only_size) == [98]


def test_main_exits_1_when_the_email_did_not_go(only_size, caplog):
    only_size["mail"]["status"] = 403
    with caplog.at_level(logging.ERROR):
        assert cw.main() == 1
    assert "database size (not a scheduled job)" in caplog.text and "job(s) NEWLY" not in caplog.text


def test_main_names_a_crash_of_the_size_check(only_size, monkeypatch):
    only_size["docs"][KEY] = {"told": 7}                 # a damaged record: the check itself raises
    assert cw.main() == 1
    (sent,) = only_size["mail"]["sent"]
    assert "could not be checked" in sent["subject"] and "TypeError" in sent["text"]
