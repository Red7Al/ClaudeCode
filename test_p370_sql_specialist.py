"""Test-specialist, P-370: the REAL claim, release and mark-sent statements and the REAL table definition, executed by SQLite
(same upsert syntax; now() and the interval are supplied), not a fake that decides the answer."""
import datetime as dt
import sqlite3

import pytest

import notify
import run_schema


class Pg:
    def __init__(self):
        self.con, self.t, self.sql = sqlite3.connect(":memory:"), dt.datetime(2026, 12, 27, 12), []
        self.con.create_function("now", 0, lambda: self.t.isoformat(" "))
        self.con.create_function("minutes_ago", 1, lambda n: (self.t - dt.timedelta(minutes=n)).isoformat(" "))
        self.con.execute(dict(run_schema.MIGRATIONS)["create missed_trade_email"])

    def __call__(self): return self
    def close(self): self.con.commit()

    def run(self, sql, **k):
        n = notify._MISSED_CLAIM_STALE_MINUTES
        return self.con.execute(sql.replace(f"now() - interval '{n} minutes'", f"minutes_ago({n})"), k).fetchall()


@pytest.fixture
def pg(monkeypatch):
    db = Pg()
    monkeypatch.setattr("db_pool.get_db", db)
    return db


K = ("ZZQ.L", "BUY", "NO_EPIC")


def test_one_holder_never_blocks_marks_or_releases_another(pg):
    a, b = notify._claim_missed_email(*K, "ua"), notify._claim_missed_email(*K, "ub")
    assert a and b
    assert notify._claim_missed_email(*K, "ua") is False
    notify._finish_missed_email(*K, "ua", a, sent=True)
    notify._finish_missed_email(*K, "ub", b, sent=False)
    assert notify._claim_missed_email(*K, "ua") is False                 # sent
    assert notify._claim_missed_email(*K, "ub")                          # released


def test_a_stale_claim_is_taken_over_a_sent_one_never_and_an_old_owner_cannot_release_it(pg):
    first = notify._claim_missed_email(*K, "ua")
    pg.t += dt.timedelta(minutes=notify._MISSED_CLAIM_STALE_MINUTES - 1)
    assert notify._claim_missed_email(*K, "ua") is False
    pg.t += dt.timedelta(minutes=2)
    second = notify._claim_missed_email(*K, "ua")
    assert second and second != first
    notify._finish_missed_email(*K, "ua", first, sent=False)
    assert notify._claim_missed_email(*K, "ua") is False
    notify._finish_missed_email(*K, "ua", second, sent=True)
    pg.t += dt.timedelta(hours=2)
    assert notify._claim_missed_email(*K, "ua") is False


def test_the_profile_id_the_database_returns_is_claimed_as_text(pg, monkeypatch):
    """user_profiles.id comes back as uuid.UUID; missed_trade_email.user_id is text. SQLite refuses to bind a UUID, as a
    claim that cannot be made would show: it falls back to the per-process mark."""
    import uuid
    uid = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr("trade_email.send_simple_email", lambda *a, **k: True)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    pg.con.execute("create table missed_trade_log (trade_date, ticker, direction, reason_class, last_reason, signal_summary,"
                   " last_seen, occurrences integer default 1, unique (trade_date, ticker, direction, reason_class))")
    notify.alert_missed_trade("ZZQ.L", "BUY", "no IG epic", email=True, recipients=["a@example.invalid"], user_id=uid)
    assert notify._EMAILED_NO_DB == set()
    assert pg.con.execute("select user_id, sent_at is not null from missed_trade_email").fetchall() == [(str(uid), 1)]
