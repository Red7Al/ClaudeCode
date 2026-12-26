# ======================================================================================================================
# File:         hvf_web/order_bridge.py
# Author:       Alex Hind
# Created:      2026-06-30
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Database -> IG working-order bridge for the FULL scanned universe (user 2026-06-30, Application Focus - Orders A/B).
#
# Why it exists: the session monitors (run_session / run_us_monitor) only consider SESSION_INSTRUMENTS — a curated
# subset — so a web Pre-order (snapshot, 600-instrument universe) within 1.5% of entry was never routed to IG unless
# it happened to be in a session list. This bridge closes that gap: every ~2h it walks the snapshot's READY setups
# and hands each candidate to ig_shim.place_hvf_order_from_sig — the SAME guarded path the sessions use, which
# enforces the quality floor (WO_MIN_QUALITY > 50), the proximity band (WO_PROXIMITY_PCT 1.5% -> PENDING on IG,
# further -> WATCHING only), tight-stop skip, direction agreement, margin-aware sizing and circuit breakers.
#
# Every decision lands in the Supabase working_orders table (via ig_shim), which the web app's "Order ops" tab shows.
#
# Usage:  python -m hvf_web.order_bridge          (one pass)
#         started every BRIDGE_INTERVAL_H hours by hvf_web/server.py's background thread.
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.0.0   2026-06-30  Alex Hind   Initial build — snapshot pre-orders -> place_hvf_order_from_sig, 2h cadence.
# ======================================================================================================================

import hashlib
import json
import logging
import os
import re
import sys
import traceback
from datetime import datetime, timezone
from typing import Optional

from log_mask import DIAGNOSTIC_LABEL, diagnostic, hide, hide_in
import account_scope          # which working_orders rows belong to which trading account

log = logging.getLogger("order_bridge")

BRIDGE_INTERVAL_H = 2          # user 2026-06-30: "every couple of hours as live prices move"
BRIDGE_MAX_PER_RUN = 6         # safety: at most this many NEW IG placements per pass
# Owner 2026-10-31, choosing from a replay of every report trigger of the last 90 days on the verified price
# file: a report trigger is ordered only on its trigger day or the next trading day. Ordered at its original
# entry, the 89 triggers passing his limits averaged +1.29R on the trigger day, +0.14R one day late, and
# -0.23R to -0.51R at every delay of 2 to 10 days. Older triggers stay on the report, unordered. An ORDERING
# policy, so it lives here, not in the report's shared calculation (2026-10-31 code review).
BRIDGE_MAX_TRIGGER_AGE_TRADING_DAYS = 1
_SNAPSHOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshot.json")


