#!/usr/bin/env python3
# ======================================================================================================================
# File:         test_reconcile_history.py
# Created:      2026-12-06
#
# P-70: the system's records follow IG. Record SHAPES (field names, action types, how ids link) are those IG returned
# on 2026-12-06 for one filled-and-closed order and one deleted order; ids, instrument, levels and money are
# substituted, because this repository is public.
# ======================================================================================================================

import datetime as dt
import json
import pathlib

import pytest

import account_scope
import ig_shim
import reconcile_fills as rf
import run_cron_watch as cw
import working_order_state as wos
from trade_email import send_simple_email as _REAL_SEND   # before the world fixture fakes it

UTC = dt.timezone.utc
CUTOFF = "2026-08-01T00:00:00"
NOW = dt.datetime(2026, 11, 19, 6, 0, tzinfo=UTC)
PROFILE = "00000000-0000-0000-0000-000000000001"


def _act(kind_actions, deal, date, *, type_="POSITION", status="ACCEPTED", channel="SYSTEM", direction="SELL",
         level=1000.5):
    return {"date": date, "epic": "EPIC.A", "dealId": deal, "channel": channel, "type": type_, "status": status,
            "description": f"{kind_actions[0][0]} {deal}",
            "details": {"actions": [{"actionType": a, "affectedDealId": i} for a, i in kind_actions],
                        "marketName": "Example Ltd", "size": 0.5, "direction": direction, "level": level,
                        "stopLevel": 1009.0, "limitLevel": 900.0}}


OPENED = _act([("STOP_ORDER_OPENED", "ORDER1")], "ORDER1", "2026-10-30T06:02:04", type_="WORKING_ORDER",
              channel="PUBLIC_WEB_API")
FILLED = _act([("POSITION_OPENED", "ORDER1"), ("STOP_ORDER_FILLED", "ORDER1")], "ORDER1", "2026-11-18T23:50:48")
CLOSED = _act([("POSITION_CLOSED", "ORDER1")], "CLOSE1", "2026-11-19T00:24:43", direction="BUY", level=1010.0)
DELETED = _act([("WORKING_ORDER_DELETED", "ORDER2")], "ORDER2", "2026-11-12T08:02:03", type_="WORKING_ORDER")
REJECTED = {"date": "2026-11-18T00:00:00", "dealId": "ORDER3", "type": "POSITION", "status": "REJECTED",
            "details": {"actions": []}}
CHAIN = [OPENED, FILLED, CLOSED, DELETED, REJECTED]
TX = {"CLOSE1": {"reference": "CLOSE1", "date": "2026-11-19T00:24:43", "open_date": "2026-11-18T23:50:48",
                 "open_level": 1000.5, "close_level": 1010.0, "size": -0.5, "pnl": -4.75, "kind": "TRADE"}}


def _order(id_=515, deal="ORDER1", status="PENDING", good_till=dt.datetime(2026, 11, 27, 6, 2, 3, tzinfo=UTC), **kw):
    row = dict.fromkeys(rf.ORDER_COLUMNS)
    row.update(id=id_, deal_id=deal, ticker="AAA.AX", epic="EPIC.A", direction="SELL", size=0.5, status=status,
               good_till=good_till, placed_at=dt.datetime(2026, 10, 30, 6, 2, tzinfo=UTC), user_id=PROFILE,
               entry_level=1000.5, stop_level=1009.0, limit_level=900.0, otype="STOP", session="WEB_BRIDGE")
    row.update(kw)
    return row


def _prow(deal="ORDER1", **kw):
    row = dict.fromkeys(rf.POSITION_COLUMNS)
    row.update(id="p-1", user_id=PROFILE, epic="EPIC.A", ticker="AAA.AX", direction="SELL", size=0.5,
               open_price=1000.5, stop_loss=1009.0, take_profit=900.0, deal_id=deal, paper_trade=False,
               opened_at=dt.datetime(2026, 11, 18, 23, 50, tzinfo=UTC), session="WEB_BRIDGE")
    row.update(kw)
    return row


def _plan(orders, activity=CHAIN, tx=TX, positions=(), rows=None, logged=(), live=(), cutoff=CUTOFF, now=NOW):
    return rf.build_plan(orders, set(live), list(positions), wos.history_from_activity(activity), tx, rows or {},
                         set(logged), {}, [PROFILE], cutoff=cutoff, now=now)


# ── What IG's history says ────────────────────────────────────────────────────────────────────────

def test_a_fill_that_has_already_closed_is_filled_not_expired():
    """P-66, the 35 rows: gone from the order book AND from the open positions."""
    (state, fill), = wos.classify([_order()], set(), [], history=wos.history_from_activity(CHAIN))

    assert state == wos.FILLED and fill["deal_id"] == "ORDER1" and fill["created"] == "2026-11-18T23:50:48"


def test_a_close_is_read_from_the_action_and_the_details_level():
    history = wos.history_from_activity(CHAIN)

    (close,) = history["closes"]
    assert (close["position_id"], close["close_id"], close["level"]) == ("ORDER1", "CLOSE1", 1010.0)
    assert history["deleted"] == {"ORDER2": "2026-11-12T08:02:03"}
    assert set(history["fills"]) == {"ORDER1"}, "a rejected record is not something that happened"


@pytest.mark.parametrize("good_till, status", [
    (dt.datetime(2026, 11, 12, 8, 2, 5, tzinfo=UTC), "EXPIRED"),       # IG drops seconds; ours is 2s later
    (dt.datetime(2026, 12, 4, 8, 2, 5, tzinfo=UTC), "CANCELLED"),
])
def test_a_deleted_order_is_expired_only_if_its_time_was_up(good_till, status):
    plan = _plan([_order(deal="ORDER2", good_till=good_till)])

    assert [s for _r, s, *_ in plan["statuses"]] == [status]


def test_a_gone_order_history_cannot_explain_is_reported_with_the_order_and_left():
    plan = _plan([_order(deal="ORDER9")])

    assert plan["statuses"] == []
    text = plan["mismatches"]["order:515"]
    for needed in ("AAA.AX", "EPIC.A", "SELL", "0.5", "1000.5", "1009.0", "900.0", "2026-11-27"):
        assert needed in text


