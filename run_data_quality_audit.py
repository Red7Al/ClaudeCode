# ======================================================================================================================
# File:         run_data_quality_audit.py
# Author:       Alex Hind
# Created:      2026-06-12
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Nightly Yahoo-vs-IG price data audit (user 2026-06-12: "Consider using IG to review yahoo data on a regular basis
# each evening"). Yahoo's LSE feed contains phantom prints (RR.L fake 1,420 high vs IG's real 1,345.9 — caused a
# genuine HVF to be missed) and the epic search once mapped LAND.L to the wrong company entirely. This audit is the
# regression net for both failure classes:
#
#   1. CLOSE deviation  — Yahoo close vs IG close per day. A large deviation (>2%) means the ticker is mapped to the
#                         WRONG INSTRUMENT or wrong currency — the most dangerous data failure possible.
#   2. Phantom wicks    — Yahoo High above IG High (or Low below IG Low) by >1%: bad exchange prints that poison
#                         pivot detection. Counted per ticker over the comparison window.
#
# Coverage & budget: rotates through the UK universe (FTSE 100 + 250 — Yahoo's US feed is clean), auditing the
# least-recently-audited tickers first, ~30 daily candles each. The IG historical-price allowance is 10,000
# points/week shared with HVF validation, so the audit self-throttles: it only spends allowance above a 5,000-point
# reserve and caps each night's batch. Full UK universe coverage takes ~2 weeks per rotation.
#
# Output: rows upserted to data_quality_log; Slack summary in WEIGHT order (CRITICAL mismatches first, then by
# phantom-wick count) — CRITICAL findings go to #alerts, otherwise a digest goes to #signals. Slack is not used
# (owner 2026-10-08). Findings stay in data_quality_log and the run log for the agent to resolve; since 2026-11-06 only a
# wrong-instrument finding on a live order or position is EMAILED (_email_findings; owner: "resolve them yourself").
#
# Usage:
#   python run_data_quality_audit.py            # auto batch size from allowance
#   python run_data_quality_audit.py 10         # cap batch at 10 tickers
#   python run_data_quality_audit.py RR.L BP.L  # audit specific tickers
#
# Environment Variables Required:
#   IG_API_KEY / IG_USERNAME / IG_PASSWORD / IG_ACCOUNT_ID
#   SUPABASE_USER / SUPABASE_DB_PASSWORD
#   SLACK_ALERTS, SLACK_SIGNALS
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.4.0   2026-06-24  Alex Hind   (user 2026-06-24) Added read-only `--verify-epic TICKER...`: resolves each ticker via
#                                 get_epic() and prints the IG instrument NAME at that epic — confirms a pin maps to the
#                                 intended company end-to-end. Wired into trading-data-quality.yml (verify_epics input).
# 1.3.0   2026-06-24  Alex Hind   (user 2026-06-24) Added a read-only `--lookup-epic TICKER...` diagnostic: prints the IG
#                                 /markets search candidates (epic, expiry, type, name) for tickers whose epic mapping needs
#                                 a human pin decision (backlog: PYPL/MSTR/GLD/DJT + unmapped names). No pin, no trade — just
#                                 surfaces the options so the correct epic can be added to ig_shim._EPIC_VERIFIED_OVERRIDES.
#                                 Wired into trading-data-quality.yml via the lookup_epics input.
# 1.2.0   2026-06-12  Alex Hind   Phase 2: full-cache identity sweep EVERY night — every cached epic (all markets,
#                                 zero IG allowance) verified via ig_shim.instrument_names_match (shared with get_epic
#                                 so the rule cannot drift). Closes the ASX gap: the UK-only identity check left US/AU
#                                 tickers unguarded and the wrong-company class recurred within hours. First run caught
#                                 BNO → Bionomics Ltd (Yahoo BNO = Brent Oil Fund) — purged, never traded.
# 1.1.0   2026-06-12  Alex Hind   Identity reconciliation for audited tickers (IDENTITY_MISMATCH → #alerts).
# 1.0.0   2026-06-12  Alex Hind   Initial build — nightly rotation audit, allowance-aware, CRITICAL → #alerts.
# ======================================================================================================================

import io
import os
import sys
import logging
from datetime import datetime, timezone
from log_mask import hide, hide_in, in_actions

# Keep console output UTF-8 for direct scheduled execution.  Do not replace stdout while imported by
# the test suite or another worker: replacing pytest's capture stream closes it during teardown.
if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("data_quality_audit")

COMPARE_DAYS      = 30      # daily candles compared per ticker
ALLOWANCE_RESERVE = 5000    # never audit below this remaining IG allowance
MAX_BATCH         = 25      # hard cap per night
CLOSE_CRITICAL    = 0.02    # >2% close deviation = wrong instrument / currency
WICK_TOLERANCE    = 0.01    # Yahoo extreme beyond IG extreme by >1% = phantom


def _uk_universe() -> list:
    from run_hvf_report import FTSE100, FTSE250
    return FTSE100 + FTSE250


def _pick_batch(limit: int) -> list:
    """Least-recently-audited UK tickers first (never-audited before all others)."""
    from db_pool import get_db
    universe = _uk_universe()
    db = get_db()
    try:
        rows = db.run("select ticker, max(audit_date) from data_quality_log group by ticker")
    finally:
        db.close()
    last = {r[0]: r[1] for r in rows}
    ordered = sorted(universe, key=lambda t: (t in last, last.get(t) or ""))
    return ordered[:limit]


class IGPriceReadFailed(RuntimeError):
    """IG's price read did not happen (refused or unanswered), so the ticker was not checked (P-300)."""


def _audit_ticker(ticker: str) -> dict:
    """Compare Yahoo vs IG daily candles for one ticker. Returns the audit row dict."""
    import yfinance as yf
    from ig_shim import get_epic, get_prices_df, epic_missing_why

    row = {"ticker": ticker, "days_compared": 0, "close_max_dev_pct": None,
           "phantom_high_wicks": 0, "phantom_low_wicks": 0,
           "verdict": "NO_IG_DATA", "detail": "", "remaining": None}

    epic = get_epic(ticker)
    if not epic:
        row["verdict"] = "NO_EPIC"
        row["detail"]  = f"ticker has no IG epic: {epic_missing_why(ticker)}"
        return row

    # ── Identity reconciliation (recon register #4): the IG instrument NAME
    # must match the Yahoo company name for this ticker — catches the
    # LAND→Gladstone Land class (wrong company mapped) continuously, not just
    # at lookup time. The same name and the same match as get_epic (2026-11-06).
    try:
        from ig_shim import instrument_names_match, _yahoo_name, _is_verified_epic
        from db_pool import get_db as _gdb
        _db = _gdb()
        try:
            _r = _db.run("select description from epic_lookup where epic = :e limit 1", e=epic)
        finally:
            _db.close()
        ig_name = (_r[0][0] or "") if _r else ""
        y_name  = _yahoo_name(ticker)
        if (ig_name and y_name and not _is_verified_epic(ticker, epic)
                and not instrument_names_match(ticker, ig_name, y_name)):
            row["verdict"] = "IDENTITY_MISMATCH"
            row["detail"]  = (f"IG instrument '{ig_name}' vs Yahoo company '{y_name}' share no "
                              f"significant words — epic {epic} may map to the WRONG COMPANY")
            return row
    except Exception as e:
        log.debug(f"{hide(ticker)}: identity check skipped ({hide_in(e, ticker)})")

    ig_df, remaining = get_prices_df(epic, resolution="DAY", count=COMPARE_DAYS)
    row["remaining"] = remaining
    if ig_df.attrs.get("failed"):
        raise IGPriceReadFailed(ig_df.attrs["failed"])
    if ig_df.empty:
        return row

    y_df = yf.Ticker(ticker).history(period=f"{COMPARE_DAYS + 10}d", interval="1d")
    if y_df is None or y_df.empty:
        row["verdict"] = "NO_YAHOO_DATA"
        return row
    y_df = y_df.copy()
    y_df.index = y_df.index.tz_localize(None).normalize()

    # ── Scale normalisation: IG quotes US shares in CENTS and some instruments
    # in different units (NVDA: IG 20,100 vs Yahoo $201 → a fake "99% deviation").
    # Snap the median close ratio to the nearest power of 10 and rescale Yahoo
    # before comparing; only residual deviation is a real data problem.
    scale_note = ""
    overlap = [d for d in ig_df.index if d in y_df.index]
    if overlap:
        ig_med = float(ig_df.loc[overlap, "Close"].median())
        y_med  = float(y_df.loc[overlap, "Close"].median())
        if ig_med > 0 and y_med > 0:
            import math
            ratio = ig_med / y_med
            snapped = 10 ** round(math.log10(ratio))
            if snapped != 1:
                y_df[["Open", "High", "Low", "Close"]] *= snapped
                scale_note = f"(Yahoo rescaled ×{snapped:g} — IG quotes different units) "

    worst_close, worst_close_day = 0.0, None
    examples = []
    n = 0
    for dt, ig in ig_df.iterrows():
        if dt not in y_df.index:
            continue
        y = y_df.loc[dt]
        n += 1
        if ig["Close"] > 0:
            dev = abs(float(y["Close"]) - float(ig["Close"])) / float(ig["Close"])
            if dev > worst_close:
                worst_close, worst_close_day = dev, dt.date()
        if float(ig["High"]) > 0 and float(y["High"]) > float(ig["High"]) * (1 + WICK_TOLERANCE):
            row["phantom_high_wicks"] += 1
            examples.append(f"{dt.date()} high {float(y['High']):.1f} (Yahoo) vs {float(ig['High']):.1f} (IG)")
        if float(ig["Low"]) > 0 and float(y["Low"]) < float(ig["Low"]) * (1 - WICK_TOLERANCE):
            row["phantom_low_wicks"] += 1
            examples.append(f"{dt.date()} low {float(y['Low']):.1f} (Yahoo) vs {float(ig['Low']):.1f} (IG)")

    row["days_compared"]     = n
    row["close_max_dev_pct"] = round(worst_close * 100, 3)

    if n == 0:
        row["verdict"] = "NO_OVERLAP"
    elif worst_close > CLOSE_CRITICAL:
        row["verdict"] = "CRITICAL_MISMATCH"
        row["detail"]  = scale_note + (f"closes deviate up to {worst_close*100:.1f}% (worst {worst_close_day}) — "
                                       f"Yahoo and IG may be quoting DIFFERENT INSTRUMENTS or currencies")
    elif row["phantom_high_wicks"] + row["phantom_low_wicks"] > 0:
        row["verdict"] = "PHANTOM_WICKS"
        row["detail"]  = scale_note + "; ".join(examples[:4])
    else:
        row["verdict"] = "OK"
        row["detail"]  = scale_note.strip()
    return row


def _save(rows: list):
    from db_pool import get_db
    db = get_db()
    try:
        for r in rows:
            db.run(
                """insert into data_quality_log
                       (audit_date, ticker, days_compared, close_max_dev_pct,
                        phantom_high_wicks, phantom_low_wicks, verdict, detail)
                   values (current_date, :t, :n, :c, :ph, :pl, :v, :d)
                   on conflict (audit_date, ticker) do update
                   set days_compared = excluded.days_compared,
                       close_max_dev_pct = excluded.close_max_dev_pct,
                       phantom_high_wicks = excluded.phantom_high_wicks,
                       phantom_low_wicks = excluded.phantom_low_wicks,
                       verdict = excluded.verdict, detail = excluded.detail""",
                t=r["ticker"], n=r["days_compared"], c=r["close_max_dev_pct"],
                ph=r["phantom_high_wicks"], pl=r["phantom_low_wicks"],
                v=r["verdict"], d=r["detail"][:500])
    finally:
        db.close()


def _post_slack(rows: list, remaining):
    """Weight order: CRITICAL first, then by phantom count desc. CRITICAL → #alerts, else digest → #signals."""
    import requests
    from notify import fmt, slack_enabled
    if not slack_enabled("signals"):
        return   # Slack #signals channel disabled (user 2026-08-01)

    rank = {"IDENTITY_MISMATCH": 0, "CRITICAL_MISMATCH": 0, "PHANTOM_WICKS": 1, "NO_OVERLAP": 2,
            "NO_IG_DATA": 3, "NO_YAHOO_DATA": 3, "NO_EPIC": 4, "OK": 5}
    rows = sorted(rows, key=lambda r: (rank.get(r["verdict"], 9),
                                       -(r["phantom_high_wicks"] + r["phantom_low_wicks"])))
    critical = [r for r in rows if r["verdict"] in ("CRITICAL_MISMATCH", "IDENTITY_MISMATCH")]
    wicky    = [r for r in rows if r["verdict"] == "PHANTOM_WICKS"]
    ok_n     = sum(1 for r in rows if r["verdict"] == "OK")

    lines = []
    for r in rows:
        if r["verdict"] == "OK":
            continue
        lines.append(f"• {fmt(r['ticker'])} — *{r['verdict']}* "
                     f"(close dev {r['close_max_dev_pct'] or 0:.2f}%, "
                     f"{r['phantom_high_wicks']}+{r['phantom_low_wicks']} phantom wicks)\n"
                     f"    _{(r['detail'] or '—')[:180]}_")

    header = (f"🔍 Data Quality Audit — Yahoo vs IG broker data: "
              f"{len(rows)} tickers, {len(critical)} critical, {len(wicky)} with phantom wicks, {ok_n} clean")
    body = "\n".join(lines) if lines else "_All audited tickers matched IG broker data — no issues found._"
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": header[:150]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": body[:2900]}},
        {"type": "context",
         "elements": [{"type": "mrkdwn",
                       "text": (f"Phantom wick = Yahoo extreme beyond IG's by >1% (bad exchange print). "
                                f"Critical = closes deviate >2% (possible wrong instrument). "
                                f"IG allowance remaining: {remaining} | "
                                + datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC"))}]},
    ]
    url = os.environ.get("SLACK_ALERTS" if critical else "SLACK_SIGNALS", "")
    if url:
        try:
            requests.post(url, json={"blocks": blocks}, timeout=10)
            log.info(f"Audit summary posted to {'#alerts' if critical else '#signals'}")
        except Exception as e:
            log.error(f"Audit Slack post failed: {e}")


class IdentitySweepFailed(RuntimeError):
    """The sweep ran but its result cannot be trusted. Carries the findings so the audit still saves and emails them."""

    def __init__(self, why: str, findings: list, said: str = ""):
        super().__init__(why)
        self.findings = findings
        self.said = said or why      # as a public Actions log says it: the instruments and epics hidden


_SWEEP_STORE = "identity_sweep"     # web_json_store: the last run's counts
# Every cached epic, plus every held row (the canaries) from both tables.
_SWEEP_SQL = ("select ticker, epic, description, coalesce(order_hold, '') <> '' from epic_lookup "
              "where epic like '%.D.%' or coalesce(order_hold, '') <> '' "
              "union all select ticker, epic, description, true from epic_lookup_removed "
              "where cleared_at is null and coalesce(order_hold, '') <> ''")


def _identity_sweep_all_cached() -> list:
    """
    Recon register #4, FULL scope (ASX 2026-06-12: the UK-only identity check
    left US/AU tickers unguarded and the wrong-company class recurred within
    hours). Every cached epic, every night, judged by ig_shim.identity_verdict. Costs ZERO IG allowance. The Yahoo
    name is get_epic's own (_yahoo_name, long name first).

    Returns the findings: WRONG rows (an order_hold is written when ig_shim.IDENTITY_AUTO_HOLD is on) and NAME_REVIEW
    rows that also fail get_epic's own name match. Nothing is deleted. A row whose Yahoo name lookup did not happen
    (unreachable or rate limited) and that the epic code alone does not condemn is "could not check": counted, never a
    finding (P-95). Raises IdentitySweepFailed (with the findings)
    when a held row (canary) comes out OK, a row's check raised, UNVERIFIED plus could not check rose above the previous run, a hold
    could not be written, or the previous or new counts could not be read or saved.
    """
    from collections import Counter
    from db_pool import get_db
    import ig_shim
    import web_store

    db = get_db()
    try:
        cached = db.run(_SWEEP_SQL)
    finally:
        db.close()
    findings, failures, tally = [], [], Counter()
    canaries = caught = could_not = 0
    unchecked_rows = []             # rows whose check raised: named in the failure, so the website keeps which
    for t, e, d, held in cached:
        canaries += bool(held)
        try:
            y = ig_shim._yahoo_name(t)   # '' for FX/index/commodity tickers, and whenever Yahoo does not answer
            down = str(ig_shim._YNAME_WHY.get(t, "")).startswith(ig_shim._WHY_UNREACHABLE)
            # No name because Yahoo never answered: only the rules that need no name (_wrong_market without one) stand.
            verdict = ("COULD_NOT_CHECK" if down and not ig_shim._wrong_market(t, e)
                       else ig_shim.identity_verdict(t, e, d, y))
            review = verdict == "NAME_REVIEW" and not ig_shim.instrument_names_match(t, d, y)
        except Exception as exc:
            log.error(f"Identity sweep: {hide(t)} ({hide(e)}) could not be checked: {type(exc).__name__}: {hide_in(exc, t, e, d)}"
                      + (" -- the first 10 such instruments are named in the sweep's failure text on the admin Batch "
                         "Activity row" if in_actions() else ""))
            unchecked_rows.append(t)
            continue
        if verdict == "COULD_NOT_CHECK":
            could_not += 1          # a held row here counts in canaries but is not claimed as caught
            continue
        tally[verdict] += 1
        if held:
            if verdict == "OK":
                failures.append(f"canary {t} ({e}) came out OK")
            else:
                caught += 1
        if verdict != "WRONG" and not review:
            continue
        what = "WRONG instrument" if verdict == "WRONG" else "name does not match, needs review"
        findings.append({"ticker": t, "days_compared": 0, "close_max_dev_pct": None,
                         "phantom_high_wicks": 0, "phantom_low_wicks": 0,
                         "verdict": "IDENTITY_MISMATCH",
                         "detail": (f"epic {e} ('{d}') fails the epic code rules for {t}; the Yahoo name could not be "
                                    f"checked — {what}" if down else
                                    f"epic {e} is '{d}' but Yahoo says {t} is '{y}' — {what}")})
        log.error(f"Identity sweep: {hide(t)} → {hide(e)} ('{hide(d)}') vs Yahoo '{hide(y)}' — {verdict}"
                  + (" -- the instrument is named in this run's data_quality_log row" if in_actions() else ""))
        if verdict == "WRONG" and not held:
            try:
                ig_shim.hold_wrong_identity(t, e, f"epic {e} ('{d}') is not {t} ('{y}')")
            except Exception as exc:
                # Type only in the failure: it reaches Batch Activity on the website. The full error is in the run log.
                log.error(f"Identity sweep: the order hold for {hide(t)} could not be written: {type(exc).__name__}: "
                          f"{hide_in(exc, t, e, d, y)}")
                failures.append(f"the order hold for {t} could not be written ({type(exc).__name__})")

    if unchecked_rows:    # first in the text: Batch Activity keeps only its first 300 characters
        failures.insert(0, f"could not be checked ({len(unchecked_rows)}): {', '.join(unchecked_rows[:10])}")
    checked = sum(tally.values())
    summary = (f"checked {checked} of {len(cached)}: WRONG {tally['WRONG']}, NAME_REVIEW {tally['NAME_REVIEW']}, "
               f"UNVERIFIED {tally['UNVERIFIED']}, OK {tally['OK']}; could not check (Yahoo unreachable) {could_not}; "
               f"canaries {caught}/{canaries}")
    log.info(f"Identity sweep: {summary}")
    if checked + could_not < len(cached):
        failures.append(f"only {checked} of {len(cached)} rows were checked")
    unchecked = tally["UNVERIFIED"] + could_not     # stored as "unverified", the same total as before P-95
    available, previous = web_store.read_json_store(_SWEEP_STORE)
    if not available:
        failures.append("the previous run's UNVERIFIED count could not be read from web_json_store")
    elif previous and unchecked > previous["unverified"]:
        failures.append(f"UNVERIFIED or could not check rose from {previous['unverified']} to {unchecked} "
                        f"(Yahoo was unreachable for {could_not} rows)")
    if not web_store.save_json_store(_SWEEP_STORE, {"unverified": unchecked, "summary": summary}):
        failures.append("this run's counts could not be saved to web_json_store")
    if failures:
        why = "; ".join(failures)
        said = hide_in(why, *(value for row in cached for value in row[:2]))
        log.error(f"Identity sweep FAILED: {said}")
        raise IdentitySweepFailed(why, findings, said)
    return findings


def _pin_sweep() -> list:
    """A pinned ticker's cached epic_lookup row that is not its pin (2026-10-27). get_epic returns the pin, but the
    epic->ticker maps and the readers that take epic_lookup directly use the row. MEASURED 2026-10-27: 8 of the 11
    pinned tickers' rows were another instrument (GLD on NewGold, MSTR on a Morningstar ETF, PYPL on a YieldMax ETF).
    Zero IG allowance."""
    from db_pool import get_db
    from ig_shim import _EPIC_VERIFIED_OVERRIDES as pins
    db = get_db()
    try:
        cached = db.run("select ticker, epic, description from epic_lookup where ticker = any(:t)", t=list(pins)) or []
    finally:
        db.close()
    findings = [{"ticker": t, "days_compared": 0, "close_max_dev_pct": None,
                 "phantom_high_wicks": 0, "phantom_low_wicks": 0, "verdict": "PIN_MISMATCH",
                 "detail": f"epic_lookup has {e} ('{d}') but the verified pin is {pins[t]}"}
                for t, e, d in cached if e != pins[t]]
    log.info(f"Pin sweep: {len(cached)} of {len(pins)} pinned tickers cached, {len(findings)} not on their pin")
    return findings


def _lookup_epics(tickers: list):
    """Read-only IG /markets search (user 2026-06-24): print every candidate market for each ticker
    so the correct epic can be picked for a human pin (ig_shim._EPIC_VERIFIED_OVERRIDES). Never trades,
    never writes. The same scoring get_epic uses is shown so the auto-pick is visible alongside."""
    from ig_shim import session
    for t in tickers:
        try:
            data = session.get("/markets", params={"searchTerm": t}, version="1")
            mkts = data.get("markets", [])
            log.info(f"=== {hide(t)}: {len(mkts)} IG candidate(s) (showing up to 15) ===")
            for m in mkts[:15]:
                print(f"  {t:<8} epic={str(m.get('epic')):<30} expiry={str(m.get('expiry','?')):<6} "
                      f"type={str(m.get('instrumentType','?')):<12} "
                      f"status={str(m.get('marketStatus','?')):<10} {m.get('instrumentName','')}")
        except Exception as e:
            log.error(f"{hide(t)}: IG /markets search failed — {hide_in(e, t)}")


def _verify_epics(tickers: list):
    """Read-only end-to-end pin check (user 2026-06-24): for each ticker, run get_epic() then read
    the IG instrument NAME at that epic, so a pin is confirmed to resolve to the intended company.
    No trade, no write."""
    from ig_shim import get_epic, session, epic_missing_why
    for t in tickers:
        try:
            epic = get_epic(t)
            if not epic:
                print(f"  {t:<8} -> (no epic resolved: {epic_missing_why(t)})")
                continue
            mkt  = session.get(f"/markets/{epic}", version="3")
            name = (mkt.get("instrument", {}) or {}).get("name", "?")
            status = (mkt.get("snapshot", {}) or {}).get("marketStatus", "?")
            print(f"  {t:<8} -> {epic:<28} [{status}] {name}")
        except Exception as e:
            log.error(f"{hide(t)}: verify failed — {hide_in(e, t)}")


# Absurd-outcome sweep (user 2026-08-16: "the status of 9844% growth is nonsense ... continue with
# price checks each night to flush these out"). Costs no IG allowance -- pure SQL over squeeze_history.
#
# The existing audit compares our prices against IG tick by tick, which catches a wrong CANDLE. It cannot
# catch a setup whose GEOMETRY is impossible, and that is what produced 9844%: a stop placed a fraction
# of a percent from entry inflates R:R, inflates the recorded return against a trivial risk, and then
# compounds. Those are now excluded from the analysis population at read time (server.py _sqa_all_rows),
# but exclusion is a bandage -- the rows are still being WRITTEN, so they are still worth reporting.
_ABSURD_RETURN_PCT = 300.0        # a single squeeze returning more than this is a data fault, not a win
# The tight-stop bound is config.TIGHT_STOP_MIN_PCT, imported at use, NOT copied here. It was a literal
# 0.5 until 2026-09-13 — a third copy of one number, in the audit whose whole job is to catch geometry
# nobody else caught. Raising the constant would have quietly stopped this sweep reporting the rows it
# newly forbade, which is the failure mode an audit is least able to survive.


def _absurd_outcomes(days: int = 400) -> list:
    """Rows in squeeze_history whose numbers cannot be true. Read-only; returns dicts for the digest."""
    # Hard imports, no numeric fallbacks. Both carried `except: <literal>` until 2026-09-13, so a config
    # import hiccup would have left this sweep auditing against the OLD bounds and reporting a clean
    # night -- the one outcome an audit must never produce by accident.
    from config import MAX_RISK_REWARD as _max_rr
    from config import TIGHT_STOP_MIN_PCT as _min_stop_pct
    out = []
    try:
        from db_pool import get_db
        db = get_db()
        try:
            rows = db.run(
                "select ticker, market, triggered_date, outcome, return_pct, risk_reward, "
                "       entry_level, stop_level, target_level, hvf_type "
                "  from squeeze_history "
                " where triggered_date >= (current_date - make_interval(days => :d)) "
                "   and entry_level is not null and stop_level is not null and entry_level <> 0",
                d=days) or []
        finally:
            db.close()
    except Exception as exc:
        log.warning(f"absurd-outcome sweep skipped: {exc}")
        return out

    for tk, mkt, td, oc, ret, rr, entry, stop, target, side in rows:
        faults = []
        entry, stop = float(entry), float(stop)
        stop_pct = abs(entry - stop) / abs(entry) * 100.0
        bull = str(side or "").upper().startswith("BULL")
        if ret is not None and abs(float(ret)) > _ABSURD_RETURN_PCT:
            faults.append(f"return {float(ret):+.0f}%")
        if rr is not None and float(rr) > _max_rr:
            faults.append(f"R:R {float(rr):.1f} > {_max_rr:g}")
        if stop_pct < _min_stop_pct:
            faults.append(f"stop {stop_pct:.2f}% from entry")
        # Geometry that cannot be right whatever the prices did: a long stopped above its entry, or
        # targeting below it (and the mirror for a short). Cheap, and it catches a whole class the
        # numeric bounds never would.
        if bull and stop > entry:
            faults.append("BULL stop above entry")
        if (not bull) and stop < entry:
            faults.append("BEAR stop below entry")
        if target is not None:
            target = float(target)
            if bull and target < entry:
                faults.append("BULL target below entry")
            if (not bull) and target > entry:
                faults.append("BEAR target above entry")
        if faults:
            out.append({"ticker": tk, "market": mkt or "", "triggered_date": str(td or ""),
                        "outcome": oc or "", "faults": faults})
    out.sort(key=lambda r: (-len(r["faults"]), r["ticker"]))
    return out


_EMAILED_VERDICTS = ("PIN_MISMATCH", "IDENTITY_MISMATCH", "CRITICAL_MISMATCH")


def _live_tickers() -> set:
    """Tickers with a live working order or a tracked open position -- ig_shim.live_tickers, the one definition
    (get_epic's alerts use it too)."""
    from ig_shim import live_tickers
    return live_tickers()


def _email_findings(rows: list) -> bool:
    """Email only a wrong-instrument finding on a live order or position -- owner 2026-11-06: "I am still getting email
    each night about 100's of instruments - please resolve them yourself - I do not plan to pick these up". Every other
    finding stays in data_quality_log and the run log for the agent. Nothing to report, nothing sent. If the live set
    cannot be read the run carries on, like the pin and absurd sweeps: the error is logged for the agent, not emailed."""
    critical = [r for r in rows if r.get("verdict") in _EMAILED_VERDICTS]
    if critical:
        try:
            live = _live_tickers()
        except Exception as e:
            log.error(f"{len(critical)} finding(s) not checked against live orders: {e}")
            return False
        critical = [r for r in critical if r["ticker"] in live]
    if not critical:
        return False
    lines = []
    for v in _EMAILED_VERDICTS:
        hits = [r for r in critical if r["verdict"] == v]
        if hits:
            lines.append(f"{v} -- {len(hits)}")
            lines += [f"  {r['ticker']}: {r.get('detail') or ''}" for r in hits]
            lines.append("")
    subject = f"Data Quality Audit: {len(critical)} wrong-instrument finding(s) on a live order or position"
    from trade_email import send_simple_email
    sent = send_simple_email(subject=subject, text="\n".join(lines), kind="data_quality")
    log.info(f"Audit findings email {'sent' if sent else 'FAILED'}: {subject}")
    return sent


def _post_absurd_slack(fresh: list, backlog: int, window_days: int) -> None:
    from notify import slack_enabled                      # every direct poster must ask (memory rule)
    if not slack_enabled("alerts"):
        return
    import os
    import requests
    url = os.environ.get("SLACK_ALERTS", "")
    if not url:
        return
    top = fresh[:15]
    lines = [f"*Absurd squeeze outcomes* — {len(fresh)} NEW row(s) in the last {window_days} days "
             f"whose numbers cannot be true."]
    lines += [f"• `{r['ticker']}` {r['triggered_date']} {r['outcome']} — {', '.join(r['faults'])}"
              for r in top]
    if len(fresh) > len(top):
        lines.append(f"…and {len(fresh) - len(top)} more new.")
    lines.append(f"_{backlog} such rows exist in the last 400 days. They are excluded from Best Settings "
                 "and Back Test at read time, but are still being written._")
    try:
        requests.post(url, json={"text": "\n".join(lines)}, timeout=10)
    except Exception as exc:
        log.warning(f"absurd-outcome Slack post failed: {exc}")


# ======================================================================================================
# FIELD COVERAGE, and why it reports itself.
#
# user 2026-09-06: "it's very dull for me to keep reporting missing data - you need to manage this".
#
# Over one session the account owner reported blank sector, blank market cap, and blank VWAP / ATR /
# VolumeScore. Every one was found by a person looking at a screen. Nothing measured the fields the site
# actually renders, so a coverage regression was invisible until somebody noticed a dash.
#
# This measures the columns a reader sees, on the whole published universe, and compares each against the
# LAST RUN rather than a fixed threshold. Absolute thresholds are the wrong tool here: sector is ~88% and
# will never be 100% (Yahoo does not classify closed-end investment trusts, and bonds, FX, commodities
# and indices have no sector at all), so a fixed bar either sits below the noise and never fires, or sits
# above it and cries wolf every morning. A DROP is the signal -- it means something that used to resolve
# has stopped.
# ======================================================================================================

# Field -> (how to read it off a record, whether a blank is ever legitimate for this market)
_NEVER_HAS_SECTOR = {"Government Bonds", "FX", "Commodities", "Indices", "Crypto"}
_COVERAGE_DROP_ALERT = 0.02      # 2 percentage points; below this is ordinary day-to-day movement


def _audit_field_coverage(alert: bool = True) -> dict:
    """Coverage of the fields the site renders, compared with the previous run."""
    from hvf_web import server
    import web_store

    snap = server._load_snapshot()
    records = snap.get("records") or []
    if not records:
        raise RuntimeError("field coverage audit requires the daily scanner snapshot")

    try:
        mcaps = server._mcap_map() or {}
    except Exception as exc:
        log.warning("market caps unavailable for the coverage audit: %s", exc)
        mcaps = {}

    def applicable(field, rec):
        # A blank that is CORRECT must not count against coverage, or the number drifts down for a
        # reason nobody can act on and the alert becomes noise.
        if field == "sector":
            return (rec.get("market") or "") not in _NEVER_HAS_SECTOR
        return True

    fields = {"name": lambda r: r.get("name"),
              "market": lambda r: r.get("market"),
              "sector": lambda r: r.get("sector"),
              "location": lambda r: r.get("location"),
              "mcap": lambda r: mcaps.get(r.get("ticker"))}

    coverage, examples = {}, {}
    for field, read in fields.items():
        rows = [r for r in records if applicable(field, r)]
        blank = [r for r in rows if read(r) in (None, "", 0)]
        coverage[field] = {"applicable": len(rows), "present": len(rows) - len(blank),
                           "pct": round(100.0 * (len(rows) - len(blank)) / len(rows), 2) if rows else None}
        examples[field] = [{"ticker": r.get("ticker"), "name": r.get("name"), "market": r.get("market")}
                           for r in blank[:20]]

    prev = web_store.load_json_store("field_coverage_audit") or {}
    prev_cov = (prev.get("coverage") or {}) if isinstance(prev, dict) else {}
    prev_rows = (prev.get("rows") or 0) if isinstance(prev, dict) else 0

    # Coverage is a percentage of APPLICABLE rows, so it survives the universe growing by a few
    # instruments. It does not survive the universe changing SHAPE: a run against a partial or stale
    # snapshot has a different market mix, and comparing across that measures the mix, not a regression.
    # Drops are still recorded either way -- they are just not alerted on, because an alert nobody can
    # act on is how a channel stops being read.
    comparable = bool(prev_rows) and abs(len(records) - prev_rows) <= 0.10 * prev_rows
    if prev_rows and not comparable:
        log.warning("previous coverage was measured over %d rows and this run has %d; "
                    "recording the numbers but not alerting on the difference", prev_rows, len(records))

    drops = []
    for field, now in coverage.items():
        was = (prev_cov.get(field) or {}).get("pct")
        if was is None or now["pct"] is None:
            continue
        if was - now["pct"] >= _COVERAGE_DROP_ALERT * 100:
            drops.append({"field": field, "was": was, "now": now["pct"],
                          "lost": round(was - now["pct"], 2)})

    report = {"audit_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "rows": len(records), "coverage": coverage, "blank_examples": examples,
              "drops": drops, "previous_rows": prev_rows,
              "previous_date": prev.get("audit_date") if isinstance(prev, dict) else None}
    if not web_store.save_json_store("field_coverage_audit", report):
        raise RuntimeError("field coverage audit could not be persisted")
    log.info("Field coverage: %s", {k: v["pct"] for k, v in coverage.items()})
    report["comparable"] = comparable
    if drops:
        log.error("COVERAGE DROPPED: %s", drops)
        if alert and comparable:
            _post_coverage_slack(drops, coverage)
    return report


def _post_coverage_slack(drops: list, coverage: dict) -> None:
    from notify import slack_enabled                      # every direct poster must ask (memory rule)
    if not slack_enabled("alerts"):
        return
    import os
    import requests
    url = os.environ.get("SLACK_ALERTS", "")
    if not url:
        return
    lines = ["*Published field coverage has DROPPED* — something that used to resolve has stopped."]
    lines += [f"• `{d['field']}` {d['was']}% → {d['now']}% (lost {d['lost']} points)" for d in drops]
    lines.append("_Full coverage: " + ", ".join(f"{k} {v['pct']}%" for k, v in coverage.items()) + "_")
    try:
        requests.post(url, json={"text": "\n".join(lines)}, timeout=10)
    except Exception as exc:
        log.warning(f"coverage Slack post failed: {exc}")


def _audit_generated_tables() -> dict:
    """Do the GENERATED lookup tables still describe reality?

    Two of them are produced by a generator and then committed, and each ships with a `--check` mode that
    fails when it has drifted. Neither check was invoked by anything: the data dictionary's only caller was
    a live_state test, which CI deselects, so it had never run outside a developer's terminal. That is this
    repository's signature defect -- correct, tested code that nothing calls -- applied to the very guards
    meant to catch drift, and adding market_hours without wiring its check would have made a third.

    What each one catches:
      * market_hours   -- a market added to the universe whose exchange has no session, which would make
                          the auto-closer silently treat it as never closing. The 205 instruments missing
                          from the first version went unnoticed for exactly this reason.
      * data dictionary -- a migration that changed the schema without regenerating the skill.

    Reported, never fatal: this runs inside the daily chain and a documentation drift must not cost the
    chain its remaining steps.
    """
    out = {}
    for name, module, args in (("market hours", "market_hours", ["--check"]),
                               ("data dictionary", "build_data_dictionary", ["--check"])):
        try:
            import runpy
            import sys as _sys
            argv = _sys.argv
            _sys.argv = [module + ".py"] + args
            try:
                runpy.run_module(module, run_name="__main__")
                out[name] = {"ok": True, "detail": "up to date"}
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
                out[name] = {"ok": code == 0, "detail": f"exit {code}"}
            finally:
                _sys.argv = argv
        except Exception as exc:
            # An unavailable check is not a passing check, and must not read like one.
            out[name] = {"ok": False, "detail": f"could not run: {exc}"}
        log.info("generated table %s: %s", name, out[name])
    stale = [n for n, r in out.items() if not r["ok"]]
    if stale:
        _post_generated_tables_slack(stale, out)
    # Which instruments can never be volume-judged in a closing window, and so can never be auto-closed
    # (user 2026-09-07: "if there is no volume information returned for a subset of data then these cannot
    # be judged. A warning should be available in the system logs to highlight this"). Reported every day
    # rather than discovered: the closer leaving a position alone looks exactly like the closer approving
    # it, and only this says which it was.
    blind = {}
    try:
        import market_hours
        import run_hvf_report
        universe = [t for ts in run_hvf_report.UNIVERSE.values() for t in ts]
        blind = {"exchanges": market_hours.unjudgeable_exchanges(),
                 "instruments": len(market_hours.unjudgeable_instruments(universe))}
        if blind["exchanges"]:
            log.warning("closing-window volume is unavailable for %d exchange(s) covering %d "
                        "instrument(s); these can never be auto-closed: %s",
                        len(blind["exchanges"]), blind["instruments"],
                        ", ".join(sorted(blind["exchanges"])))
    except Exception as exc:
        log.warning("could not determine unjudgeable exchanges: %s", exc)
    return {"checks": out, "stale": stale, "unjudgeable": blind}


def _post_generated_tables_slack(stale: list, detail: dict) -> None:
    from notify import slack_enabled                      # every direct poster must ask (memory rule)
    if not slack_enabled("alerts"):
        return
    import os
    import requests
    url = os.environ.get("SLACK_ALERTS", "")
    if not url:
        return
    lines = ["*A generated lookup table has drifted from its source.*"]
    for name in stale:
        lines.append(f"• {name}: {detail[name]['detail']}")
    lines.append("_Regenerate: `python market_hours.py --refresh` / `python build_data_dictionary.py`_")
    try:
        requests.post(url, json={"text": "\n".join(lines)}, timeout=10)
    except Exception as exc:
        log.warning(f"generated-table Slack post failed: {exc}")


def _audit_current_instrument_metrics() -> dict:
    """Audit RVOL/VWAP/ATR coverage for EVERY current snapshot row.

    A current bar with no reported volume is not made up: RVOL falls back to the latest usable volume
    bar in server._live_instrument_metrics.  The small remaining equity set is given one bounded
    write-through history repair attempt; failures are persisted as evidence for follow-up rather than
    becoming a silent dash in Instruments.
    """
    from collections import Counter
    from datetime import date, timedelta
    from hvf_web import server
    import price_store
    import web_store

    snap = server._load_snapshot()
    if not snap.get("records"):
        # This audit is meaningful only in the scanner worker after it has built a snapshot.  Persisting
        # an empty green report from the standalone nightly price-audit runner would conceal the fact
        # that no instrument rows were assessed.
        raise RuntimeError("current instrument metric audit requires the daily scanner snapshot")
    metrics = server._live_instrument_metrics(snap)
    repairable = [r for r in snap.get("records", [])
                  if metrics.get(r.get("ticker"), {}).get("status")
                  in ("no_price_history", "insufficient_volume_history")]
    repairs = {}
    # Never turn a data-quality check into an uncontrolled full-universe provider pull.  The normal
    # scanner owns daily ingestion; this is limited to the explicit exception set.
    for row in repairable[:50]:
        ticker = row.get("ticker")
        if not ticker:
            continue
        try:
            frame = price_store.get_bars_or_fetch(
                ticker, ticker, date.today() - timedelta(days=365 * 3), date.today() + timedelta(days=1),
                source="metric-completeness-backfill", stale_days=1)
            repairs[ticker] = 0 if frame is None else int(len(frame))
        except Exception as exc:
            repairs[ticker] = f"repair failed: {exc}"[:180]

    # The repair may have upserted bars, so do not reuse an in-process cache built before it.
    server._LIVE_INSTRUMENT_METRICS_CACHE.update(gen=None, data={})
    metrics = server._live_instrument_metrics(snap)
    statuses = Counter((metrics.get(r.get("ticker")) or {}).get("status", "not_calculated")
                       for r in snap.get("records", []))
    unresolved = [{"ticker": r.get("ticker"), "name": r.get("name"),
                   "market": r.get("market"),
                   "status": (metrics.get(r.get("ticker")) or {}).get("status", "not_calculated")}
                  for r in snap.get("records", [])
                  if (metrics.get(r.get("ticker")) or {}).get("status")
                  in ("no_price_history", "insufficient_volume_history")]
    not_applicable = {"no_reported_volume", "delisted"}
    missing_vwap_rows = [{"ticker": r.get("ticker"), "name": r.get("name"),
                          "status": (metrics.get(r.get("ticker")) or {}).get("status")}
                         for r in snap.get("records", [])
                         if (metrics.get(r.get("ticker")) or {}).get("above_vwap") is None
                         and (metrics.get(r.get("ticker")) or {}).get("status") not in not_applicable]
    missing_atr_rows = [{"ticker": r.get("ticker"), "name": r.get("name"),
                         "status": (metrics.get(r.get("ticker")) or {}).get("status")}
                        for r in snap.get("records", [])
                        if (metrics.get(r.get("ticker")) or {}).get("atr_expanding") is None
                        and (metrics.get(r.get("ticker")) or {}).get("status") not in not_applicable]
    missing_vwap, missing_atr = len(missing_vwap_rows), len(missing_atr_rows)
    report = {"audit_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "rows": len(snap.get("records", [])), "metric_statuses": dict(statuses),
              "missing_vwap": missing_vwap, "missing_atr": missing_atr,
              "missing_vwap_rows": missing_vwap_rows, "missing_atr_rows": missing_atr_rows,
              "not_applicable": [{"ticker": r.get("ticker"), "name": r.get("name"),
                                  "status": (metrics.get(r.get("ticker")) or {}).get("status")}
                                 for r in snap.get("records", [])
                                 if (metrics.get(r.get("ticker")) or {}).get("status") in not_applicable],
              "unresolved": unresolved, "repair_attempts": repairs}
    if not web_store.save_json_store("current_instrument_metric_audit", report):
        raise RuntimeError("current instrument metric audit could not be persisted")
    log.info("Current metric audit: %s; unresolved equity rows=%s; VWAP missing=%s; ATR missing=%s",
             dict(statuses), len(unresolved), missing_vwap, missing_atr)
    return report


def main():
    args = sys.argv[1:]
    if args == ["--coverage-only"]:
        _audit_field_coverage()
        return
    if args == ["--current-metrics-only"]:
        _audit_current_instrument_metrics()
        # Runs in the SAME step, so the fields a reader sees are measured every day the metrics are --
        # a second workflow entry is one more thing that can quietly stop being called.
        try:
            _audit_field_coverage()
        except Exception as exc:
            log.error("field coverage audit failed: %s", exc)
        # Same step again, same reasoning: a separate workflow entry is one more thing that can quietly
        # stop being called, which is the exact failure these two checks exist to catch.
        try:
            _audit_generated_tables()
        except Exception as exc:
            log.error("generated-table audit failed: %s", exc)
        return
    # Epic-lookup diagnostic — run BEFORE the audit-batch parsing so it never triggers a price audit.
    if args and args[0] == "--lookup-epic":
        _lookup_epics(args[1:])
        return
    if args and args[0] == "--verify-epic":
        _verify_epics(args[1:])
        return
    if args and not args[0].isdigit():
        batch = args
    else:
        cap = int(args[0]) if args else MAX_BATCH
        batch = _pick_batch(cap)

    log.info(f"Auditing {len(batch)} tickers (30 daily candles each vs IG)...")
    rows, remaining = [], None
    # ONE login attempt for the batch, not one per ticker (owner 2026-10-18; ig_shim.login_for_job). An ig_shim that
    # cannot be imported skips only the IG comparison; the identity and absurd-outcome sweeps still run.
    ig_skipped, ig_login_note, not_checked = 0, None, []
    failed_reads, batch_size = [], len(batch)      # the cause of each IG price read that did not happen
    if batch:
        try:
            from ig_shim import login_for_job
            ig_login_note = login_for_job("Data Quality Audit")
        except Exception as e:
            log.error(f"ig_shim unavailable ({type(e).__name__}: {e})")
            ig_login_note = f"IG LOGIN ERROR ({type(e).__name__})"
        if ig_login_note:
            log.error(f"{ig_login_note} - the {len(batch)}-ticker IG comparison is skipped this run")
            ig_skipped, batch = len(batch), []
    for ticker in batch:
        try:
            r = _audit_ticker(ticker)
            remaining = r.pop("remaining", None) or remaining
            rows.append(r)
            log.info(f"  {hide(ticker):<8} {r['verdict']:<18} close_dev={r['close_max_dev_pct']}% "
                     f"wicks={r['phantom_high_wicks']}+{r['phantom_low_wicks']}")
            if remaining is not None and remaining < ALLOWANCE_RESERVE:
                log.warning(f"IG allowance {remaining} below {ALLOWANCE_RESERVE} reserve — stopping batch early")
                break
        except Exception as e:
            not_checked.append(ticker)     # no row: a lookup that did not happen is not a verdict (P-95)
            if isinstance(e, IGPriceReadFailed):
                failed_reads.append(str(e))
                why = f"IG price read failed: {e}"
            else:
                why = f"{type(e).__name__}: {hide_in(e, ticker)}"
            log.warning(f"  {hide(ticker)}: could not check — {why}"
                        + (" -- the first 10 such instruments are named in the admin Batch Activity row" if in_actions()
                           else ""))
    price_failure = None
    if failed_reads:
        price_failure = (f"{len(failed_reads)} of {batch_size} tickers not checked, IG price read failed "
                         f"({'; '.join(sorted(set(failed_reads)))})")
        log.error(f"Price check FAILED: {price_failure}")

    # Phase 2 — full-cache identity sweep (every cached epic, every market;
    # zero IG allowance). Runs after the price rotation so its findings join
    # the same weight-ordered digest.
    sweep_failure = sweep_said = None      # sweep_said goes to the log, sweep_failure to the website
    try:
        rows.extend(_identity_sweep_all_cached())
    except IdentitySweepFailed as e:
        rows.extend(e.findings)
        sweep_failure, sweep_said = str(e), e.said      # the rest of the audit still runs; the run fails at the end
    try:
        rows.extend(_pin_sweep())
    except Exception as e:
        log.error(f"pin sweep failed: {e}")

    if rows:
        _save(rows)
        _post_slack(rows, remaining)

    # Absurd-outcome sweep — no IG allowance, so it runs even when the price batch stopped early.
    # Log what is NEW (no longer emailed, 2026-11-06). The backlog is ~1,800 rows; re-listing it nightly would be noise that
    # trains everyone to ignore the channel; it is carried as a single number so a rising trend is still
    # visible. Roughly 1-2 genuinely new rows appear per day, which is an alert worth reading.
    import datetime as _dt
    _WINDOW_DAYS = 2
    bad = _absurd_outcomes()
    cutoff = _dt.date.today() - _dt.timedelta(days=_WINDOW_DAYS)
    fresh = [r for r in bad if r["triggered_date"]
             and _dt.date.fromisoformat(r["triggered_date"][:10]) >= cutoff]
    if bad:
        log.warning(f"Absurd outcomes: {len(fresh)} new in {_WINDOW_DAYS}d, {len(bad)} in 400d"
                    + (" -- the first 10 new ones are named on this run's admin Batch Activity row (the rows are in "
                       "squeeze_history)" if fresh and in_actions() else ""))
        for r in fresh[:20]:
            log.warning(f"  {hide(r['ticker']):<10} {r['triggered_date']} {r['outcome']:<10} "
                        f"{', '.join(r['faults'])}")
    else:
        log.info("Absurd outcomes: none")
    if fresh:
        _post_absurd_slack(fresh, len(bad), _WINDOW_DAYS)
    _email_findings(rows)

    log.info(f"Audit complete: {len(rows)} tickers, {len(not_checked)} could not be checked, "
             f"allowance remaining {remaining}")
    try:   # record this run in the web app's Batch Activity (user 2026-08-11, P-12)
        from web_store import append_batch
        append_batch("cron-job.org", f"Data quality audit — {len(rows)} ticker(s)"
                     + (f"; {ig_login_note} - {ig_skipped} IG comparisons skipped" if ig_skipped else "")
                     + (f"; could not check {len(not_checked)}: {', '.join(not_checked[:10])}" if not_checked else "")
                     + (f"; price check FAILED: {price_failure[:300]}" if price_failure else "")
                     + (f"; identity sweep FAILED: {sweep_failure[:300]}" if sweep_failure else "")
                     + (f"; {len(fresh)} new absurd outcome(s): {', '.join(r['ticker'] for r in fresh[:10])}"
                        if fresh else ""),
                     by="cron")
    except Exception:
        pass
    failures = [f"{check} FAILED: {why}" for check, why in
                (("price check", price_failure), ("identity sweep", sweep_said)) if why]
    if failures:
        raise SystemExit("; ".join(failures))


if __name__ == "__main__":
    main()
