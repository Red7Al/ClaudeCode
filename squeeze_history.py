# ======================================================================================================================
# File:         squeeze_history.py
# Author:       Alex Hind
# Created:      2026-07-17
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# The SQUEEZE HISTORY store + the 15-month engine replay (user 2026-07-17, P-09 / P-21a): "move through 15 months of
# price history for each instrument and add all the squeeze to the squeeze history", and "for all instruments find all
# the funnels (along with entry, stop and target price) over the last 15 months".
#
# hvf_triggers only holds what a LIVE scan happened to witness, so it starts on 2026-06-30 and misses every funnel that
# formed before the recorder existed — or while an instrument was outside the universe. This replays the engine over
# price_history to reconstruct them, giving P-21b a population big enough to draw conclusions from.
#
# HOW THE REPLAY STAYS HONEST
#   * Trend is recomputed AS OF each step via price_action._trend_from_weekly over a weekly frame built from bars up to
#     that date. get_trend_structure() fetches its own data and only ever knows "now"; using it would score every
#     historical bar with today's trend and fabricate a plausible-looking history. That split is why P-09 was blocked.
#   * Only bars up to the step date are passed to the engine. No lookahead.
#   * The step is WEEKLY (every 5 trading bars): a funnel persists for weeks, so weekly discovery finds the same
#     instances at ~1/5 the cost (~55 min vs 4.6 h for the universe). It only affects first_seen (±4 days) — NOT the
#     trigger date or the outcome, which are derived exactly from price afterwards.
#   * Funnel identity is (ticker, timeframe, h3_date, l3_date) — the SAME key hvf_recorder uses, so a replayed funnel
#     and a live-recorded one are the same row, and re-running is a no-op.
#
# Usage:
#   python squeeze_history.py --months 15                 # whole universe
#   python squeeze_history.py --months 15 --tickers HWDN.L,BARC.L
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.0.0   2026-07-17  Alex Hind   Initial build — squeeze_history table + 15-month weekly-step engine replay.
# ======================================================================================================================

import argparse
import datetime as dt
import logging
from collections import Counter, defaultdict

from log_mask import hide

log = logging.getLogger("squeeze_history")

_DDL = [
    """create table if not exists squeeze_history (
        id             bigserial primary key,
        ticker         text not null,
        market         text,
        timeframe      text,
        hvf_type       text,
        h1_level double precision, h2_level double precision, h3_level double precision,
        l1_level double precision, l2_level double precision, l3_level double precision,
        h1_date date, h2_date date, h3_date date, l1_date date, l2_date date, l3_date date,
        entry_level    double precision,
        stop_level     double precision,
        target_level   double precision,
        quality        double precision,
        risk_reward    double precision,
        long_trend     text,
        first_seen     date,      -- first replay step at which this funnel existed
        last_seen      date,      -- last replay step at which it was still the current funnel
        first_signal   text,      -- DEVELOPING / READY / TRIGGERED when first seen
        ready_date     date,      -- first step seen READY
        triggered_date date,      -- DERIVED from price (first close beyond entry after the pivots), not a step
        outcome        text,      -- TARGET / STOPPED / OPEN / NEVER_TRIGGERED
        outcome_date   date,
        return_pct     double precision,
        rvol           double precision,
        source         text default 'replay',
        refreshed_at   timestamptz not null default now(),
        recorded_at    timestamptz not null default now()
    )""",
    "alter table squeeze_history add column if not exists refreshed_at timestamptz not null default now()",
    # Same funnel-instance identity as hvf_triggers, so replay and live recording agree on what "one funnel" is.
    """create unique index if not exists uq_squeeze_history_instance
       on squeeze_history (ticker, coalesce(timeframe,''), coalesce(h3_date,'1900-01-01'),
                           coalesce(l3_date,'1900-01-01'))""",
    "create index if not exists idx_squeeze_history_ticker on squeeze_history (ticker, triggered_date desc)",
    "create index if not exists idx_squeeze_history_outcome on squeeze_history (outcome)",
]

RVOL_BARS = 20          # mirrors hvf_web/server.py::RVOL_BARS
STEP_BARS = 5           # weekly step


def ensure_schema(db):
    for stmt in _DDL:
        db.run(stmt)


def _f(v):
    try:
        return float(v) if v is not None else None
    except Exception:
        return None


def _d(v):
    return str(v)[:10] if v else None