def test_watching_placeholders_are_never_a_mismatch():
    live = _order(1, deal="WATCH-AAA.AX-1", deal_ref="WATCH-AAA.AX-1", status="WATCHING",
                  good_till=dt.datetime(2026, 12, 30, tzinfo=UTC))
    old = _order(2, deal="WATCH-BBB-2", status="WATCHING", good_till=dt.datetime(2026, 11, 1, tzinfo=UTC))

    plan = _plan([live, old], activity=[])

    assert plan["mismatches"] == {}
    assert [(r["id"], s) for r, s, *_ in plan["statuses"]] == [(2, "EXPIRED")]


# ── The scheduled run's plan ──────────────────────────────────────────────────────────────────────

def test_a_close_is_recorded_with_igs_price_date_and_money():
    plan = _plan([_order()], rows={"ORDER1": _prow()})

    (item,) = plan["closes"]
    assert item["pos"]["direction"] == "SELL" and item["pos"]["size"] == 0.5
    assert item["tx"]["pnl"] == -4.75 and item["close"]["close_id"] == "CLOSE1"
    assert item["pos"]["opened_at"] == "2026-11-18T23:50:48+00:00"
    assert item["keep_open"] is False and plan["mismatches"] == {}


def test_nothing_before_the_cutoff_is_recorded_and_the_stale_row_is_only_reported():
    """The 9 stale positions rows closed before LIVE_FROM: not deleted by the schedule, rule 6."""
    plan = _plan([_order(status="EXPIRED")], rows={"ORDER1": _prow()}, cutoff="2026-12-07T00:00:00")

    assert plan["closes"] == [] and plan["statuses"] == [] and plan["positions"] == []
    assert list(plan["mismatches"]) == ["stale:ORDER1"]


def test_a_row_already_marked_expired_is_reported_not_rewritten():
    plan = _plan([_order(status="EXPIRED")])

    assert plan["statuses"] == []
    assert "is recorded EXPIRED" in plan["mismatches"]["status:515"]


def test_a_recorded_close_is_not_planned_again():
    assert _plan([_order(status="FILLED")], logged={"CLOSE1"})["closes"] == []


def test_a_close_without_a_transaction_waits_then_is_reported():
    early = _plan([_order()], tx={}, now=dt.datetime(2026, 11, 19, 1, 0, tzinfo=UTC))
    late = _plan([_order()], tx={})

    assert early["closes"] == [] == late["closes"] and early["waiting"] == ["2026-11-19T00:24:43"]
    assert "close:CLOSE1" not in early["mismatches"]
    assert "NOT recorded" in late["mismatches"]["close:CLOSE1"]


def test_an_open_position_gets_its_row_and_one_with_no_order_is_reported():
    ours = {"deal_id": "ORDER1", "epic": "EPIC.A", "direction": "SELL", "size": 0.5, "level": 1000.5,
            "stop": 1009.0, "limit": 900.0, "created": "2026-11-18T23:50:48"}
    theirs = dict(ours, deal_id="HAND1")

    plan = _plan([_order()], activity=[OPENED, FILLED], positions=[ours, theirs])

    assert [(r["id"], p["deal_id"]) for r, p in plan["positions"]] == [(515, "ORDER1")]
    assert list(plan["mismatches"]) == ["position:HAND1"]


# ── Close logging safe to repeat ──────────────────────────────────────────────────────────────────

class _Ledger:
    """trade_log / positions / daily_pnl as far as _log_trade_close_to_db touches them."""

    def __init__(self, positions=(), fail_on=None):
        self.trades, self.positions, self.days, self.fail_on = [], set(positions), [], fail_on

    def run(self, sql, **kw):
        q = " ".join(sql.split())
        if self.fail_on and self.fail_on in q:
            raise RuntimeError("connection reset by peer")
        if "information_schema" in q:
            return [list(c) for c in ig_shim.TRADE_CLOSE_COLUMNS]
        if q.startswith("select id from trade_log where close_deal_id"):
            return [[t["id"]] for t in self.trades if t["cid"] == kw["c"]]
        if q.startswith("select id from trade_log where deal_id"):
            only_open = "close_deal_id is null" in q
            return [[t["id"]] for t in self.trades if t["deal"] == kw["d"] and not (only_open and t["cid"])]
        if q.startswith("select (closed_at"):
            return [[dt.date(2026, 11, 19)]]
        if q.startswith("insert into trade_log"):
            self.trades.append({"id": len(self.trades), "deal": kw["v_deal"], "cid": kw["v_cid"], "pnl": kw["v_pnl"],
                                "closed": kw["v_closed"], "price": kw["v_close"]})
        elif q.startswith("update trade_log"):
            self.trades[kw["v_id"]].update(cid=kw["v_cid"], pnl=kw["v_pnl"], closed=kw["v_closed"],
                                           price=kw["v_close"])
        elif q.startswith("delete from positions"):
            self.positions.discard(kw["d"])
        elif q.startswith("insert into daily_pnl"):
            self.days.append((kw["v_uid"], kw["v_day"]))
        return []

    def close(self):
        pass


@pytest.fixture
def ledger(monkeypatch):
    db = _Ledger(positions={"ORDER1"})
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    return db


def _log_from_history(**kw):
    item = _plan([_order()], rows={"ORDER1": _prow()})["closes"][0]
    return ig_shim._log_trade_close_to_db("ORDER1", 1010.0, "SYSTEM", close_deal_id="CLOSE1",
                                          closed_at="2026-11-19T00:24:43+00:00", pnl=-4.75, pos=item["pos"],
                                          review=False, **kw)


def test_recording_the_same_close_twice_writes_one_trade(ledger):
    assert _log_from_history() is None
    assert _log_from_history() is None

    assert len(ledger.trades) == 1 and ledger.trades[0]["pnl"] == -4.75
    assert ledger.trades[0]["closed"] == "2026-11-19T00:24:43+00:00"
    assert ledger.positions == set()
    assert set(ledger.days) == {(PROFILE, "2026-11-19")}, "the day of IG's close, rebuilt"


def test_a_row_the_close_button_wrote_is_completed_not_duplicated(ledger):
    ledger.trades.append({"id": 0, "deal": "ORDER1", "cid": None, "pnl": -9.0, "closed": None, "price": 0})

    assert _log_from_history() is None

    assert len(ledger.trades) == 1
    assert ledger.trades[0]["cid"] == "CLOSE1" and ledger.trades[0]["price"] == 1010.0


