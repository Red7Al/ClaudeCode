#!/usr/bin/env python3
# ======================================================================================================================
# File:         test_reconcile_p70_guards.py
# Created:      2026-12-06 (test-specialist, independent review of P-70)
#
# Cases the author's tests left open, each found by a mutant that survived test_reconcile_history.py:
#   * the SCHEDULED run's cutoff (LIVE_FROM) -- the guarantee that nothing dated before 2026-12-07 is recorded and no
#     stale positions row is deleted -- was only tested with an explicit cutoff;
#   * IG's own P&L could be replaced by the computed one (the fixture's two numbers were equal);
#   * a partial close, the second day rebuilt, the slippage review off for history, rejected records, close reasons;
#   * apply_repair had no test at all (originals kept, conditional update, positions delete only for a closed row);
#   * Cron Watch's main() could drop the reconcile check.
# Fixtures reuse test_reconcile_history's IG record shapes (measured 2026-12-06, ids substituted: public repo).
# ======================================================================================================================

import datetime as dt
import json

import pytest

import ig_shim
import reconcile_fills as rf
import run_cron_watch as cw
import working_order_state as wos
from test_reconcile_history import (CHAIN, CLOSED, FILLED, PROFILE, TX, _act, _Book, _Ledger, _order, _prow,
                                    world)  # noqa: F401  (world is a fixture)

UTC = dt.timezone.utc


# ── The scheduled run's cutoff is LIVE_FROM, end to end ───────────────────────────────────────────────

class _BookWithPositions(_Book):
    """_Book plus a positions table, so the stale-row path is exercised through run()."""

    def run(self, sql, **kw):
        q = " ".join(sql.split())
        if q.startswith("select id, user_id, epic, ticker"):
            return [[p[c] for c in rf.POSITION_COLUMNS] for p in self.positions]
        return super().run(sql, **kw)


def test_the_scheduled_run_records_no_close_before_live_from_and_deletes_no_stale_row(world, monkeypatch):
    """CHAIN's close is 2026-11-19, before LIVE_FROM. run(apply=True) must write nothing for it."""
    world["activity"] = CHAIN
    world["book"] = _BookWithPositions([_order(status="EXPIRED")], positions=[_prow()])
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: list(TX.values()))
    logged = []
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a, **k: logged.append((a, k)))

    rf.run(user="Alex", apply=True)

    assert logged == [], "a close dated before LIVE_FROM was recorded by the scheduled run"
    assert not [q for q, _kw in world["book"].writes if "positions" in q or "trade_log" in q]
    assert "stale:ORDER1" in world["store"][rf.HEARTBEAT_KEY]["seen"]


def test_live_from_is_the_agreed_date():
    assert rf.LIVE_FROM == "2026-12-07T00:00:00"


# ── Close logging: IG's money, partial closes, both days, no review for history ──────────────────────

@pytest.fixture
def ledger(monkeypatch):
    db = _Ledger(positions={"ORDER1"})
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    return db


def _pos():
    return rf.build_plan([_order()], set(), [], wos.history_from_activity(CHAIN), TX, {"ORDER1": _prow()}, set(), {},
                         [PROFILE], cutoff="2026-08-01T00:00:00",
                         now=dt.datetime(2026, 11, 19, 6, tzinfo=UTC))["closes"][0]["pos"]


def test_igs_pnl_is_kept_even_when_it_differs_from_the_levels(ledger):
    """IG's figure includes currency conversion and charges; the computed one is only a fallback."""
    assert ig_shim._log_trade_close_to_db("ORDER1", 1010.0, "SYSTEM", close_deal_id="CLOSE1",
                                          closed_at="2026-11-19T00:24:43+00:00", pnl=-3.91, pos=_pos(),
                                          review=False) is None

    assert ledger.trades[0]["pnl"] == -3.91


def test_a_computed_pnl_has_the_right_sign_for_a_sell():
    """Fallback path (the close button): a SELL closed higher loses."""
    class _Db(_Ledger):
        pass
    db = _Db(positions={"ORDER1"})
    import unittest.mock as m
    with m.patch.object(ig_shim, "get_db", lambda: db):
        ig_shim._log_trade_close_to_db("ORDER1", 1010.0, "MANUAL", pos=_pos(), review=False)
    assert db.trades[0]["pnl"] == round((1000.5 - 1010.0) * 0.5, 2)