def _candidates(login: str = None) -> list:
    """Snapshot records to hand to the order engine, each carrying `_sig` when it is a report trigger.

    TRIGGERED: the open triggers on the owner's Scanner Report, from the report's own calculation
    (server.report_order_sigs -> _report_pick; owner 2026-10-31: "never was more than one calculation
    needed"), no more than BRIDGE_MAX_TRIGGER_AGE_TRADING_DAYS old. Their levels and trigger-date measures go
    to the engine unchanged, with NO 1.5% pre-filter: each goes to IG at its own entry, as "Create an order"
    places it (a limit at entry once price is past it), so every report trigger inside the age rule leaves a
    working_orders row or a logged reason; an older one is listed in one warning line and never ordered by
    any path -- its ticker does not fall through to the READY setup (2026-10-31 code review). A TRIGGERED scan record the report hides
    is never ordered. Until 2026-10-31 this function judged the snapshot's current funnel on latest-bar
    values inside 1.5% of the twice-daily scan price, silently, and 40 of 66 report triggers got no order.

    READY (not yet triggered): the scan's own setup, quality over the floor and within 1.5% of entry."""
    # Supabase-first, exactly like hvf_web/server._load_snapshot (user 2026-08-15: "order bridge must
    # run"). Reading the local file directly only ever worked because this ran inside the laptop's Flask
    # process, which kept hvf_web/snapshot.json fresh. That file is gitignored and absent on a clean
    # runner, so a scheduled pass would have found zero candidates and reported success having done
    # nothing at all — the worst kind of silent failure on an order path. load_snapshot() verifies the
    # published object and still falls back to the local last-known-good copy on a configured machine.
    try:
        import scanner_snapshot_store
        _snap = scanner_snapshot_store.load_snapshot(_SNAPSHOT)
        records, snap_gen = _snap.get("records", []), _snap.get("generated_utc")
    except Exception as e:
        log.warning(f"bridge: Scanner snapshot store unavailable ({type(e).__name__}); trying the local file")
        try:
            with open(_SNAPSHOT, encoding="utf-8") as fh:
                _snap = json.load(fh)
            records, snap_gen = _snap.get("records", []), _snap.get("generated_utc")
        except Exception as e2:
            # Red, not green (2026-10-31 test review: an unreadable snapshot exited 0 having placed nothing).
            raise IdentityUnresolved("the Scanner snapshot is unreadable -- no pass without it", e2)
    if not records:
        raise IdentityUnresolved("the Scanner snapshot contains no records -- refusing to treat that as "
                                 "'nothing to do'")
    try:
        from config_store import cfg_num
        _minq = float(cfg_num("bridge_min_quality", 50))
    except Exception:
        _minq = 50
    report = report_error = None
    try:
        from hvf_web.server import report_order_sigs
        report = report_order_sigs(login, {"generated_utc": snap_gen, "records": records})
    except Exception as e:
        report_error = e
        log.warning(f"bridge: Scanner Report triggers unavailable ({type(e).__name__})")
    if report is None:
        # Fails closed and LOUD, as the duplicate guard does (2026-10-31 review): a green run that silently
        # ordered no trigger is how 40 of 66 went unordered. main() exits 1, so Cron Watch emails.
        raise IdentityUnresolved("the Scanner Report's trigger history cannot be read -- no pass without it", report_error)
    from hvf_web.server import _trading_days_since, _summary_section
    # Two checks, BOTH must pass (2026-10-31 test review): no more than BRIDGE_MAX_TRIGGER_AGE_TRADING_DAYS weekdays
    # since the trigger date, AND -- when the summary built with this snapshot has the instrument's newest bar with
    # a close -- no bar after the trigger bar (the exchange's own sessions). The bar check alone let a gap in the
    # bars (all European 10-30 bars were missing) keep a trigger orderable for days; now a gap can only tighten.
    last_bar = _summary_section("last_bar", {"generated_utc": snap_gen}) or {}
    out, aged, by_weekday = [], [], []
    for r in records:
        tk = r.get("ticker")
        if tk in report:
            sig = report[tk]
            trig, lb = sig.get("trig_date"), last_bar.get(tk)
            if not (isinstance(trig, str) and len(trig) == 10):
                # One bad row skips its own trigger, never the pass (2026-10-31 code review).
                log.warning(f"bridge: report trigger {hide(tk)} has an unreadable trigger date {trig!r} -- not ordered")
                continue
            try:
                age = _trading_days_since(trig)
            except (TypeError, ValueError):
                log.warning(f"bridge: report trigger {hide(tk)} has an unreadable trigger date {trig!r} -- not ordered")
                continue
            if lb is None:
                by_weekday.append(tk)
            if age > BRIDGE_MAX_TRIGGER_AGE_TRADING_DAYS:
                aged.append(f"{hide(tk)} {trig} ({age}d)")
                continue
            if lb is not None and lb > trig:      # the instrument has traded a session since its trigger bar
                aged.append(f"{hide(tk)} {trig} (bar {lb})")
                continue
            log.info(f"bridge: report trigger {hide(tk)} {sig['direction']} triggered {sig['trig_date']} "
                     f"-> order engine")
            out.append(dict(r, _sig=sig))
            continue
        if not r.get("has_signal") or r.get("status") != "READY":
            continue
        q, e, p = r.get("quality"), r.get("entry"), r.get("current_price")
        if not (isinstance(q, (int, float)) and q > _minq and e and p):
            continue
        if abs(e / p - 1) * 100 > 1.5:
            continue
        out.append(r)
    if by_weekday:
        log.warning(f"bridge: {len(by_weekday)} report trigger(s) judged by weekdays, no last-bar date in the "
                    f"summary: {', '.join(hide(t) for t in by_weekday)}")
    if aged:
        log.warning(f"bridge: {len(aged)} report trigger(s) past their trigger day and next trading day, not "
                    f"ordered (owner 2026-10-31): {', '.join(aged)}")
    out.sort(key=_candidate_order)
    return out


