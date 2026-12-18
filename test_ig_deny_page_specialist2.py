"""P-127, test-specialist cases of the second review (2026-12-17): each kills a mutant of mutants/ig_deny_page.py that
survived the earlier tests. The REAL IGSession and pause code run; HTTP, clock and email are test_ig_login_pause's."""
import json

import ig_shim
from test_ig_deny_page import SINGLE, _accepts, _answers, _at, _deny_record, _pause, _subjects, block  # noqa: F401
from test_ig_login_pause import T0, ig  # noqa: F401

MIN = 60
KEY = "ig_login_pause:ACC:deny"


def test_an_accepted_login_with_no_block_page_on_record_writes_no_record(ig, monkeypatch):
    """Kills accept_stamp_on_every_login: every login of every job would otherwise write app_config (and log
    'record NOT written' on each login while the database is slow)."""
    _accepts(ig, monkeypatch)
    assert _at(ig, monkeypatch, 0, 1) == "ok"
    assert KEY not in ig["store"]


def test_a_second_accepted_login_does_not_rewrite_an_answered_record(block, monkeypatch):
    _at(block, monkeypatch, 0, 1)
    _accepts(block, monkeypatch)
    assert _at(block, monkeypatch, 5, 2) == "ok"
    answered = block["store"][KEY]
    assert json.loads(answered)["accepted"] == T0 + 5 * MIN
    assert _at(block, monkeypatch, 30, 3) == "ok"
    assert block["store"][KEY] == answered, "only a block page newer than the last accepted login needs a stamp"


def test_an_accepted_login_keeps_the_block_pages_for_the_three_in_150_minutes_count(block, monkeypatch):
    """The accepted time is kept across a later refusal, and the earlier block pages still count towards three."""
    _at(block, monkeypatch, 0, 1)
    _accepts(block, monkeypatch)
    _at(block, monkeypatch, 5, 2)
    _answers(block, monkeypatch)
    assert _at(block, monkeypatch, 10, 3) == "refused"
    rec = _deny_record(block)
    assert rec["accepted"] == T0 + 5 * MIN and [d["runner"] for d in rec["denies"]] == ["1.1.bridge", "3.1.bridge"]
    assert _pause(block) is None
    assert _at(block, monkeypatch, 20, 4) == "refused"
    assert _pause(block) is not None, "the third block page within 150 minutes pauses every job"


def test_the_single_block_page_email_is_counted_in_its_own_bucket_not_the_allowance_bucket(block, monkeypatch):
    """P-194 (mutant single_email_shares_allowance_bucket survived): the day's emailed-record entries are
    "bucket/signature". A single block page must be recorded under ig_shim.DENY_EMAIL_BUCKET, never under the
    request-limit pause emails' ALLOWANCE_EMAIL_BUCKET, or the two would share one per-bucket cap."""
    assert ig_shim.DENY_EMAIL_BUCKET != ig_shim.ALLOWANCE_EMAIL_BUCKET
    assert _at(block, monkeypatch, 0, 1) == "refused"
    assert _subjects(block) == [SINGLE]
    days = [k for k in block["store"] if k.startswith("alert_emails:")]
    assert len(days) == 1, days
    sent = json.loads(block["store"][days[0]])["sent"]
    assert [e.split("/")[0] for e in sent] == [ig_shim.DENY_EMAIL_BUCKET], sent
