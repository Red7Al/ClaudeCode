#!/usr/bin/env python3
# ======================================================================================================================
# File:         reconcile_fills.py
# Author:       Alex Hind (via Claude)
# Created:      2026-09-11
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# THE ONE RECONCILER: brings the system's records into line with what IG says happened (P-70, owner 2026-12-06:
# "do not resolve manually now as a one off, make sure this is never an issue again").
# Run every ten minutes by the Closing Window job. It reads IG's working orders, open positions, activity history and
# transactions, and then:
#   * marks a working order FILLED when IG's history (or an open position) shows its fill, CANCELLED / EXPIRED only
#     when IG's history shows it deleted; an expired WATCHING row (never sent to IG) is marked EXPIRED;
#   * writes the positions row for an open position the system ordered;
#   * records each close in trade_log with IG's price, date and P&L, and rebuilds that day's daily_pnl;
#   * emails the account holder once about anything it cannot reconcile (seen on two passes running), and writes a
#     heartbeat that run_cron_watch.py watches.
#
# WHAT IT NEVER DOES: place, amend or delete anything at IG -- every IG call is a read.
#
# WHAT THE SCHEDULED RUN NEVER DOES: record or alter anything that happened before LIVE_FROM. Older closes, rows
# already marked EXPIRED / CANCELLED, and positions rows closed before then are changed only by the history repair
# (--repair), which is a DRY RUN listing every proposed change and printing that list's code. --apply writes only with
# --confirm <code> of the list the owner confirmed (CLAUDE.md rule 6) and refuses if the list has changed since.
# No workflow passes either.
# The repair (P-80): an IG close naming an order's deal id proves its fill (the fill itself may be older than the
# history read); a trade_log row without IG ids is matched on open price too, and a close it cannot be told apart from
# (a row differing only in open price included) is not added; a position IG still holds keeps its row; a list with a
# BLOCK line cannot be applied.
#
# Which state a working order is in is NOT decided here -- see working_order_state.
#
# Usage:  python reconcile_fills.py [--user NAME] [--apply]
#         python reconcile_fills.py --repair [--since 2026-08-01] [--user NAME] [--apply --confirm CODE]
#         Dry run unless --apply is passed.
# ======================================================================================================================

import argparse
import datetime as dt
import hashlib
import json
import logging
import time

import account_scope          # which working_orders rows belong to which trading account
import log_mask               # the repository is public, and so is every Actions run log
import working_order_state as wos

log = logging.getLogger("reconcile_fills")

LIVE_FROM = "2026-12-07T00:00:00"      # UTC. The scheduled run records nothing that happened before this.
HEARTBEAT_KEY = "reconcile_heartbeat"  # web_json_store; read by run_cron_watch
IG_CALL_GAP_S = 6.0                    # at most 10 IG reads a minute (the account allows 30)
NO_PNL_GRACE_H = 2                     # IG's transaction can trail its activity record
OPEN = ("PENDING", "WATCHING")

LEGACY_COLUMNS = ("id", "user_id", "epic", "direction", "size", "opened_at", "open_price")
ORDER_COLUMNS = ("deal_id", "ticker", "epic", "direction", "size", "placed_at", "status", "good_till", "user_id",
                 "id", "entry_level", "stop_level", "limit_level", "otype", "session", "signal_summary",
                 "fill_deal_id", "lwr_owner_login", "lwr_account_fingerprint")
POSITION_COLUMNS = ("id", "user_id", "epic", "ticker", "direction", "size", "open_price", "stop_loss",
                    "take_profit", "atr_multiplier", "deal_id", "paper_trade", "opened_at", "session",
                    "signal_summary")


def pair_fills(orders, positions, claimed=(), ig_order_ids=None, history=None):
    """(matches, unmatched) for orders that have left IG's working-order book.

    A thin shell over working_order_state.classify, which is the ONLY place allowed to interpret absence from IG.
    """
    ids = set(ig_order_ids or ())
    states = wos.classify(orders, ids, positions, claimed=claimed, history=history)
    matches, unmatched = [], []
    for o, (state, fill) in zip(orders, states):
        if state == wos.FILLED:
            matches.append({**o, "fill_deal_id": fill.get("deal_id"), "filled_at": fill.get("created"),
                            "fill_size": fill.get("size")})
        else:
            unmatched.append({**o, "why": {wos.DEAD: "IG's history shows it deleted, or it ran out of time",
                                           wos.LIVE: "still live, or the match is ambiguous",
                                           wos.WATCHING: "watching: no IG order was ever placed",
                                           wos.UNKNOWN: "no open position matches it and IG's history does not "
                                                        "explain it"}[state]})
    return matches, unmatched


# ----------------------------------------------------------------------------------------------------------------------
# Reads
# ----------------------------------------------------------------------------------------------------------------------

def pending_rows(db, owner=None, deals=()):
    """This account's open (PENDING / WATCHING) working orders, plus any row naming one of `deals`.

    Scoped to the account whose IG book is read (2026-09-12): working_orders is multi-tenant. A separate function so
    a test can call the REAL read rather than a copy of its SQL.
    """
    return db.run(f"select {', '.join(ORDER_COLUMNS)} from working_orders "
                  "where (status in ('PENDING','WATCHING') or deal_id = any(:deals) or fill_deal_id = any(:deals)) "
                  "  and user_id = any(:own)",
                  deals=sorted(deals), own=account_scope.row_identities(owner)) or []


def _orders(db, owner, deals=()):
    return [dict(zip(ORDER_COLUMNS, r)) for r in pending_rows(db, owner, deals)]


def _position_rows(db, owner):
    rows = db.run(f"select {', '.join(POSITION_COLUMNS)} from positions where user_id = any(:ids)",
                  ids=account_scope.row_profile_ids(owner)) or []
    return {str(r[10]): dict(zip(POSITION_COLUMNS, r)) for r in rows if r[10]}