def test_two_partial_closes_are_two_trades(ledger):
    for cid, keep in (("CLOSE1", True), ("CLOSE2", False)):
        assert ig_shim._log_trade_close_to_db("ORDER1", 1010.0, "SYSTEM", close_deal_id=cid,
                                              closed_at="2026-11-19T00:24:43+00:00", pnl=-2.0, pos=_pos(),
                                              review=False, keep_open=keep) is None

    assert [t["cid"] for t in ledger.trades] == ["CLOSE1", "CLOSE2"]
    assert ledger.positions == set()


def test_a_partial_close_in_the_plan_keeps_the_position_open():
    still_open = {"deal_id": "ORDER1", "epic": "EPIC.A", "direction": "SELL", "size": 0.25, "level": 1000.5,
                  "stop": 1009.0, "limit": 900.0, "created": "2026-11-18T23:50:48"}
    plan = rf.build_plan([_order(status="FILLED")], set(), [still_open], wos.history_from_activity(CHAIN), TX,
                         {"ORDER1": _prow()}, set(), {}, [PROFILE], cutoff="2026-08-01T00:00:00",
                         now=dt.datetime(2026, 11, 19, 6, tzinfo=UTC))

    assert [i["keep_open"] for i in plan["closes"]] == [True]


def test_completing_a_close_button_row_rebuilds_its_old_day_too(ledger):
    """The button wrote the row on 2026-11-19 (the ledger's stored day); IG says it closed on 2026-11-20."""
    ledger.trades.append({"id": 0, "deal": "ORDER1", "cid": None, "pnl": -9.0, "closed": None, "price": 0})

    ig_shim._log_trade_close_to_db("ORDER1", 1010.0, "SYSTEM", close_deal_id="CLOSE1",
                                   closed_at="2026-11-20T00:24:43+00:00", pnl=-4.75, pos=_pos(), review=False)

    assert {d for _u, d in ledger.days} == {"2026-11-19", "2026-11-20"}


def test_a_close_read_from_history_sends_no_slippage_alert(ledger, monkeypatch):
    sent = []
    import notify
    monkeypatch.setattr(notify, "alert_stop_slippage", lambda **k: sent.append(k))
    monkeypatch.setattr(ig_shim, "_post_trade_review", lambda *a, **k: sent.append(a))
    # 1030 is 2.4x the stop distance beyond the 1009 stop of a SELL: the live path raises a slippage alert.
    ig_shim._log_trade_close_to_db("ORDER1", 1030.0, "SYSTEM", close_deal_id="CLOSE1",
                                   closed_at="2026-11-19T00:24:43+00:00", pnl=-14.75, pos=_pos(), review=False)

    assert sent == [] and ledger.trades[0]["pnl"] == -14.75


def test_the_live_close_path_still_raises_the_slippage_alert(ledger, monkeypatch):
    """Control for the test above: the same close with review on does alert, so the fixture can trigger it."""
    sent = []
    import notify
    monkeypatch.setattr(notify, "alert_stop_slippage", lambda **k: sent.append(k))
    monkeypatch.setattr(ig_shim, "_post_trade_review", lambda *a, **k: None)
    ig_shim._log_trade_close_to_db("ORDER1", 1030.0, "SYSTEM", pos=_pos())

    assert len(sent) == 1


# ── What IG's history says: rejected records and close reasons ────────────────────────────────────────

def test_a_rejected_fill_or_close_is_not_something_that_happened():
    rejected_fill = dict(FILLED, status="REJECTED")
    rejected_close = dict(CLOSED, status="REJECTED")

    history = wos.history_from_activity([rejected_fill, rejected_close])

    assert history == {"fills": {}, "deleted": {}, "closes": []}


def test_get_close_reason_skips_a_rejected_close(monkeypatch):
    class _S:
        def get(self, *a, **k):
            return {"activities": [dict(CLOSED, status="REJECTED", details=dict(CLOSED["details"], level=1.0)),
                                   CLOSED]}
    monkeypatch.setattr(ig_shim, "session", _S())

    assert ig_shim.get_close_reason("ORDER1") == ("SYSTEM", 1010.0)


@pytest.mark.parametrize("channel, reason", [("SYSTEM", "SYSTEM"), ("DEALER", "SYSTEM"),
                                             ("PUBLIC_WEB_API", "MANUAL"), ("WEB", "MANUAL")])