def _weekly(daily):
    return daily.resample("W").agg({"Open": "first", "High": "max", "Low": "min",
                                    "Close": "last", "Volume": "sum"}).dropna()


def _exit_outcome(bull, entry, stop, target, bars):
    """(outcome, outcome_date, return_pct) walking bars from the trigger. Stop wins a same-bar tie —
    the worst case, and the same convention the Performance report uses."""
    for bd, hi, lo, _cl, _v in bars:
        if hi is None or lo is None:
            continue
        hit_stop = (lo <= stop) if bull else (hi >= stop)
        hit_tgt = (hi >= target) if bull else (lo <= target)
        if hit_stop:
            return "STOPPED", bd, ((stop - entry) / entry * 100 if bull else (entry - stop) / entry * 100)
        if hit_tgt:
            return "TARGET", bd, ((target - entry) / entry * 100 if bull else (entry - target) / entry * 100)
    last = next((c for (_b, _h, _l, c, _v) in reversed(bars) if c is not None), None)
    if last is None:
        return "OPEN", None, None
    return "OPEN", None, ((last - entry) / entry * 100 if bull else (entry - last) / entry * 100)


def _trigger_date(bull, entry, ready, bars):
    """First bar on/after the funnel's last pivot whose CLOSE breaks the entry — hvf_clean's own trigger
    rule. None = the funnel never triggered inside the window."""
    for bd, _hi, _lo, cl, _v in bars:
        if cl is None or (ready and bd < ready):
            continue
        if (cl > entry) if bull else (cl < entry):
            return bd
    return None


def _rvol_at(bars, td):
    i = next((k for k, b in enumerate(bars) if b[0] == td), None)
    if i is None:
        return None
    vol = bars[i][4]
    prior = [b[4] for b in bars[max(0, i - RVOL_BARS):i] if b[4]]
    if not vol or len(prior) < 5:
        return None
    avg = sum(prior) / len(prior)
    return round(vol / avg, 2) if avg > 0 else None