def _legacy_rows(db, profile_ids, has_ids):
    """trade_log rows closed since LIVE_FROM that carry no IG id (before the columns exist, that is all of them)."""
    no_ids = " and deal_id is null and close_deal_id is null" if has_ids else ""
    return [dict(zip(LEGACY_COLUMNS, r)) for r in db.run(
        f"select {', '.join(LEGACY_COLUMNS)} from trade_log "
        f"where user_id = any(:u) and closed_at >= :s{no_ids}", u=profile_ids, s=LIVE_FROM) or []]


def _has_close_ids(db):
    return bool(db.run("select 1 from information_schema.columns where table_schema = 'public' "
                       "and table_name = 'trade_log' and column_name = 'close_deal_id'"))


def read_ig(user, since):
    """(live order ids, open positions, activity, {close id: transaction}) -- reads only, spaced, all or nothing."""
    import ig_shim
    with ig_shim._IG_LOCK, ig_shim.acting_session(user):
        live_ids = {str((wo.get("workingOrderData") or {}).get("dealId") or "")
                    for wo in (ig_shim.get_working_orders() or [])}
        time.sleep(IG_CALL_GAP_S)
        raw = ig_shim.get_open_positions() or []
        time.sleep(IG_CALL_GAP_S)
        activity = ig_shim.get_activity(since, gap_s=IG_CALL_GAP_S)
        time.sleep(IG_CALL_GAP_S)
        transactions = ig_shim.get_transactions(since, strict=True)
    positions = []
    for p in raw:
        mk, pd = (p.get("market") or {}), (p.get("position") or {})
        positions.append({"deal_id": str(pd.get("dealId") or ""), "epic": str(mk.get("epic") or ""),
                          "direction": pd.get("direction"), "size": pd.get("size"),
                          "level": pd.get("level"), "stop": pd.get("stopLevel"), "limit": pd.get("limitLevel"),
                          "created": str(pd.get("createdDateUTC") or pd.get("createdDate") or "")[:19]})
    return live_ids, positions, activity, {str(t["reference"]): t for t in transactions if t.get("reference")}


# ----------------------------------------------------------------------------------------------------------------------
# Deciding what to change -- no IG or database calls below until apply_plan
# ----------------------------------------------------------------------------------------------------------------------

def _utc(text):
    return dt.datetime.fromisoformat(str(text)[:19]).replace(tzinfo=dt.timezone.utc)


def _order_text(row, why):
    import notify
    return (f"Working order {row['id']} ({row['ticker']}, status {row['status']}, IG deal {row['deal_id']}): {why}\n"
            + notify.format_order_details({"ticker": row["ticker"], "epic": row["epic"],
                                           "direction": row["direction"], "otype": row.get("otype"),
                                           "size": row.get("size"), "entry": row.get("entry_level"),
                                           "stop": row.get("stop_level"), "limit": row.get("limit_level"),
                                           "target": row.get("limit_level"), "good_till": row.get("good_till")},
                                          "ORDER DETAILS (our record of this order -- do NOT place it again without "
                                          "checking IG's history)"))


def _settle_open_orders(plan, orders, live_ids, positions, history, now):
    rows = [o for o in orders if o["status"] in OPEN]
    claimed = {str(o["fill_deal_id"]) for o in orders if o.get("fill_deal_id")}
    states = wos.classify(rows, live_ids, positions, now=now, claimed=claimed, history=history)
    for row, (state, evidence) in zip(rows, states):
        never_sent = row["status"] == wos.WATCHING or str(row["deal_id"] or "").startswith("WATCH-")
        if state == wos.FILLED:
            plan["statuses"].append((row, "FILLED", f"fill reconciled by reconcile_fills {now:%Y-%m-%d}",
                                     evidence.get("deal_id"), evidence.get("created") or None))
        elif state == wos.DEAD and never_sent:
            plan["statuses"].append((row, "EXPIRED", "never sent to IG; good-till passed", None, None))
        elif state == wos.DEAD and evidence:
            gone, till = _utc(evidence["deleted_at"]), row.get("good_till")
            status = "EXPIRED" if till and gone >= till - dt.timedelta(minutes=5) else "CANCELLED"
            plan["statuses"].append((row, status, f"IG deleted the order {evidence['deleted_at']}Z", None, None))
        elif state in (wos.DEAD, wos.UNKNOWN):
            plan["mismatches"][f"order:{row['id']}"] = _order_text(
                row, "IG holds no such order and no open position, and its history does not say what happened. "
                     "Left as it is.")


def _match_open_positions(plan, by_deal, positions, position_rows):
    for p in positions:
        if p["deal_id"] in position_rows:
            continue
        row = by_deal.get(p["deal_id"])
        if row:
            plan["positions"].append((row, p))
        else:
            plan["mismatches"][f"position:{p['deal_id']}"] = (
                f"IG holds an open {p['direction']} position (deal {p['deal_id']}, epic {p['epic']}, size {p['size']}, "
                f"stop {p['stop']}) that no working order of this system explains.")


def _account_owners(db, user, profile_ids):
    """The bound profile(s) whose user_profiles.ig_account_id is the IG account being read."""
    import ig_shim
    account = getattr(ig_shim.session_for(user), "_account_id", None)
    return [str(r[0]) for r in db.run("select id from user_profiles where id = any(:u) and ig_account_id = :a",
                                      u=profile_ids, a=account) or []]