def _candidate_order(r: dict):
    """Report triggers before READY setups -- a trigger has at most one more trading day to be ordered, so a
    READY setup must never take its place under BRIDGE_MAX_PER_RUN (2026-10-31 test review) -- then nearest
    entry first; a record with no scan price goes last within its group, not first (it was sorted as entry/1)."""
    e, p = (r.get("_sig") or {}).get("hvf_h3_level") or r.get("entry") or 0, r.get("current_price")
    return (not r.get("_sig"), not p, abs(e / p - 1) if p else 0.0)


class IdentityUnresolved(RuntimeError):
    """A guard the pass depends on cannot be read -- the acting account's identity set is empty, or (since
    2026-10-31) the Scanner Report's trigger history -- so the pass must not place anything.

    Raised rather than returned, because every historical bug in this area came from an empty result being
    read as "nothing to avoid". A caller that must place orders has to handle this explicitly.

    str(exc) is safe for the public Actions log: the fixed message plus the TYPE of the underlying error, never its
    words (P-145). .diagnostic is those words, masked and cut (log_mask.diagnostic): for the account holder's email
    body only. .sqlstate is a database error's five-character code, or None.
    """

    def __init__(self, message: str, cause: BaseException = None):
        self.cause_type = type(cause).__name__ if cause is not None else None
        self.diagnostic = diagnostic(cause) if cause is not None else None
        fields = cause.args[0] if cause is not None and cause.args else None      # pg8000: a dict of error fields
        code = str(fields.get("C")) if isinstance(fields, dict) else ""
        self.sqlstate = code if re.fullmatch(r"[0-9A-Z]{5}", code) else None
        super().__init__(f"{message} [{self.cause_type}]" if self.cause_type else message)


class SnapshotNotFetched(IdentityUnresolved):
    """P-348: the workflow could not fetch the snapshot, so there is no candidate list. str() is the fetch script's
    fixed cause text (safe for the public log)."""


# (words of the IdentityUnresolved message, cause class for the email, the guard that failed -- for the log)
_ABORT_CLASSES = (("IG working orders", "IG unreadable", "working orders"),
                  ("IG open positions", "IG unreadable", "positions"),
                  ("trigger lookup", "database unreadable", "order history"),
                  ("working_orders lookup", "database unreadable", "working orders"),
                  ("contains no records", "snapshot empty", "candidates"),
                  ("snapshot", "snapshot unreadable", "candidates"),
                  ("Scanner Report", "report unreadable", "report"),
                  ("trading profile", "no trading profile", "trading profile"))


def _abort_class(message: str) -> tuple:
    return next(((cls, guard) for needle, cls, guard in _ABORT_CLASSES if needle in message),
                ("unclassified", "unknown"))


