#!/usr/bin/env python3
# ======================================================================================================================
# File:         test_reconcile_repair_p80.py
# Created:      2026-12-07
#
# P-80: the history repair's first live dry run was wrong. It added three trades trade_log already held (three rows,
# one instrument, one size, a day apart: told apart only by open price), and left orders CANCELLED although an IG close
# named their deal id. Row SHAPES are trade_log's (numeric columns arrive as Decimal; the old close button wrote no
# deal ids) and IG's records as in test_reconcile_history; every id, instrument, level and amount is made up, because
# this repository is public.
# ======================================================================================================================

import datetime as dt
from decimal import Decimal

import pytest

import ig_shim
import reconcile_fills as rf
import working_order_state as wos
from test_reconcile_history import (CUTOFF, NOW, PROFILE, _act, _Book, _code, _order, _prow,
                                    world)  # noqa: F401  (world is a fixture)

UTC = dt.timezone.utc
OPENS = {"P1": 4621.607, "P2": 4605.6, "P3": 4603.6}          # one instrument, one size, three trades
BASE = ["--repair", "--user", "Alex"]


def _closed(position, close=None, date="2026-11-19T00:24:43"):
    return _act([("POSITION_CLOSED", position)], close or f"C-{position}", date, direction="BUY", level=1010.0)


def _tx(close, open_level, open_date="2026-11-18T23:50:48"):
    return {"reference": close, "date": "2026-11-19T00:24:43", "open_date": open_date, "open_level": open_level,
            "close_level": 1010.0, "size": -0.5, "pnl": -4.75, "kind": "TRADE"}


def _row(id_, open_price, **kw):
    """A trade_log row as the old close button wrote it."""
    row = {"id": id_, "user_id": PROFILE, "epic": "EPIC.A", "direction": "SELL", "size": Decimal("0.5"),
           "opened_at": dt.datetime(2026, 11, 18, 23, 55, tzinfo=UTC),
           "open_price": None if open_price is None else Decimal(str(open_price)),
           "closed_at": dt.datetime(2026, 11, 19, 0, 26, tzinfo=UTC), "close_price": Decimal("1010.0"),
           "pnl": Decimal("0.0"), "pnl_pct": Decimal("0.0"), "close_reason": "MANUAL", "session": "WEB_BRIDGE",
           "close_deal_id": None}
    row.update(kw)
    return row


def _filled(id_, position, **kw):
    return _order(id_, deal=position, status="FILLED", **kw)


def _three():
    orders = [_filled(n, p) for n, p in enumerate(OPENS, start=1)]
    activity = [_closed(p) for p in OPENS]
    tx = {f"C-{p}": _tx(f"C-{p}", level) for p, level in OPENS.items()}
    return orders, activity, tx


def _repair(orders, activity, tx, rows=(), prows=None, daily=None, open_ids=()):
    extra = {"open_ids": open_ids} if open_ids else {}
    return rf.build_repair(orders, wos.history_from_activity(activity), tx, prows or {}, list(rows), daily or {}, {},
                           [PROFILE], CUTOFF, now=NOW, **extra)


def _plan(orders, activity, tx, legacy):
    return rf.build_plan(orders, set(), [], wos.history_from_activity(activity), tx, {}, set(), {}, [PROFILE],
                         cutoff=CUTOFF, now=NOW, legacy=legacy)


# ── One matcher, open price included: the repair ─────────────────────────────────────────────────────

def test_the_repair_tells_three_like_trades_apart_by_open_price_and_adds_none():
    orders, activity, tx = _three()
    rows = [_row(f"t-{p}", level) for p, level in OPENS.items()]

    rep = _repair(orders, activity, tx, rows)

    assert rep["inserts"] == []
    assert {old["id"]: item["close"]["position_id"] for old, item in rep["updates"]} == {
        "t-P1": "P1", "t-P2": "P2", "t-P3": "P3"}
    assert rep["unresolved"] == [] == rep["blockers"]