def _close_record(close, tx, row, prow, names, profile_ids, owners):
    """The trade as IG reports it: levels, size, dates and P&L from the transaction; setup from our own rows.
    A close no row of ours explains is a hand trade (ig_shim.HAND_SESSION). Where no row names a bound profile it is
    booked to the one that owns the IG account (owners); user_id None when that is not exactly one."""
    import ig_shim
    ours = bool(row or prow)
    row, prow = row or {}, prow or {}
    owner = str(prow.get("user_id") or row.get("user_id") or "")
    opened = tx.get("open_date")
    return {"user_id": owner if owner in profile_ids else (owners[0] if len(owners) == 1 else None),
            "epic": close["epic"],
            "ticker": prow.get("ticker") or row.get("ticker") or names.get(close["epic"]) or close["name"],
            "direction": "BUY" if close["direction"] == "SELL" else "SELL",    # the close deals the other way
            "size": abs(float(tx["size"])), "open_price": tx["open_level"],
            "stop_loss": prow.get("stop_loss") or row.get("stop_level") or close.get("stop") or 0,
            "take_profit": prow.get("take_profit") or row.get("limit_level"),
            "deal_id": close["position_id"], "paper_trade": False,
            "opened_at": f"{str(opened)[:19]}+00:00" if opened else prow.get("opened_at"),
            "session": prow.get("session") or row.get("session") or (None if ours else ig_shim.HAND_SESSION),
            "signal_summary": prow.get("signal_summary") or row.get("signal_summary")}


def _plan_closes(plan, history, transactions, by_deal, position_rows, logged, open_ids, names, profile_ids,
                 cutoff, now, owners):
    for c in history["closes"]:
        if c["date"] < cutoff:
            continue
        prow = position_rows.get(c["position_id"])
        if c["close_id"] in logged and not (prow and c["position_id"] not in open_ids):
            continue                                 # already recorded, and nothing left to tidy
        tx = transactions.get(c["close_id"])
        if not tx or tx.get("open_level") is None or tx.get("close_level") is None or not tx.get("size"):
            plan["waiting"].append(c["date"])
            if now - _utc(c["date"]) > dt.timedelta(hours=NO_PNL_GRACE_H):
                plan["mismatches"][f"close:{c['close_id']}"] = (
                    f"IG closed position {c['position_id']} ({c['name']}) at {c['level']} on {c['date']}Z but shows no "
                    f"transaction for close {c['close_id']}, so its profit or loss is NOT recorded.")
            continue
        pos = _close_record(c, tx, by_deal.get(c["position_id"]), prow, names, profile_ids, owners)
        if pos["user_id"] is None:
            plan["waiting"].append(c["date"])
            plan["mismatches"][f"close:{c['close_id']}"] = (
                f"IG closed {pos['ticker']} {pos['direction']} {pos['size']} (position {c['position_id']}, close "
                f"{c['close_id']}) at {tx['close_level']} on {c['date']}Z, and it is NOT recorded: {len(owners)} of the "
                f"{len(profile_ids)} bound trading profiles carry this IG account id (exactly one must).")
            continue
        plan["closes"].append({"close": c, "tx": tx, "keep_open": c["position_id"] in open_ids, "original": prow,
                               "pos": pos})


def _by_deal(orders):
    out = {}
    for o in orders:
        for key in (o.get("deal_id"), o.get("fill_deal_id")):
            if key and not str(key).startswith(("WATCH-", "PAPER-")):
                out[str(key)] = o
    return out


def _same_price(a, b):
    """Two open levels are one trade's. Exact: measured 2026-12-07, each of the 9 id-less trade_log rows holds IG's
    openLevel to the last digit. A missing level proves nothing."""
    return a is not None and b is not None and abs(float(a) - float(b)) < 1e-6


def _legacy_near(item, legacy):
    """The trade_log rows (written without an IG id) that could be this close. Rows with its open price (or with
    none) are the candidates; only when there is no such row do rows differing in open price alone count, so that
    the close is never added silently beside one of them."""
    pos = item["pos"]
    opened = dt.datetime.fromisoformat(str(pos["opened_at"])) if pos["opened_at"] else None
    near = [r for r in legacy
            if r["epic"] == pos["epic"] and r["direction"] == pos["direction"]
            and abs(float(r["size"]) - pos["size"]) < 1e-6
            and (opened is None or r["opened_at"] is None or abs(r["opened_at"] - opened) < dt.timedelta(hours=36))]
    return [r for r in near
            if r["open_price"] is None or _same_price(r["open_price"], pos["open_price"])] or near


def _legacy_match(item, legacy):
    """The one existing trade_log row (written without an IG id) that is this close, or None."""
    near = _legacy_near(item, legacy)
    sure = (len(near) == 1 and item["pos"]["opened_at"] and near[0]["opened_at"]
            and _same_price(near[0]["open_price"], item["pos"]["open_price"]))
    return near[0] if sure else None


def _adopt_legacy(plan, legacy, logged):
    """A deployed close button still running the old code writes a trade_log row with no IG id: that row is this
    close, so it is completed, not added again. When it cannot be told which row, nothing is written. The one
    matcher, for the scheduled run and the repair. Returns the rows no close was matched to."""
    legacy, keep = list(legacy), []
    fresh = [item for item in plan["closes"] if item["close"]["close_id"] not in logged]
    for item in fresh:                   # every sure match first: a row one close owns cannot put another in doubt
        old = _legacy_match(item, legacy)
        if old:
            legacy.remove(old)
            item["adopt"], item["pos"]["user_id"] = old["id"], str(old["user_id"])
    for item in plan["closes"]:
        c = item["close"]
        near = _legacy_near(item, legacy) if item in fresh and "adopt" not in item else []
        if near:
            rows = sorted(f"{r['id']} (open {r['open_price']})" for r in near)
            plan["waiting"].append(c["date"])
            plan["mismatches"][f"close:{c['close_id']}"] = (
                f"IG closed {item['pos']['ticker']} {item['pos']['direction']} {item['pos']['size']} (position "
                f"{c['position_id']}, close {c['close_id']}, opened at {item['pos']['open_price']}) at "
                f"{item['tx']['close_level']} on {c['date']}Z. trade_log row(s) {', '.join(rows)} may already be this "
                "trade and it cannot be told which, so this close is NOT recorded.")
            continue
        keep.append(item)
    plan["closes"] = keep
    return legacy


