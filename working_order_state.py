#!/usr/bin/env python3
# ======================================================================================================================
# File:         working_order_state.py
# Created:      2026-09-11
#
# THE ONE PLACE that decides what a working_orders row actually is. Nothing else may infer it.
#
# WHY. "Absent from IG's working-order book" has three different causes, and three pieces of code were each deciding
# for themselves which one it was:
#   * it FILLED and became a position;
#   * it is WATCHING, so no IG order was ever placed (the row carries a synthetic WATCH-... id);
#   * it is genuinely dead.
# run_working_order_sweep read absence as dead, full stop. On 2026-09-04 it expired 85 rows: 12 were fills, recovered
# by hand ("the sweep could not tell a fill from an expiry"), and 19 were live WATCHING rows still inside good-till.
# reconcile_fills then added a fourth opinion. One column, four interpretations.
#
# So absence is interpreted here and nowhere else. The states are what is TRUE of the row, not what to write in the
# status column -- the caller chooses its own label, because the sweep and the reconciler want different words for the
# same fact.
#
# IT FAILS SAFE. Anything that cannot be determined is LIVE or UNKNOWN, which every caller treats as leave alone.
# DEAD requires positive evidence, never merely an unanswered question: IG's activity history showing the order
# deleted, or (for a row that never reached IG) its good-till passing. Until 2026-12-06 "gone from IG and no open
# position" was DEAD, and a fill that had already closed was written EXPIRED (P-66: 35 rows).
#
# WHAT IG'S HISTORY SAYS (measured 2026-12-06 on 1,344 activity records): a fill keeps the working order's dealId
# (action POSITION_OPENED); a delete or expiry is WORKING_ORDER_DELETED; a close names the position in
# actions[].affectedDealId and carries the price in details.level; `date` is UTC. Only status ACCEPTED happened.
# ======================================================================================================================

WATCHING = "WATCHING"   # no IG order exists yet, by design -- absence proves nothing
LIVE     = "LIVE"       # IG is holding it, or we cannot tell: leave it alone
FILLED   = "FILLED"     # gone from IG and an open position matches it
DEAD     = "DEAD"       # positive evidence it cannot come back: IG's history says deleted, or it ran out of time unplaced
UNKNOWN  = "UNKNOWN"    # gone from IG, no position matches it and no history explains it: leave it and say so

SIZE_ABS_TOLERANCE = 0.011      # smallest dealable increments; a fill may differ slightly from the request
SIZE_PCT_TOLERANCE = 0.05


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _size_matches(a, b):
    x, y = _num(a), _num(b)
    return x is not None and y is not None and abs(y - x) <= max(SIZE_ABS_TOLERANCE, abs(x) * SIZE_PCT_TOLERANCE)


def _day(v):
    """'YYYY-MM-DD' from a date, datetime or string; None if there isn't one.

    Normalised HERE rather than in each caller: the sweep reads placed_at::date (a date) and IG returns an ISO
    string, and comparing those two raises TypeError. A caller that has to remember a conversion will eventually
    forget, and this function exists precisely so nobody has to remember anything.
    """
    if v is None or v == "":
        return None
    return (v.isoformat() if hasattr(v, "isoformat") else str(v))[:10]


def _action_types(act):
    return [str(a.get("actionType") or "").upper() for a in ((act.get("details") or {}).get("actions") or [])]


def is_close(action_type):
    return action_type.startswith("POSITION") and "CLOSED" in action_type


def close_reason(act):
    """STOP_HIT | TARGET_HIT | SYSTEM | MANUAL for one IG close activity. The one mapping."""
    for t in _action_types(act):
        if "STOP" in t:
            return "STOP_HIT"
        if "LIMIT" in t or "PROFIT" in t:
            return "TARGET_HIT"
    return "SYSTEM" if str(act.get("channel") or "").upper() in ("SYSTEM", "DEALER") else "MANUAL"