def test_a_partial_close_leaves_the_position_open(ledger):
    assert _log_from_history(keep_open=True) is None

    assert ledger.positions == {"ORDER1"}


def test_a_failed_write_names_its_cause(monkeypatch):
    monkeypatch.setattr(ig_shim, "get_db", lambda: _Ledger(fail_on="insert into trade_log"))

    assert "connection reset by peer" in _log_from_history()


# ── The IG readers ────────────────────────────────────────────────────────────────────────────────

class _Session:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def get(self, path, version=None, params=None):
        self.calls.append((path, dict(params or {})))
        return self.pages.pop(0)


def test_the_close_price_comes_from_details_level_of_the_close(monkeypatch):
    """P-68: the opening record's STOP_ORDER_FILLED read as the close, at the absent top-level level (0)."""
    monkeypatch.setattr(ig_shim, "session", _Session([{"activities": [FILLED, CLOSED]}]))

    assert ig_shim.get_close_reason("ORDER1") == ("SYSTEM", 1010.0)


def test_activity_reads_every_page(monkeypatch):
    nxt = "/history/activity?from=2026-08-01T00:00:00&to=2026-11-18T00%3A00%3A00&pageSize=500"
    fake = _Session([{"activities": [CLOSED], "metadata": {"paging": {"next": nxt}}},
                     {"activities": [DELETED], "metadata": {"paging": {"next": None}}}])
    monkeypatch.setattr(ig_shim, "session", fake)

    assert ig_shim.get_activity("2026-08-01T00:00:00", gap_s=0) == [CLOSED, DELETED]
    assert fake.calls[1][1]["to"] == "2026-11-18T00:00:00"


def test_a_history_that_cannot_be_read_to_the_end_raises(monkeypatch):
    nxt = {"activities": [], "metadata": {"paging": {"next": "/history/activity?to=2026-11-18T00:00:00"}}}
    monkeypatch.setattr(ig_shim, "session", _Session([nxt]))

    with pytest.raises(RuntimeError, match="could not be paged"):
        ig_shim.get_activity("2026-08-01T00:00:00", gap_s=0)


def test_a_transaction_carries_the_close_id(monkeypatch):
    row = {"dateUtc": "2026-11-19T00:24:43", "instrumentName": "Example Ltd", "profitAndLoss": "£-4.75",
           "openLevel": "1000.5", "closeLevel": "1010.0", "size": "-0.5", "reference": "CLOSE1"}
    monkeypatch.setattr(ig_shim, "session", _Session([{"transactions": [row]}]))

    assert ig_shim.get_transactions("2026-08-01T00:00:00")[0]["reference"] == "CLOSE1"


# ── A whole pass: heartbeat, email, dry run, failure ──────────────────────────────────────────────

class _Book:
    def __init__(self, orders, positions=(), fail_status=False):
        self.orders, self.positions, self.fail_status, self.writes = orders, list(positions), fail_status, []

    def run(self, sql, **kw):
        q = " ".join(sql.split())
        if q.startswith("select deal_id, ticker"):
            return [[o[c] for c in rf.ORDER_COLUMNS] for o in self.orders]
        if q.startswith("select id, user_id, epic"):
            return [[p[c] for c in rf.POSITION_COLUMNS] for p in self.positions]
        if q.startswith(("update", "insert", "delete", "alter")):
            if self.fail_status:
                raise RuntimeError("read-only transaction")
            self.writes.append((q, kw))
        return []

    def close(self):
        pass


@pytest.fixture
def world(monkeypatch):
    """One order IG cannot explain, plus whatever a test adds; a real heartbeat store in memory."""
    import contextlib

    import config_store
    import trade_email
    import web_store
    w = {"store": {}, "mail": [], "book": _Book([_order(deal="ORDER9")]), "activity": [], "save_ok": True,
         "config": {}}
    # The mismatch email goes through notify._email_alert (the daily cap); its count lives in app_config.
    monkeypatch.setenv("RESEND_API_KEY", "ci-placeholder")
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(config_store, "get_value", lambda k, d=None: w["config"].get(k, d))
    monkeypatch.setattr(config_store, "set_value", lambda k, v, **kw: w["config"].__setitem__(k, v) or True)

    def save(key, doc, **kw):
        if w["save_ok"]:
            w["store"][key] = dict(doc)
        return w["save_ok"]
    monkeypatch.setattr(web_store, "read_json_store", lambda k: (True, w["store"].get(k)))
    monkeypatch.setattr(web_store, "load_json_store", lambda k: w["store"].get(k))
    monkeypatch.setattr(web_store, "save_json_store", save)
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **kw: w["mail"].append(kw) or True)
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: w["book"])
    monkeypatch.setattr(account_scope, "row_identities", lambda login=None: ["Alex", PROFILE])
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda login=None: [PROFILE])
    monkeypatch.setattr(ig_shim, "session_for", lambda user=None: object())
    monkeypatch.setattr(ig_shim, "acting_session", lambda user=None: contextlib.nullcontext())
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, "get_activity", lambda since, gap_s=0: w["activity"])
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: [])
    monkeypatch.setattr(ig_shim, "tickers_for_epics", lambda epics: {})
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda profile: ["holder@example.invalid"])
    monkeypatch.setattr(rf, "IG_CALL_GAP_S", 0)
    return w


def test_a_mismatch_is_emailed_once_on_the_second_pass_to_the_account_holder(world):
    sent = []
    for _pass in range(3):
        rf.run(user="Alex", apply=True)
        sent.append(len(world["mail"]))

    assert sent == [0, 1, 1]
    assert world["mail"][0]["recipients"] == ["holder@example.invalid"]
    assert "AAA.AX" in world["mail"][0]["text"] and "1009.0" in world["mail"][0]["text"]
    assert world["store"][rf.HEARTBEAT_KEY]["last_ok"]


def test_a_dry_run_writes_nothing_and_emails_nothing(world):
    world["activity"] = [FILLED]
    world["book"] = _Book([_order()])

    result = rf.run(user="Alex", apply=False)

    assert result["matched"] == 1 and result["filled"] == 0
    assert world["book"].writes == [] and world["store"] == {} and world["mail"] == []


