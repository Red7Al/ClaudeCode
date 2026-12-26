# ======================================================================================================================
# File:         price_audit.py
# Author:       Alex Hind
# Created:      2026-06-29
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Daily audit + backfill of the Supabase price_history "golden" dataset (user 2026-06-29). For every monitored
# instrument it re-fetches the recent OHLCV window from the authoritative source (yfinance today; IG can be added),
# compares it against what is stored, records any discrepancy, then UPSERTs so the stored series is corrected and
# extended. Each price keeps its source + recorded_at / updated_at (handled by price_store). A summary row is written
# to price_audit_log so each run is itself auditable.
#
# Usage:
#   python price_audit.py                 # daily audit — re-verify the last AUDIT_LOOKBACK_DAYS for every ticker
#   python price_audit.py --backfill 1100 # one-off deep backfill (~3y) for tickers that are missing / short
#   python price_audit.py --tickers ABF.L,DIS [--lookback 30] [--source YF] [--slack]
#
# A discrepancy = stored close differs from the freshly-fetched close for the same bar_date by > DISCREPANCY_TOL_PCT.
# These are reported (and corrected) — that is the point of the audit: keep the golden set provably correct.
#
# Environment: SUPABASE_USER, SUPABASE_DB_PASSWORD (via db_pool); optionally SLACK_TWITTER for the --slack summary.
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.0.0   2026-06-29  Alex Hind   Initial build — per-ticker re-fetch/compare/correct, discrepancy detection,
#                                 price_audit_log run record, optional Slack summary.
# ======================================================================================================================

import argparse
import logging
import os
import time
from datetime import date, datetime, timezone, timedelta

import pandas as pd

import price_store
from db_pool import get_db

log = logging.getLogger("price_audit")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

AUDIT_LOOKBACK_DAYS = 30        # daily mode re-verifies the trailing month (catches YF revisions + gaps)
DISCREPANCY_TOL_PCT = 0.1       # |stored-fetched|/fetched*100 above this = a real discrepancy
PER_TICKER_PAUSE_S = 0.0        # raise if yfinance starts throttling

# IG-as-truth cross-check (user 2026-06-29: "prefer IG as the truth"). IG has a small weekly price-history
# allowance, so it is a SHORT recent-window verifier, not the bulk source: agreeing bars are flagged
# double_checked; disagreeing bars are overwritten with the IG value (rescaled to the stored units) and
# re-sourced 'IG'. Skip once the allowance runs low so a daily audit never exhausts it.
IG_VERIFY_DAYS = 7

# A SELF-IMPOSED DEADLINE, so an overrunning pass stops itself instead of being killed.
#
# WHY (measured 2026-09-26). The Morning Chain's price refresh is capped at 90 minutes
# (trading-price-refresh.yml). On BOTH Saturdays in the fetched history -- 2026-09-19 and 2026-09-26 --
# it hit that cap and GitHub killed it, which reports as "cancelled", and all five downstream jobs in the
# chain were skipped: the HVF report (and with it instrument_metrics.record_daily, so the Scanner's
# RVOL/VWAP/ATR columns went blank), the scanner email, the winners precompute, the best-settings audit
# and HVF orders. ONE slow pass took out six jobs.
#
# It was not hung. Measured from its own progress lines, it reached 1475 of 1773 in 80 minutes -- 3.25
# s/ticker against 0.65-1.0 on a weekday -- and needed roughly 16 more minutes. The cause is the IG
# cross-check: at the identical point in the run, Friday 2026-09-25 had made 5 IG fixes in 17.3 minutes
# and Saturday 2026-09-26 had made 4,938 in 79.6. Every weekday run in price_audit_log records "IG fixes
# 5" or 6; the Saturday 23:00 run records 1,069. Something about a non-trading day makes the YF-vs-IG
# comparison disagree on almost every ticker, and each disagreement is a write.
#
# THIS DOES NOT FIX THAT, and deliberately so: whether those Saturday "corrections" are right or wrong is
# a data-integrity question that has not been answered, and the cross-check exists because real phantom
# LSE prints once cost a missed HVF. What this does is stop a slow pass from destroying the rest of the
# chain, and make the truncation auditable -- a killed run wrote thousands of bars and left NO row in
# price_audit_log at all, because the insert only runs after the loop.
#
# 75 minutes leaves 15 inside the 90-minute cap for the prune, the audit-log write and the Slack summary.
MAX_SECONDS = int(os.environ.get("PRICE_AUDIT_MAX_SECONDS") or 4500)
IG_MIN_REMAINING = 300
IG_SANITY_MAX_DRIFT_PCT = 50    # after unit-rescaling, a still-huge gap = epic/unit mismatch -> don't corrupt