def replay_ticker(ticker: str, market: str, months: int = 15):
    """Every distinct funnel the engine would have seen for `ticker` over the window, with its levels,
    the date it really triggered and how it resolved. Returns a list of dicts (one per funnel)."""
    import price_store
    from hvf_clean import detect_hvf
    from price_action import _trend_from_weekly

    end = dt.date.today()
    # The engine's longest daily window is 240 bars and the trend needs ~30 weekly bars, so fetch a year
    # more than the reporting window or the earliest steps would be scored on truncated history.
    bars_df = price_store.get_bars(ticker, end - dt.timedelta(days=months * 31 + 420), end)
    if bars_df is None or len(bars_df) < 80:
        return []
    window_start = end - dt.timedelta(days=months * 31)

    tuples = [(i.date(), r.High, r.Low, r.Close, r.Volume) for i, r in bars_df.iterrows()]
    by_date = {t[0]: k for k, t in enumerate(tuples)}

    funnels = {}
    idx = [k for k, t in enumerate(tuples) if t[0] >= window_start]
    for k in idx[::STEP_BARS]:
        step_date = tuples[k][0]
        daily = bars_df.iloc[:k + 1]
        if len(daily) < 60:
            continue
        wk = _weekly(daily)
        sig = _trend_from_weekly(wk, ticker).get("signal", "SIDEWAYS")
        if sig == "SIDEWAYS":
            continue                                    # the engine rejects these outright — skip the work
        # Pick the BEST timeframe for this step, exactly as get_hvf_signal_mtf does live
        # (TRIGGERED > READY > DEVELOPING, then quality). Recording all four would triple-count one
        # funnel: the same pivots surface under daily-240/180/90 at once (HWDN.L h3=2025-12-22
        # l3=2026-01-05 appeared 3x), which would bias any analysis built on these rows.
        cands = []
        for tf, frame in (("daily-240", daily.tail(240)), ("daily-180", daily.tail(180)),
                          ("daily-90", daily.tail(90)), ("weekly", wk.tail(120))):
            try:
                r = detect_hvf(ticker, frame, sig, weekly=(tf == "weekly"))
            except Exception:
                continue
            if r and r.get("hvf_type") and r.get("h3_date") and r.get("l3_date"):
                cands.append((tf, r))
        _rank = {"TRIGGERED": 3, "READY": 2, "DEVELOPING": 1}
        for tf, r in sorted(cands, key=lambda c: (-_rank.get(c[1].get("hvf_signal"), 0),
                                                  -(c[1].get("pattern_quality") or 0)))[:1]:
            key = (_d(r.get("h3_date")), _d(r.get("l3_date")))
            f = funnels.get(key)
            if f is None:
                funnels[key] = f = {
                    "ticker": ticker, "market": market, "timeframe": tf, "hvf_type": r.get("hvf_type"),
                    "entry_level": _f(r.get("h3_level")), "stop_level": _f(r.get("stop_level")),
                    "target_level": _f(r.get("target")), "quality": _f(r.get("pattern_quality")),
                    "risk_reward": _f(r.get("risk_reward")), "long_trend": sig,
                    "first_seen": step_date, "first_signal": r.get("hvf_signal"), "ready_date": None,
                    **{f"{p}_level": _f(r.get(f"{p}_level")) for p in ("h1", "h2", "h3", "l1", "l2", "l3")},
                    **{f"{p}_date": _d(r.get(f"{p}_date")) for p in ("h1", "h2", "h3", "l1", "l2", "l3")},
                }
            f["last_seen"] = step_date
            if r.get("hvf_signal") in ("READY", "TRIGGERED") and f["ready_date"] is None:
                f["ready_date"] = step_date

    # Resolve each funnel against price: the exact break, then the outcome from there.
    out = []
    for f in funnels.values():
        e, s, t = f["entry_level"], f["stop_level"], f["target_level"]
        if e is None or s is None or t is None:
            continue
        bull = f["hvf_type"] == "BULLISH"
        ready = max([d for d in (f["h3_date"], f["l3_date"]) if d], default=None)
        ready_d = dt.date.fromisoformat(ready) if ready else None
        td = _trigger_date(bull, e, ready_d, tuples)
        if td is None:
            f.update(triggered_date=None, outcome="NEVER_TRIGGERED", outcome_date=None,
                     return_pct=None, rvol=None)
        else:
            # Walk from the bar AFTER the trigger: entry is the trigger bar's CLOSE, so that bar's own
            # intraday high/low happened before you were in the trade. Including it counted same-bar
            # stops that could not have hit you and over-stated the loss rate (user 2026-07-17; the
            # Performance report was fixed the same way, P-01).
            i = by_date.get(td, 0)
            oc, od, ret = _exit_outcome(bull, e, s, t, tuples[i + 1:])
            f.update(triggered_date=td, outcome=oc, outcome_date=od,
                     return_pct=(round(ret, 2) if ret is not None else None), rvol=_rvol_at(tuples, td))
        out.append(f)
    return out


# Rows per batched upsert in store(). 31 columns a row, so 100 keeps the statement well inside
# any parameter limit while turning a 416-row daily write into 5 round trips.
_STORE_BATCH = 100

# What a trigger was judged on. Until the row has a triggered_date the daily upsert moves these; after it they are
# the record of that trade and stay, and a reading in the OPPOSITE direction changes nothing on the row at all
# (P-418 freeze, 2026-12-29: COHR and EQT read both BEARISH and BULLISH on the same pivot dates).
_FROZEN_ON_TRIGGER = ("hvf_type", "entry_level", "stop_level", "target_level", "quality", "risk_reward")