def test_the_fill_is_written_by_row_id_with_igs_time(world):
    world["activity"] = [FILLED]
    world["book"] = _Book([_order()])

    assert rf.run(user="Alex", apply=True)["filled"] == 1

    (_sql, kw), = world["book"].writes
    assert (kw["v_id"], kw["v_new"], kw["v_old"], kw["v_when"]) == (515, "FILLED", "PENDING", "2026-11-18T23:50:48")


def test_an_ig_failure_keeps_the_last_good_time_and_records_why(world, monkeypatch):
    world["store"][rf.HEARTBEAT_KEY] = {"last_ok": "2026-11-19T05:00:00+00:00", "seen": ["order:515"], "told": []}

    def refused(since, gap_s=0):
        raise RuntimeError("403 exceeded-api-key-allowance")
    monkeypatch.setattr(ig_shim, "get_activity", refused)

    result = rf.run(user="Alex", apply=True)

    beat = world["store"][rf.HEARTBEAT_KEY]
    assert "exceeded-api-key-allowance" in result["errors"][0] and "exceeded-api-key-allowance" in beat["errors"][0]
    assert beat["last_ok"] == "2026-11-19T05:00:00+00:00" and beat["seen"] == ["order:515"]
    assert world["book"].writes == [] and world["mail"] == []


def test_a_failed_write_is_named_and_does_not_count_as_a_good_pass(world):
    world["activity"] = [FILLED]
    world["book"] = _Book([_order()], fail_status=True)

    result = rf.run(user="Alex", apply=True)

    assert "read-only transaction" in result["errors"][0] and "515" in result["errors"][0]
    assert world["store"][rf.HEARTBEAT_KEY]["last_ok"] is None


def test_an_unsaved_heartbeat_sends_nothing_rather_than_every_ten_minutes(world):
    rf.run(user="Alex", apply=True)
    world["save_ok"] = False

    result = rf.run(user="Alex", apply=True)

    assert world["mail"] == [] and "could not be saved" in result["errors"][-1]


# ── History repair ────────────────────────────────────────────────────────────────────────────────

def _repair(trade_rows=(), daily=None, orders=None, rows=None):
    return rf.build_repair(orders if orders is not None else [_order(status="EXPIRED"),
                                                             _order(9, deal="ORDER9", status="EXPIRED")],
                           wos.history_from_activity(CHAIN), TX, rows if rows is not None else {"ORDER1": _prow()},
                           list(trade_rows), daily or {}, {}, [PROFILE], CUTOFF, now=NOW)


def test_the_repair_lists_status_trade_day_and_row_removal_and_what_it_leaves():
    text = "\n".join(rf.describe_repair(_repair()))

    assert "order 515 AAA.AX: EXPIRED -> FILLED" in text
    assert "TRADE   add AAA.AX SELL 0.5" in text and "pnl -4.75" in text
    assert "REMOVE  positions row AAA.AX ORDER1" in text
    assert "DAY     2026-11-19" in text and "no row -> pnl -4.75 trades 1" in text
    assert "order 9 AAA.AX EXPIRED: no IG activity record; left unchanged" in text


def test_an_old_trade_row_is_updated_not_added_again_and_both_days_are_rebuilt():
    old = {"id": "t-1", "user_id": PROFILE, "epic": "EPIC.A", "direction": "SELL", "size": 0.5, "open_price": 1000.5,
           "opened_at": dt.datetime(2026, 11, 18, 23, 51, tzinfo=UTC),
           "closed_at": dt.datetime(2026, 11, 25, 9, 0, tzinfo=UTC), "close_price": 0, "pnl": 500.25,
           "close_reason": "SYSTEM", "close_deal_id": None}

    rep = _repair(trade_rows=[old], daily={(PROFILE, "2026-11-25"): {"total_pnl": 500.25, "trade_count": 1}})

    assert [o["id"] for o, _i in rep["updates"]] == ["t-1"] and rep["inserts"] == []
    assert rep["days"][(PROFILE, "2026-11-25")] == ((500.25, 1), (0, 0))
    assert rep["days"][(PROFILE, "2026-11-19")] == (None, (-4.75, 1))


def test_the_repair_defaults_to_a_dry_run(world, monkeypatch, capsys):
    world["activity"] = CHAIN
    world["book"] = _Book([_order(status="EXPIRED")])
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: list(TX.values()))

    assert rf.main(["--repair", "--user", "Alex"]) == 0

    out = capsys.readouterr().out
    assert "EXPIRED -> FILLED" in out and "DRY RUN - nothing written." in out
    assert world["book"].writes == [] and world["mail"] == [] and world["store"] == {}


def test_no_workflow_runs_the_history_repair():
    import yaml
    for path in pathlib.Path(".github/workflows").glob("*.yml"):
        for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
            for step in job.get("steps") or []:
                run = str(step.get("run") or "")
                assert not ("reconcile_fills" in run and "--repair" in run), path.name


# ── Cron Watch watches the heartbeat ──────────────────────────────────────────────────────────────

MONDAY = dt.datetime(2026, 12, 14, 12, 5, tzinfo=UTC)


@pytest.fixture
def watch(world, monkeypatch):
    told = []
    monkeypatch.setattr(cw, "_notify", lambda subject, body, **k: told.append((subject, body)) or True)
    return world, told


def test_a_stopped_reconciler_is_told_once_with_its_cause_and_then_its_recovery(watch):
    world, told = watch
    world["store"][rf.HEARTBEAT_KEY] = {"last_ok": "2026-12-14T09:00:00+00:00", "at": "2026-12-14T12:00:00+00:00",
                                        "errors": ["RuntimeError: IG login paused"]}

    assert cw.check_reconcile(now=MONDAY) == 1 and cw.check_reconcile(now=MONDAY) == 0
    world["store"][rf.HEARTBEAT_KEY]["last_ok"] = "2026-12-14T12:00:00+00:00"
    assert cw.check_reconcile(now=MONDAY) == 0

    assert [s.split()[-1] for s, _b in told] == ["STOPPED", "RECOVERED"]
    assert "IG login paused" in told[0][1]