# THE PREVIOUS DAY'S BAR, CHECKED AND RETRIED (owner approved 2026-10-12).
#
# MEASURED: for every trading day 2026-09-29..10-08 about 600 instruments (FTSE 250 247, FTSE 100 ~100,
# Euronext 100) had their day-D bar first written by the run AFTER the next morning's. Same 30-day window on
# 2026-10-08: the 03:31 UTC morning run got 20.9 bars per UK instrument, the 23:05 evening run 21.9 -- Yahoo
# left out the newest day in the morning, and the run still reported success. The morning scan accepts a
# stored series up to 5 days old (price_store.get_bars_or_fetch, stale_days=5), so it ran a day behind.
#
# NOT PROVEN is why Yahoo omits it. So the daily run now measures it: after the main pass it counts, per
# market, the instruments whose newest bar is older than the previous weekday, re-asks Yahoo once for each
# with a different request (Ticker.history(period="5d") instead of download(start, end)), and records both
# counts in price_audit_log. A holiday (Golden Week) shows up as "still missing" in that market, as it should.
# Bounded by RETRY_MAX_SECONDS so the 90-minute job cap (75-minute budget + this) is never reached.
RETRY_MAX_SECONDS = 420

# A SEPARATE, WIDER TOLERANCE FOR THE IG COMPARISON, because it compares two DIFFERENT SOURCES.
#
# DISCREPANCY_TOL_PCT (0.1%) is right where it is used at line ~144: that compares a freshly fetched
# Yahoo close against the stored Yahoo close, so any gap is a revision or a bad write and 0.1% is a fine
# net. Reusing it for IG-vs-Yahoo was the mistake: IG quotes mid/bid where Yahoo reports the exchange
# close, so the two disagree by a small amount on EVERY bar, always.
#
# MEASURED 2026-09-27 -- IG against Yahoo on the same bar_dates:
#   * live IG pull for BP.L, HSBA.L and AAPL, 21 weekday bars: drifts 0.03% to 0.34% (AAPL also needs the
#     x100 unit rescale, and does, correctly);
#   * the bars IG had overwritten the previous day, re-fetched from Yahoo, 6 bars: median 0.437%,
#     max 0.687%. 6 of 6 exceeded 0.1%. 0 of 6 exceeded 1.0%.
# So at 0.1% the cross-check flags essentially EVERY bar it looks at, on any day.
#
# WHY THAT WENT UNNOTICED FOR SO LONG, and it is the interesting part: IG_MIN_REMAINING stops the
# cross-check once the weekly IG allowance falls below 300, and on a weekday the allowance is already
# spent -- it read 284 while this was being measured. So only ~5 tickers were ever checked, which is
# exactly the "IG fixes 5" recorded on every weekday run in price_audit_log. An API quota, not the
# tolerance, was what kept it quiet. When the weekly allowance resets the mis-tuning is exposed: the
# Saturday 2026-09-26 pass made 4,938 fixes, ran 4.6x slower, was killed at the 90-minute cap and took
# five downstream jobs with it, and stripped volume from 1,127 of 1,773 tickers.
#
# 1.0% sits above every structural drift measured (max 0.687%) and well below a real error: the phantom
# LSE print this check exists for, RR.L's fake 1,420 against IG's 1,345.9, is 5.5%. The sample is small --
# 27 bars across 9 tickers -- so this is a threshold chosen from measurement, not a proven optimum, and
# the audit log's IG-fix count is the thing to watch after it ships.
IG_DISCREPANCY_TOL_PCT = 1.0

_AUDIT_LOG_DDL = """create table if not exists price_audit_log (
    id              bigserial primary key,
    run_at          timestamptz not null default now(),
    mode            text        not null,
    source          text        not null,
    tickers_checked int         not null,
    bars_written    int         not null,
    discrepancies   int         not null,
    max_drift_pct   double precision,
    duration_s      double precision,
    notes           text
)"""


def _ensure_audit_log(db):
    db.run(_AUDIT_LOG_DDL)