def history_from_activity(activities):
    """IG /history/activity (v3, detailed) as {"fills": {order id: {...}}, "deleted": {order id: date},
    "closes": [{...}]}. Rejected records are ignored: nothing happened."""
    out = {"fills": {}, "deleted": {}, "closes": []}
    for act in activities or []:
        if str(act.get("status") or "").upper() != "ACCEPTED":
            continue
        det = act.get("details") or {}
        for a in det.get("actions") or []:
            kind, ident = str(a.get("actionType") or "").upper(), str(a.get("affectedDealId") or "")
            if not ident:
                continue
            rec = {"date": str(act.get("date") or ""), "epic": str(act.get("epic") or ""),
                   "direction": det.get("direction"), "size": det.get("size"), "level": det.get("level"),
                   "stop": det.get("stopLevel"), "limit": det.get("limitLevel"),
                   "name": det.get("marketName")}
            if kind == "POSITION_OPENED":
                out["fills"][ident] = {**rec, "deal_id": ident, "created": rec["date"]}
            elif kind == "WORKING_ORDER_DELETED":
                out["deleted"][ident] = rec["date"]
            elif is_close(kind):
                out["closes"].append({**rec, "position_id": ident, "close_id": str(act.get("dealId") or ""),
                                      "reason": close_reason(act)})
    return out


def classify(rows, ig_order_ids, positions, now=None, claimed=(), history=None):
    """[(state, evidence_or_None)] -- ONE ENTRY PER ROW, in the order given. For FILLED the evidence is the
    position ({deal_id, created, ...}); for a DEAD row IG's history deleted, {"deleted_at": date}.

    `rows`      [{deal_id, status, epic, direction, size, placed_at, good_till}]
    `positions` [{deal_id, epic, direction, size, created}] -- IG's open positions
    `claimed`   position deal ids already recorded as some other row's fill
    `history`   history_from_activity(...), or None when IG's history was not read -- then nothing gone from IG
                can be DEAD, only UNKNOWN

    A LIST, NOT A DICT KEYED BY deal_id. deal_id is nullable -- measured 2026-09-11, four live rows carried
    NULL (^AXJO, DGE.L, SPX.L, WTB.L) -- so a dict collapsed all of them onto one key and they overwrote each
    other. They happened to share a verdict, so the answer was right by luck. Returning a list aligned to the
    input makes the collision impossible rather than unlikely.

    Matching is unambiguous or it does not happen: exactly one candidate position for exactly one candidate row,
    same epic and direction, size within tolerance, and the position opened no earlier than the order was placed.
    A position two rows could claim is given to neither -- a wrong attribution feeds the wrong setup's R:R into a
    decision that closes a real position, and leaving it alone costs nothing.
    """
    import datetime as _dt
    now = now or _dt.datetime.now(_dt.timezone.utc)
    claimed = {str(c) for c in (claimed or []) if c}
    out, cands = {}, {}

    def expired(row):
        gt = row.get("good_till")
        return bool(gt and gt < now)

    # Rows are identified by POSITION in the input, never by deal_id -- see the docstring.
    out = [None] * len(rows)
    open_rows = []                                  # (index, row) still needing a match
    for i, r in enumerate(rows):
        did = str(r.get("deal_id") or "")
        if str(r.get("status") or "") == WATCHING or did.startswith("WATCH-"):
            # Never expected at IG. It can only die of old age.
            out[i] = (DEAD if expired(r) else WATCHING, None)
        elif not did or did.startswith("PAPER-"):
            # Nothing to ask IG about: no id, or a paper order IG never saw.
            out[i] = (DEAD if expired(r) else LIVE, None)
        elif did in ig_order_ids:
            out[i] = (LIVE, None)
        elif history and did in history["fills"]:
            out[i] = (FILLED, history["fills"][did])
        elif history and did in history["deleted"]:
            out[i] = (DEAD, {"deleted_at": history["deleted"][did]})
        else:
            open_rows.append((i, r))

    # Pass 2 -- gone from IG: filled, or dead. Candidates both ways before anything is decided.
    for i, r in open_rows:
        ok = []
        for p in positions:
            if str(p.get("deal_id") or "") in claimed:
                continue
            if str(p.get("epic") or "") != str(r.get("epic") or ""):
                continue
            if str(p.get("direction") or "") != str(r.get("direction") or ""):
                continue
            if not _size_matches(r.get("size"), p.get("size")):
                continue
            placed, created = _day(r.get("placed_at")), _day(p.get("created"))
            if placed and created and created < placed:
                continue        # a position older than the order cannot be its fill

            ok.append(p)
        cands[i] = ok

    wanted = {}
    for i, ok in cands.items():
        for p in ok:
            wanted.setdefault(str(p.get("deal_id")), []).append(i)

    for i, r in open_rows:
        ok = cands.get(i) or []
        if len(ok) == 1 and len(wanted.get(str(ok[0].get("deal_id")), [])) == 1:
            out[i] = (FILLED, ok[0])
        elif ok:
            out[i] = (LIVE, None)        # ambiguous: refuse to guess, leave it alone
        else:
            out[i] = (UNKNOWN, None)
    return out