def store(db, rows: list, update_existing: bool = False) -> int:
    """Store funnels without duplicating an instance.

    The historical backfill keeps its original insert-only behaviour. The daily current-snapshot path uses
    ``update_existing`` to advance mutable lifecycle fields while preserving the earliest first-seen/ready
    evidence already recorded for that funnel. Once it has triggered, ``_FROZEN_ON_TRIGGER`` and a stored ready
    date stay, and an opposite-direction reading leaves the whole row untouched (logged, not counted).
    """
    changed = 0
    unchanged = []      # tickers of triggered rows the scan now reads in the opposite direction
    cols = ("ticker", "market", "timeframe", "hvf_type", "h1_level", "h2_level", "h3_level",
            "l1_level", "l2_level", "l3_level", "h1_date", "h2_date", "h3_date", "l1_date", "l2_date",
            "l3_date", "entry_level", "stop_level", "target_level", "quality", "risk_reward",
            "long_trend", "first_seen", "last_seen", "first_signal", "ready_date", "triggered_date",
            "outcome", "outcome_date", "return_pct", "rvol")
    ph = ",".join(f":{c}" for c in cols)
    conflict = ("on conflict (ticker, coalesce(timeframe,''), coalesce(h3_date,'1900-01-01'), "
                "coalesce(l3_date,'1900-01-01')) ")
    if update_existing:
        frozen = "".join(
            f"{c}=case when squeeze_history.triggered_date is null then coalesce(excluded.{c},squeeze_history.{c}) "
            f"else squeeze_history.{c} end," for c in _FROZEN_ON_TRIGGER)
        conflict += f"""do update set
            market=coalesce(excluded.market,squeeze_history.market),
            {frozen}
            last_seen=case when squeeze_history.last_seen is null then excluded.last_seen
                           when excluded.last_seen is null then squeeze_history.last_seen
                           else greatest(squeeze_history.last_seen,excluded.last_seen) end,
            first_seen=case when squeeze_history.first_seen is null then excluded.first_seen
                            when excluded.first_seen is null then squeeze_history.first_seen
                            else least(squeeze_history.first_seen,excluded.first_seen) end,
            first_signal=coalesce(squeeze_history.first_signal,excluded.first_signal),
            ready_date=case when squeeze_history.ready_date is null then excluded.ready_date
                            when excluded.ready_date is null or squeeze_history.triggered_date is not null
                                then squeeze_history.ready_date
                            else least(squeeze_history.ready_date,excluded.ready_date) end,
            refreshed_at=now()
            where squeeze_history.triggered_date is null
               or coalesce(excluded.hvf_type,squeeze_history.hvf_type)
                  =coalesce(squeeze_history.hvf_type,excluded.hvf_type)
            returning ticker"""
    else:
        conflict += "do nothing returning ticker"
    sql = f"insert into squeeze_history ({','.join(cols)}) values ({ph}) {conflict}"
    # BATCHED 2026-09-28. This was one INSERT per row -- 416 network round trips on a normal daily
    # report -- inside the same silent phase that hit the workflow's 120-minute cap. The per-row path
    # is kept as the FALLBACK so the old promise holds: one bad funnel must not lose the rest, and its
    # ticker must still appear in the warning.
    #
    # The conflict key is (ticker, coalesce(timeframe,''), coalesce(h3_date,...), coalesce(l3_date,...)),
    # and ON CONFLICT DO UPDATE cannot touch one key twice in a statement, so a batch is deduped on that
    # exact key first. Last write wins, which is what the sequential loop did.
    def _key(r):
        return (r.get("ticker"), r.get("timeframe") or "",
                r.get("h3_date") or "1900-01-01", r.get("l3_date") or "1900-01-01")

    deduped = {}
    for r in rows:
        deduped[_key(r)] = r
    ordered = list(deduped.values())
    for offset in range(0, len(ordered), _STORE_BATCH):
        batch = ordered[offset:offset + _STORE_BATCH]
        vals, params = [], {}
        for i, r in enumerate(batch):
            vals.append("(" + ",".join(f":{c}{i}" for c in cols) + ")")
            for c in cols:
                params[f"{c}{i}"] = r.get(c)
        batched = (f"insert into squeeze_history ({','.join(cols)}) values "
                   + ",".join(vals) + f" {conflict}")
        try:
            done = db.run(batched, **params) or ()
            changed += len(done)
            if update_existing and len(done) < len(batch):
                unchanged += (Counter(r.get("ticker") for r in batch) - Counter(row[0] for row in done)).elements()
        except Exception as batch_error:
            log.warning(f"store batch of {len(batch)} failed ({batch_error}); retrying row by row")
            for r in batch:
                try:
                    if db.run(sql, **{c: r.get(c) for c in cols}):
                        changed += 1
                    elif update_existing:
                        unchanged.append(r.get("ticker"))
                except Exception as e:
                    log.warning(f"store failed {r.get('ticker')}: {e}")
    if unchanged:
        log.warning("squeeze history: %d triggered row(s) left unchanged, the scan now reads the opposite direction "
                    "on the same pivots: %s", len(unchanged), ", ".join(str(hide(t)) for t in unchanged))
    return changed