def _universe():
    """{ticker: yahoo_symbol} for every monitored instrument."""
    from run_hvf_report import UNIVERSE
    try:
        from config import YAHOO_MAP
    except Exception:
        YAHOO_MAP = {}
    out = {}
    for tickers in UNIVERSE.values():
        for tk in tickers:
            out[tk] = YAHOO_MAP.get(tk, tk)
    return out


def _today():
    return datetime.now(timezone.utc).date()


def _newest_closed_bar(df):
    """The newest bar date price_store.upsert_bars would write. A row Yahoo returns with no close, or with its open or
    close outside low-high, is never stored, so it must not count as delivered (2026-10-31: the 10-30 bar of every
    European and crypto instrument was absent from price_history while this audit reported 11 of 1,990 missing)."""
    return max((r[0] for r in price_store.valid_rows(df)), default=None)


def _prev_weekday(d):
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _markets():
    """{ticker: market} from the scan universe."""
    from run_hvf_report import UNIVERSE
    return {tk: m for m, tks in UNIVERSE.items() for tk in tks}


def _by_market(tickers, markets):
    counts = {}
    for tk in tickers:
        m = markets.get(tk, "Other")
        counts[m] = counts.get(m, 0) + 1
    return ", ".join(f"{m} {n}" for m, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])))


def _retry_prev_bar(missing, expected, today, source, db, max_seconds=RETRY_MAX_SECONDS):
    """Re-ask Yahoo once, with a different request, for instruments whose first fetch lacked the bar
    `expected[ticker]` (the weekday before that ticker's fetch day).
    Stores completed bars only (dates before `today`, so a partial intraday bar is never written). Returns
    (recovered tickers, tickers not tried because the time cap was reached)."""
    import yfinance as yf
    t0 = time.time()
    recovered, untried = [], []
    for tk, ysym in missing.items():
        if time.time() - t0 > max_seconds:
            untried.append(tk)
            continue
        try:
            h = yf.Ticker(ysym).history(period="5d", auto_adjust=True)
        except Exception as e:
            log.warning(f"{tk}: previous-day retry failed: {e}")
            continue
        if h is None or h.empty:
            continue
        days = [pd.Timestamp(i).date() for i in h.index]
        h = h[[d < today for d in days]]
        if h.empty:
            continue
        price_store.upsert_bars(tk, h, source, db=db, yahoo_symbol=ysym)
        if (_newest_closed_bar(h) or date.min) >= expected[tk]:
            recovered.append(tk)
    return recovered, untried


def audit_ticker(ticker, yahoo_symbol, window_days, source, db, last_bar=None):
    """Re-fetch the trailing `window_days`, compare to stored, UPSERT. Returns
    (bars_written, discrepancies, max_drift_pct). When `last_bar` is a dict, (newest bar Yahoo returned,
    the weekday before this fetch's end date) is recorded in it under `ticker`."""
    import yfinance as yf
    end = _today()
    start = end - timedelta(days=window_days)
    try:
        dl = yf.download(yahoo_symbol, start=start.strftime("%Y-%m-%d"),
                         end=end.strftime("%Y-%m-%d"), progress=False, auto_adjust=True)
    except Exception as e:
        log.warning(f"{ticker}: fetch failed: {e}")
        return 0, 0, None
    if dl is None or dl.empty:
        log.warning(f"{ticker}: source returned no data")
        return 0, 0, None
    if getattr(dl.columns, "nlevels", 1) > 1:
        dl = dl.copy()
        dl.columns = dl.columns.get_level_values(0)
    if last_bar is not None:
        # The expected bar follows THIS fetch's own end date. MEASURED 2026-10-13: the evening run starts
        # ~23:00 UTC and crosses midnight; judged against the date at the end of the run, 1,702 of 1,750
        # read as "missing" a bar that download(end=<fetch day>) excludes by design.
        last_bar[ticker] = (_newest_closed_bar(dl) or date.min, _prev_weekday(end))

    # Compare against what is stored for the same window BEFORE overwriting.
    discrepancies, max_drift = 0, 0.0
    stored = price_store.get_bars(ticker, start, end, db=db)
    if stored is not None and not stored.empty:
        s_close = stored["Close"]
        for bd, _o, _h, _l, c, _v in price_store.valid_rows(dl):   # a refused bar corrects nothing
            ts = pd.Timestamp(bd)
            if ts in s_close.index:
                old = float(s_close.loc[ts])
                drift = abs(old - c) / c * 100 if c else 0.0
                if drift > DISCREPANCY_TOL_PCT:
                    discrepancies += 1
                    max_drift = max(max_drift, drift)
                    log.info(f"{ticker} {ts.date()}: stored {old:g} -> source {c:g} ({drift:.2f}% drift) - correcting")

    written = price_store.upsert_bars(ticker, dl, source, db=db, yahoo_symbol=yahoo_symbol)
    return written, discrepancies, (max_drift or None)


