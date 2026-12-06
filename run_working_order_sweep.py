#!/usr/bin/env python3
# ======================================================================================================================
# File:         run_working_order_sweep.py
# Author:       Alex Hind
# Created:      2026-09-03
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Marks working_orders rows that IG is no longer holding as EXPIRED, so the Order Bridge stops treating them as live.
#
# WHY. The bridge builds a skip-list from every working_orders row with status PENDING or WATCHING and silently
# `continue`s past any candidate on that list -- no log line, no record. Measured 2026-09-03: the skip-list held 95
# tickers while IG was holding SIX working orders, so 89 were phantom, and six of that day's 29 bridge candidates
# (CDNS, CVSG.L, NKE, PHP.L, SCHO, SMIN.L) were being skipped because of an order that does not exist. That is lost
# trading, not a reporting fault.
#
# The rows went stale because ig_shim.reconcile_working_orders() -- which is what clears them -- is called from
# intraday_signals.py and run_session.py only, and both session monitors are switched off. Nothing has reconciled
# working orders since.
#
# WHY THIS IS NOT reconcile_working_orders(). That function is the right long-term answer and should be scheduled, but
# it also CANCELS live orders at IG when price has moved more than WO_CANCEL_BAND_PCT from entry (ig_shim ~2961). This
# script deliberately does less: it reads IG to learn which orders are real, and then writes ONLY to our own database.
# It never sends anything to the broker. That makes it safe to run at any time to unblock the bridge, and keeps the
# decision to cancel a real order separate and explicit.
#
# SAFETY.
#   * Read-only against IG. The single IG call is get_working_orders().
#   * Refuses to sweep if IG cannot be read -- an empty read must never be taken as "nothing is live".
#   * Dry run by default. --apply is required to write.
#   * Only touches rows whose deal_id IG does not return. A row IG still holds is never modified.
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.0.0   2026-09-03  Alex Hind   Initial build.
# 1.1.0   2026-12-06  Alex Hind   P-70: reconcile_fills is the one reconciler. This reads no IG history, so an order
#                                 gone from IG is UNKNOWN to it, never DEAD; only age can expire a row here.
# ======================================================================================================================

import argparse
import logging
import sys

import account_scope          # which working_orders rows belong to which trading account

log = logging.getLogger("wo_sweep")

STATUSES = ("PENDING", "WATCHING")


def live_deal_ids(owner):
    """Deal ids IG is actually holding. Raises if IG cannot be read -- silence must not read as 'none'."""
    import ig_shim
    with ig_shim._IG_LOCK, ig_shim.acting_session(owner):
        orders = ig_shim.get_working_orders()
    if orders is None:
        raise RuntimeError("IG returned no answer for working orders")
    out = set()
    for w in orders:
        od = w.get("workingOrderData") or {}
        if od.get("dealId"):
            out.add(str(od["dealId"]))
    return out


def open_positions(owner):
    """IG's open positions, in the shape working_order_state.classify expects.

    Needed because a filled order is ALSO absent from the working-order book: without the positions list the
    sweep cannot tell a fill from an expiry, which is the mistake it made on 2026-09-04.
    """
    import ig_shim
    with ig_shim._IG_LOCK, ig_shim.acting_session(owner):
        raw = ig_shim.get_open_positions()
    if raw is None:
        raise RuntimeError("IG returned no answer for open positions")
    out = []
    for p in raw:
        mk, pd = (p.get("market") or {}), (p.get("position") or {})
        out.append({"deal_id": pd.get("dealId"), "epic": str(mk.get("epic") or ""),
                    "direction": pd.get("direction"), "size": pd.get("size"),
                    "created": str(pd.get("createdDateUTC") or pd.get("createdDate") or "")[:10]})
    return out


def open_rows(owner=None):
    """The PENDING/WATCHING rows this sweep is allowed to judge, for ONE account.

    ONLY ROWS BELONGING TO THE ACCOUNT WHOSE BOOK WE READ (2026-09-12). live_deal_ids(owner) reads ONE
    IG account, and this used to judge EVERY user's rows against it -- so another user's order was
    "absent from IG" purely because we had looked in the wrong account. That is exactly what happened
    at 2026-09-11 20:50:54: four rows belonging to 'Rich' were expired, and the note left on them
    ("IG is not holding this order and no position matches it") was false -- they had never been at IG
    at all. working_orders is multi-tenant; see account_scope.

    A separate function so a test can call the REAL read. The first version of the tenant tests rewrote
    this SQL inline, and deleting the predicate from the production query left them green.

    id, NOT deal_id, identifies a row. deal_id is nullable and four live rows carried NULL on
    2026-09-11 -- the old update built its list with str(None), searched for the literal string 'None',
    matched nothing, and still logged "marked 4 row(s) EXPIRED".
    """
    from db_pool import get_db
    db = get_db()
    try:
        return db.run("select id, deal_id, ticker, status, placed_at::date, good_till, epic, "
                      "direction, size, user_id "
                      "from working_orders where status in ('PENDING','WATCHING') "
                      "and user_id = any(:ids) order by ticker",
                      ids=account_scope.row_identities(owner)) or []
    finally:
        db.close()