def build_plan(orders, live_ids, positions, history, transactions, position_rows, logged, names, profile_ids,
               cutoff=None, now=None, legacy=(), owners=None):
    """What the scheduled run would change, and what it cannot reconcile. Pure. cutoff: LIVE_FROM.
    legacy: trade_log rows since the cutoff that carry no IG id.
    owners: the bound profiles that own the IG account being read (default: all of profile_ids)."""
    now, cutoff = now or dt.datetime.now(dt.timezone.utc), cutoff or LIVE_FROM
    plan = {"statuses": [], "positions": [], "closes": [], "mismatches": {}, "waiting": []}
    by_deal = _by_deal(orders)
    open_ids = {p["deal_id"] for p in positions}
    _settle_open_orders(plan, orders, live_ids, positions, history, now)
    _match_open_positions(plan, by_deal, positions, position_rows)
    for ident, fill in history["fills"].items():
        row = by_deal.get(ident)
        if row and row["status"] not in OPEN + ("FILLED",) and fill["date"] >= cutoff:
            plan["mismatches"][f"status:{row['id']}"] = _order_text(
                row, f"IG filled it on {fill['date']}Z but it is recorded {row['status']}.")
    _plan_closes(plan, history, transactions, by_deal, position_rows, logged, open_ids, names, profile_ids,
                 cutoff, now, profile_ids if owners is None else owners)
    _adopt_legacy(plan, legacy, logged)
    explained = {c["position_id"] for c in history["closes"] if c["date"] >= cutoff}
    for ident, prow in position_rows.items():
        if ident not in open_ids and ident not in explained and not ident.startswith("PAPER-"):
            plan["mismatches"][f"stale:{ident}"] = (
                f"positions still lists {prow['ticker']} (deal {ident}, opened {prow['opened_at']}) but IG has no such "
                f"open position. It blocks new orders on {prow['ticker']}.")
    return plan


# ----------------------------------------------------------------------------------------------------------------------
# Writes
# ----------------------------------------------------------------------------------------------------------------------

def _set_status(db, row, status, note, fill_deal_id=None, filled_at=None, owner=None):
    """Change one working order, by id, only while it still has the status we judged. Owner-scoped."""
    db.run("""update working_orders
                 set status = cast(:v_new as text), updated_at = now(),
                     filled_at = coalesce(cast(:v_when as timestamptz), filled_at,
                                          case when cast(:v_new as text) = 'FILLED' then now() end),
                     fill_deal_id = coalesce(:v_fill, fill_deal_id),
                     notes = coalesce(notes || ' | ', '') || :v_note
               where id = :v_id and status = :v_old and user_id = any(:own)""",
           v_new=status, v_when=filled_at, v_fill=fill_deal_id, v_note=note, v_id=row["id"], v_old=row["status"],
           own=account_scope.row_identities(owner))


def apply_plan(plan, user, summary):
    """Write the plan. Every failed step is named in summary['errors'] and the rest still run."""
    import ig_shim
    from db_pool import get_db
    profile_ids = account_scope.row_profile_ids(user)
    for row, status, note, fill_id, filled_at in plan["statuses"]:
        try:
            db = get_db()
            try:
                _set_status(db, row, status, note, fill_id, filled_at, owner=user)
            finally:
                db.close()
            summary["filled"] += status == "FILLED"
            log.info("  order %s -> %s", row["id"], status)
        except Exception as exc:
            summary["errors"].append(f"could not mark order {row['id']} {row['ticker']} {status}: {exc}")
    for row, p in plan["positions"]:
        try:
            cause = ig_shim._log_position_to_db(
                str(row["user_id"]) if str(row["user_id"]) in profile_ids else profile_ids[0],
                p["epic"], row["ticker"], p["direction"], p["size"], p["level"],
                p["stop"] or row.get("stop_level") or 0, p["limit"] or row.get("limit_level"), p["deal_id"], False,
                row.get("session"), row.get("signal_summary"), row.get("lwr_owner_login"),
                row.get("lwr_account_fingerprint"), opened_at=f"{p['created']}+00:00" if p["created"] else None)
        except Exception as exc:
            cause = f"{type(exc).__name__}: {exc}"
        if cause:
            summary["errors"].append(f"could not write the positions row for {row['ticker']} {p['deal_id']}: {cause}")
    for item in plan["closes"]:
        c, tx = item["close"], item["tx"]
        try:
            cause = ig_shim._log_trade_close_to_db(
                c["position_id"], tx["close_level"], c["reason"], close_deal_id=c["close_id"],
                closed_at=f"{str(tx['date'])[:19]}+00:00", pnl=tx["pnl"], pos=item["pos"], review=False,
                keep_open=item["keep_open"], adopt_id=item.get("adopt"),
                original=json.dumps({"positions": item["original"]}, default=str) if item["original"] else None)
        except Exception as exc:
            cause = f"{type(exc).__name__}: {exc}"
        if cause:
            summary["errors"].append(f"could not record the close of {item['pos']['ticker']} "
                                     f"{c['position_id']}: {cause}")
        else:
            summary["closed"] += 1
    # Hidden in the log only: summary["errors"] also goes to the mismatch email, which must still name the instrument.
    named = [row["ticker"] for row, *_ in plan["statuses"]] + [row["ticker"] for row, _ in plan["positions"]]
    named += [p["deal_id"] for _, p in plan["positions"]] + [i["pos"]["ticker"] for i in plan["closes"]]
    named += [i["close"]["position_id"] for i in plan["closes"]]
    for text in summary["errors"]:
        log.error("%s", log_mask.hide_in(text, *named))


# ----------------------------------------------------------------------------------------------------------------------
# Heartbeat and the mismatch email
# ----------------------------------------------------------------------------------------------------------------------

def _code(lines):
    """A short fingerprint of a list, whatever order it came in."""
    return hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()[:12]