def _ig_verify(ticker, db):
    """IG-as-truth cross-check. Returns (corrected, double_checked, remaining_allowance). (0, 0, None)
    when IG can't be used for this ticker. IG prices are rescaled to the stored (YF) units before any
    comparison/overwrite, because IG quotes some instruments in cents/pence (run_data_quality_audit logic)."""
    try:
        from ig_shim import get_epic, get_prices_df
    except Exception:
        return 0, 0, None
    try:
        epic = get_epic(ticker)
    except Exception:
        epic = None
    if not epic:
        return 0, 0, None
    try:
        ig_df, remaining = get_prices_df(epic, resolution="DAY", count=IG_VERIFY_DAYS)
    except Exception as e:
        log.warning(f"{ticker}: IG fetch failed: {e}")
        return 0, 0, None
    if ig_df is None or ig_df.empty:
        return 0, 0, remaining
    ig_df = ig_df.copy()
    ig_df.index = pd.to_datetime(ig_df.index).normalize()
    stored = price_store.get_bars(ticker, ig_df.index.min().date(), ig_df.index.max().date(), db=db)
    if stored is None or stored.empty:
        return 0, 0, remaining
    overlap = [d for d in ig_df.index if d in stored.index]
    if not overlap:
        return 0, 0, remaining

    import math
    ig_med = float(ig_df.loc[overlap, "Close"].median())
    y_med = float(stored.loc[overlap, "Close"].median())
    if ig_med <= 0 or y_med <= 0:
        return 0, 0, remaining
    snapped = 10 ** round(math.log10(ig_med / y_med))      # IG units / stored units
    igy = ig_df[["Open", "High", "Low", "Close"]] / snapped  # IG, rescaled into the stored units

    agree, fix = [], []
    for d in overlap:
        try:
            ig_c, st_c = float(igy.loc[d, "Close"]), float(stored.loc[d, "Close"])
        except Exception:
            continue
        if st_c <= 0:
            continue
        drift = abs(ig_c - st_c) / st_c * 100
        if drift > IG_SANITY_MAX_DRIFT_PCT:
            continue                                        # unit/epic mismatch — never corrupt the row
        (fix if drift > IG_DISCREPANCY_TOL_PCT else agree).append(d)

    corrected = 0
    if fix:
        fdf = igy.loc[fix].copy()
        # IG IS TRUTH FOR PRICE; YAHOO REMAINS THE ONLY SOURCE OF VOLUME, SO THE STORED VOLUME IS KEPT.
        #
        # This line used to be `fdf["Volume"] = float("nan")`, and upsert_bars sets volume=excluded.volume
        # unconditionally, so every price correction NULLED that bar volume. Not writing IG's own volume is
        # right -- it is not comparable with Yahoo's, and for some instruments IG reports none at all -- but
        # discarding the volume already stored was not the same decision, and it is the one that shipped.
        #
        # WHAT IT COST, MEASURED 2026-09-26. Of the 5,102 IG-source bars inside the trailing 30 days, 5,102
        # had NULL volume and 0 had any; the 31,484 YF bars all had it. Today's pass alone stripped volume
        # from 5,116 bars across 1,127 of 1,773 tickers -- 64% of the universe -- because the Saturday
        # cross-check finds a discrepancy on nearly every ticker. RVOL and VolumeScore are computed FROM
        # volume, which is the owner's standing complaint about those columns being blank. So a price
        # correction was breaking the volume metrics on the same bar it corrected, and doing it worst on the
        # day it fired most.
        #
        # The corrections are also transient: 4 of 5,126 IG bars ever written predate 2026-09-19, because
        # each daily YF pass re-fetches the trailing window and overwrites them. So the volume was being
        # destroyed for a price change that the next pass undid.
        fdf["Volume"] = stored.loc[fix, "Volume"]
        for d in fix:
            log.info(f"{ticker} {d.date()}: stored {float(stored.loc[d, 'Close']):g} -> IG (truth) "
                     f"{float(igy.loc[d, 'Close']):g} - correcting")
        corrected = price_store.upsert_bars(ticker, fdf, "IG", db=db)
    dc = price_store.set_double_checked(ticker, [d.date() for d in agree], db=db) if agree else 0
    return corrected, dc, remaining