@pytest.mark.parametrize("rows", [
    [_row("t-1", 4605.6), _row("t-2", 4605.6)],                       # two rows, same open price
    [_row("t-1", None)],                                              # a row with no open price to compare
])
def test_a_close_that_cannot_be_told_from_an_old_row_is_never_added(rows):
    rep = _repair([_filled(1, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, rows)

    assert rep["inserts"] == [] and rep["updates"] == [] and rep["days"] == {}
    (why,) = [u for u in rep["unresolved"] if "NOT recorded" in u]
    for row in rows:
        assert row["id"] in why
        assert any(u.startswith(f"trade_log row {row['id']} ") for u in rep["unresolved"])


def test_the_ambiguity_line_does_not_depend_on_the_order_the_database_returns_rows():
    rows = [_row("t-1", 4605.6), _row("t-2", 4605.6)]
    texts = [rf.describe_repair(_repair([_filled(1, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, order))
             for order in (rows, rows[::-1])]

    assert rf._code(texts[0]) == rf._code(texts[1])


# ── The same matcher in the scheduled run ────────────────────────────────────────────────────────────

def test_the_scheduled_run_adopts_the_row_with_the_closes_open_price():
    plan = _plan([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)},
                 [_row("t-1", 4621.607), _row("t-2", 4605.6)])

    assert [i["adopt"] for i in plan["closes"]] == ["t-2"] and plan["mismatches"] == {}


def test_the_scheduled_run_writes_nothing_for_a_row_whose_open_price_is_missing():
    plan = _plan([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, [_row("t-1", None)])

    assert plan["closes"] == [] and "t-1" in plan["mismatches"]["close:C-P2"]


class _TradeBook(_Book):
    """_Book plus trade_log, returning exactly the columns the SQL names -- a column not selected is not there."""

    def __init__(self, orders, trades=(), positions=()):
        super().__init__(orders, positions)
        self.trades = list(trades)

    def run(self, sql, **kw):
        q = " ".join(sql.split())
        if "from user_profiles" in q:
            return [[PROFILE]]                               # this profile owns the IG account being read
        if q.startswith("select id, user_id, epic, direction, size") and " from trade_log " in q:
            columns = q[len("select "):q.index(" from ")].split(", ")
            return [[t.get(c) for c in columns] for t in self.trades]
        return super().run(sql, **kw)


def _live_world(world, monkeypatch, book, activity, tx, positions=()):
    world["activity"], world["book"] = activity, book
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: list(tx.values()))
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: list(positions))


def test_the_scheduled_run_reads_the_open_price_from_trade_log(world, monkeypatch):
    monkeypatch.setattr(rf, "LIVE_FROM", CUTOFF)
    book = _TradeBook([_filled(2, "P2")], [_row("t-1", 4621.607), _row("t-2", 4605.6)])
    _live_world(world, monkeypatch, book, [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)})
    calls = []
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a, **k: calls.append(k["adopt_id"]))

    rf.run(user="Alex", apply=True)

    assert calls == ["t-2"]


def test_the_repair_run_reads_the_open_price_from_trade_log(world, monkeypatch, capsys):
    orders, activity, tx = _three()
    rows = [_row(f"t-{p}", level) for p, level in OPENS.items()]
    _live_world(world, monkeypatch, _TradeBook(orders, rows), activity, tx)

    assert rf.main(BASE) == 0

    out = capsys.readouterr().out
    assert out.count("TRADE   update row") == 3 and "TRADE   add" not in out and "LEFT" not in out
    assert "To apply exactly this list" in out


# ── A close naming the order's deal id proves the fill ───────────────────────────────────────────────

@pytest.mark.parametrize("status", ["CANCELLED", "EXPIRED"])
def test_a_close_proves_the_fill_of_an_order_filled_before_the_history_read(status):
    order = _order(145, deal="P1", status=status, placed_at=dt.datetime(2026, 7, 7, 11, 30, tzinfo=UTC))

    rep = _repair([order], [_closed("P1")], {"C-P1": _tx("C-P1", 4605.6, open_date="2026-07-28T14:00:05")})

    ((row, new, note, fill_id, when),) = rep["statuses"]
    assert (row["id"], new, fill_id, when) == (145, "FILLED", "P1", "2026-07-28T14:00:05")
    assert f"was {status}" in note and "C-P1" in note
    assert len(rep["inserts"]) == 1 and rep["blockers"] == []


def test_a_proven_fill_with_no_known_open_time_is_left_and_says_why():
    """Writing FILLED without a time would stamp filled_at with the time of the repair."""
    order = _order(145, deal="P1", status="CANCELLED", placed_at=dt.datetime(2026, 7, 7, tzinfo=UTC))

    rep = _repair([order], [_closed("P1")], {})

    assert rep["statuses"] == []
    assert any(u.startswith("order 145 ") and "C-P1" in u and "no transaction gives the time" in u
               for u in rep["unresolved"])