def test_close_reason_by_channel(channel, reason):
    act = _act([("POSITION_CLOSED", "ORDER1")], "CLOSE1", "2026-11-19T00:24:43", channel=channel)

    assert wos.close_reason(act) == reason


def test_activity_with_more_than_twenty_pages_raises(monkeypatch):
    page = {"metadata": {"paging": {"next": "/history/activity?to=2026-11-18T00:00:00"}}}
    calls = []

    class _S:
        def get(self, *a, **k):
            calls.append(1)
            return dict(page, activities=[dict(CLOSED, dealId=f"C{len(calls)}")])
    monkeypatch.setattr(ig_shim, "session", _S())

    with pytest.raises(RuntimeError, match="more than 20 pages"):
        ig_shim.get_activity("2026-08-01T00:00:00", gap_s=0)


# ── apply_repair (never scheduled; rule 6) ───────────────────────────────────────────────────────────

class _RecDb:
    def __init__(self, log):
        self.log = log

    def run(self, sql, **kw):
        self.log.append((" ".join(sql.split()), kw))
        if "information_schema" in sql:
            return [list(c) for c in ig_shim.TRADE_CLOSE_COLUMNS]
        return []

    def close(self):
        pass


def _rep(original=True):
    item = {"close": {"position_id": "ORDER1", "close_id": "CLOSE1", "reason": "SYSTEM", "date": "2026-11-19"},
            "tx": TX["CLOSE1"], "original": _prow() if original else None, "pos": _pos(), "keep_open": False}
    old = {"id": "t-1", "user_id": PROFILE, "closed_at": "2026-11-25", "close_price": 0, "pnl": 500.25}
    return {"statuses": [], "inserts": [], "updates": [(old, item)], "removals": [], "unresolved": [],
            "days": {(PROFILE, "2026-11-19"): (None, (-4.75, 1))}}


def test_apply_repair_keeps_originals_first_and_updates_only_unrepaired_rows(monkeypatch):
    log = []
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _RecDb(log))
    monkeypatch.setattr(ig_shim, "rebuild_daily_pnl", lambda db, u, d: log.append(("REBUILD", (u, d))))

    assert rf.apply_repair(_rep(), "Alex") == []

    sql = [q for q, _ in log]
    day_save = next(i for i, q in enumerate(sql) if q.startswith("update daily_pnl set repair_original"))
    trade = next(i for i, q in enumerate(sql) if q.startswith("update trade_log"))
    rebuild = sql.index("REBUILD")
    assert day_save < trade < rebuild
    assert "repair_original is null" in sql[day_save], "a second repair must not overwrite the first original"
    assert sql[trade].endswith("where id = :v_id and close_deal_id is null")
    kept = json.loads(log[trade][1]["v_original"])
    assert kept["trade_log"]["pnl"] == 500.25 and kept["positions"]["deal_id"] == "ORDER1"
    assert any(q == "delete from positions where deal_id = :d" for q in sql)


def test_apply_repair_deletes_no_positions_row_it_did_not_list(monkeypatch):
    log = []
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _RecDb(log))
    monkeypatch.setattr(ig_shim, "rebuild_daily_pnl", lambda db, u, d: None)

    rf.apply_repair(_rep(original=False), "Alex")

    assert not [q for q, _ in log if q.startswith("delete from positions")]


def _old_trade(opened, size=0.5, id_="t-1"):
    return {"id": id_, "user_id": PROFILE, "epic": "EPIC.A", "direction": "SELL", "size": size, "opened_at": opened,
            "open_price": 1000.5,
            "closed_at": dt.datetime(2026, 11, 25, 9, tzinfo=UTC), "close_price": 0, "pnl": 500.25,
            "close_reason": "SYSTEM", "close_deal_id": None}


def _repair(trade_rows):
    return rf.build_repair([_order(status="EXPIRED")], wos.history_from_activity(CHAIN), TX, {"ORDER1": _prow()},
                           trade_rows, {}, {}, [PROFILE], "2026-08-01T00:00:00",
                           now=dt.datetime(2026, 11, 19, 6, tzinfo=UTC))


def test_an_old_trade_opened_days_apart_is_not_taken_as_this_close():
    rep = _repair([_old_trade(dt.datetime(2026, 11, 10, tzinfo=UTC))])

    assert rep["updates"] == [] and len(rep["inserts"]) == 1