def run(mode, window_days, source, tickers=None, slack=False, use_ig=None, max_seconds=None):
    t0 = time.time()
    refused_before = price_store.refused_bars
    uni = _universe()
    if tickers:
        uni = {tk: uni.get(tk, tk) for tk in tickers}
    if use_ig is None:
        use_ig = (mode == "daily")   # IG cross-check only in daily mode; the deep backfill is YF-only (allowance)
    log.info(f"price audit [{mode}] - {len(uni)} instruments, window {window_days}d, "
             f"source {source}, IG-truth {'on' if use_ig else 'off'}")

    total = len(uni)
    # ONE login for the whole run (owner 2026-10-18; ig_shim.login_for_job), made BEFORE a database connection is
    # held and only when IG is to be used on at least one instrument. An ig_shim that cannot be imported is a
    # code fault, recorded as such; the Yahoo audit still runs, as it did when _ig_verify swallowed it.
    ig_login_note = None
    if use_ig and total:
        try:
            import ig_shim
            from ig_shim import login_for_job
            # P-127: the IG cross-check is optional here, and failing this step would stop the Morning Chain's report.
            ig_shim.DENY_FAILS_RUN = False
            ig_login_note = login_for_job("price audit")
        except Exception as e:
            log.error(f"ig_shim unavailable ({type(e).__name__}: {e}) - no IG cross-check this run")
            ig_login_note = f"IG LOGIN ERROR ({type(e).__name__})"
    ig_ok = use_ig and not ig_login_note
    db = get_db()
    tot_written = tot_disc = checked = ig_corrected = ig_dc = pruned = 0
    stopped_early = 0
    max_drift = 0.0
    last_bar = {} if mode == "daily" else None
    prev_note = ""
    try:
        price_store.ensure_schema(db)
        _ensure_audit_log(db)
        budget = MAX_SECONDS if max_seconds is None else max_seconds
        for i, (tk, ysym) in enumerate(uni.items(), 1):
            # Checked BEFORE the work, not after, so the budget bounds when the last ticker STARTS.
            if budget and (time.time() - t0) > budget:
                stopped_early = i - 1
                log.error("TIME BUDGET of %ds reached after %d/%d instruments - stopping cleanly so the "
                          "rest of the Morning Chain still runs. The remaining %d keep their existing "
                          "bars; the next pass picks them up.", budget, stopped_early, total,
                          total - stopped_early)
                break
            w, d, md = audit_ticker(tk, ysym, window_days, source, db, last_bar=last_bar)
            checked += 1
            tot_written += w
            tot_disc += d
            if md:
                max_drift = max(max_drift, md)
            if ig_ok:                                   # IG-as-truth cross-check (user 2026-06-29)
                c, dc, rem = _ig_verify(tk, db)
                ig_corrected += c
                ig_dc += dc
                if rem is not None and rem < IG_MIN_REMAINING:
                    log.warning(f"IG allowance low ({rem}) - stopping IG cross-checks for the rest of this run")
                    ig_ok = False
            if i % 25 == 0 or i == total:
                log.info(f"  progress {i}/{total} - {tot_written} bars, {tot_disc} YF fixes, "
                         f"{ig_corrected} IG fixes, {ig_dc} double-checked")
            if PER_TICKER_PAUSE_S:
                time.sleep(PER_TICKER_PAUSE_S)

        if last_bar:                                    # the previous day's bar -- see RETRY_MAX_SECONDS
            today = _today()
            expected = {tk: exp for tk, (lb, exp) in last_bar.items()}
            missing = {tk: uni[tk] for tk, (lb, exp) in last_bar.items() if lb < exp}
            markets = _markets()
            days = sorted(set(expected.values()))
            prev_note = (f"prev-day bar {'/'.join(str(d) for d in days)}: missing after first fetch "
                         f"{len(missing)}/{len(last_bar)}"
                         + (f" ({_by_market(missing, markets)})" if missing else ""))
            if missing:
                got, untried = _retry_prev_bar(missing, expected, today, source, db)
                still = [tk for tk in missing if tk not in got and tk not in untried]
                prev_note += (f"; retry recovered {len(got)}"
                              + (f" ({_by_market(got, markets)})" if got else "")
                              + f", still missing {len(still)}"
                              + (f" ({_by_market(still, markets)})" if still else "")
                              + (f", not retried (time cap) {len(untried)}" if untried else ""))
            log.info(prev_note)

        try:                                            # keep only RETENTION_YEARS (user 2026-06-29)
            pruned = price_store.prune_older_than()
        except Exception as e:
            log.warning(f"prune failed: {e}")

        dur = time.time() - t0
        notes = f"{checked} checked; IG fixes {ig_corrected}; double-checked {ig_dc}; pruned {pruned}"
        refused = price_store.refused_bars - refused_before
        refused_note = f"refused {refused} bar(s) with open or close outside low-high" if refused else ""
        if refused_note:
            notes += "; " + refused_note
        if ig_login_note:
            notes += f"; {ig_login_note} - no IG cross-check this run"
        if prev_note:
            notes += "; " + prev_note
        if stopped_early:
            # In the notes, not only the log: price_audit_log is what anyone asks later, and a
            # truncated pass that looks identical to a complete one is the silent-failure shape
            # this repository keeps producing.
            notes += f"; TRUNCATED at {stopped_early}/{total} on the {int(time.time() - t0)}s budget"
        db.run("insert into price_audit_log (mode,source,tickers_checked,bars_written,discrepancies,"
               "max_drift_pct,duration_s,notes) values (:m,:s,:tc,:bw,:dc,:md,:du,:no)",
               m=mode, s=source, tc=checked, bw=tot_written + ig_corrected, dc=tot_disc + ig_corrected,
               md=(max_drift or None), du=round(dur, 1), no=notes)
    finally:
        db.close()

    summary = ((f"Price audit [{mode}] TRUNCATED at {stopped_early}/{total}: " if stopped_early else
                f"Price audit [{mode}] done: ") + f"{checked} instruments, {tot_written} bars written, "
               f"{tot_disc} YF + {ig_corrected} IG discrepancies corrected, {ig_dc} double-checked "
               f"(max drift {max_drift:.2f}%), pruned {pruned}, {dur:.0f}s"
               + (f"; {ig_login_note} - no IG cross-check" if ig_login_note else "")
               + (f"; {refused_note}" if refused_note else ""))
    log.info(summary)
    if slack:
        try:
            from intraday_signals import _post_text_to_slack  # best-effort; skip if unavailable
            _post_text_to_slack(summary)
        except Exception as e:
            log.warning(f"slack summary skipped: {e}")
    try:   # record this run in the web app's Batch Activity (user 2026-08-11, P-12). Shared by both
        # "Price Data Refresh" (04:30 UTC) and "Price History Audit" (23:00 UTC) — same script/mode
        # ("daily") at both cron times, so this can't distinguish which job triggered it by name alone.
        from web_store import append_batch
        append_batch("cron-job.org", f"Price audit [{mode}] — {checked} instruments, {tot_written} bars written", by="cron")
    except Exception:
        pass
    return summary