def _abort(exc: Exception, cands: list, profile: dict) -> str:
    """P-288: the pass stopped before ordering. Log the failed guard and email the account holder the order details of
    each Scanner Report trigger (P-144 "A"; READY setups are only counted). Returns the label for summary["aborted"],
    which is all the public log gets: no error words, no ticker. The error's masked words go in the email body only
    (P-145 "B"), and only when the holder's own address resolved. Bucket bridge_abort_emails, cap 3 a day (P-143 "C").
    A failed email never changes the pass's outcome: it stays aborted, exit 1.
    A SnapshotNotFetched (P-348) has no candidates to know of; its subject carries the pass time, so the daily
    dedupe does not drop a second lost pass (the bucket cap still applies)."""
    unfetched = isinstance(exc, SnapshotNotFetched)
    if unfetched:
        cls, guard = "snapshot not fetched", "candidates"
    elif isinstance(exc, IdentityUnresolved):
        cls, guard = _abort_class(str(exc))
        if exc.cause_type == "IGLoginBlocked":
            cls = "IG logins paused"
    else:       # not a refusal of a guard's own: it stops the pass the same way, and says where it was raised
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        log.error(f"bridge: unexpected {type(exc).__name__} at {os.path.basename(frame.filename)}:{frame.lineno}")
        cls, guard = "unexpected error", "duplicate" if cands else "candidates"
        exc = IdentityUnresolved("the pass stopped on an unexpected error", exc)
    kind = exc.cause_type or type(exc).__name__
    detail = str(exc) if unfetched else kind
    label = f"{guard} guard: {cls} ({detail}{f', SQLSTATE {exc.sqlstate}' if exc.sqlstate else ''})"
    log.error(f"bridge: ABORTED before placing any order - {label}")
    trig = []
    try:
        from ig_shim import _profile_recipients
        from notify import _email_alert, format_order_details
        recipients = _profile_recipients(profile)
        trig = [r["_sig"] | {"ticker": r["ticker"]} for r in cands if (r.get("_sig") or {}).get("trig_date")]
        subject = f"Order Bridge pass ABORTED -- no order placed ({cls})"
        body = f"Cause: {label}\n\nNo order was placed this pass. "
        if unfetched:
            subject += f", pass of {datetime.now(timezone.utc):%H:%M} UTC"
            body += ("The candidates are unknown, so no order list is available. Open the Scanner Report, and check "
                     "IG's working orders and positions before placing anything.\n")
        elif trig:
            tickers = sorted(s["ticker"] for s in trig)
            subject += f": {len(trig)} report trigger(s) -- " + ", ".join(tickers[:3])
            subject += f" +{len(tickers) - 3} more" if len(tickers) > 3 else ""
            # The daily dedupe is on the subject: the hash keeps a changed set from being dropped as a repeat.
            of_set = "\n".join(sorted(f"{s['ticker']}|{s.get('direction')}" for s in trig))
            tag = f" [{hashlib.sha1(of_set.encode('utf-8')).hexdigest()[:8]}]"
            subject = subject[:200 - len(tag)] + tag
            body += (f"None of the {len(trig)} report trigger(s) below was sent to IG this pass. Before placing one, check IG's "
                     f"working orders and positions for that instrument: an earlier pass may already have placed it. "
                     f"Markets Admin was not checked. No IG epic was looked up: find each on IG by name.\n\n")
            body += "\n\n".join(format_order_details(
                {"ticker": s["ticker"], "direction": s.get("direction"), "otype": "STOP/LIMIT",
                 "entry": s.get("hvf_h3_level"), "stop": s.get("hvf_stop_level"), "limit": s.get("hvf_target"),
                 "target": s.get("hvf_target"), "ig_units": False}) for s in trig) + "\n"
        elif cands:
            body += "No Scanner Report trigger was among the candidates; check IG before placing anything.\n"
        else:
            body += "No candidate list could be built; open the Scanner Report and check IG before placing anything.\n"
        if exc.diagnostic:
            body += (f"\n{DIAGNOSTIC_LABEL}: {exc.diagnostic}\n" if recipients else
                     "\nThe error's own words are left out: the account holder's email address could not be confirmed, "
                     "so this email went to the general list.\n")
        if len(cands) > len(trig):
            body += (f"\n{len(cands) - len(trig)} READY setup(s) not listed: not Scanner Report triggers; your limits "
                     f"and Markets Admin were not checked\n")
        if not _email_alert(subject, body, bucket="bridge_abort_emails", cap=3, reserved=True,
                            kind="order_not_placed", recipients=recipients):
            log.error(f"bridge: the ABORTED-pass email was not sent -- {len(trig)} report trigger(s) unordered")
    except Exception as e:
        log.error(f"bridge: the ABORTED-pass email failed ({type(e).__name__}) -- {len(trig)} report trigger(s) "
                  f"unordered; cause was: {label}")
    return label


def _note_source(sources: Optional[dict], found: set, label: str) -> None:
    """Record, for a caller that asked (remove_instruments), WHICH guard half named each ticker."""
    if sources is not None:
        for t in found:
            sources.setdefault(t, []).append(label)