def _snapshot_rows(snapshot: dict) -> list:
    """Convert the current Scanner's signal records into history-compatible funnel instances."""
    generated = str((snapshot or {}).get("generated_utc") or dt.datetime.now(dt.timezone.utc).isoformat())[:10]
    rows = []
    for record in (snapshot or {}).get("records", []):
        if not record.get("has_signal"):
            continue
        card = record.get("_card") or {}
        status = str(record.get("status") or card.get("hvf_signal") or "DEVELOPING").upper()
        row = {
            "ticker": record.get("ticker"), "market": record.get("market"),
            "timeframe": record.get("timeframe") or card.get("hvf_timeframe"),
            "hvf_type": card.get("hvf_type") or ("BULLISH" if record.get("direction") == "BULL" else "BEARISH"),
            "entry_level": record.get("entry") or card.get("h3_level"),
            "stop_level": record.get("stop") or card.get("stop_level"),
            "target_level": record.get("target") or card.get("target"),
            "quality": record.get("quality"), "risk_reward": record.get("rr") or card.get("risk_reward"),
            "long_trend": None, "first_seen": generated, "last_seen": generated,
            "first_signal": status, "ready_date": generated if status in {"READY", "TRIGGERED"} else None,
            "triggered_date": None, "outcome": "NEVER_TRIGGERED", "outcome_date": None,
            "return_pct": None, "rvol": None,
        }
        for pivot in ("h1", "h2", "h3", "l1", "l2", "l3"):
            row[f"{pivot}_level"] = card.get(f"{pivot}_level")
            row[f"{pivot}_date"] = card.get(f"{pivot}_date") or record.get(f"{pivot}_date")
        pivot_dates = [row[f"{pivot}_date"] for pivot in ("h3", "l3") if row[f"{pivot}_date"]]
        if status in {"READY", "TRIGGERED"} and pivot_dates:
            row["ready_date"] = max(pivot_dates)
        if row["ticker"] and row["h3_date"] and row["l3_date"]:
            rows.append(row)
    return rows


# Calendar days of bars to keep BEFORE the earliest date a row actually needs. _rvol_at averages the
# RVOL_BARS (20) TRADING bars before the trigger, which is ~28 calendar days; 45 leaves margin for
# holidays and thin listings. Too small silently returns rvol=None instead of a number, so this errs long.
_BAR_BUFFER_DAYS = 45


def _bar_cutoffs(active: list, flat_start: str) -> dict:
    """{ticker: earliest bar date that ticker's active rows can actually need}.

    WHY THIS EXISTS. refresh_daily asked for a FLAT 18*31 = 558-day window for every active ticker.
    MEASURED against the live table 2026-09-28: 512,804 bars, 52.2 MB per run at the 101.72 B/row wire
    width, 1.56 GB per 30 days on a daily job -- 31% of the whole 5 GB free-tier allowance, for one
    function.

    THE SAVING IS 26.4%, NOT "most". Measured old-vs-new over the live active set the same day:
    512,804 -> 377,607 bars, 52.2 MB -> 38.4 MB, 1.56 -> 1.15 GB/30d. An earlier guess that nearly all
    of the window was dead weight was WRONG and is recorded here so it is not repeated: many rows are
    NEVER_TRIGGERED with old pivots and legitimately need their full history. The decisive win in this
    change is the batched write, not this; keep both, but do not quote this one as the big number.

    Each row needs bars from its last pivot onward (_trigger_date skips anything before `ready`) and
    RVOL_BARS bars before its trigger (_rvol_at). So the earliest useful date is
    min(ready, triggered_date) - _BAR_BUFFER_DAYS.

    CLAMPED TO flat_start AND NEVER WIDER. A row with no pivot and no trigger date keeps the full flat
    window, and no cutoff is ever earlier than flat_start, so the fetched set is always a SUBSET of what
    the old code fetched. That is deliberate: it bounds the blast radius to "a needed bar was excluded",
    which is exactly what the equality check against the old window tests for.
    """
    cutoffs = {}
    for _id, ticker, _t, _e, _s, _tg, h3d, l3d, ready_date, triggered_date, _o in active:
        if not ticker:
            continue
        pivots = [v for v in (ready_date, h3d, l3d) if v]
        ready = max(pivots) if pivots else None
        candidates = [str(v)[:10] for v in (ready, triggered_date) if v]
        if not candidates:
            cutoffs[ticker] = flat_start          # no anchor at all: keep the full window
            continue
        earliest = dt.date.fromisoformat(min(candidates)) - dt.timedelta(days=_BAR_BUFFER_DAYS)
        want = max(earliest.isoformat(), flat_start)
        prior = cutoffs.get(ticker)
        # flat_start wins outright: it is the widest this may ever be.
        if prior == flat_start:
            continue
        cutoffs[ticker] = want if prior is None else min(prior, want)
    return cutoffs