# ── A position IG still holds keeps its row ──────────────────────────────────────────────────────────

STILL_OPEN = {"market": {"epic": "EPIC.A"},
              "position": {"dealId": "P1", "direction": "SELL", "size": 0.25, "level": 4605.6, "stopLevel": 1009.0,
                           "limitLevel": 900.0, "createdDateUTC": "2026-11-18T23:50:48"}}


@pytest.mark.parametrize("held, removed", [([STILL_OPEN], False), ([], True)])
def test_a_partly_closed_position_ig_still_holds_keeps_its_row(world, monkeypatch, capsys, held, removed):
    book = _TradeBook([_filled(1, "P1")], positions=[_prow("P1")])
    _live_world(world, monkeypatch, book, [_closed("P1")], {"C-P1": _tx("C-P1", 4605.6)}, positions=held)

    assert rf.main(BASE) == 0

    out = capsys.readouterr().out
    assert "TRADE   add" in out and ("REMOVE  positions row" in out) is removed


@pytest.mark.parametrize("old_row", [[], [_row("t-1", 4605.6)]], ids=["added", "updated"])
def test_applying_the_repair_does_not_delete_an_open_positions_row(monkeypatch, old_row):
    writes, closes = [], []

    class _Db:
        def run(self, sql, **kw):
            writes.append(" ".join(sql.split()))
            return [list(c) for c in ig_shim.TRADE_CLOSE_COLUMNS] if "information_schema" in sql else []

        def close(self):
            pass
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db())
    monkeypatch.setattr(ig_shim, "rebuild_daily_pnl", lambda db, u, d: None)
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a, **k: closes.append(k["keep_open"]))
    monkeypatch.setattr(rf.account_scope, "row_profile_ids", lambda login=None: [PROFILE])
    rep = _repair([_filled(1, "P1")], [_closed("P1")], {"C-P1": _tx("C-P1", 4605.6)}, old_row,
                  prows={"P1": _prow("P1")}, open_ids={"P1"})

    assert rf.apply_repair(rep, "Alex") == []

    assert not [q for q in writes if q.startswith("delete from positions")]
    assert closes == ([] if old_row else [True])


# ── A list that must not be applied ──────────────────────────────────────────────────────────────────

def _blocked_world(world, monkeypatch, book):
    _live_world(world, monkeypatch, book, [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)})
    applied = []
    monkeypatch.setattr(rf, "apply_repair", lambda rep, user: applied.append(rep) or [])
    return applied


@pytest.mark.parametrize("book, why", [
    # A row left alone (another size, so not matched) with the added close's open price.
    (lambda: _TradeBook([_filled(2, "P2")], [_row("t-1", 4605.6, size=Decimal("2"))]),
     "has the same open price 4605.6 as the added close C-P2"),
    # Our own positions row names the trade, but no filled order does, and it is not labelled hand-placed.
    (lambda: _TradeBook([], positions=[_prow("P2")]), "no filled order of ours, and not labelled hand-placed"),
])
def test_a_list_with_a_block_line_cannot_be_applied(world, monkeypatch, capsys, book, why):
    applied = _blocked_world(world, monkeypatch, book())

    assert rf.main(BASE) == 0
    dry = capsys.readouterr().out
    assert "BLOCK   " in dry and why in dry
    assert "This list cannot be applied" in dry and "--confirm" not in dry

    lines = rf.repair(CUTOFF, user="Alex")
    code = rf._code(lines[:-2])                        # even the right code of this very list does not get past
    assert rf.main(BASE + ["--apply", "--confirm", code]) == 1
    assert "REFUSED nothing written: 1 BLOCK line(s)" in capsys.readouterr().out and applied == []


def test_a_hand_placed_close_needs_no_order(world, monkeypatch, capsys):
    applied = _blocked_world(world, monkeypatch, _TradeBook([]))

    assert rf.main(BASE) == 0
    out = capsys.readouterr().out
    assert f"({ig_shim.HAND_SESSION})" in out and "BLOCK" not in out
    assert rf.main(BASE + ["--apply", "--confirm", _code(out)]) == 0 and len(applied) == 1