@pytest.mark.parametrize("now, last_ok", [
    (dt.datetime(2026, 12, 13, 12, 5, tzinfo=UTC), "2026-12-11T20:50:30+00:00"),   # Sunday: Friday's last pass
    (dt.datetime(2026, 12, 14, 5, 30, tzinfo=UTC), "2026-12-11T20:50:30+00:00"),   # Monday, first hour
    (dt.datetime(2026, 12, 6, 12, 0, tzinfo=UTC), None),                           # before it is installed
])
def test_quiet_hours_and_before_install_are_not_a_fault(watch, now, last_ok):
    world, told = watch
    world["store"][rf.HEARTBEAT_KEY] = {"last_ok": last_ok} if last_ok else None

    assert cw.check_reconcile(now=now) == 0 and told == []


def test_a_heartbeat_never_written_is_a_fault_once_a_pass_was_due(watch):
    _world, told = watch

    assert cw.check_reconcile(now=MONDAY) == 1 and "STOPPED" in told[0][0]


def test_an_unreadable_heartbeat_is_could_not_check_not_stopped(watch, monkeypatch):
    """A failed read says nothing about the reconciler: no "STOPPED" claim, nothing remembered, so no false
    "RECOVERED" later."""
    import web_store
    world, told = watch
    monkeypatch.setattr(web_store, "read_json_store", lambda k: (False, None))
    monkeypatch.setattr(web_store, "load_json_store", lambda k: None)

    assert cw.check_reconcile(now=MONDAY) == 1
    assert cw.check_reconcile(now=MONDAY, dry_run=True) == 0

    ((subject, body),) = told
    assert "could not be checked" in subject and "STOPPED" not in subject + body
    assert "could not be read" in body and world["store"] == {}


def test_a_database_that_refuses_the_connection_is_could_not_check(monkeypatch):
    """The same, with the real store functions and a connection that really fails."""
    told = []

    def refused(*a, **k):
        raise ConnectionError("pool full")
    monkeypatch.setattr("db_pool.get_db", refused)
    monkeypatch.setattr(cw, "_notify", lambda subject, body, **k: told.append(subject) or True)

    assert cw.check_reconcile(now=MONDAY) == 1
    (subject,) = told
    assert "could not be checked" in subject


def _main_with_only_the_reconcile_check(monkeypatch, *argv):
    """Cron Watch's main() with the real check_reconcile, whatever today's date is."""
    monkeypatch.setattr(rf, "LIVE_FROM", "2000-01-01T00:00:00")
    monkeypatch.setattr(cw, "check", lambda **kw: 0)
    monkeypatch.setattr(cw, "check_account_requests", lambda dry_run=False: 0)
    monkeypatch.setattr(cw, "check_db_size", lambda dry_run=False: 0)
    monkeypatch.setattr("sys.argv", ["run_cron_watch.py", *argv])
    return cw.main()


def test_a_dry_run_of_cron_watch_sends_and_saves_nothing_about_the_reconciler(watch, monkeypatch):
    world, told = watch

    assert _main_with_only_the_reconcile_check(monkeypatch, "--dry-run") == 0
    assert told == [] and world["store"] == {}


def test_a_reconcile_check_that_crashes_is_told_with_its_cause_and_fails_the_run(watch, monkeypatch):
    world, told = watch
    world["store"][rf.HEARTBEAT_KEY] = {"last_ok": "not a time"}

    assert _main_with_only_the_reconcile_check(monkeypatch) == 1
    ((subject, body),) = told
    assert "could not be checked" in subject and "ValueError" in body and "not a time" in body


# ── The monitor path no longer decides on its own that an order is dead ────────────────────────────

def test_the_monitor_reconcile_leaves_a_gone_order_pending(monkeypatch):
    """ig_shim.reconcile_working_orders wrote CANCELLED / EXPIRED on absence alone."""
    row = ["ORDER1", "ref", PROFILE, "AAA.AX", "EPIC.A", "SELL", 0.5, 1000.5, 1009.0, 900.0, "STOP", "WEB_BRIDGE",
           "", dt.datetime(2030, 1, 1, tzinfo=UTC), None, False, None, None]
    statuses = []

    class _Db:
        def run(self, sql, **kw):
            if "status in ('PENDING','WATCHING')" in sql:
                return [row]
            if sql.startswith("select status, proximity_pct"):
                return [["PENDING", None]]
            return []

        def close(self):
            pass

    monkeypatch.setattr(ig_shim, "get_db", _Db)
    monkeypatch.setattr(account_scope, "row_identities", lambda login=None: ["Alex", PROFILE])
    monkeypatch.setattr(ig_shim, "get_working_orders", lambda: [])
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: [])
    monkeypatch.setattr(ig_shim, "_set_working_order_status", lambda *a, **k: statuses.append(a))

    summary = ig_shim.reconcile_working_orders()

    assert statuses == [] and summary["pending"] == 1 and summary["cancelled"] == [] == summary["expired"]


# ── NO-SHIP fixes (test-specialist, 2026-12-06) ───────────────────────────────────────────────────

def _old_row(id_="t-1", **kw):
    """A trade_log row as the deployed (old) close button writes it: no IG ids."""
    row = {"id": id_, "user_id": PROFILE, "epic": "EPIC.A", "direction": "SELL", "size": 0.5, "open_price": 1000.5,
           "opened_at": dt.datetime(2026, 11, 18, 23, 51, tzinfo=UTC)}
    row.update(kw)
    return row


def test_the_repair_writes_pnl_pct_from_igs_levels_and_keeps_the_old_one(monkeypatch):
    log = []

    class _Db:
        def run(self, sql, **kw):
            log.append((" ".join(sql.split()), kw))
            return [list(c) for c in ig_shim.TRADE_CLOSE_COLUMNS] if "information_schema" in sql else []

        def close(self):
            pass
    old = dict(_old_row(), closed_at=dt.datetime(2026, 11, 25, 9, tzinfo=UTC), close_price=0, pnl=500.25,
               pnl_pct=50.0, close_reason="SYSTEM", close_deal_id=None, session="WEB_BRIDGE")
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db())
    monkeypatch.setattr(ig_shim, "rebuild_daily_pnl", lambda db, u, d: None)

    assert rf.apply_repair(_repair(trade_rows=[old]), "Alex") == []

    (kw,) = [kw for q, kw in log if q.startswith("update trade_log")]
    assert kw["v_pct"] == round((1000.5 - 1010.0) / 1000.5 * 100, 4)       # a SELL closed higher
    assert '"pnl_pct": 50.0' in kw["v_original"]