def _price_bars_by_cutoff(db, cutoffs: dict) -> dict:
    """{ticker: [(bar_date, high, low, close, volume), ...]} from each ticker's OWN start date.

    Asks price_bars first (owner 2026-10-21: read files, not the database) -- the one reader of the price
    bars file, as server._perf_bars does; the database query below is its fallback and its shadow reference.
    """
    import price_bars
    items = sorted((tk, d0) for tk, d0 in cutoffs.items() if tk and d0)
    return price_bars.serve(db, [(tk, dt.date.fromisoformat(str(d0)[:10])) for tk, d0 in items],
                            dt.timedelta(0), lambda: _bars_from_database(db, items))


def _bars_from_database(db, items: list) -> dict:
    """One round trip per batch against a VALUES join -- the identical idiom hvf_web/server.py::_perf_bars
    uses, kept here so the two do not drift into different answers about the same table."""
    by_ticker = defaultdict(list)
    for offset in range(0, len(items), 100):
        batch = items[offset:offset + 100]
        vals = ",".join(f"(:t{i}, :d{i}::date)" for i in range(len(batch)))
        params = {}
        for i, (ticker, d0) in enumerate(batch):
            params[f"t{i}"] = ticker
            params[f"d{i}"] = str(d0)
        raw = db.run(
            f"select p.ticker,p.bar_date,p.high,p.low,p.close,p.volume from price_history p "
            f"join (values {vals}) as f(ticker, d0) on p.ticker = f.ticker and p.bar_date >= f.d0 "
            f"order by p.ticker,p.bar_date", **params) or []
        for ticker, bar_date, high, low, close, volume in raw:
            by_ticker[ticker].append((bar_date, high, low, close, volume))
    return by_ticker


# Rows per batched UPDATE. The statement carries 6 placeholders a row, so 500 keeps it well inside any
# parameter limit while turning 4,287 round trips into 9.
_UPDATE_BATCH = 500


def _apply_refresh(db, updates: list) -> int:
    """Write every recomputed lifecycle row in batches instead of one statement per row.

    WHY. MEASURED 2026-09-28 on the live database: the loop issued 4,287 single-row UPDATEs, one network
    round trip each, and the phase took ~51 minutes (~714 ms a row) with no log output at all. On
    2026-09-28 the morning chain hit its 120-minute cap mid-phase and Scanner report email, Winners
    precompute, Best settings audit and HVF orders were all skipped as a result.

    `rvol` keeps its coalesce so a recomputed NULL never erases a stored value -- same rule as before.
    """
    written = 0
    for offset in range(0, len(updates), _UPDATE_BATCH):
        batch = updates[offset:offset + _UPDATE_BATCH]
        vals = ",".join(
            f"(:i{i}::bigint, :td{i}::date, :o{i}::text, :od{i}::date, :r{i}::numeric, :v{i}::numeric)"
            for i in range(len(batch)))
        params = {}
        for i, (row_id, td, outcome, od, ret, rvol) in enumerate(batch):
            params[f"i{i}"] = row_id
            params[f"td{i}"] = td
            params[f"o{i}"] = outcome
            params[f"od{i}"] = od
            params[f"r{i}"] = ret
            params[f"v{i}"] = rvol
        db.run(
            f"update squeeze_history sh set triggered_date=v.td, outcome=v.outcome, outcome_date=v.od, "
            f"return_pct=v.ret, rvol=coalesce(v.rvol, sh.rvol), refreshed_at=now() "
            f"from (values {vals}) as v(id, td, outcome, od, ret, rvol) where sh.id = v.id", **params)
        written += len(batch)
        log.info("squeeze history: %d/%d lifecycle rows written", written, len(updates))
    return written