def _load_heartbeat():
    """(readable, document). Unreadable is not empty: saving over it would forget what was already emailed."""
    try:
        import web_store
        ok, doc = web_store.read_json_store(HEARTBEAT_KEY)
        return ok, doc or {}
    except Exception as exc:
        log.error("could not read the reconcile heartbeat: %s", exc)
        return False, {}


def _save_heartbeat(doc):
    try:
        import web_store
        if web_store.save_json_store(HEARTBEAT_KEY, doc):
            return True
        log.error("the reconcile heartbeat was not saved")
    except Exception as exc:
        log.error("the reconcile heartbeat was not saved: %s", exc)
    return False


def _email_mismatches(user, texts):
    """To the account holder, counted in the system's daily alert cap. False = not sent (the next pass tries again)."""
    try:
        import ig_shim
        import notify
        body = "IG and the system's records disagree. Nothing at IG was touched.\n\n" + "\n\n".join(texts)
        # The cap sends one subject once a day, so the subject carries which mismatches these are.
        subject = f"IG reconcile: {len(texts)} mismatch(es) need attention [{_code(texts)}]"
        return bool(notify._email_alert(subject, body, recipients=ig_shim._profile_recipients({"name": user})))
    except Exception as exc:
        log.error("mismatch email failed: %s", exc)
        return False


def report(user, summary, mismatches, complete_to, now=None):
    """Write the heartbeat; email a mismatch once, and only when it was also there on the previous pass (a fill can
    land between two IG reads). mismatches None = this pass could not look, so what is known is kept."""
    now = now or dt.datetime.now(dt.timezone.utc)
    readable, doc = _load_heartbeat()
    if not readable:
        summary["errors"].append("the reconcile heartbeat could not be read; nothing emailed or saved")
        log.error("the reconcile heartbeat could not be read; nothing emailed or saved (cause logged above)")
        return
    before = set(doc.get("seen") or [])
    current = before if mismatches is None else set(mismatches)
    told = set(doc.get("told") or []) & current
    due = [] if mismatches is None else sorted((current & before) - told)
    new = {"at": now.isoformat(timespec="seconds"),
           "last_ok": doc.get("last_ok") if summary["errors"] else now.isoformat(timespec="seconds"),
           "complete_to": complete_to or doc.get("complete_to"),
           "seen": sorted(current), "told": sorted(told), "errors": summary["errors"][:10]}
    if not _save_heartbeat(new):                      # unsaved "told" would email again every ten minutes
        summary["errors"].append("the reconcile heartbeat could not be saved; nothing emailed")
        return
    if due and _email_mismatches(user, [mismatches[k] for k in due]):
        summary["emailed"] = len(due)
        new["told"] = sorted(told | set(due))
        _save_heartbeat(new)


# ----------------------------------------------------------------------------------------------------------------------
# The scheduled pass
# ----------------------------------------------------------------------------------------------------------------------

def _since(orders, complete_to, now):
    """How far back to read IG: the oldest open order, and any close not yet known to be recorded."""
    starts = [min(_utc(complete_to or LIVE_FROM), now) - dt.timedelta(days=2)]
    starts += [o["placed_at"] for o in orders if o["status"] in OPEN and o.get("placed_at")]
    return min(starts).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def run(user=None, apply=False):
    """One pass. Returns a summary; never raises, so a scheduled caller cannot be brought down by it."""
    summary = {"pending": 0, "still_at_ig": 0, "matched": 0, "filled": 0, "closed": 0, "emailed": 0,
               "unmatched": [], "rows": [], "errors": []}
    plan, complete_to, now = None, None, dt.datetime.now(dt.timezone.utc)
    try:
        from hvf_web import server
        from db_pool import get_db
        import ig_shim
        user = user or server._OWNER
        if ig_shim.session_for(user) is None:
            log.warning("no IG credentials for %s; nothing to do", user)
            return summary
        profile_ids = account_scope.row_profile_ids(user)
        if not profile_ids:
            raise RuntimeError(f"no trading profile is bound to {user}")

        db = get_db()
        try:
            orders = _orders(db, user)
        finally:
            db.close()
        _readable, beat = _load_heartbeat()
        live_ids, positions, activity, transactions = read_ig(user, _since(orders, beat.get("complete_to"), now))
        history = wos.history_from_activity(activity)

        deals = ({p["deal_id"] for p in positions} | set(history["fills"])
                 | {c["position_id"] for c in history["closes"]})
        db = get_db()
        try:
            orders = _orders(db, user, deals)
            position_rows = _position_rows(db, user)
            logged, has_ids = set(), _has_close_ids(db)
            legacy = _legacy_rows(db, profile_ids, has_ids)
            owners = _account_owners(db, user, profile_ids)
            if has_ids:
                logged = {str(r[0]) for r in db.run(
                    "select close_deal_id from trade_log where close_deal_id = any(:c)",
                    c=[c["close_id"] for c in history["closes"]]) or []}
        finally:
            db.close()
        names = ig_shim.tickers_for_epics(c["epic"] for c in history["closes"])
        plan = build_plan(orders, live_ids, positions, history, transactions, position_rows, logged, names,
                          profile_ids, now=now, legacy=legacy, owners=owners)

        summary["pending"] = sum(1 for o in orders if o["status"] in OPEN)
        summary["still_at_ig"] = sum(1 for o in orders if o["status"] in OPEN and str(o["deal_id"]) in live_ids)
        summary["rows"] = [{"ticker": r["ticker"], "deal_id": r["deal_id"], "fill_deal_id": f, "filled_at": w}
                           for r, s, _n, f, w in plan["statuses"] if s == "FILLED"]
        summary["matched"] = len(summary["rows"])
        summary["unmatched"] = [{"key": k, "why": v.splitlines()[0]} for k, v in plan["mismatches"].items()]
        for row, status, _note, _fill, _when in plan["statuses"]:
            log.info("  plan: order %s -> %s", row["id"], status)
        log.info("  plan: %d position row(s), %d close(s), %d mismatch(es)",
                 len(plan["positions"]), len(plan["closes"]), len(plan["mismatches"]))
        kinds = [key.split(":", 1)[0] for key in plan["mismatches"]]
        if kinds:                     # counts only: this log is public (P-78); the email carries the details
            log.warning("  mismatches by kind: %s", ", ".join(f"{k} {kinds.count(k)}" for k in sorted(set(kinds))))
        complete_to = min(plan["waiting"]) if plan["waiting"] else now.strftime("%Y-%m-%dT%H:%M:%S")
        if not apply:
            log.info("DRY RUN - nothing written. Re-run with --apply.")
            return summary
        apply_plan(plan, user, summary)
    except Exception as exc:
        log.error("reconciliation failed: %s: %s", type(exc).__name__, exc)
        summary["errors"].append(f"{type(exc).__name__}: {exc}")
    if apply:
        mismatches = None
        if plan is not None:
            mismatches = dict(plan["mismatches"])
            mismatches.update({f"write:{e[:120]}": e for e in summary["errors"]})
        report(user, summary, mismatches, complete_to if plan is not None else None, now=now)
    return summary


