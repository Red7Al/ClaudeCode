"""PROVEN_SQL and its readers (P-204 / P-212 item 2), run for real against an in-memory sqlite table holding
placeholder rows shaped like ig_listing_evidence rows (ticker, epic, verdict, listing_ok, checked_at).
_proven_now counts the proofs that need the listing rule, one per ticker; _proven_epic (a REFUSAL reader: the
same-company check) must still see a legacy proven row, so the stricter test never weakens a refusal."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import run_ig_listing_evidence as job

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
FRESH, STALE = (NOW - timedelta(days=1)).isoformat(), (NOW - timedelta(days=9)).isoformat()
# ticker, epic, verdict, listing_ok, checked_at
ROWS = [
    ("AAA.L", "KA.D.AAA.DAILY.IP", "proven", 1, FRESH),
    ("AAA.L", "KA.D.AAA.DFB.IP", "proven", 1, FRESH),         # a second proven epic: still ONE ticker
    ("BBB.L", "KA.D.BBB.DAILY.IP", "proven", None, FRESH),    # legacy row: no listing_ok recorded
    ("FFF.L", "KA.D.FFF.DAILY.IP", "proven", 0, FRESH),       # the listing rule failed
    ("DDD.L", "KA.D.DDD.DAILY.IP", "proven", 1, STALE),       # expired proof
    ("EEE.L", "KA.D.EEE.DAILY.IP", "person", 1, FRESH),       # not proven
]


@pytest.fixture
def table(monkeypatch):
    con = sqlite3.connect(":memory:")
    con.execute("create table ig_listing_evidence (ticker, epic, verdict, listing_ok, checked_at, outcome, "
                "ig_name, our_name, ig_type)")
    con.executemany("insert into ig_listing_evidence values (?,?,?,?,?,'found','Alphaco','Alphaco','SHARES')", ROWS)
    monkeypatch.setattr(job, "_db_run", lambda sql, **kw: con.execute(
        sql, {k: v.isoformat() if isinstance(v, datetime) else v for k, v in kw.items()}).fetchall())
    monkeypatch.setattr(job, "_now", lambda: NOW)
    return con


def test_proven_now_counts_each_ticker_once_and_only_with_the_listing_rule(table):
    assert job._proven_now() == 1       # AAA.L only: BBB.L has no listing_ok, FFF.L failed it, DDD.L expired


def test_proven_sql_needs_listing_ok_true(table):
    rows = table.execute(f"select ticker from ig_listing_evidence where {job.PROVEN_SQL} order by ticker",
                         {"since": job._proof_since().isoformat()}).fetchall()
    assert [r[0] for r in rows] == ["AAA.L", "AAA.L"]


@pytest.mark.parametrize("ticker,epic", [("AAA.L", "KA.D.AAA.DAILY.IP"), ("BBB.L", "KA.D.BBB.DAILY.IP"),
                                         ("FFF.L", "KA.D.FFF.DAILY.IP")])
def test_the_refusal_reader_still_sees_a_legacy_or_failed_listing_proof(table, ticker, epic):
    """_proven_epic only adds refusals (a twin that already holds a proven epic): it must not need listing_ok."""
    assert job._proven_epic(ticker) == epic


def test_the_refusal_reader_still_ignores_expired_and_unproven_rows(table):
    assert job._proven_epic("DDD.L") is None and job._proven_epic("EEE.L") is None