def refresh_daily(snapshot: dict) -> dict:
    """Incrementally refresh current funnels plus all unresolved lifecycle rows from price_history."""
    from db_pool import get_db
    db = get_db()
    try:
        ensure_schema(db)
        current = _snapshot_rows(snapshot)
        current_changed = store(db, current, update_existing=True)
        active = db.run(
            "select id,ticker,hvf_type,entry_level,stop_level,target_level,h3_date,l3_date,ready_date,"
            "triggered_date,outcome from squeeze_history where outcome is null or outcome in ('OPEN','NEVER_TRIGGERED')") or []
        tickers = sorted({row[1] for row in active if row[1]})
        start = (dt.date.today() - dt.timedelta(days=18 * 31)).isoformat()
        # Logged because this phase used to emit NOTHING for ~51 minutes, so a run that was working and
        # a run that was stuck looked identical -- it was misdiagnosed as a hang on 2026-09-28.
        log.info("squeeze history: %d active lifecycle rows across %d tickers; fetching bars ...",
                 len(active), len(tickers))
        cutoffs = _bar_cutoffs(active, start)
        bars_by_ticker = _price_bars_by_cutoff(db, cutoffs) if cutoffs else {}
        log.info("squeeze history: bars fetched for %d tickers (%d bars); replaying outcomes ...",
                 len(bars_by_ticker), sum(len(b) for b in bars_by_ticker.values()))
        refreshed = 0
        data_through = None
        pending = []
        for row_id, ticker, hvf_type, entry, stop, target, h3d, l3d, ready_date, triggered_date, _outcome in active:
            bars = bars_by_ticker.get(ticker) or []
            if not bars or None in (entry, stop, target):
                continue
            last_bar = str(bars[-1][0])[:10]
            data_through = max(data_through or last_bar, last_bar)
            pivot_dates = [v for v in (ready_date, h3d, l3d) if v]
            ready = max(pivot_dates) if pivot_dates else None
            ready = dt.date.fromisoformat(str(ready)[:10]) if ready else None
            td = triggered_date
            if td is None:
                td = _trigger_date(hvf_type == "BULLISH", float(entry), ready, bars)
            rvol = None
            if td is None:
                outcome, outcome_date, return_pct = "NEVER_TRIGGERED", None, None
            else:
                idx = next((i for i, bar in enumerate(bars) if str(bar[0])[:10] == str(td)[:10]), None)
                if idx is None:
                    continue
                outcome, outcome_date, return_pct = _exit_outcome(
                    hvf_type == "BULLISH", float(entry), float(stop), float(target), bars[idx + 1:])
                rvol = _rvol_at(bars, td)
            pending.append((row_id, td, outcome, outcome_date,
                            (round(return_pct, 2) if return_pct is not None else None), rvol))
            refreshed += 1
        _apply_refresh(db, pending)
        log.info("squeeze history: %d rows refreshed, data through %s", refreshed, data_through)
        return {"current_funnels": len(current), "current_upserts": current_changed,
                "active_refreshed": refreshed, "data_through": data_through}
    finally:
        db.close()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="Replay the HVF engine over price history into squeeze_history.")
    ap.add_argument("--months", type=int, default=15)
    ap.add_argument("--tickers", type=str, help="comma-separated subset (default: whole universe)")
    a = ap.parse_args()

    from price_audit import _universe
    from db_pool import get_db
    uni = _universe()
    tickers = [t.strip() for t in a.tickers.split(",")] if a.tickers else list(uni)

    # market per ticker, from the scan universe
    from run_hvf_report import UNIVERSE
    mkt = {t: m for m, ts in UNIVERSE.items() for t in ts}

    db = get_db()
    try:
        ensure_schema(db)
    finally:
        db.close()

    t0 = dt.datetime.now()
    total_f = total_new = 0
    for i, tk in enumerate(tickers, 1):
        try:
            rows = replay_ticker(tk, mkt.get(tk), a.months)
        except Exception as e:
            log.warning(f"{tk}: replay failed: {e}")
            continue
        if rows:
            db = get_db()
            try:
                total_new += store(db, rows)
            finally:
                db.close()
            total_f += len(rows)
        if i % 25 == 0 or i == len(tickers):
            el = (dt.datetime.now() - t0).total_seconds()
            rate = i / el if el else 0
            log.info(f"  {i}/{len(tickers)} — {total_f} funnels found, {total_new} new — "
                     f"{el/60:.1f}m elapsed, ~{(len(tickers)-i)/rate/60:.0f}m left" if rate else "")
    log.info(f"Squeeze history replay done: {len(tickers)} instruments, {total_f} funnels, "
             f"{total_new} new, {(dt.datetime.now()-t0).total_seconds()/60:.1f} minutes")


if __name__ == "__main__":
    main()