def test_two_candidate_old_trades_are_ambiguous_and_neither_is_rewritten():
    near = dt.datetime(2026, 11, 18, 23, 51, tzinfo=UTC)
    rep = _repair([_old_trade(near), _old_trade(near, id_="t-2")])

    assert rep["updates"] == []


def test_apply_repair_rewrites_pnl_pct_with_pnl(monkeypatch):
    log = []
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _RecDb(log))
    monkeypatch.setattr(ig_shim, "rebuild_daily_pnl", lambda db, u, d: None)

    rf.apply_repair(_rep(), "Alex")

    (trade,) = [q for q, _ in log if q.startswith("update trade_log")]
    assert "pnl_pct" in trade


# ── Cron Watch wires the heartbeat check into main() ─────────────────────────────────────────────────

def test_cron_watch_main_fails_when_the_reconciler_has_stopped(monkeypatch):
    monkeypatch.setattr("sys.argv", ["run_cron_watch.py"])
    for name in ("check", "check_account_requests"):
        if hasattr(cw, name):
            monkeypatch.setattr(cw, name, lambda *a, **k: 0)
    monkeypatch.setattr(cw, "check_reconcile", lambda dry_run=False: 1)
    monkeypatch.setattr(cw, "check_db_size", lambda dry_run=False: 0)

    assert cw.main() == 1


# ── Round 2 (re-review of the fixes): cases found by mutants that survived ───────────────────────────

OTHER = "00000000-0000-0000-0000-000000000002"


def test_a_mismatch_already_told_is_not_emailed_again_on_a_later_day(world):
    """The heartbeat's 'told' list, not the daily subject cap, is what stops the repeat."""
    for _pass in range(2):
        rf.run(user="Alex", apply=True)
    assert len(world["mail"]) == 1

    world["config"].clear()                                  # a new day: the subject cap no longer blocks it
    rf.run(user="Alex", apply=True)

    assert len(world["mail"]) == 1


def test_an_adopted_row_keeps_the_user_it_was_written_for():
    from test_reconcile_history import _old_row
    plan = rf.build_plan([_order()], set(), [], wos.history_from_activity(CHAIN), TX, {}, set(), {},
                         [PROFILE, OTHER], cutoff="2026-08-01T00:00:00",
                         now=dt.datetime(2026, 11, 19, 6, tzinfo=UTC), legacy=[_old_row(user_id=OTHER)])

    (item,) = plan["closes"]
    assert item["adopt"] == "t-1" and item["pos"]["user_id"] == OTHER


def test_legacy_rows_exclude_rows_that_already_carry_an_ig_id():
    """A row already completed with IG's ids is some other close; adopting it would overwrite that trade."""
    seen = []

    class _Db:
        def run(self, sql, **kw):
            seen.append(" ".join(sql.split()))
            return []

    rf._legacy_rows(_Db(), [PROFILE], has_ids=True)
    rf._legacy_rows(_Db(), [PROFILE], has_ids=False)

    assert seen[0].endswith("and deal_id is null and close_deal_id is null")
    assert "deal_id" not in seen[1].split("from trade_log")[1], "before the columns exist they cannot be named"


def test_adopting_a_row_keeps_its_first_original_and_sets_the_position_id(monkeypatch):
    log = []

    class _Db:
        def run(self, sql, **kw):
            q = " ".join(sql.split())
            log.append((q, kw))
            if "information_schema" in q:
                return [list(c) for c in ig_shim.TRADE_CLOSE_COLUMNS]
            if q.startswith("select (closed_at"):
                return [[dt.date(2026, 11, 19)]]
            return []

        def close(self):
            pass
    monkeypatch.setattr(ig_shim, "get_db", lambda: _Db())

    assert ig_shim._log_trade_close_to_db("ORDER1", 1010.0, "SYSTEM", close_deal_id="CLOSE1",
                                          closed_at="2026-11-19T00:24:43+00:00", pnl=-4.75, pos=_pos(),
                                          review=False, adopt_id="t-1") is None

    (q, kw), = [(q, kw) for q, kw in log if q.startswith("update trade_log")]
    assert "repair_original = coalesce(repair_original, json_build_object(" in q
    assert "deal_id = :v_deal" in q and kw["v_deal"] == "ORDER1" and kw["v_id"] == "t-1"


def _week(rows):
    from test_reconcile_history import _ledger_db
    today = f"{dt.datetime.now():%Y-%m-%d} 10:00:00"
    return _ledger_db([r[:5] + (today,) for r in rows])


