#!/usr/bin/env python3
# ======================================================================================================================
# File:         test_working_order_sweep_dry_run.py
# Created:      2026-12-06
#
# P-66 (2026-12-06): the Order Bridge runs the working-order sweep WITHOUT the write flag, because the sweep marked
# filled orders EXPIRED. The workflow-text test (test_working_order_state) only proves the flag is absent. These
# prove the effect: the exact command the Order Bridge runs, given a row the sweep calls DEAD, opens no database
# connection for writing, while the same row with --apply IS written (so the harness can see a write).
# ======================================================================================================================

import datetime as dt
import logging
import pathlib
import shlex
import sys

import pytest
import yaml

import run_working_order_sweep as sw

PAST = dt.datetime(2026, 7, 7, tzinfo=dt.timezone.utc)   # good_till is a timestamptz


class _RecordingDb:
    """Stands in for db_pool.get_db(). Records every statement; answers the post-update count."""

    def __init__(self, calls, expired_count):
        self.calls, self.expired_count = calls, expired_count

    def run(self, sql, **kw):
        self.calls.append((" ".join(sql.split()), kw))
        if sql.lstrip().lower().startswith("select count"):
            return [[self.expired_count]]
        return []

    def close(self):
        pass


@pytest.fixture
def dead_row(monkeypatch):
    """One WATCHING row past its good-till, gone from IG, no position: working_order_state calls it DEAD."""
    calls = []
    monkeypatch.setattr(sw, "live_deal_ids", lambda owner: set())
    monkeypatch.setattr(sw, "open_positions", lambda owner: [])
    monkeypatch.setattr(sw, "open_rows", lambda owner=None: [
        (4242, "WATCH-X-1", "XYZ", "WATCHING", dt.date(2026, 7, 1), PAST, "E1", "BUY", 0.04, "u1")])
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _RecordingDb(calls, expired_count=1))
    return calls


def _bridge_sweep_argv():
    """The sweep command exactly as the Order Bridge workflow runs it."""
    wf = yaml.safe_load(pathlib.Path(".github/workflows/trading-order-bridge.yml").read_text(encoding="utf-8"))
    runs = [str(s.get("run") or "") for job in wf["jobs"].values() for s in job.get("steps") or []]
    (cmd,) = [r for r in runs if "run_working_order_sweep" in r]
    argv = shlex.split(cmd)
    assert argv[0] == "python" and argv[1] == "run_working_order_sweep.py", cmd
    return argv[1:]


def test_the_order_bridge_sweep_command_writes_nothing_for_a_dead_row(dead_row, monkeypatch, caplog):
    monkeypatch.setattr(sys, "argv", _bridge_sweep_argv())
    caplog.set_level(logging.INFO, logger="wo_sweep")

    assert sw.main() == 0
    assert dead_row == [], f"the Order Bridge sweep wrote to the database: {dead_row}"
    assert "DRY RUN - nothing written" in caplog.text
    assert "XYZ" in caplog.text, "the dry run must still name the row it would have expired"


def test_the_same_dead_row_with_apply_is_written_so_the_harness_sees_writes(dead_row, monkeypatch):
    """Positive control: without it, the test above would pass on a harness that cannot observe a write."""
    monkeypatch.setattr(sys, "argv", ["run_working_order_sweep.py", "--apply"])

    assert sw.main() == 0
    updates = [c for c in dead_row if c[0].lower().startswith("update working_orders")]
    assert len(updates) == 1 and "status = 'EXPIRED'" in updates[0][0]
    assert updates[0][1]["ids"] == [4242]


def test_the_default_with_no_flags_is_a_dry_run(dead_row, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["run_working_order_sweep.py"])

    assert sw.main() == 0
    assert dead_row == []


def test_an_unreadable_ig_book_still_refuses_and_writes_nothing(dead_row, monkeypatch, caplog):
    """Failure path with a real failing step: the IG read raises; the sweep must say so and write nothing."""
    def boom(owner):
        raise RuntimeError("IG returned no answer for working orders")
    monkeypatch.setattr(sw, "live_deal_ids", boom)
    monkeypatch.setattr(sys, "argv", ["run_working_order_sweep.py", "--apply"])

    assert sw.main() == 1
    assert dead_row == []
    assert "IG returned no answer for working orders" in caplog.text