def test_an_updated_row_with_no_filled_order_blocks_unless_it_is_labelled_hand_placed():
    """An update keeps the row's own session, so that is the label that counts."""
    tx = {"C-P2": _tx("C-P2", 4605.6)}

    ours = _repair([], [_closed("P2")], tx, [_row("t-1", 4605.6)])
    hand = _repair([], [_closed("P2")], tx, [_row("t-1", 4605.6, session=ig_shim.HAND_SESSION)])

    assert len(ours["updates"]) == 1 and "C-P2" in ours["blockers"][0]
    assert hand["blockers"] == []


def test_an_already_recorded_close_is_not_an_add_and_blocks_nothing_on_price():
    recorded = _row("t-9", 4605.6, close_deal_id="C-P2")
    unrelated = _row("t-1", 4605.6, epic="EPIC.Z")

    rep = _repair([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, [recorded, unrelated],
                  prows={"P2": _prow("P2")})

    assert rep["blockers"] == []


# ── Added by the test-specialist review (2026-12-07) ─────────────────────────────────────────────────

def test_a_row_whose_open_price_is_near_but_not_the_same_is_not_adopted():
    """Exact means exact: a level 0.6 away is not this trade's (kills a loosened tolerance)."""
    plan = _plan([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)},
                 [_row("t-1", 4605.0), _row("t-2", 4605.6)])

    assert [i["adopt"] for i in plan["closes"]] == ["t-2"] and plan["mismatches"] == {}


def test_a_left_row_with_no_open_price_does_not_crash_the_block_check():
    """A row another size (so not near) and with no open price is left; the price check must skip it, not raise."""
    rep = _repair([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)},
                  [_row("t-1", None, size=Decimal("2"))])

    assert len(rep["inserts"]) == 1 and rep["blockers"] == []
    assert any(u.startswith("trade_log row t-1 ") for u in rep["unresolved"])


def test_an_already_recorded_close_does_not_take_an_old_row_that_is_another_trade():
    """A close already in trade_log (only its positions row to tidy) must not complete an id-less row too."""
    recorded = _row("t-9", 4605.6, close_deal_id="C-P2")
    other = _row("t-1", 4605.6)

    rep = _repair([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, [recorded, other],
                  prows={"P2": _prow("P2")})

    assert rep["updates"] == []
    assert any(u.startswith("trade_log row t-1 ") for u in rep["unresolved"])


def test_an_order_left_cancelled_does_not_count_as_a_filled_order_for_the_block():
    """The close names the order, but no transaction gives its open time, so it stays CANCELLED: the added close
    then has no filled order of ours and is not hand-placed, so the list is blocked."""
    order = _order(145, deal="P1", status="CANCELLED", placed_at=dt.datetime(2026, 7, 7, tzinfo=UTC))

    rep = _repair([order], [_closed("P1")], {"C-P1": _tx("C-P1", 4605.6, open_date=None)})

    assert rep["statuses"] == [] and len(rep["inserts"]) == 1
    assert any("C-P1" in b and "no filled order of ours" in b for b in rep["blockers"])


def test_the_scheduled_run_does_not_silently_add_a_close_beside_a_row_that_differs_only_in_open_price():
    """The deployed close button writes positions.open_price. If that ever differs from IG's openLevel, the close
    must not be added silently beside the row: either adopted or reported, never a second trade with no email."""
    plan = _plan([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, [_row("t-1", 4605.0)])

    assert plan["closes"] == [] and "t-1" in plan["mismatches"]["close:C-P2"]


# ── A row differing only in open price: reported, never added beside (test-specialist NO-SHIP) ────────

def test_a_differing_open_price_is_emailed_and_nothing_is_recorded(world, monkeypatch):
    monkeypatch.setattr(rf, "LIVE_FROM", CUTOFF)
    book = _TradeBook([_filled(2, "P2")], [_row("t-1", 4605.0)])
    _live_world(world, monkeypatch, book, [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)})
    calls = []
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a, **k: calls.append(k))

    for _pass in range(2):
        rf.run(user="Alex", apply=True)

    assert calls == []
    (mail,) = world["mail"]
    for needed in ("t-1 (open 4605.0)", "opened at 4605.6", "C-P2", "NOT recorded"):
        assert needed in mail["text"]