def main():
    ap = argparse.ArgumentParser(description="Audit/backfill the Supabase price_history golden dataset.")
    ap.add_argument("--backfill", type=int, metavar="DAYS",
                    help="deep backfill window in days (e.g. 1100 ~ 3y) instead of the daily audit window")
    ap.add_argument("--lookback", type=int, default=AUDIT_LOOKBACK_DAYS,
                    help=f"daily audit window in days (default {AUDIT_LOOKBACK_DAYS})")
    ap.add_argument("--tickers", type=str, help="comma-separated subset (default: whole universe)")
    ap.add_argument("--source", type=str, default="YF", help="source label to record (default YF)")
    ap.add_argument("--slack", action="store_true", help="post the run summary to Slack")
    ap.add_argument("--no-ig", action="store_true", help="skip the IG-as-truth cross-check (YF only)")
    ap.add_argument("--max-seconds", type=int, default=None,
                    help=f"stop cleanly after this many seconds (default {MAX_SECONDS}; 0 = no limit)")
    a = ap.parse_args()
    tickers = [t.strip() for t in a.tickers.split(",") if t.strip()] if a.tickers else None
    if a.backfill:
        run("backfill", a.backfill, a.source, tickers, a.slack, use_ig=(False if a.no_ig else False),
            max_seconds=a.max_seconds)
    else:
        run("daily", a.lookback, a.source, tickers, a.slack, use_ig=(False if a.no_ig else True),
            max_seconds=a.max_seconds)


if __name__ == "__main__":
    main()
