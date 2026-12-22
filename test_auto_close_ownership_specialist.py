"""Test-specialist cases for P-311: the automatic close acts only on what the system placed. EVERY ROW IS CONSTRUCTED
(the repository is public)."""
import datetime as dt
import runpy
import sys
from pathlib import Path

import pytest

import audit_trading_state as ats
import auto_close_failed_opens as ac
from test_auto_close_failed_opens import _order, _world

pytestmark = pytest.mark.usefixtures("empty_database")
DAY = "2026-03-02"


def _row(ticker, day=DAY):
    return (ticker, day, "BUY", 0.02)


def test_rows_with_no_deal_id_match_no_position(monkeypatch):
    """working_orders.deal_id is NULL on 45% of rows: such a row must claim nothing, and must not break the lookup."""
    closed, deals, run = _world(monkeypatch, [_row("ZZHA"), _row("ZZSE")], [_order(None), _order(None), _order("DIACONSTRUCTED01")])
    summary = run(DAY)
    assert closed == [deals[1]] and summary["not_ours"] == 1


def test_a_position_ig_gives_no_deal_id_for_is_left_open_and_counted(monkeypatch):
    import ig_shim
    closed, _, run = _world(monkeypatch, [_row("ZZHA")], [_order(None), _order("None")])
    held = ig_shim.get_open_positions()
    held[0]["position"]["dealId"] = None
    summary = run(DAY)
    assert closed == [] and (summary["opened_today"], summary["not_ours"]) == (1, 1), summary


def test_his_trades_do_not_use_up_the_limit_on_closes(monkeypatch):
    rows = [_row(f"ZZH{i}") for i in range(ac.MAX_PER_RUN + 1)] + [_row("ZZSE")]
    closed, deals, run = _world(monkeypatch, rows, [_order(f"DIACONSTRUCTED{len(rows) - 1:02d}")])
    summary = run(DAY)
    assert closed == [deals[-1]] and summary["not_ours"] == ac.MAX_PER_RUN + 1


def test_only_that_day_s_trades_are_counted_as_not_ours(monkeypatch):
    closed, _, run = _world(monkeypatch, [_row("ZZHA"), _row("ZZHB", "2026-02-27")], [])
    assert run(DAY)["not_ours"] == 1 and closed == []


def test_an_account_whose_identities_cannot_be_read_closes_nothing(monkeypatch):
    import account_scope
    closed, _, run = _world(monkeypatch, [_row("ZZSE")], [_order("DIACONSTRUCTED00")])
    monkeypatch.setattr(account_scope, "row_identities", lambda login=None: (_ for _ in ()).throw(KeyError("binding")))
    summary = run(DAY)
    assert closed == [] and ac.exit_code(summary) == 1 and "KeyError" in summary["error"]


@pytest.mark.parametrize("db_error, code", [(None, 0), (ConnectionError("pool is full for ZZHA"), 1)])
def test_the_step_the_workflow_runs_prints_the_count_and_no_name(monkeypatch, capsys, caplog, db_error, code):
    """The script itself, as `python auto_close_failed_opens.py --apply` runs it: its stdout is the public log."""
    import dotenv
    closed, deals, _ = _world(monkeypatch, [_row("ZZHA"), _row("ZZSE")], [_order("DIACONSTRUCTED01")], db_error=db_error)
    # runpy runs a second copy of the module, so its own table writes reach this stand-in as well.
    import db_pool
    lookup = db_pool.get_db()

    class _DB:
        def run(self, sql, **kw):
            return lookup.run(sql, **kw) if "from working_orders" in sql else []

        def close(self):
            pass

    monkeypatch.setattr(db_pool, "get_db", lambda *a, **k: _DB())
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", ["auto_close_failed_opens.py", "--date", DAY, "--user", "Alex", "--apply"])
    caplog.set_level("INFO")
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(Path(ac.__file__)), run_name="__main__")
    out = capsys.readouterr()
    text = out.out + out.err + caplog.text
    assert stopped.value.code == code
    assert closed == ([] if db_error else [deals[1]])
    for secret in ("ZZHA", "ZZSE", "DIACONSTRUCTED", "XX.D."):
        assert secret not in text, text
    if db_error:
        assert "working_orders read failed: ConnectionError: pool is full" in out.out
    else:
        assert "'not_ours': 1" in out.out and "keeping <instrument>: not placed by the system" in caplog.text


class _Sqlite:
    """working_orders in a real SQL engine, so the query itself is judged. `= any(:x)` is Postgres; here it is `in (...)`."""

    def __init__(self, rows):
        import sqlite3
        self.db = sqlite3.connect(":memory:")
        self.db.execute("create table working_orders (deal_id text, fill_deal_id text, user_id text, status text)")
        self.db.executemany("insert into working_orders values (?,?,?,?)", rows)

    def run(self, sql, **kw):
        import re
        args = {}

        def _in(m):
            keys = [f"{m.group(1)}{i}" for i in range(len(kw[m.group(1)]))]
            args.update(zip(keys, kw[m.group(1)]))
            return "in (" + ",".join(":" + k for k in keys) + ")"
        return self.db.execute(re.sub(r"= any\(:(\w+)\)", _in, sql), args).fetchall()

    def close(self):
        pass