def sweep(apply_changes=False, owner=None):
    from db_pool import get_db
    from hvf_web import server

    owner = owner or server._OWNER
    try:
        live = live_deal_ids(owner)
    except Exception as ex:
        log.error("could not read IG working orders (%s); refusing to sweep -- an unreadable account "
                  "must never be treated as an empty one", ex)
        return 1
    log.info("IG is holding %d working order(s)", len(live))

    rows = open_rows(owner)

    # WHICH ROWS ARE DEAD IS NOT DECIDED HERE (2026-09-11). This used to be `deal_id not in live`, which reads
    # absence from IG as death -- but a FILLED order is also absent, and a WATCHING row carries a synthetic
    # WATCH-... id that can never appear in an IG list at all. On 2026-09-04 that expired 85 rows: 12 were fills,
    # put back by hand, and 19 were live WATCHING rows still inside good-till. working_order_state interprets
    # absence once, for every caller, and only DEAD is swept.
    import working_order_state as wos
    positions = open_positions(owner)
    recs = [{"id": r[0], "deal_id": r[1], "ticker": r[2], "status": r[3], "placed_at": r[4],
             "good_till": r[5], "epic": r[6], "direction": r[7], "size": r[8],
             "user_id": r[9]} for r in rows]
    states = wos.classify(recs, live, positions)

    stale = [rec for rec, (state, _f) in zip(recs, states) if state == wos.DEAD]
    kept = len(recs) - len(stale)
    log.info("%d row(s) marked %s; %d are DEAD, %d left alone (live, filled or still watching)",
             len(recs), "/".join(STATUSES), len(stale), kept)
    for rec in stale:
        log.info("   %-10s %-9s placed %s  good-till %s",
                 rec["ticker"], rec["status"], rec["placed_at"], str(rec["good_till"] or "")[:10])
    for rec, (state, fill) in zip(recs, states):
        if state != wos.DEAD:
            log.info("   keeping %-10s %-9s -> %s%s", rec["ticker"], rec["status"], state,
                     f" (position {fill.get('deal_id')})" if fill else "")

    if not stale:
        log.info("nothing to sweep")
        return 0
    if not apply_changes:
        log.info("DRY RUN - nothing written. Re-run with --apply to mark these %d row(s) EXPIRED.", len(stale))
        return 0

    db = get_db()
    try:
        ids = [int(rec["id"]) for rec in stale]
        # The owner predicate is repeated on the WRITE deliberately. The read above is already scoped,
        # so this can never match anything extra -- it is here so that a future change to the read
        # cannot turn this into a cross-account write. Cheap, and the failure it guards was real.
        db.run("update working_orders set status = 'EXPIRED', "
               "notes = coalesce(notes, '') || ' | swept: IG is not holding this order and no position "
               "matches it', updated_at = now() "
               "where id = any(:ids) and status in ('PENDING','WATCHING') and user_id = any(:own)",
               ids=ids, own=account_scope.row_identities(owner))
        # COUNT WHAT CHANGED, don't report what was intended. The previous version logged the size of its
        # own to-do list, so when the update matched nothing it still reported success -- which is how this
        # stayed broken through the one run it ever had.
        done = db.run("select count(*) from working_orders where id = any(:ids) and status = 'EXPIRED'",
                      ids=ids)[0][0]
    finally:
        db.close()
    if done != len(stale):
        log.error("expected to expire %d row(s) but %d are EXPIRED; the table did not take the update",
                  len(stale), done)
        return 1
    log.info("marked %d row(s) EXPIRED; the bridge skip-list should now match IG", done)
    return 0


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="write the changes (default is a dry run)")
    ap.add_argument("--owner", default="", help="act as this web user (default: the configured owner)")
    a = ap.parse_args()
    return sweep(apply_changes=a.apply, owner=a.owner or None)


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(override=True)
    sys.exit(main())