def test_the_repair_does_not_add_a_close_beside_a_row_that_differs_only_in_open_price():
    rep = _repair([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, [_row("t-1", 4605.0)])

    assert rep["inserts"] == [] and rep["updates"] == []
    assert any("t-1 (open 4605.0)" in u and "NOT recorded" in u for u in rep["unresolved"])


@pytest.mark.parametrize("order", [["P1", "P2"], ["P2", "P1"]])
def test_a_row_another_close_owns_does_not_stop_this_one_whatever_ig_lists_first(order):
    """P1 has the old row (its price). P2 has none: P1's row must not put it in doubt, even when P2 comes first."""
    orders = [_filled(1, "P1"), _filled(2, "P2")]
    tx = {f"C-{p}": _tx(f"C-{p}", OPENS[p]) for p in order}

    plan = _plan(orders, [_closed(p) for p in order], tx, [_row("t-1", OPENS["P1"])])

    assert {i["close"]["position_id"]: i.get("adopt") for i in plan["closes"]} == {"P1": "t-1", "P2": None}
    assert plan["mismatches"] == {}


# ── A close already recorded: a row removal, not a trade ─────────────────────────────────────────────

def _recorded():
    """The close is in trade_log; its positions row is still there, and no working order names it."""
    return _repair([], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)}, [_row("t-9", 4605.6, close_deal_id="C-P2")],
                   prows={"P2": _prow("P2")})


def test_an_already_recorded_close_prints_as_a_row_removal_and_adds_and_blocks_nothing():
    rep = _recorded()

    text = "\n".join(rf.describe_repair(rep))
    assert "TRADE   add" not in text and "BLOCK" not in text and "0 trade(s) added" in text
    assert "REMOVE  positions row AAA.AX P2" in text and "close C-P2 is already in trade_log" in text


def test_applying_a_row_removal_keeps_the_row_before_deleting_it(monkeypatch):
    log = []

    class _Db:
        def run(self, sql, **kw):
            q = " ".join(sql.split())
            log.append((q, kw))
            if "information_schema" in q:
                return [list(c) for c in ig_shim.TRADE_CLOSE_COLUMNS]
            if q.startswith("select id from trade_log where close_deal_id"):
                return [["t-9"]]
            return []

        def close(self):
            pass
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db())
    monkeypatch.setattr(ig_shim, "get_db", lambda: _Db())
    monkeypatch.setattr(ig_shim, "rebuild_daily_pnl", lambda db, u, d: None)
    monkeypatch.setattr(rf.account_scope, "row_profile_ids", lambda login=None: [PROFILE])

    assert rf.apply_repair(_recorded(), "Alex") == []

    sql = [q for q, _ in log]
    (kept,) = [i for i, q in enumerate(sql) if q.startswith("update trade_log set repair_original")]
    gone = sql.index("delete from positions where deal_id = :d")
    assert kept < gone and log[kept][1]["v_cid"] == "C-P2" and '"deal_id": "P2"' in log[kept][1]["v_original"]
    assert not [q for q in sql if q.startswith("insert into trade_log")]


def test_the_same_open_price_on_another_instrument_does_not_block():
    rep = _repair([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)},
                  [_row("t-1", 4605.6, epic="EPIC.Z")])

    assert len(rep["inserts"]) == 1 and rep["blockers"] == []


# ── Added by the test-specialist re-test (2026-12-07) ────────────────────────────────────────────────

def test_a_row_with_no_open_price_beside_an_exact_one_still_puts_the_close_in_doubt():
    """A row with no open price cannot be ruled out, even when another row has the close's exact price."""
    plan = _plan([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)},
                 [_row("t-1", 4605.6), _row("t-2", None)])

    assert plan["closes"] == []
    assert "t-1 (open 4605.6)" in plan["mismatches"]["close:C-P2"] and "t-2 (open None)" in plan["mismatches"]["close:C-P2"]


def test_an_already_recorded_close_still_removes_its_positions_row_beside_an_old_row():
    """An id-less row near an already-recorded close neither takes that close nor stops its positions row going."""
    rep = _repair([_filled(2, "P2")], [_closed("P2")], {"C-P2": _tx("C-P2", 4605.6)},
                  [_row("t-9", 4605.6, close_deal_id="C-P2"), _row("t-1", 4605.6)], prows={"P2": _prow("P2")})

    assert [i["close"]["close_id"] for i in rep["removals"]] == ["C-P2"]
    assert not [u for u in rep["unresolved"] if "NOT recorded" in u]