def test_the_query_itself_picks_only_this_account_s_order_ids(monkeypatch):
    import account_scope
    import db_pool
    db = _Sqlite([("ZZ-OURS", None, "profile-1", "EXPIRED"), ("ZZ-LOGIN", None, "Alex", "FILLED"),
                  ("ZZ-OTHER", None, "profile-2", "FILLED"), ("WATCH-1", "ZZ-INFERRED", "profile-1", "FILLED"),
                  (None, "ZZ-NULL", "profile-1", "FILLED"), (None, None, "Alex", "DELETED")])
    monkeypatch.setattr(db_pool, "get_db", lambda *a, **k: db)
    monkeypatch.setattr(account_scope, "row_identities", lambda login=None: ["Alex", "profile-1"])
    held = [{"deal_id": d, "ticker": "ZZ"} for d in
            ("ZZ-OURS", "ZZ-LOGIN", "ZZ-OTHER", "ZZ-INFERRED", "ZZ-NULL", "ZZ-HAND", None)]
    assert ac.system_deals("Alex", held) == {"ZZ-OURS", "ZZ-LOGIN"}


def test_a_failed_lookup_s_own_message_is_already_safe_for_the_public_log(monkeypatch):
    """audit_trading_state logs this message as it is."""
    import db_pool
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(db_pool, "get_db", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad ZZ-DEAL of ZZHA.L")))
    with pytest.raises(RuntimeError) as failed:
        ac.system_deals("Alex", [{"deal_id": "ZZ-DEAL", "ticker": "ZZHA.L"}])
    assert "working_orders read failed: ValueError: bad" in str(failed.value)
    assert "ZZ-DEAL" not in str(failed.value) and "ZZHA" not in str(failed.value)


# --- each failing step of a real close, in an Actions log ---

@pytest.mark.parametrize("step", ["not dealable", "intent", "close", "outcome"])
def test_no_failing_step_of_a_close_names_the_instrument_in_the_public_log(monkeypatch, caplog, step):
    import ig_shim
    import market_hours
    closed, deals, run = _world(monkeypatch, [_row("ZZSE")], [_order("DIACONSTRUCTED00")])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    def boom(*a, **k):
        raise RuntimeError(f"step refused ZZSE {deals[0]}")

    def record(db, user, row, profit, currency, outcome):
        if (step == "intent") == (outcome == "submitted"):
            boom()
    if step == "not dealable":
        monkeypatch.setattr(market_hours, "is_tradeable_now", lambda e: False)
    elif step == "close":
        monkeypatch.setattr(ig_shim, "close_trade", boom)
    else:
        monkeypatch.setattr(ac, "record", record)
    summary = run(DAY)
    text = caplog.text + str(ac.public_summary(summary))
    assert "ZZSE" not in text and deals[0] not in text, text
    assert ("IG will not deal" if step == "not dealable" else "step refused") in caplog.text
    assert summary["closed"] == (step == "outcome")
    assert ac.exit_code(summary) == (step in ("intent", "close"))


def test_a_pass_that_dies_after_the_ownership_check_names_the_cause_and_no_instrument(monkeypatch, caplog):
    closed, deals, run = _world(monkeypatch, [_row("ZZSE")], [_order("DIACONSTRUCTED00")])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(ac, "ensure_schema", lambda db: (_ for _ in ()).throw(RuntimeError(f"no table ZZSE {deals[0]}")))
    summary = run(DAY)
    assert closed == [] and ac.exit_code(summary) == 1
    for text in (caplog.text, summary["error"]):
        assert "no table" in text and "ZZSE" not in text and deals[0] not in text, text


@pytest.mark.parametrize("key", ["error", "paused"])
def test_the_printed_summary_hides_an_epic_in_ig_s_own_words(monkeypatch, key):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    shown = ac.public_summary({"rows": [], "failures": [], key: "IG said no to /markets/XX.D.ZZSE.DAILY.IP"})
    assert shown[key] == "IG said no to /markets/<epic>"


# --- the trading state audit, through its real run() ---

def _audit_world(monkeypatch, names, ours):
    import contextlib
    import db_pool
    import ig_shim
    import market_hours
    import order_filter_audit
    rows = [_row(t or "ZZPIN") for t in names]
    _, deals, _ = _world(monkeypatch, rows, [_order(f"DIACONSTRUCTED{i:02d}") for i in ours])
    monkeypatch.setattr(ig_shim, "tickers_for_epics",
                        lambda epics: {f"XX.D.T{i}.DAILY.IP": t for i, t in enumerate(names) if t})
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ats, "open_working_rows", lambda owner=None: [])
    monkeypatch.setattr(market_hours, "close_utc", lambda tk, d: dt.datetime(2026, 3, 2, 16, 30, tzinfo=dt.timezone.utc))
    return lambda: ats.run(on_date=DAY, user="Alex", alert=False, now=dt.datetime(2026, 3, 2, 21, 0, tzinfo=dt.timezone.utc))


def test_the_audit_never_says_the_closer_missed_a_hand_trade(monkeypatch):
    """ZZHA is his. None is a pinned epic epic_lookup cannot name today; ZZPIN is the same once P-301 names it."""
    for names in (["ZZHA", None, "ZZSE"], ["ZZHA", "ZZPIN", "ZZSE"]):
        res = _audit_world(monkeypatch, names, ours=[2])()
        assert len(res["findings"]) == 1 and res["findings"][0].startswith("ZZSE "), res
        assert "the closer did not act" in res["findings"][0]


def test_the_audit_is_clear_when_every_open_position_is_his(monkeypatch):
    assert _audit_world(monkeypatch, ["ZZHA", "ZZPIN"], ours=[])()["findings"] == []