# ----------------------------------------------------------------------------------------------------------------------
# History repair -- dry run unless --apply; never scheduled
# ----------------------------------------------------------------------------------------------------------------------

def _repair_statuses(out, orders, by_deal, history, transactions, since, now):
    """Orders IG shows filled that are recorded otherwise. Proof is the fill, or an IG close naming the order's deal
    id: the fill can be older than the history read, and then the open time is the close's transaction's."""
    closes = {}
    for c in history["closes"]:
        closes.setdefault(c["position_id"], []).append(c["close_id"])
    for row in orders:
        ident = str(row.get("deal_id") or "")
        if by_deal.get(ident) is not row:
            continue                                 # no deal id, or a placeholder never sent to IG
        fill, proof = history["fills"].get(ident), closes.get(ident)
        if (fill or proof) and row["status"] != "FILLED":
            if fill:
                when, how = fill["date"], f"IG filled it {fill['date']}Z"
            else:
                when, close_id = next(((str(transactions[c]["open_date"])[:19], c) for c in proof
                                       if (transactions.get(c) or {}).get("open_date")), (None, None))
                if not when:                         # writing it would stamp filled_at with the time of the repair
                    out["unresolved"].append(
                        f"order {row['id']} {row['ticker']} {row['status']}: IG close {', '.join(sorted(proof))} shows "
                        "it filled, but no transaction gives the time it opened; left unchanged")
                    continue
                how = f"IG close {close_id} names this order; opened {when}Z"
            out["statuses"].append((row, "FILLED", f"was {row['status']}; set FILLED by history repair "
                                    f"{now:%Y-%m-%d} ({how})", ident, when))
        elif not (fill or proof) and row["status"] in ("EXPIRED", "CANCELLED") and ident not in history["deleted"] \
                and str(row.get("placed_at"))[:10] >= since[:10]:
            out["unresolved"].append(f"order {row['id']} {row['ticker']} {row['status']}: no IG activity record; "
                                     "left unchanged")


def _repair_blockers(out, orders, left):
    """Why this list must not be applied (P-80): a trade_log row left alone that may be a trade being added, and a
    close being recorded that is neither a filled order of ours nor labelled hand-placed."""
    import ig_shim
    why = [f"trade_log row {r['id']} {r['epic']} is left unchanged and has the same open price {r['open_price']} as "
           f"the added close {item['close']['close_id']} ({item['pos']['ticker']}): it may be the same trade"
           for item in out["inserts"] for r in left
           if r["epic"] == item["pos"]["epic"] and _same_price(r["open_price"], item["pos"]["open_price"])]
    filled = _by_deal([o for o in orders if o["status"] == "FILLED"] + [row for row, *_ in out["statuses"]])
    labelled = [(item, item["pos"]["session"]) for item in out["inserts"]]
    labelled += [(item, old.get("session")) for old, item in out["updates"]]       # an update keeps the row's label
    why += [f"close {item['close']['close_id']} {item['pos']['ticker']} (position {item['close']['position_id']}, "
            f"session {session}): no filled order of ours, and not labelled hand-placed ({ig_shim.HAND_SESSION})"
            for item, session in labelled
            if item["close"]["position_id"] not in filled and session != ig_shim.HAND_SESSION]
    return why