def _flag_unnamed(what: str, items: list, epic_of, name_of, epic2tk: dict) -> None:
    """IG listed `items` (positions or working orders) and epic_lookup named some of them. One it cannot name is held
    by the account but its instrument is not skipped, so the duplicate guard cannot see it (P-175 item C). The pass
    goes on: the log carries counts only (public Actions log, P-78); the epics and IG's instrument names go in the
    email detail, under the existing daily alert cap."""
    unnamed = [x for x in items if not (epic_of(x) and str(epic_of(x)) in epic2tk)]
    if not unnamed:
        return
    log.warning(f"bridge: IG listed {len(items)} {what}(s), {len(items) - len(unnamed)} named through epic_lookup; "
                f"{len(unnamed)} not named (details emailed)")
    try:
        from notify import alert_system_error
        alert_system_error("WEB_BRIDGE", "Duplicate guard",
                           f"{len(unnamed)} of {len(items)} IG {what}(s) not named through epic_lookup",
                           f"IG holds these {what}(s) that epic_lookup cannot name, so the bridge cannot skip their "
                           "instrument:\n" + "\n".join(f"epic={epic_of(x)!r} name={name_of(x)!r}" for x in unnamed),
                           reserved=True)
    except Exception as e:
        log.warning(f"bridge: unnamed-{what} email failed ({type(e).__name__}: {e})")


def _already_working(owner: str = None, sources: Optional[dict] = None) -> set:
    """Tickers we must not place another order on: a live working order, OR an open position.

    Every half fails CLOSED (the open-position half too since 2026-12-17: it failed open, so a second order could be
    placed on a position already held): any unreadable source raises IdentityUnresolved, naming the cause.
    sources, when a dict, is filled {ticker: [which half named it]}; the return value is unchanged.

    THE POSITION HALF WAS MISSING UNTIL 2026-09-04, and was being covered by accident. This read only
    working_orders in PENDING/WATCHING. Nothing had reconciled that table since the session monitors were
    switched off, so filled orders sat there as PENDING for ever -- and those stale rows were what kept
    the bridge off instruments the account already held. Clearing 89 phantom rows (run_working_order_sweep)
    removed 12 rows covering live holdings and exposed the gap: measured that day, none of the 14 open
    positions appeared on this list.

    An open position is a stronger reason not to re-order than a pending order is. Reading IG directly
    rather than trusting our own table, because it was precisely our table being wrong that hid this.
    """
    skip = set()
    ids = account_scope.row_identities(owner)
    # NO TRADING PROFILE, NO TRADING (2026-09-13).
    #
    # The test is the PROFILE binding, not the identity set. identities() always includes the login NAME,
    # so it is never empty for a known login -- checking `if not ids` would never fire. But working_orders
    # carries TWO namespaces, and the account's broker-placed rows (measured 2026-09-12: 263 of 482) are
    # keyed on the profile UUID. Lose the binding and those rows become invisible to this guard while the
    # set still looks populated, and the bridge places a SECOND live order on an instrument already held.
    #
    # Seeing too FEW rows is the dangerous direction here -- the opposite of the money reads, where an
    # empty set safely shows nothing. A bridge that places real orders acts for a trading profile; with no
    # profile resolved it has no business placing at all, so refusing is right on both counts.
    if not account_scope.row_profile_ids(owner):
        raise IdentityUnresolved(
            f"no trading profile bound for owner={owner!r}; refusing to place. The duplicate guard cannot "
            f"see this account's broker-keyed rows without it, so it cannot prove the account is clear")
    try:
        from db_pool import get_db
        db = get_db()
        try:
            # SCOPED TO THE ACCOUNT THIS BRIDGE PLACES FOR (2026-09-12). It was unscoped, and
            # working_orders is multi-tenant: ig_shim.session_for gives every login its own IG session.
            # Measured -- user 'Rich' held four PENDING rows (DGE.L, SPX.L, ^AXJO, WTB.L) with good_till
            # 2026-07-06/07 that were never expired, and this guard skipped those four tickers for the
            # owner from July until 2026-09-11. Another user's order is not a reason not to place ours.
            rows = db.run("select distinct ticker from working_orders "
                          "where status in ('PENDING','WATCHING') and user_id = any(:ids)",
                          ids=account_scope.row_identities(owner))
            if rows is None:   # P-175 (D): no result set is not "no rows"
                # Plain RuntimeError: the except below wraps it in IdentityUnresolved, so the wording is not doubled.
                raise RuntimeError("working_orders read returned no result set")
            from_table = {r[0] for r in (rows or [])}
            _note_source(sources, from_table, "working_orders row (PENDING/WATCHING)")
            skip |= from_table
        finally:
            db.close()
    except Exception as e:
        # NO LONGER FAILS OPEN (2026-09-13). This used to log and continue with an empty skip set, which is
        # the same hazard as an empty identity set above: the bridge places on an instrument the account
        # already has a working order for. Not placing is the safe failure for a duplicate guard; the pass
        # is skipped and the next one picks the setups up.
        raise IdentityUnresolved("working_orders lookup failed; refusing to place this pass", e)
    # IG's own working orders (owner 2026-11-14: never send an order again without checking it is not already there).
    # Our table misses an order IG accepted but whose row was never written (IG 5xx after accepting, no deal
    # reference, a failed insert), and the next pass would place it a second time. Fails CLOSED, like the table half:
    # when IG cannot be read, "no working order" is not proven.
    try:
        import ig_shim
        wos = ig_shim.get_working_orders() or []
        w_epic2tk = ig_shim.tickers_for_epics(((w.get("workingOrderData") or {}).get("epic") for w in wos),
                                              every=True)
        _flag_unnamed("working order", wos, lambda w: (w.get("workingOrderData") or {}).get("epic"),
                      lambda w: (w.get("marketData") or {}).get("instrumentName"), w_epic2tk)
        at_ig = set().union(*w_epic2tk.values())
        if at_ig:
            log.info(f"bridge: skipping {len(at_ig)} instrument(s) IG already holds a working order for")
        _note_source(sources, at_ig, "IG working order")
        skip |= at_ig
    except Exception as e:
        raise IdentityUnresolved("IG working orders could not be read; refusing to place this pass -- IG may already "
                                 "hold an order our table does not show", e)
    # Open positions, resolved to tickers through the same epic_lookup the account screens use.
    try:
        import ig_shim
        raw = ig_shim.get_open_positions() or []
        epic2tk = ig_shim.tickers_for_epics(((p.get("market") or {}).get("epic") for p in raw), every=True)
        _flag_unnamed("open position", raw, lambda p: (p.get("market") or {}).get("epic"),
                      lambda p: (p.get("market") or {}).get("instrumentName"), epic2tk)
        held = set().union(*epic2tk.values())
        if held:
            log.info(f"bridge: skipping {len(held)} instrument(s) already held as open positions")
        _note_source(sources, held, "IG open position")
        skip |= held
    except Exception as e:
        # Owner 2026-11-14: check working orders AND positions before placing; not provably absent, do not place.
        raise IdentityUnresolved("IG open positions could not be read; refusing to place this pass -- the account "
                                 "may already hold a position", e)
    return skip