def _confirm_world(world, monkeypatch):
    world["activity"] = CHAIN
    world["book"] = _Book([_order(status="EXPIRED")])
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: list(TX.values()))
    applied = []
    monkeypatch.setattr(rf, "apply_repair", lambda rep, user: applied.append(rep) or [])
    return applied


def _code(text):
    import re
    return re.search(r"--confirm ([0-9a-f]{12})", text).group(1)


def test_repair_apply_needs_the_code_of_the_list_that_was_confirmed(world, monkeypatch, capsys):
    applied = _confirm_world(world, monkeypatch)
    base = ["--repair", "--user", "Alex"]
    assert rf.main(base) == 0
    code = _code(capsys.readouterr().out)

    assert rf.main(base + ["--apply"]) == 1
    assert "REFUSED" in capsys.readouterr().out and applied == []

    world["book"] = _Book([_order(status="EXPIRED"), _order(9, deal="ORDER9", status="EXPIRED")])
    assert rf.main(base + ["--apply", "--confirm", code]) == 1, "the list changed since it was confirmed"
    out = capsys.readouterr().out
    assert "REFUSED" in out and code in out and applied == []

    world["book"] = _Book([_order(status="EXPIRED")])
    assert rf.main(base + ["--apply", "--confirm", code]) == 0
    assert "APPLIED." in capsys.readouterr().out and len(applied) == 1


def test_the_code_does_not_depend_on_the_order_the_database_returns_rows(world, monkeypatch, capsys):
    _confirm_world(world, monkeypatch)
    a, b = _order(9, deal="ORDER9", status="EXPIRED"), _order(8, deal="ORDER8", status="EXPIRED")
    codes = []
    for orders in ([a, b], [b, a]):
        world["book"] = _Book(orders)
        rf.main(["--repair", "--user", "Alex"])
        codes.append(_code(capsys.readouterr().out))

    assert codes[0] == codes[1]


def test_a_repair_that_fails_to_write_exits_non_zero(world, monkeypatch, capsys):
    _confirm_world(world, monkeypatch)
    rf.main(["--repair", "--user", "Alex"])
    code = _code(capsys.readouterr().out)
    monkeypatch.setattr(rf, "apply_repair", lambda rep, user: ["could not record the close: boom"])

    assert rf.main(["--repair", "--user", "Alex", "--apply", "--confirm", code]) == 1
    assert "boom" in capsys.readouterr().out


class _OldRows(_Book):
    """_Book plus id-less trade_log rows written by the old close code."""

    def __init__(self, orders, old):
        super().__init__(orders)
        self.old = old

    def run(self, sql, **kw):
        q = " ".join(sql.split())
        if q.startswith("select id, user_id, epic, direction, size, opened_at, open_price from trade_log"):
            assert kw["s"] == rf.LIVE_FROM and kw["u"] == [PROFILE]
            return [[r[c] for c in rf.LEGACY_COLUMNS] for r in self.old]
        return super().run(sql, **kw)


def test_the_scheduled_run_adopts_the_old_buttons_row_instead_of_adding_a_second(world, monkeypatch):
    monkeypatch.setattr(rf, "LIVE_FROM", CUTOFF)
    world["activity"] = CHAIN
    world["book"] = _OldRows([_order(status="FILLED")], [_old_row()])
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: list(TX.values()))
    calls = []
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a, **k: calls.append(k))

    rf.run(user="Alex", apply=True)

    assert [k["adopt_id"] for k in calls] == ["t-1"]


def test_an_adopted_row_is_completed_in_place(ledger):
    ledger.trades.append({"id": 0, "deal": None, "cid": None, "pnl": -9.0, "closed": None, "price": 0})

    assert _log_from_history(adopt_id=0) is None

    assert len(ledger.trades) == 1
    assert ledger.trades[0]["cid"] == "CLOSE1" and ledger.trades[0]["pnl"] == -4.75


@pytest.mark.parametrize("old", [[_old_row(), _old_row("t-2")]])
def test_two_old_rows_that_could_be_this_close_stop_it_and_are_reported(old):
    plan = rf.build_plan([_order()], set(), [], wos.history_from_activity(CHAIN), TX, {}, set(), {}, [PROFILE],
                         cutoff=CUTOFF, now=NOW, legacy=old)

    assert plan["closes"] == [] and plan["waiting"] == ["2026-11-19T00:24:43"]
    text = plan["mismatches"]["close:CLOSE1"]
    assert "t-1" in text and "t-2" in text and "NOT recorded" in text


def test_an_old_row_for_another_trade_is_not_adopted():
    plan = rf.build_plan([_order()], set(), [], wos.history_from_activity(CHAIN), TX, {}, set(), {}, [PROFILE],
                         cutoff=CUTOFF, now=NOW, legacy=[_old_row(size=2.0)])

    assert [i.get("adopt") for i in plan["closes"]] == [None]


def test_mismatch_emails_stop_at_the_daily_cap_and_are_sent_later(world):
    import notify
    day = f"alert_emails:{dt.datetime.now(UTC):%Y-%m-%d}"
    world["config"][day] = json.dumps({"sent": [f"x{i}" for i in range(notify.ALERT_EMAILS_PER_DAY)]})
    for _pass in range(2):
        rf.run(user="Alex", apply=True)

    assert world["mail"] == [] and world["store"][rf.HEARTBEAT_KEY]["told"] == []

    world["config"].clear()                                  # next day
    rf.run(user="Alex", apply=True)
    assert len(world["mail"]) == 1 and world["mail"][0]["recipients"] == ["holder@example.invalid"]
    assert len(json.loads(world["config"][day])["sent"]) == 1, "counted"


def test_two_different_mismatches_on_one_day_are_both_emailed(world):
    for orders in ([_order(deal="ORDER9")], [_order(7, deal="ORDER7")]):
        world["book"] = _Book(orders)
        rf.run(user="Alex", apply=True)
        rf.run(user="Alex", apply=True)

    assert len(world["mail"]) == 2


# ── Hand trades (owner 2026-12-06, "A"): money counts to the daily limit; not in win rate ─────────