def build_repair(orders, history, transactions, position_rows, trade_rows, daily, names, profile_ids, since,
                 now=None, owners=None, open_ids=()):
    """Every change the repair proposes. Pure. trade_rows: the account's trade_log since `since`;
    daily: {(user id, 'YYYY-MM-DD'): row} from daily_pnl; open_ids: the positions IG still holds."""
    import ig_shim
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {"statuses": [], "inserts": [], "updates": [], "removals": [], "unresolved": [], "days": {}}
    by_deal = _by_deal(orders)
    _repair_statuses(out, orders, by_deal, history, transactions, since, now)
    logged = {str(r["close_deal_id"]) for r in trade_rows if r.get("close_deal_id")}
    plan = {"closes": [], "waiting": [], "mismatches": {}}
    _plan_closes(plan, history, transactions, by_deal, position_rows, logged, set(open_ids), names, profile_ids,
                 since, now, profile_ids if owners is None else owners)
    legacy = [r for r in trade_rows if not r.get("close_deal_id")]
    left = _adopt_legacy(plan, legacy, logged)
    by_id = {r["id"]: r for r in legacy}
    after = {r["id"]: (str(r["user_id"]), r["closed_at"].astimezone(dt.timezone.utc).date().isoformat(),
                       float(r["pnl"]), r.get("session")) for r in trade_rows}
    touched = set()
    for n, item in enumerate(plan["closes"]):
        old = by_id.get(item.get("adopt"))
        day = str(item["tx"]["date"])[:10]
        if old:
            out["updates"].append((old, item))
            touched.add(after[old["id"]][:2])
            after[old["id"]] = (str(old["user_id"]), day, float(item["tx"]["pnl"]), old.get("session"))
            touched.add(after[old["id"]][:2])
        else:
            if item["close"]["close_id"] in logged:
                out["removals"].append(item)         # already in trade_log: only its positions row goes
            else:
                out["inserts"].append(item)
                after[f"new{n}"] = (str(item["pos"]["user_id"]), day, float(item["tx"]["pnl"]), item["pos"]["session"])
            touched.add((str(item["pos"]["user_id"]), day))
    out["unresolved"] += [v.splitlines()[0] for v in plan["mismatches"].values()]
    out["unresolved"] += [f"trade_log row {r['id']} {r['epic']}: no IG close was matched to it; left unchanged"
                          for r in left]
    closed = {c["position_id"] for c in history["closes"]}
    out["unresolved"] += [f"positions row {p['ticker']} {i}: IG history shows no close; left unchanged"
                          for i, p in position_rows.items() if i not in closed]
    for key in sorted(touched):
        trades = [(p, session) for user, day, p, session in after.values() if (user, day) == key]
        old = daily.get(key)
        out["days"][key] = (None if old is None else (float(old["total_pnl"]), int(old["trade_count"])),
                            (round(sum(p for p, _s in trades), 2),         # as ig_shim.rebuild_daily_pnl
                             sum(1 for _p, session in trades if session != ig_shim.HAND_SESSION)))
    out["blockers"] = _repair_blockers(out, orders, left)
    return out


def describe_repair(rep):
    """One line per proposed change, plus what is left alone. These lines are what --confirm is the code of."""
    import ig_shim
    lines = [f"STATUS  order {r['id']} {r['ticker']}: {r['status']} -> {s} (filled {w}Z)"
             for r, s, _note, _fill, w in rep["statuses"]]
    for old, item in rep["updates"]:
        pos, tx = item["pos"], item["tx"]
        pct = ig_shim.pnl_pct(pos["direction"], pos["open_price"], tx["close_level"])
        lines.append(f"TRADE   update row {old['id']} {pos['ticker']}: closed {old['closed_at']} at "
                     f"{old['close_price']} pnl {old['pnl']} ({old.get('pnl_pct')}%) -> {tx['date']}Z at "
                     f"{tx['close_level']} pnl {tx['pnl']} ({pct}%), close {item['close']['close_id']} (original kept)")
    for item in rep["inserts"]:
        pos, tx = item["pos"], item["tx"]
        lines.append(f"TRADE   add {pos['ticker']} {pos['direction']} {pos['size']} open {pos['open_price']} close "
                     f"{tx['close_level']} at {tx['date']}Z pnl {tx['pnl']} ({pos['session']}), close "
                     f"{item['close']['close_id']}")
    for item in rep["inserts"] + [i for _old, i in rep["updates"]] + rep["removals"]:
        if item["original"] and not item["keep_open"]:
            known = (f"; close {item['close']['close_id']} is already in trade_log, no trade added"
                     if item in rep["removals"] else "")
            lines.append(f"REMOVE  positions row {item['original']['ticker']} {item['close']['position_id']} "
                         f"(closed at IG {item['close']['date']}Z{known}; row kept in trade_log.repair_original)")
    for (user, day), (old, new) in rep["days"].items():
        was = "no row" if old is None else f"pnl {old[0]} trades {old[1]}"
        lines.append(f"DAY     {day} user {user[:8]}: {was} -> pnl {new[0]} trades {new[1]}")
    lines += [f"LEFT    {u}" for u in rep["unresolved"]]
    lines += [f"BLOCK   {b}" for b in rep["blockers"]]
    lines.append(f"TOTAL   {len(rep['statuses'])} status change(s), {len(rep['updates'])} trade update(s), "
                 f"{len(rep['inserts'])} trade(s) added, {len(rep['days'])} day(s) rebuilt, "
                 f"{len(rep['unresolved'])} left unchanged")
    return lines


def apply_repair(rep, user):
    """Write a confirmed repair. Originals first, so they are kept even if a later step fails. Returns the errors."""
    import ig_shim
    from db_pool import get_db
    summary = {"filled": 0, "closed": 0, "errors": []}
    db = get_db()
    try:
        ig_shim.ensure_trade_close_columns(db)
        for user_id, day in rep["days"]:
            db.run("""update daily_pnl set repair_original = json_build_object('total_pnl', total_pnl,
                             'trade_count', trade_count, 'win_count', win_count, 'loss_count', loss_count)::text
                       where user_id = :u and trade_date = cast(:d as date) and repair_original is null""",
                   u=user_id, d=day)
        for old, item in rep["updates"]:
            c, tx = item["close"], item["tx"]
            db.run("""update trade_log
                         set repair_original = coalesce(repair_original, :v_original), close_price = :v_close,
                             pnl = :v_pnl, pnl_pct = :v_pct, closed_at = :v_closed, close_reason = :v_reason, deal_id = :v_deal,
                             close_deal_id = :v_cid
                       where id = :v_id and close_deal_id is null""",
                   v_original=json.dumps({"trade_log": old, "positions": item["original"]}, default=str),
                   v_pct=ig_shim.pnl_pct(item["pos"]["direction"], item["pos"]["open_price"], tx["close_level"]),
                   v_close=tx["close_level"], v_pnl=tx["pnl"], v_closed=f"{str(tx['date'])[:19]}+00:00",
                   v_reason=c["reason"], v_deal=c["position_id"], v_cid=c["close_id"], v_id=old["id"])
            if item["original"] and not item["keep_open"]:
                db.run("delete from positions where deal_id = :d", d=c["position_id"])
        for item in rep["removals"]:                 # the close logger keeps an original only on a row it inserts
            db.run("""update trade_log
                         set repair_original = cast(coalesce(cast(repair_original as jsonb), cast('{}' as jsonb))
                                                    || cast(:v_original as jsonb) as text)
                       where close_deal_id = :v_cid""",
                   v_original=json.dumps({"positions": item["original"]}, default=str),
                   v_cid=item["close"]["close_id"])
    finally:
        db.close()
    apply_plan({"statuses": rep["statuses"], "positions": [], "closes": rep["inserts"] + rep["removals"]}, user,
               summary)
    db = get_db()
    try:
        for user_id, day in rep["days"]:
            ig_shim.rebuild_daily_pnl(db, user_id, day)
    finally:
        db.close()
    return summary["errors"]