def _ordered_triggers(sigs: list, owner: str = None) -> set:
    """Tickers whose report trigger this account has ALREADY ordered: a working_orders row for the same ticker
    and direction placed -- or filled -- on or after the trigger date, in ANY status. A trigger is ordered once. Without this,
    the bridge would re-place a trigger every pass for its 90 days on the report after its order was stopped
    out, expired or deleted -- _already_working sees only PENDING/WATCHING orders and open positions.
    placed_at is set on every row (516 of 516, default now(), measured 2026-10-31). Fails closed, as
    _already_working does: an unreadable guard aborts the pass rather than risk a second order.
    A pre-order placed before the trigger that FILLED on or after it is that trigger's order (2026-10-31 code
    review): judged on placed_at alone, the trigger would be placed again once that trade had closed."""
    if not sigs:
        return set()
    try:
        from db_pool import get_db
        db = get_db()
        try:
            rows = db.run("select ticker, direction, placed_at, filled_at from working_orders "
                          "where ticker = any(:tks) and user_id = any(:ids)",
                          tks=sorted({s["ticker"] for s in sigs}), ids=account_scope.row_identities(owner))
        finally:
            db.close()
    except Exception as e:
        raise IdentityUnresolved("working_orders trigger lookup failed; refusing to place this pass", e)
    done = set()
    for s in sigs:
        for tk, direction, placed, filled in rows or []:
            if tk == s["ticker"] and direction == s["direction"] and (
                    str(placed)[:10] >= s["trig_date"] or (filled is not None and str(filled)[:10] >= s["trig_date"])):
                log.info(f"bridge: report trigger {hide(tk)} {s['trig_date']} already ordered (placed {str(placed)[:16]}, "
                         f"filled {str(filled)[:16] if filled is not None else '-'}) -- a trigger is ordered once")
                done.add(tk)
                break
    return done