def _weekly_stats(monkeypatch, rows):
    import cot_analysis
    import notify
    import run_session
    wrapper, _db = _week(rows)
    sent = []
    monkeypatch.setattr(cot_analysis, "refresh_all_cot", lambda: None)
    monkeypatch.setattr(run_session, "refresh_senator_scores", lambda: None)
    monkeypatch.setattr(run_session, "refresh_superinvestors", lambda: None)
    monkeypatch.setattr(run_session, "_pool_get_db", lambda: wrapper)
    monkeypatch.setattr(notify, "weekly_digest", lambda **k: sent.append(k["stats"]))
    run_session.run_weekend_review()
    return sent[0]


WEEK = [(PROFILE, "AAA.AX", "SELL", -4.0, "WEB_BRIDGE"), (PROFILE, "BBB", "BUY", 6.0, "WEB_BRIDGE"),
        (PROFILE, "HAND", "BUY", 90.0, "IG_UNMATCHED")]


def test_a_winning_hand_trade_is_not_a_weekly_win(monkeypatch):
    stats = _weekly_stats(monkeypatch, WEEK)

    assert stats["total_pnl"] == 92.0 and stats["trade_count"] == 2 and stats["win_rate"] == pytest.approx(50.0)


def test_the_weekly_best_trade_is_a_system_trade(monkeypatch):
    assert _weekly_stats(monkeypatch, WEEK)["best_trade"].startswith("BBB")


def test_a_winning_hand_trade_is_not_a_daily_win():
    from test_reconcile_history import _ledger_db
    wrapper, db = _ledger_db([(PROFILE, "HAND", "BUY", 90.0, "IG_UNMATCHED", "2026-11-19 12:00:00"),
                              (PROFILE, "BBB", "BUY", -6.0, "WEB_BRIDGE", "2026-11-19 11:00:00")])

    ig_shim.rebuild_daily_pnl(wrapper, PROFILE, "2026-11-19")

    assert db.execute("select total_pnl, trade_count, win_count, loss_count from daily_pnl").fetchone() == \
        (84.0, 1, 0, 1)


def test_a_hand_close_is_not_booked_to_whichever_profile_is_listed_first():
    plan = rf.build_plan([], set(), [], wos.history_from_activity(CHAIN), TX, {}, set(), {}, [OTHER, PROFILE],
                         cutoff="2026-08-01T00:00:00", now=dt.datetime(2026, 11, 19, 6, tzinfo=UTC))

    assert plan["closes"] == [] and "close:CLOSE1" in plan["mismatches"]


# ── Round 3: who owns a hand close ──────────────────────────────────────────────────────────────────

def test_account_owners_asks_the_database_for_the_account_being_read(monkeypatch):
    import types
    seen = []

    class _Db:
        def run(self, sql, **kw):
            seen.append((" ".join(sql.split()), kw))
            return [[PROFILE]]
    monkeypatch.setattr(ig_shim, "session_for", lambda user=None: types.SimpleNamespace(_account_id="ACC-1"))

    assert rf._account_owners(_Db(), "Alex", [OTHER, PROFILE]) == [PROFILE]
    (q, kw), = seen
    assert q.endswith("where id = any(:u) and ig_account_id = :a") and kw == {"u": [OTHER, PROFILE], "a": "ACC-1"}


@pytest.mark.parametrize("accounts, booked", [({OTHER: "ACC-X", PROFILE: "ACC-1"}, True),
                                              ({OTHER: "ACC-X", PROFILE: "ACC-Y"}, False)])
def test_the_repair_run_books_a_hand_close_only_to_the_account_owner(world, monkeypatch, capsys, accounts, booked):
    """End to end through repair(): the owners it reads must reach build_repair (not default to every profile)."""
    import types

    import account_scope
    from test_reconcile_history import _Accounts
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda login=None: [OTHER, PROFILE])
    monkeypatch.setattr(ig_shim, "session_for", lambda user=None: types.SimpleNamespace(_account_id="ACC-1"))
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: list(TX.values()))
    world["activity"] = CHAIN
    world["book"] = _Accounts(accounts)

    assert rf.main(["--repair", "--user", "Alex"]) == 0

    out = capsys.readouterr().out
    assert ("TRADE   add" in out) is booked and ("NOT recorded" in out) is (not booked)