def repair(since, user=None, apply=False, confirm=None):
    """List (and with apply, make) the history repair since `since`. Returns the lines. Raises on a failed read.
    apply writes only when `confirm` is the code of the list as it is NOW (rule 6) and the list has no BLOCK line:
    otherwise REFUSED."""
    from hvf_web import server
    from db_pool import get_db
    import ig_shim
    user = user or server._OWNER
    profile_ids = account_scope.row_profile_ids(user)
    if not profile_ids:
        raise RuntimeError(f"no trading profile is bound to {user}")
    since = f"{since[:10]}T00:00:00"
    _live, positions, activity, transactions = read_ig(user, since)
    history = wos.history_from_activity(activity)
    deals = set(history["fills"]) | {c["position_id"] for c in history["closes"]}
    db = get_db()
    try:
        extra = [r[0] for r in db.run(
            "select deal_id from working_orders where status in ('EXPIRED','CANCELLED') and deal_id is not null "
            "and placed_at >= :s and user_id = any(:own)", s=since,
            own=account_scope.row_identities(user)) or []]
        orders = _orders(db, user, deals | set(extra))
        position_rows = _position_rows(db, user)
        owners = _account_owners(db, user, profile_ids)
        close_id = "close_deal_id" if _has_close_ids(db) else "null"
        columns = LEGACY_COLUMNS + ("closed_at", "close_price", "pnl", "pnl_pct", "close_reason", "session",
                                    "close_deal_id")
        trade_rows = [dict(zip(columns, r)) for r in db.run(
            f"select {', '.join(columns[:-1])}, {close_id} from trade_log "
            "where user_id = any(:u) and closed_at >= :s", u=profile_ids, s=since) or []]
        daily = {(str(r[0]), str(r[1])): {"total_pnl": r[2], "trade_count": r[3]} for r in db.run(
            "select user_id, trade_date, total_pnl, trade_count from daily_pnl "
            "where user_id = any(:u) and trade_date >= cast(:s as date)", u=profile_ids, s=since[:10]) or []}
    finally:
        db.close()
    names = ig_shim.tickers_for_epics(c["epic"] for c in history["closes"])
    rep = build_repair(orders, history, transactions, position_rows, trade_rows, daily, names, profile_ids, since,
                       owners=owners, open_ids={p["deal_id"] for p in positions})
    lines = describe_repair(rep)
    code = _code(lines)
    if rep["blockers"]:
        why = f"{len(rep['blockers'])} BLOCK line(s) above must be resolved first"
        return lines + ([f"REFUSED nothing written: {why}."] if apply else
                        ["DRY RUN - nothing written.", f"This list cannot be applied: {why}."])
    if not apply:
        return lines + ["DRY RUN - nothing written.", f"To apply exactly this list: --apply --confirm {code}"]
    if confirm != code:
        why = "no --confirm code was given" if not confirm else f"the confirmed list was {confirm}, and it has changed"
        return lines + [f"REFUSED nothing written: {why}. This list is {code}; it needs confirming: "
                        f"--apply --confirm {code}"]
    errors = apply_repair(rep, user)
    return lines + ([f"FAILED  {e}" for e in errors] or ["APPLIED."])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bring the system's records into line with IG (reads IG only).")
    ap.add_argument("--user", help="acting user (default: the account owner)")
    ap.add_argument("--apply", action="store_true", help="actually write; otherwise dry run")
    ap.add_argument("--repair", action="store_true", help="history repair (rule 6: confirm the dry-run list first)")
    ap.add_argument("--since", default="2026-08-01", help="history repair start date")
    ap.add_argument("--confirm", help="history repair: the code the dry run printed; --apply refuses without it")
    a = ap.parse_args(argv)
    if a.repair:
        lines = repair(a.since, user=a.user, apply=a.apply, confirm=a.confirm)
        print("\n".join(lines))
        return 1 if any(line.startswith(("REFUSED", "FAILED")) for line in lines) else 0
    result = run(user=a.user, apply=a.apply)
    # Counts only: this log is public, and the lines above already name what changed.
    print({k: (v if isinstance(v, int) else len(v)) for k, v in result.items()})
    # P-88 (2026-12-17): a paused login as the ONLY error is not a failed run (28 red runs, 2026-11-11). It stays in
    # summary["errors"], so last_ok does not advance and Cron Watch reports the stale heartbeat with this cause.
    # IGRunnerDenied, a subclass, stays red, and so does a pause with any second failure (e.g. the heartbeat).
    paused = len(result["errors"]) == 1 and result["errors"][0].startswith("IGLoginBlocked: ")
    if paused:
        log.warning("PASS PAUSED, run stays green: no fills, closes or positions were reconciled, no mismatch was "
                    "checked and the last good pass time was not advanced. Cause: %s", result["errors"][0])
    elif result["errors"]:
        log.error("PASS FAILED with %d error(s), each named above; filled %d, closed %d, emailed %d",
                  len(result["errors"]), result["filled"], result["closed"], result["emailed"])
    return 1 if result["errors"] and not paused else 0


if __name__ == "__main__":
    from dotenv import load_dotenv; load_dotenv(override=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    raise SystemExit(main())