def _ledger_db(rows):
    """sqlite holding trade_log / daily_pnl; the Postgres-only spellings are rewritten, the logic is not."""
    import sqlite3
    db = sqlite3.connect(":memory:")
    db.execute("create table trade_log (user_id, ticker, direction, pnl, session, closed_at)")
    db.execute("create table daily_pnl (user_id, trade_date, total_pnl, trade_count, win_count, loss_count, "
               "unique (user_id, trade_date))")
    db.executemany("insert into trade_log values (?, ?, ?, ?, ?, ?)", rows)

    class _Db:
        def run(self, sql, **kw):
            if not any(t in sql for t in ("trade_log", "daily_pnl")):
                return []
            for pg, lite in (("(closed_at at time zone 'UTC')::date", "date(closed_at)"),
                             ("cast(:v_uid as uuid)", ":v_uid"), ("cast(:v_day as date)", ":v_day")):
                sql = sql.replace(pg, lite)
            return db.execute(sql, kw).fetchall()

        def close(self):
            pass
    return _Db(), db


DAY_ROWS = [(PROFILE, "AAA.AX", "SELL", -4.0, "WEB_BRIDGE", "2026-11-19 10:00:00"),
            (PROFILE, "BBB", "BUY", 6.0, "WEB_BRIDGE", "2026-11-19 11:00:00"),
            (PROFILE, "HAND", "BUY", -50.0, "IG_UNMATCHED", "2026-11-19 12:00:00"),
            (PROFILE, "OLD", "BUY", -1.0, None, "2026-11-19 13:00:00")]


def test_a_hand_trades_loss_counts_in_daily_pnl_but_not_in_wins_or_losses():
    wrapper, db = _ledger_db(DAY_ROWS)

    ig_shim.rebuild_daily_pnl(wrapper, PROFILE, "2026-11-19")

    row = db.execute("select total_pnl, trade_count, win_count, loss_count from daily_pnl").fetchone()
    assert row == (-49.0, 3, 1, 2)


def test_the_weekly_win_rate_leaves_hand_trades_out_but_keeps_their_money(monkeypatch):
    import cot_analysis
    import notify
    import run_session
    today = f"{dt.datetime.now():%Y-%m-%d} 10:00:00"
    wrapper, _db = _ledger_db([r[:5] + (today,) for r in DAY_ROWS])
    sent = []
    monkeypatch.setattr(cot_analysis, "refresh_all_cot", lambda: None)
    monkeypatch.setattr(run_session, "refresh_senator_scores", lambda: None)
    monkeypatch.setattr(run_session, "refresh_superinvestors", lambda: None)
    monkeypatch.setattr(run_session, "_pool_get_db", lambda: wrapper)
    monkeypatch.setattr(notify, "weekly_digest", lambda **k: sent.append(k["stats"]))

    run_session.run_weekend_review()

    assert sent[0]["total_pnl"] == -49.0 and sent[0]["trade_count"] == 3
    assert sent[0]["win_rate"] == pytest.approx(100 / 3)


def test_the_repair_day_lines_count_the_same_way_as_the_rebuild():
    hand = dict(_old_row("t-9", epic="EPIC.Z"), session="IG_UNMATCHED", pnl=-50.0, close_price=1,
                closed_at=dt.datetime(2026, 11, 19, 12, tzinfo=UTC), close_reason="MANUAL", close_deal_id="OTHER")

    rep = _repair(trade_rows=[hand])

    assert rep["days"][(PROFILE, "2026-11-19")][1] == (-54.75, 1)


def test_a_close_nothing_of_ours_explains_is_a_hand_trade_but_our_own_row_without_a_session_is_not():
    hand = _plan([], rows={})["closes"][0]["pos"]
    ours = _plan([_order(session=None)])["closes"][0]["pos"]

    assert hand["session"] == ig_shim.HAND_SESSION and ours["session"] is None


# ── Whose money is a close no row of ours names (quant-dev, 2026-12-06) ───────────────────────────

SECOND = "00000000-0000-0000-0000-000000000002"


class _Accounts(_Book):
    """_Book plus user_profiles.ig_account_id."""

    def __init__(self, accounts):
        super().__init__([])
        self.accounts = accounts

    def run(self, sql, **kw):
        if "from user_profiles" in sql:
            return [[i] for i, a in self.accounts.items() if i in kw["u"] and a == kw["a"]]
        return super().run(sql, **kw)


@pytest.mark.parametrize("accounts, booked", [
    ({SECOND: "ACC-OTHER", PROFILE: "ACC-1"}, [PROFILE]),     # the second listed profile owns the account
    ({SECOND: "ACC-OTHER", PROFILE: "ACC-OTHER2"}, []),       # none does: not recorded
])
def test_a_hand_close_goes_to_the_profile_that_owns_the_ig_account(world, monkeypatch, accounts, booked):
    import types
    monkeypatch.setattr(rf, "LIVE_FROM", CUTOFF)
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda login=None: [SECOND, PROFILE])
    monkeypatch.setattr(ig_shim, "session_for", lambda user=None: types.SimpleNamespace(_account_id="ACC-1"))
    world["activity"] = CHAIN
    world["book"] = _Accounts(accounts)
    monkeypatch.setattr(ig_shim, "get_transactions", lambda since, strict=False: list(TX.values()))
    calls = []
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a, **k: calls.append(k["pos"]["user_id"]))

    result = rf.run(user="Alex", apply=True)

    assert calls == booked
    assert ("close:CLOSE1" in [u["key"] for u in result["unmatched"]]) is (not booked)


def test_the_repair_leaves_a_close_whose_account_owner_is_unclear():
    rep = rf.build_repair([], wos.history_from_activity(CHAIN), TX, {}, [], {}, {}, [SECOND, PROFILE], CUTOFF,
                          now=NOW, owners=[])

    assert rep["inserts"] == [] and any("CLOSE1" in u and "NOT recorded" in u for u in rep["unresolved"])


def test_a_mismatch_email_that_fails_to_send_is_sent_on_the_next_pass_and_only_then_marked_told(world, monkeypatch):
    import trade_email
    outcomes, tried = [False], []
    monkeypatch.setattr(trade_email, "send_simple_email",
                        lambda **kw: tried.append(kw) or (outcomes.pop(0) if outcomes else True))
    told = []
    for _pass in range(4):
        rf.run(user="Alex", apply=True)
        told.append((len(tried), len(world["store"][rf.HEARTBEAT_KEY]["told"])))

    assert told == [(0, 0), (1, 0), (2, 1), (2, 1)]