def _alert_unaccounted(unordered: dict, sigs: dict) -> list:
    """P-04 check 1 (owner 2026-11-11): every report trigger in the ordering window ends a pass ordered, skipped
    WITH a recorded reason (a missed_trade_log row today), or too old. A trigger left with none of those -- it
    raised, was deferred by the per-run cap, or the engine returned nothing without recording why -- is emailed
    (capped system alert), so the owner need not spot it. Returns the unaccounted tickers."""
    try:
        from db_pool import get_db
        db = get_db()
        try:
            rows = db.run("select distinct ticker from missed_trade_log where trade_date = current_date "
                          "and ticker = any(:t)", t=sorted(unordered))
        finally:
            db.close()
        recorded = {r[0] for r in rows or []}
    except Exception as e:
        log.warning(f"bridge: missed_trade_log unreadable ({e}); treating every unordered trigger as unaccounted")
        recorded = set()
    bad = sorted(t for t in unordered if t not in recorded)
    if bad:
        lines = [f"{t} {sigs[t].get('direction')} triggered {sigs[t].get('trig_date')}: {unordered[t]}" for t in bad]
        log.error(f"bridge: {len(bad)} report trigger(s) with no order and no recorded reason "
                  f"(listed in the alert email)")
        try:
            from notify import alert_system_error
            alert_system_error("WEB_BRIDGE", "Order Bridge", f"{len(bad)} report trigger(s) unaccounted for",
                               "In the ordering window, no order and no recorded reason:\n" + "\n".join(lines),
                               reserved=True)
        except Exception as e:
            log.warning(f"bridge: unaccounted-trigger email failed: {e}")
    return bad