def test_a_mismatch_email_refused_by_resend_is_resent_next_pass_and_once_it_is_accepted(world, monkeypatch, caplog):
    """The REAL send_simple_email and Resend sender run (no stub of the send); only the HTTP answer is fed. Resend
    answers HTTP 500 on pass 2, so the email is not marked told and its day-claim is released; pass 3 sends it (HTTP 200);
    pass 4 sends nothing more."""
    import requests
    import trade_email
    monkeypatch.setattr(trade_email, "send_simple_email", _REAL_SEND)
    for name in ("YAHOO_USER", "YAHOO_APP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    answers, posted = [500, 200], []

    class _Resend:
        def __init__(self, status): self.status_code, self.text = status, "resend answered"

    def post(url, **kw):
        assert "resend" in url, url                      # nothing else may be called
        posted.append(kw["json"]["subject"])
        return _Resend(answers.pop(0) if answers else 200)
    monkeypatch.setattr(requests, "post", post)

    told = []
    for _pass in range(4):
        rf.run(user="Alex", apply=True)
        told.append((len(posted), len(world["store"][rf.HEARTBEAT_KEY]["told"])))

    assert told == [(0, 0), (1, 0), (2, 1), (2, 1)]
    assert len(set(posted)) == 1 and "IG reconcile" in posted[0]
    assert "Resend API 500" in caplog.text and "it will be tried again" in caplog.text


# ── P-88: which failures turn the scheduled run red (reliability, 2026-12-17) ─────────────────────

LAST_OK = "2026-12-17T14:10:00+00:00"
BLOCK = {"since": "2026-12-17 14:21 UTC", "last_try": 1797517260.0, "status": 403, "job": "Closing Window",
         "reason": "HTTP 403"}


def _refuse(monkeypatch, exc):
    def refused():
        raise exc
    monkeypatch.setattr(ig_shim, "get_working_orders", refused)


def test_a_paused_login_leaves_the_run_green_and_the_heartbeat_ageing_with_the_cause(world, monkeypatch, caplog):
    """Run 50097355426: IGLoginBlocked. 28 red runs on 2026-11-11 is why a pause must not fail the run."""
    world["store"][rf.HEARTBEAT_KEY] = {"last_ok": LAST_OK}
    _refuse(monkeypatch, ig_shim.IGLoginBlocked(BLOCK))

    assert rf.main(["--user", "Alex", "--apply"]) == 0

    beat = world["store"][rf.HEARTBEAT_KEY]
    assert beat["last_ok"] == LAST_OK
    assert beat["errors"][0].startswith("IGLoginBlocked: IG logins paused since 2026-12-17 14:21 UTC")
    (line,) = [r.getMessage() for r in caplog.records if "PASS PAUSED" in r.getMessage()]
    assert "no fills, closes or positions were reconciled" in line and "paused since 2026-12-17 14:21" in line
    assert world["mail"] == []


@pytest.mark.parametrize("exc", [ig_shim.IGRunnerDenied(1797517260.0), RuntimeError("connection reset")])
def test_a_refused_runner_or_any_other_failure_still_fails_the_run(world, monkeypatch, exc, caplog):
    _refuse(monkeypatch, exc)

    assert rf.main(["--user", "Alex", "--apply"]) == 1
    assert f"reconciliation failed: {type(exc).__name__}: {exc}" in caplog.text
    assert "PASS FAILED with 1 error(s)" in caplog.text and "filled 0, closed 0" in caplog.text


@pytest.mark.parametrize("broken", ["save", "read"])
def test_a_pause_with_the_heartbeat_broken_fails_the_run(world, monkeypatch, broken, caplog):
    """Nothing else would ever report the pause's effect on reconciliation."""
    import web_store
    _refuse(monkeypatch, ig_shim.IGLoginBlocked(BLOCK))
    if broken == "save":
        world["save_ok"] = False
    else:
        monkeypatch.setattr(web_store, "read_json_store", lambda k: (False, None))

    assert rf.main(["--user", "Alex", "--apply"]) == 1
    why = "was not saved" if broken == "save" else "could not be read"
    assert any(r.levelname == "ERROR" and why in r.getMessage() for r in caplog.records)
    assert "PASS FAILED with 2 error(s)" in caplog.text and "PASS PAUSED" not in caplog.text


def test_a_failed_write_names_no_instrument_in_the_actions_log_but_does_for_the_email(monkeypatch, caplog):
    """The repository is public. All three failing steps are driven; rows and ids are constructed."""
    import db_pool
    import ig_shim
    import account_scope
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(account_scope, "row_profile_ids", lambda login=None: [PROFILE])
    monkeypatch.setattr(db_pool, "get_db", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no db for ZZAA.L")))
    monkeypatch.setattr(ig_shim, "_log_position_to_db", lambda *a, **k: "insert refused for ZZBB")
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", lambda *a, **k: "update refused")
    plan = {"statuses": [({"id": 1, "ticker": "ZZAA.L"}, "FILLED", "note", "DIACONSTRUCTED01", None)],
            "positions": [({"ticker": "ZZBB", "user_id": PROFILE},
                           {"epic": "XX.D.ZZBB.DAILY.IP", "direction": "BUY", "size": 0.01, "level": 1, "stop": None,
                            "limit": None, "deal_id": "DIACONSTRUCTED02", "created": "2026-03-02"})],
            "closes": [{"close": {"position_id": "DIACONSTRUCTED03", "reason": "STOP_HIT", "close_id": "DIACONSTRUCTED04"},
                        "tx": {"close_level": 1, "date": "2026-03-02T10:00:00", "pnl": 0}, "pos": {"ticker": "ZZCC"},
                        "keep_open": False, "original": None}]}
    summary = {"filled": 0, "closed": 0, "errors": []}

    rf.apply_plan(plan, "Alex", summary)

    assert len(summary["errors"]) == 3 and all(t in " ".join(summary["errors"]) for t in ("ZZAA.L", "ZZBB", "ZZCC"))
    for cause in ("no db for", "insert refused for", "update refused"):
        assert cause in caplog.text
    for secret in ("ZZAA.L", "ZZBB", "ZZCC", "DIACONSTRUCTED02", "DIACONSTRUCTED03"):
        assert secret not in caplog.text, caplog.text