def run_bridge() -> dict:
    """One bridge pass. Returns a summary dict {candidates, attempted, placed}."""
    from run_session import get_user_profile
    import trading_limits
    profile = get_user_profile()
    try:
        cands = _candidates(trading_limits.login_for_profile(profile))
    except Exception as exc:
        return {"candidates": 0, "attempted": 0, "placed": 0, "let_winners_run": None,
                "aborted": _abort(exc, [], profile)}
    summary = {"candidates": len(cands), "attempted": 0, "placed": 0, "let_winners_run": None}
    if not cands:
        log.info("bridge: no report triggers and no READY setups within 1.5% - nothing to do.")
        # Stop management is independent of whether this pass found a new candidate.  The function is
        # currently safety-disabled in ig_shim, so this is a no-op until the full per-user live path is
        # explicitly enabled after end-to-end verification.
        try:
            from ig_shim import run_let_winners_run
            summary["let_winners_run"] = run_let_winners_run()
        except Exception as exc:
            log.warning(f"bridge: let-winners-run pass failed safely: {exc}")
        return summary
    try:
        skip = _already_working() | _ordered_triggers([r["_sig"] for r in cands if r.get("_sig")])
    except Exception as exc:
        # The duplicate guard could not be built, so we cannot prove this account is not already working
        # these instruments. Placing anyway risks a second live order. Abort the pass and say so loudly.
        summary["aborted"] = _abort(exc, cands, profile)
        return summary

    from ig_shim import place_hvf_order_from_sig

    # Real above_vwap/atr_expanding (user 2026-08-11, data-completeness audit): each record's OWN fields
    # from hvf_web/build_snapshot.py are ALWAYS None — get_hvf_signal_mtf() never computes them. server.py's
    # api_records() avoids this by recomputing live from volume_score.py; this bridge (which runs in the
    # same Flask process — see the module docstring) reuses that exact source so "Require above VWAP" /
    # "Require ATR expanding" actually gate the 2h automated sweep, not just the session monitors.
    try:
        from hvf_web.server import _live_vwap_atr, _load_snapshot
        vwap_atr = _live_vwap_atr(_load_snapshot())
    except Exception as e:
        log.warning(f"bridge: live VWAP/ATR lookup unavailable, falling back to snapshot fields (likely "
                    f"None — see hvf_web/server.py _live_vwap_atr docstring): {e}")
        vwap_atr = {}

    unordered = {}      # report trigger -> why this pass left it without an order (P-04 check 1)
    for r in cands:
        if summary["placed"] >= BRIDGE_MAX_PER_RUN:
            log.info(f"bridge: per-run cap ({BRIDGE_MAX_PER_RUN}) reached - remaining candidates wait for the next pass.")
            for rest in cands[cands.index(r):]:
                if rest.get("_sig") and rest["ticker"] not in skip:
                    unordered[rest["ticker"]] = f"deferred by the per-run cap ({BRIDGE_MAX_PER_RUN})"
            break
        tk = r["ticker"]
        if tk in skip:
            continue
        card = r.get("_card") or {}
        sig = dict(r["_sig"]) if r.get("_sig") else {
            "ticker": tk,
            "direction": "BUY" if r.get("direction") == "BULL" else "SELL",
            "hvf_type": card.get("hvf_type") or ("BULLISH" if r.get("direction") == "BULL" else "BEARISH"),
            "hvf_signal": r.get("status"),
            "hvf_h3_level": r.get("entry"), "hvf_stop_level": r.get("stop"), "hvf_target": r.get("target"),
            "hvf_quality": r.get("quality"), "hvf_risk_reward": r.get("rr"),
            "hvf_timeframe": r.get("timeframe"),
            "index": r.get("market"), "location": r.get("location"),   # for the Config trade filters
            # For the owner's personal trading-limit floors (user 2026-08-11) — real values from
            # _live_vwap_atr above, NOT the snapshot record's own (always-None) fields.
            "above_vwap": vwap_atr.get(tk, (None, None))[0],
            "atr_expanding": vwap_atr.get(tk, (None, None))[1],
        }
        summary["attempted"] += 1
        try:
            from ig_shim import order_skip_reason
            order_skip_reason(tk)   # forget an earlier trigger's refusal on this thread (mirrors server.py's place route)
            # A report trigger goes to IG now, as "Create an order" places it from the same row: a far one
            # deferred as WATCHING would never be promoted (reconcile_fills.py header) and would block the
            # ticker from every later pass.
            wo = place_hvf_order_from_sig(sig, profile, "WEB_BRIDGE", 1.0,
                                          watch=False if r.get("_sig") else None)
            if wo:
                summary["placed"] += 1
                log.info(f"bridge: {hide(tk)} -> working order ({wo.get('status', 'ok')})")
            elif r.get("_sig"):
                unordered[tk] = order_skip_reason(tk) or "no order placed"
        except Exception as e:
            log.warning(f"bridge: {hide(tk)} failed: {hide_in(e, tk)}")
            if r.get("_sig"):
                unordered[tk] = f"raised: {e}"
    if unordered:
        _alert_unaccounted(unordered, {r["ticker"]: r["_sig"] for r in cands if r.get("_sig")})

    try:
        from ig_shim import run_let_winners_run
        summary["let_winners_run"] = run_let_winners_run()
    except Exception as exc:
        log.warning(f"bridge: let-winners-run pass failed safely: {exc}")
    log.info(f"bridge pass done: {summary}")
    return summary


def fetch_failed() -> int:
    """P-348, the workflow's failure step: the snapshot was not fetched. Email the account holder through the one
    aborted-pass email. Reads FETCH_CAUSE (fetch_ionos_evening.sh's fixed text) and FETCH_RC. No IG, no order."""
    cause = os.environ.get("FETCH_CAUSE") or (f"the fetch step failed (exit {os.environ.get('FETCH_RC') or '?'}) "
                                              f"without recording a cause; see the run log")
    profile = None
    try:
        from run_session import get_user_profile
        profile = get_user_profile()
    except Exception as e:
        log.warning(f"bridge: trading profile unreadable ({type(e).__name__}) -- the email goes to the general list")
    _abort(SnapshotNotFetched(cause), [], profile)
    return 0


def main(argv: Optional[list] = None) -> int:
    """The workflow's entry. An ABORTED pass exits 1 so the run shows red and Cron Watch emails: 2026-10-26 the
    06:00 and 08:00 passes aborted (no database login) and the runs reported success, so nobody was told."""
    if "--fetch-failed" in (argv or []):
        return fetch_failed()
    summary = run_bridge()
    return 1 if summary.get("aborted") else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    raise SystemExit(main(sys.argv[1:]))
