# ======================================================================================================================
# File:         ig_shim.py
# Author:       Alex Hind
# Created:      2026-05-30
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# IG API execution shim for the EndToEndTrading system.
# Pure execution layer — contains NO trading decision logic.
# All decisions are made upstream by the Claude Cloud Routines.
#
# Responsibilities:
#   - IG API session management (authentication, token refresh)
#   - Opening and closing CFD positions via IG OTC API
#   - Circuit breaker enforcement (daily loss limit, max positions, spread)
#   - Epic lookup with Supabase cache and IG search fallback
#   - Trade and P&L logging to Supabase
#   - Trailing stop updates
#   - Health check / connectivity verification
#
# All credentials are loaded exclusively from environment variables.
# No credentials are ever written to this file or any log.
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# P-396   2026-12-28              (owner "8 - yes") "Max trades per instrument / day" is enforced before every new IG order
#                                 (market, working order, WATCHING promotion), per account, ticker and UTC day, at
#                                 min(saved, 5). An unreadable setting or count sends nothing and emails the holder.
# P-375   2026-12-28              place_working_order refuses the order, and emails the account holder, when our record of open
#                                 positions or pending orders cannot be read (was: a warning, and the order was placed).
# P-175   2026-12-18              get_open_positions / get_working_orders return a list only when IG answered 200 with a list
#                                 at the key; a 404 or a 200 without it raises IGReadUnproven (was: read as "none").
#                                 tickers_for_epics logs a counts-only warning for epics not in epic_lookup.
# P-127   2026-12-14              (owner 2026-12-14) IG's block page refuses one runner, not every job: see "Login pause".
# 1.23.0  2026-07-03  Alex Hind   (user 2026-07-03, #11) Per-user live routing for the LOCAL web server: acting_session
#                                 (login) context manager swaps the module-global `session` to that login's own session
#                                 under _IG_LOCK for one operation (owner = no-op; non-owner w/o creds RAISES). /api/place-
#                                 order wraps placement in it; /api/positions read serialised under the same lock. Actions
#                                 monitors (separate process) unaffected. Remaining: per-login engine config + a real 2nd-
#                                 account demo test before enabling a second live trader.
# 1.22.0  2026-07-03  Alex Hind   (user 2026-07-03 "each user must use their own IG credentials") IGSession is now
#                                 credential-parameterizable (defaults to env creds — global singleton byte-identical);
#                                 _resolve_ig_creds(login) reads a login's own IG creds from web_users; session_for(login)
#                                 pools a per-login session and returns None for a non-owner with no creds (won't trade on
#                                 another account). Enabling layer only — live bridge/monitor routing + demo test still to do.
# 1.21.0  2026-07-03  Alex Hind   (user 2026-07-03, Config tab) Per-source trade-execution toggles: open_trade and
#                                 place_hvf_order_from_sig check config_store.monitor_enabled(session) — a source
#                                 switched off scans/reports but places nothing. Gate fails OPEN on config errors.
# 1.20.0  2026-06-29  Alex Hind   (user 2026-06-29) Bridge tuning: WO_PROXIMITY_PCT 1.0 -> 1.5 (place the IG working
#                                 order once price is within 1.5% of entry) and a new WO_MIN_QUALITY=50 floor in
#                                 place_hvf_order_from_sig — a setup only becomes a live IG order when Quality > 50.
# 1.19.0  2026-06-26  Alex Hind   (user 2026-06-26) New describe_size_skip() — THE single source for the size<=0 Slack
#                                 wording ("give a better explanation in slack"). Distinguishes a margin DEFICIT (free
#                                 balance < 0 → nothing trades until a position closes / funds added) from an IG-minimum
#                                 unaffordable instrument (needs ~£X free MARGIN — a deposit, not trade value) from a generic
#                                 zero-size (stop/epic). Keeps the needles notify classes on. Working-order path + run_session
#                                 both delegate here.
# 1.18.0  2026-06-26  Alex Hind   (user 2026-06-26) place_hvf_order_from_sig size<=0 (working-order path) now classifies via
#                                 LAST_SIZE_SKIP — a structural ACCOUNT_TOO_SMALL skip (e.g. IREN) reports the funding gap
#                                 and is summarised daily instead of paging #alerts every cycle, matching the run_session
#                                 paths. (Closes the BACKLOG "working-order size=0 still pages individually" item.) epic
#                                 pre-initialised so the lookup is NameError-safe.
# 1.17.0  2026-06-24  Alex Hind   (user 2026-06-24) get_epic Step 0: a ticker in _EPIC_VERIFIED_OVERRIDES now returns its
#                                 epic DIRECTLY (authoritative pin) — bypasses cache/IG-search/identity-check. Pinned 9
#                                 backlog tickers verified from a live IG /markets NAME lookup: PYPL/MSTR/SYM/FLY/FTAI/LUNR/
#                                 QBTS/RGTI/GLD (several can't be auto-resolved — a ticker search returns the wrong YieldMax/
#                                 Defiance ETF). Makes the real US equities tradeable; the 2 prior overrides (ETH/SPCX) now
#                                 also return directly (was: validate-on-cache-hit only).
# 1.16.0  2026-06-24  Alex Hind   (user 2026-06-24) calculate_position_size now records WHY it returned size 0 in the
#                                 module-level LAST_SIZE_SKIP[epic] = (reason, needed_margin, available): ACCOUNT_TOO_SMALL
#                                 (structural — min deal margin > available, e.g. crypto on a small account), or ERROR
#                                 (exception). Lets callers distinguish an EXPECTED unaffordable skip (summarise the funding
#                                 gap, don't page per cycle) from a genuine fixable size=0 (real missed trade -> alert).
#                                 Cleared on a successful size. No change to the size value or any trade decision.
# 1.15.0  2026-06-22  Alex Hind   (user 2026-06-22) (a) check_circuit_breakers(skip_spread=) — place_working_order (HVF path)
#                                 now skips the spread-width check ("an HVF-triggered order has no need to check spread").
#                                 (b) the price-outside-funnel / wrong-epic guards now alert SILENTLY (logged, not Slacked).
# 1.14.0  2026-06-19  Alex Hind   FIX wrong-instrument epic resolution (user 2026-06-19, AXP→AXP Energy). (1) y_name was
#                                 referenced but never assigned, so the identity guard NameError'd and never ran — now
#                                 computed via _yahoo_name (memoised). (2) get_epic now validates identity on the cache HIT
#                                 too (not just on miss): a cached epic whose IG name doesn't match the Yahoo company is
#                                 alerted, purged and re-resolved — never traded. _EPIC_VERIFIED_OVERRIDES whitelists pairs
#                                 the matcher can't confirm (spot ETH, SpaceX). Exchange is carried by the Yahoo ticker
#                                 (AXP=NYSE AmEx, AXP.AX=ASX AXP Energy), so both can be pinned to their own unique epic.
# 1.13.0  2026-06-15  Alex Hind   open_trade market pre-checks (Step 4) now FAIL CLOSED (user 2026-06-15). Previously a
#                                 try/except logged a warning and fell through to place the order with spread/stop/status
#                                 UNVERIFIED — how a 0.098%-stop AMD market order slipped past the 4d tight-stop guard.
#                                 An exception in 4a-4d now blocks the trade + alerts (fail-safe) instead of placing it.
# 1.12.0  2026-06-15  Alex Hind   Backlog #9b (behaviour): place_hvf_order_from_sig now skips a setup flagged
#                                 hvf_tight_stop_intraday SILENTLY (no missed-trade alert) — the funnel is structurally
#                                 untradeable at IG intraday (stop < config.TIGHT_STOP_MIN_PCT of price); the report still
#                                 shows it labelled. open_trade 4d guard repointed at config.TIGHT_STOP_MIN_PCT (single
#                                 source of truth). NB AMD 2026-06-15 was a CONFIRMATION-STACK trade (ATR stop), a separate
#                                 path from this HVF flag — the 4d fail-open weakness that let it through is logged separately.
# 1.0.0   2026-05-30  Alex Hind   Initial build
# 1.0.1   2026-05-30  Alex Hind   Fix expiry from "-" to "DFB" for rolling CFD contracts. Add get_close_reason() to
#                                 query IG activity history for STOP_HIT / TARGET_HIT etc. Add get_open_positions() 404
#                                 guard (no positions returns empty list, not an error).
# 1.0.2   2026-06-03  Alex Hind   check_circuit_breakers: retry Supabase user_profile query up to 2 times (2s delay)
#                                 before returning "User profile not found". Guards against transient connection drops
#                                 that return empty rows for a valid user_id (seen in production for KEEL 04-Jun-2026).
# 1.0.3   2026-06-05  Alex Hind   calculate_position_size: remove max(size, min_size) that forced size up to IG minimum
#                                 regardless of margin — caused IBM INSUFFICIENT_FUNDS (03-Jun-2026). Now skips trade
#                                 when calculated size < min_size. Exception fallback changed from 0.5 to 0.0 (safe).
# 1.1.0   2026-06-05  Alex Hind   calculate_position_size: when size < min_size, try IG minimum deal size if account
#                                 margin can support it (min_size × price × margin_factor ≤ available × 0.9). Only skip
#                                 when truly unaffordable. Fixes GOOGL and RIOT being missed. open_trade: resolve user
#                                 display name from user_profiles instead of hardcoded "Owner".
# 1.6.0   2026-06-10  Alex Hind   HVF setups now placed as IG WORKING ORDERS (user 2026-06-10: "HVF provides STOP, ENTRY
#                                 and EXIT — these should be ORDERS in IG"). New: place_working_order (pending
#                                 STOP/LIMIT entry at H3 with HVF stop+target attached, confirmed via /confirms),
#                                 update_working_order (re-signal = AMEND not duplicate), delete_working_order,
#                                 get_working_orders, reconcile_working_orders (fill → positions row so the monitor
#                                 manages closure; cancelled/ expired surfaced), place_hvf_order_from_sig (routing
#                                 helper). Caps fix: per-instrument/per-session counts now include positions opened
#                                 today (was trade_log only — trades still open did NOT count toward caps) and today's
#                                 PENDING working orders. detect_ig_scale: aligns Yahoo-unit HVF levels to IG points
#                                 (EURUSD 1.1539 → 11538.6 ×10⁴, JPY ×10² — verified live 2026-06-10); non-power-of-ten
#                                 mismatches still refused by the entry-distance guard. Live-tested: EURUSD far-from-
#                                 market LIMIT placed → ACCEPTED → reconciled → deleted.
# 1.11.1  2026-06-13  Alex Hind   calculate_position_size: added a guard comment documenting that spread-bet margin
#                                 has NO FX conversion (size × level × margin_factor = GBP directly), verified vs the
#                                 live account (RR.L £262.06 computed = £261.60 actual deposit). Considered adding
#                                 USD→GBP FX (user request) and REJECTED — would under-reserve ~23% and reintroduce
#                                 INSUFFICIENT_FUNDS. No behaviour change.
# 1.11.0  2026-06-12  Alex Hind   Wrong-instrument hardening after the ASX incident (ticker 'ASX' = ASE Technology on
#                                 Yahoo; best-scored IG match was ASX Ltd, the Australian exchange — wrong company
#                                 queued as WATCHING 54.2% from entry): (a) get_epic now verifies the chosen IG
#                                 instrument NAME shares a significant word with the Yahoo company name; mismatches are
#                                 overridden by a name-matching candidate or refused + alerted. (b) Cache keyed by the
#                                 ORIGINAL ticker — UK rows carry .L (migrated; bare keys collided: TSCO = Tesco AND
#                                 Tractor Supply); .L lookups never fall back to bare keys. (c) WATCHING queue rejects
#                                 setups where price sits beyond 1.2× the pattern's own stop distance — such patterns
#                                 are invalidated or mis-instrumented, nothing valid to watch. Cache audit purged 29
#                                 mismatched rows, migrated 15 UK keys; zero trades/orders were exposed.
# 1.10.0  2026-06-12  Alex Hind   (a) get_prices_df(): IG candles as DataFrame + remaining weekly allowance — IG is
#                                 the arbiter data source for UK pattern levels (user 2026-06-12). (b) get_epic() now
#                                 SCORES search results instead of taking the first: exact ticker in the epic body, DFB
#                                 preferred, .L tickers require the KA.D. UK-share family (search for 'LAND' returned
#                                 Gladstone Land Corp [US] first and Land Securities fifth — a wrong-instrument trade
#                                 risk; 3 bad cached mappings found and purged: LAND/TEM/SPX, none ever traded). A .L
#                                 ticker that cannot resolve to a UK epic is refused and alerted, never cached.
# 1.9.0   2026-06-11  Alex Hind   (Z) get_epic: strip Yahoo .L suffix before DB lookup so LAND.L → LAND matches EPIC_MAP
#                                 seeded entries. Tries normalized key first, then original, searches IG with
#                                 normalized, caches under normalized key. (B) open_trade: INSUFFICIENT_FUNDS retry —
#                                 halve size and resubmit once before alerting as missed. (C) open_trade: tight-stop
#                                 guard — skip trade when stop_distance < 0.5% of price AND price ≥ 500pt (GBX
#                                 equities); alerts as missed with explanation.
# 1.8.0   2026-06-11  Alex Hind   GBX (pence) conversion for US stocks quoted on IG UK. place_working_order now reads
#                                 instrument.currencies[0] .baseExchangeRate (pence per USD) and applies it to
#                                 Yahoo-derived HVF levels before the sanity guard. detect_ig_scale (power-of-ten FX
#                                 logic) unchanged and still handles EURUSD/USDJPY. Fixes RIOT/NVDA etc. rejecting with
#                                 "99.4% from current IG price".
# 1.7.0   2026-06-11  Alex Hind   Proximity band for working orders: orders placed only when price is within
#                                 WO_PROXIMITY_PCT (1%) of entry. Beyond that, logged as WATCHING (no capital
#                                 committed). reconcile_working_orders upgrades WATCHING→PENDING when price enters band;
#                                 cancels PENDING when price drifts beyond WO_CANCEL_BAND_PCT (2.5%) with Slack alert.
#                                 _promote_watching_order() places the live IG order at promotion time.
#                                 _get_pending_working_order now matches WATCHING rows to prevent duplicates.
# 1.6.0   2026-06-11  Alex Hind   Post-trade review: _post_trade_review() called from _log_trade_close_to_db after every
#                                 close. Checks R:R, stop tightness vs spread, and minimum meaningful risk (£). Posts a
#                                 GOOD / MARGINAL / POOR verdict to #alerts with specific flags so bad trade decisions
#                                 surface immediately. R:R now calculated from stored levels and included in the
#                                 trade_closed Slack notification.
# 1.5.0   2026-06-07  Alex Hind   CRITICAL safety fix: enforce the daily loss limit. check_circuit_breakers read
#                                 daily_loss_hit, but that flag was NEVER set anywhere → the daily loss limit was not
#                                 enforced at all. Now compares the day's realised P&L to daily_loss_limit% of account
#                                 balance, blocks the trade and persists daily_loss_hit on breach. (Found in deep-review
#                                 Pass 2. Basis = % of current balance — flag if a different basis is intended.)
# 1.4.0   2026-06-06  Alex Hind   Fix 3 bugs: (a) get_close_reason: removed unsafe fallback that returned the first
#                                 transaction with any non-zero open/close level — had zero deal_id check, so it logged
#                                 the wrong trade's close price; (b) update_stop: add ensure_authenticated() before PUT
#                                 — was using potentially stale token when called between health_check intervals; (c)
#                                 _log_trade_close: pnl_pct sign was wrong for SELL trades (subtracted in wrong
#                                 direction — profitable SELLs showed negative).
# 1.3.0   2026-06-06  Alex Hind   calculate_position_size: add optional available_funds parameter — callers that have
#                                 already fetched the balance can pass it directly, avoiding a duplicate IG API call and
#                                 preventing a race where a concurrent fill changes the available balance between the
#                                 two reads.
# 1.2.0   2026-06-06  Alex Hind   Add KN.D.* to US_EQUITY_PREFIXES — covers Canadian/US cross-listed names (e.g. KEEL
#                                 KN.D.BITFCN.DAILY.IP) that trade NYSE hours only. Previously missed hours guard —
#                                 could place trades outside NYSE window for these instruments.
# 1.0.4   2026-06-05  Alex Hind   open_trade paper trade path: return dict instead of bare string. Caller accessed
#                                 trade_result["level"] which crashed with TypeError on paper trades because string
#                                 indices must be integers. Now returns {"deal_id", "level": 0.0, "stop_level": 0.0,
#                                 "limit_level": 0.0} matching live trade format.
#
# Dependencies:
# ----------------------------------------------------------------------------------------------------------------------
#   pip install requests pg8000
#
# Environment Variables Required:
# ----------------------------------------------------------------------------------------------------------------------
#   IG_API_KEY            IG developer API key
#   IG_USERNAME           IG account username (not email)
#   IG_PASSWORD           IG account password
#   IG_ACCOUNT_ID         IG account reference (e.g. HTIRV)
#   SUPABASE_USER         Supabase PostgreSQL user (postgres.{project_id})
#   SUPABASE_DB_PASSWORD  Supabase database password
# ======================================================================================================================

import atexit
import os
import hashlib
import re
import socket
import sys
from dotenv import load_dotenv; load_dotenv(override=True)
import math
import time
import json
import logging
from urllib.parse import quote_plus
from log_mask import hide, hide_in, in_actions      # a public Actions log does not name instruments (P-308)
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
import pg8000.native

import account_scope as _account_scope   # which working_orders rows belong to which trading account
import db_pool as _db_pool               # live_access: who may log in to IG
from instrument_name import is_placeholder_name   # THE definition of 'no real name'

from config import (
    EPIC_MAP,
    ATR_MULTIPLIERS,
    ATR_MULTIPLIER_DEFAULT,
    MAX_SPREAD_PCT,
    MAX_SPREAD_TO_STOP_RATIO,
    TIGHT_STOP_MIN_PCT,
    SPREAD_RETRY_ATTEMPTS,
    SPREAD_RETRY_WAIT_SECS,
    IG_SESSION_TTL_SECONDS,
    MIN_RISK_REWARD,
    DEFAULT_TARGET_RR,
    SESSION_TRADE_CAPS,
    MAX_TRADES_PER_INSTRUMENT_PER_DAY,
    MAX_TRADES_PER_SESSION,
)


# ======================================================================================================================
# Logging
# ======================================================================================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger("ig_shim")


# ======================================================================================================================
# Configuration — loaded from environment variables only
# ======================================================================================================================

IG_API_KEY    = os.environ["IG_API_KEY"]
IG_USERNAME   = os.environ["IG_USERNAME"]
IG_PASSWORD   = os.environ["IG_PASSWORD"]
IG_ACCOUNT_ID = os.environ["IG_ACCOUNT_ID"]
IG_BASE_URL   = "https://api.ig.com/gateway/deal"

SUPABASE_HOST = "aws-0-eu-west-1.pooler.supabase.com"
SUPABASE_USER = os.environ["SUPABASE_USER"]         # format: postgres.{project_id}
SUPABASE_PASS = os.environ["SUPABASE_DB_PASSWORD"]


# ======================================================================================================================
# Supabase connection factory
# Returns a new connection on each call — caller must close after use.
# ======================================================================================================================

def get_db() -> pg8000.native.Connection:
    """Supabase connection via the shared resilient session-pooler helper (timeout + retry)."""
    from db_pool import get_db as _pool_get_db
    return _pool_get_db()


# ======================================================================================================================
# Login pause (owner 2026-10-19). MEASURED 2026-10-19: IG refused this account's login from 05:00 to 18:25 and the
# jobs kept trying -- the Order Bridge 36 times, Closing Window 3 per run every 10 minutes. After IG refuses a login
# (4xx on POST /session) every job stops logging in; one test login is allowed per LOGIN_PROBE_INTERVAL_S, by
# whichever job runs first. The first accepted login lifts the pause. One email when it starts, one when it ends.
# Held in app_config so all jobs share it, and in memory so a database outage cannot reopen it within a process.
# One exception (P-86): while IG's latest refusal is its API-key request limit (HTTP 403 KEY_ALLOWANCE_CODE), the
# wait follows how many such refusals there have been in a row (the record's "count"): KEY_ALLOWANCE_WAITS_S, then
# LOGIN_PROBE_INTERVAL_S. An accepted login or any other refusal starts the count again. A pause made only of these
# refusals sends its start and lift emails at most once per UTC day each. Two emails about it are not limited: its first
# different refusal, and its refusal LONG_PAUSE_COUNT in a row (then its lift email is not limited either).
# How long IG's limit lasts is UNPROVEN.
# The other exception (P-127, owner 2026-12-14): IG's block page (HTTP 403, no errorCode, HTML titled DENY_PAGE_TITLE)
# refuses one runner, so it does not pause every job by itself. That runner sends no other login and its run shows as
# failed; every job pauses when a second runner is refused with no accepted login in between, or on refusal
# DENY_PAUSE_COUNT within DENY_WINDOW_S. Why IG refuses some runners is UNPROVEN.
# ======================================================================================================================

LOGIN_PROBE_INTERVAL_S = 115 * 60      # every 2 hours, the Order Bridge's cadence, with 5 minutes' slack
KEY_ALLOWANCE_CODE = "error.public-api.exceeded-api-key-allowance"
KEY_ALLOWANCE_WAITS_S = tuple(minutes * 60 for minutes in (5, 10, 20, 30, 30, 30))   # after refusal 1 to 6 in a row
LONG_PAUSE_COUNT = len(KEY_ALLOWANCE_WAITS_S) + 1     # this refusal in a row moves to 115 min: over 2 hours refused
ALLOWANCE_EMAIL_BUCKET = "ig_allowance_emails"       # notify._email_alert's once-a-day record for these two emails
DENY_PAGE_TITLE = "Custom Deny Page for IG Sites"    # IG's block page, as 13 refused logins named it (to 2026-12-14)
DENY_WINDOW_S = 150 * 60               # block pages older than this no longer count towards a pause of every job
DENY_PAUSE_COUNT = 3                   # this block page within DENY_WINDOW_S pauses every job, accepted logins or not
DENY_EMAIL_BUCKET = "ig_deny_emails"   # notify._email_alert's once-a-day record for a single block page
RUNNER_DENIED_ENV = "IG_RUNNER_DENIED"  # when the block page refused this runner; handed on to the job's later steps
DENY_FAILS_RUN = True                  # price_audit.py sets False: the Morning Chain's report jobs need its success
_LOCAL_BLOCKS: dict = {}                # account id -> pause record, this process


def _now() -> float:
    """The clock the pause runs on (tests set it)."""
    return time.time()


def _is_key_allowance(block) -> bool:
    """True when the refusal recorded in `block` is IG's API-key request limit."""
    return block.get("status") == 403 and block.get("reason") == KEY_ALLOWANCE_CODE


def _allowance_count(block) -> int:
    """API-key request-limit refusals in a row up to the one in `block` (a record with no count is 1). A count that is
    not a whole number of 1 or more is taken as 1, and the value is logged."""
    count = block.get("count")
    if count is None:
        return 1
    if type(count) is int and count >= 1:
        return count
    log.error(f"IG login pause: refusal count {count!r} in the pause record is not a whole number of 1 or more - "
              "treated as 1")
    return 1


def _allowance_only(block) -> bool:
    """True when every refusal of this pause was IG's API-key request limit (its emails go once a day)."""
    return _is_key_allowance(block) and not block.get("other_refusal")


def _pause_s(block) -> int:
    """Seconds from the refusal recorded in `block` to the next test login."""
    if _is_key_allowance(block) and _allowance_count(block) <= len(KEY_ALLOWANCE_WAITS_S):
        return KEY_ALLOWANCE_WAITS_S[_allowance_count(block) - 1]
    return LOGIN_PROBE_INTERVAL_S


class _PausedResponse:
    """Stands in for IG's refusal while logins are paused, so a handler reading e.response sees what IG last said."""

    def __init__(self, block, message):
        self.status_code = int(block.get("status") or 401)
        self.text = message
        self.headers = {}
        self._reason = block.get("reason")

    def json(self):
        return {"errorCode": self._reason}


class IGLoginBlocked(requests.HTTPError):
    """No login was sent: IG logins are paused after a refusal. Raised as the HTTPError IG's own refusal raised, with
    the same status, so every existing handler (open, close, amend, stop updates) behaves exactly as it did when IG
    refused -- without contacting IG."""

    def __init__(self, block):
        message = (f"IG logins paused since {block.get('since')} ({block.get('reason')}); "
                   f"next test login after {_probe_due(block)}")
        super().__init__(message, response=_PausedResponse(block, message))


class IGReadUnproven(requests.HTTPError):
    """IG answered a list read (GET /positions, GET /workingorders) with something that does not prove the list is
    empty: HTTP 404, or a 200 whose body has no list at the expected key. IG answers a flat account with 200 and an
    empty list, so "none" is not proven and no caller may treat it as none (P-175: a duplicate-order guard that read
    this as "nothing held" could place a second order). An HTTPError, so handlers of IG errors still apply; .response
    is IG's own response (status and errorCode readable)."""


class IGRunnerDenied(IGLoginBlocked):
    """No login was sent: IG's block page refused this runner less than a pause interval ago. A subclass, so every
    handler of IGLoginBlocked still applies; a job that must not show as successful catches it first."""

    def __init__(self, at):
        message = (f"IG's block page refused this runner's login at {_utc(at)}: this runner sends no other login "
                   f"for {LOGIN_PROBE_INTERVAL_S // 60} minutes")
        requests.HTTPError.__init__(self, message, response=_PausedResponse({"status": 403}, message))


def _utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _job_name() -> str:
    return os.environ.get("GITHUB_WORKFLOW") or "not run from GitHub Actions"


def _runner_id() -> str:
    """This machine: on GitHub's hosted runners each job (and each re-run of it) gets its own; else the host name."""
    run = os.environ.get("GITHUB_RUN_ID")
    if run:
        return f"{run}.{os.environ.get('GITHUB_RUN_ATTEMPT')}.{os.environ.get('GITHUB_JOB')}"
    return socket.gethostname()


def _block_key(acct) -> str:
    return f"ig_login_pause:{acct}"


def _block_store_get(acct):
    """The shared pause record ("" when none). conftest keeps these keys in memory for every test."""
    import config_store
    return config_store.get_value(_block_key(acct), "")


def _block_store_set(acct, value: str) -> bool:
    import config_store
    return config_store.set_value(_block_key(acct), value, updated_by="ig_shim")


def _event_time(rec) -> float:
    return float(rec.get("last_try") or rec.get("lifted_at") or 0)


def _read_block(acct):
    """The pause record for this account, or None. The LATEST event wins, this process's or the shared one: a pause
    lifted by another job (a {"lifted_at"} record) ends this process's too; an unreadable store falls back to this
    process's own record."""
    shared = None
    try:
        raw = _block_store_get(acct)
        shared = json.loads(raw) if raw else None
    except Exception as e:
        log.warning(f"IG login pause: shared record unreadable ({e}) - using this process's")
    cands = [r for r in (shared, _LOCAL_BLOCKS.get(acct)) if r]
    latest = max(cands, key=_event_time) if cands else None
    return latest if latest and latest.get("last_try") else None


def _write_block(acct, block) -> None:
    """Record a pause, or (block=None) its lifting, as a timestamped {"lifted_at"} record -- see _read_block."""
    rec = block or {"lifted_at": _now()}
    _LOCAL_BLOCKS[acct] = rec
    try:
        if not _block_store_set(acct, json.dumps(rec)):
            log.error("IG login pause: shared record NOT written - other jobs will not see it")
    except Exception as e:
        log.error(f"IG login pause: shared record NOT written ({e})")


def _probe_due(block) -> str:
    return _utc(float(block.get("last_try") or 0) + _pause_s(block))


def _pause_email(subject: str, text: str, cause: str, once_a_day: bool = False,
                 bucket: str = ALLOWANCE_EMAIL_BUCKET, counted: bool = True) -> None:
    """Email about the pause. cause: IG's refusal, for the log. once_a_day: an allowance-only pause's start or lift
    (P-86), or a single block page (P-127, its own bucket) -- that email goes at most once per UTC day per bucket, and
    one that does not go is logged with the cause. A send that
    fails (send_simple_email returns False) is an error naming the subject and cause. counted=False (a pause START):
    still once a day, but never withheld by the daily alert limit (P-160)."""
    import log_mask

    def failed():
        log.error(f"IG login pause email FAILED to send: {log_mask.hide(subject)} -- cause of the pause: {cause} "
                  "(why the send failed is logged above)")
    try:
        if once_a_day:
            from notify import _email_alert
            if not _email_alert(subject, text, bucket=bucket, on_send_failure=failed, kind="ig_pause",
                                counted=counted):
                log.warning(f"IG login pause email not sent: {log_mask.hide(subject)} -- cause of the pause: {cause}")
        else:
            from trade_email import send_simple_email
            if not send_simple_email(subject=subject, text=text, kind="ig_pause"):
                failed()
    except Exception as e:
        log.error(f"IG login pause email failed: {e}")


def _page_title(text) -> str:
    """The <title> of an HTML answer, spaces collapsed; "" when it has none."""
    title = re.search(r"<title[^>]*>(.*?)</title>", text[:4000], re.I | re.S)
    return " ".join(title.group(1).split()) if title else ""


def _refusal_answer(resp):
    """(errorCode or None, description) of IG's refusal, safe for a PUBLIC log. Only these are ever copied: an errorCode
    shaped like IG's dotted codes, an HTML page's title of plain words, a numeric or HTTP-date Retry-After. Anything
    else is described (type, length), never copied. Never raises: what cannot be read is said to be unreadable."""
    code, parts = None, []
    try:
        text = resp.text or ""
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        raw = data.get("errorCode") if isinstance(data, dict) else None
        title = _page_title(text)
        if isinstance(raw, str) and len(raw) <= 100 and re.fullmatch(r"[a-z-]+([.][a-z0-9_-]+)+", raw):
            code = raw
            parts.append(f"errorCode {code}")
        elif re.fullmatch(r"[A-Za-z .,:|!?()-]{1,80}", title):
            parts.append(f"HTML page titled '{title}'")
        elif not text.strip():
            parts.append("empty body")
        else:
            kind = str(resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            kind = kind if re.fullmatch(r"[a-z]+/[a-z0-9.+-]{1,40}", kind) else "unstated type"
            parts.append(f"body not shown ({len(text)} characters, {kind}, no recognised errorCode or title)")
    except Exception as e:
        parts.append(f"body unreadable ({type(e).__name__})")
    try:
        wait = resp.headers.get("Retry-After")
        if wait is None:
            parts.append("no Retry-After header")
        elif re.fullmatch(r"[0-9]{1,9}|[A-Z][a-z]{2}, [0-9]{2} [A-Z][a-z]{2} [0-9]{4} [0-9:]{8} GMT", str(wait)):
            parts.append(f"Retry-After {wait}")
        else:
            parts.append("Retry-After present, not in a recognised form")
    except Exception as e:
        parts.append(f"headers unreadable ({type(e).__name__})")
    return code, "; ".join(parts)


def _is_deny_page(resp, code) -> bool:
    """IG's block page: HTTP 403, no errorCode, and exactly its title. An unreadable body is not one."""
    if resp.status_code != 403 or code is not None:
        return False
    try:
        return _page_title(resp.text or "") == DENY_PAGE_TITLE
    except Exception as e:
        log.error(f"IG login refused: body unreadable ({type(e).__name__}), so not taken as IG's block page")
        return False


def _deny_key(acct) -> str:
    return f"{_block_key(acct)}:deny"


def _read_deny(acct, strict: bool = False) -> dict:
    """The block pages of this account: {"denies": [{"t", "runner", "job"}], "accepted": time of the last accepted
    login after one}. Unreadable or corrupt: raises when strict (a refusal must then pause every job), else logged and
    answered empty."""
    import config_store
    try:
        raw = config_store.get_value(_deny_key(acct), "", strict=strict)
        rec = json.loads(raw) if raw else {}
        denies = [{"t": float(d["t"]), "runner": str(d["runner"]), "job": str(d["job"])} for d in rec.get("denies", [])]
        return {"denies": denies, "accepted": float(rec.get("accepted") or 0)}
    except Exception as e:
        if strict:
            raise
        log.warning(f"IG login block-page record unreadable ({type(e).__name__}: {e})")
        return {"denies": [], "accepted": 0.0}


def _write_deny(acct, rec) -> bool:
    import config_store
    try:
        if config_store.set_value(_deny_key(acct), json.dumps(rec), updated_by="ig_shim"):
            return True
        log.error("IG login block-page record NOT written - other jobs will not see it")
    except Exception as e:
        log.error(f"IG login block-page record NOT written ({type(e).__name__}: {e})")
    return False


def _runner_refused(rec):
    """When the block page refused THIS runner less than a pause interval ago (this process, an earlier step of the
    job, or the shared record), else None."""
    runner = _runner_id()
    marks = [d["t"] for d in rec["denies"] if d["runner"] == runner]
    marks.append(float(os.environ.get(RUNNER_DENIED_ENV) or 0))
    at = max(marks)
    return at if at and _now() - at < LOGIN_PROBE_INTERVAL_S else None


def _mark_runner_refused(at: float) -> None:
    """Hold this process, and through GITHUB_ENV the job's later steps, from logging in again."""
    os.environ[RUNNER_DENIED_ENV] = str(at)
    path = os.environ.get("GITHUB_ENV")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{RUNNER_DENIED_ENV}={at}\n")
    except OSError as e:
        log.error(f"IG block page: this job's later steps are NOT told ({type(e).__name__}: {e}); only the shared "
                  "record holds this runner")


def _record_deny(acct):
    """Record this runner's block page. Returns why EVERY job must now pause, or None for a single refusal."""
    now, runner, job = _now(), _runner_id(), _job_name()
    mine = {"t": now, "runner": runner, "job": job}
    try:
        rec = _read_deny(acct, strict=True)
    except Exception as e:
        why = f"the record of earlier block pages could not be read ({type(e).__name__}: {e})"
        log.error(f"IG block page: {why}")
        _write_deny(acct, {"denies": [mine], "accepted": 0.0})       # replaces a corrupt record
        return why
    recent = [d for d in rec["denies"] if now - d["t"] <= DENY_WINDOW_S]
    others = [d for d in recent if d["runner"] != runner and d["t"] > rec["accepted"]]
    recent.append(mine)
    if not _write_deny(acct, {"denies": recent, "accepted": rec["accepted"]}):
        return "this block page could not be recorded for the other jobs"
    if others:
        first = others[-1]
        return (f"a second runner was refused with no accepted login in between: {first['job']} (runner "
                f"{first['runner']}, {_utc(first['t'])}) and {job} (runner {runner})")
    if len(recent) >= DENY_PAUSE_COUNT:
        return f"block page number {len(recent)} within {DENY_WINDOW_S // 60} minutes, the latest on {job}"
    return None


def _stamp_accepted(acct, rec) -> None:
    """An accepted login answers the block pages before it (a second runner then no longer counts them)."""
    if any(d["t"] > rec["accepted"] for d in rec["denies"]):
        _write_deny(acct, {"denies": rec["denies"], "accepted": _now()})


def _email_single_deny(answer: str, cause: str) -> None:
    job = _job_name()
    log.error(f"IG's block page refused this runner's login ({answer}): this runner sends no other login, other jobs "
              "carry on")
    _pause_email(
        "IG's block page refused one job's login - that job did no IG work, other jobs carry on",
        f"IG refused a login with its block page: HTTP 403, no errorCode.\n"
        f"IG's answer: {answer}.\n"
        f"Job: {job} ({os.environ.get('GITHUB_JOB') or 'no job name'}). Runner: {_runner_id()}. "
        f"Time: {_utc(_now())}.\n\n"
        "That job did no IG work from this refusal on and sends no other login. Its run shows as failed, except the "
        "price audit's, which carries on without its IG check.\n"
        f"Other jobs carry on. Every job pauses, with another email, if a second runner is refused before any login "
        f"is accepted, or on refusal {DENY_PAUSE_COUNT} within {DENY_WINDOW_S // 60} minutes.\n"
        "Later single refusals today are written to the job logs only.",
        cause=cause, once_a_day=True, bucket=DENY_EMAIL_BUCKET)


def _fail_a_refused_run() -> None:
    """At exit (P-127): a GitHub job whose runner IG's block page refused shows as failed, even when the job's own
    code carried on past the error."""
    if not (DENY_FAILS_RUN and os.environ.get(RUNNER_DENIED_ENV) and os.environ.get("GITHUB_ACTIONS") == "true"):
        return
    log.error("IG's block page refused this runner's login, so this job's IG work was not done: exit code 1")
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)


atexit.register(_fail_a_refused_run)


def _block_after_refusal(acct, block, resp) -> None:
    """IG refused the login: start the pause (email) or, on a refused test login, push the next one out (no email).
    A block page (P-127) starts a pause only as _record_deny says, and never lifts or shortens one."""
    code, answer = _refusal_answer(resp)
    reason = code or f"HTTP {resp.status_code}"
    now = _now()
    job = _job_name()
    deny, why = _is_deny_page(resp, code), None
    if deny:
        _mark_runner_refused(now)
        why = _record_deny(acct)
        if not block and not why:
            _email_single_deny(answer, cause=f"HTTP {resp.status_code} {reason}")
            return
    since = (block or {}).get("since") or _utc(now)
    if deny and block:      # the pause keeps its reason, status and history; only the next test login moves
        new = dict(block, last_try=now)
    else:
        new = {"since": since, "last_try": now, "reason": reason, "status": resp.status_code,
               "job": (block or {}).get("job") or job}
    in_a_row = ""
    if _is_key_allowance(new):
        new["count"] = _allowance_count(block) + 1 if block and _is_key_allowance(block) else 1
        in_a_row = f" (request-limit refusal {new['count']} in a row)"
    if not _is_key_allowance(new) or (block and not _allowance_only(block)):
        new["other_refusal"] = True
    _write_block(acct, new)
    log.error(f"IG refused the login (HTTP {resp.status_code}, errorCode {code}) - IG logins paused{in_a_row}; "
              f"IG's answer: {answer}; next test login after {_probe_due(new)}"
              + (f"; why every job is paused: {why}" if why else ""))
    if not block:
        allowance = _allowance_only(new)
        if allowance:
            waits = ", ".join(str(s // 60) for s in KEY_ALLOWANCE_WAITS_S)
            when = (f"This is IG's request limit on the API key. The next test login is after {_probe_due(new)}.\n"
                    f"While IG keeps refusing for this reason the wait after each refusal in a row is {waits} minutes, "
                    f"then {LOGIN_PROBE_INTERVAL_S // 60} minutes.\n"
                    "When IG accepts a login, the jobs resume by themselves.\n"
                    "This email and the 'accepting logins again' email are each sent at most once a day (UTC); later "
                    "request-limit pauses the same day are written to the job logs only, unless IG's refusal changes "
                    "or the pause lasts more than 2 hours: then you are emailed.\n")
        else:
            when = (f"One test login is made every {_pause_s(new) // 60} minutes; the next after "
                    f"{_probe_due(new)}.\n"
                    "When IG accepts it, the jobs resume by themselves and you get a second email.\n")
        _pause_email(
            f"IG refused the login ({reason}) - IG logins paused",
            f"IG refused the login: HTTP {resp.status_code}, errorCode {code}.\n"
            f"IG's answer: {answer}.\n"
            f"Job: {job}.\n"
            + (f"Why every job is paused: {why}.\n" if why else "") + "\n"
            "Every job has stopped logging in to IG: no orders are placed or closed until IG accepts a login.\n"
            f"{when}"
            "If the account is locked or the password or API key changed, contact IG.",
            cause=f"HTTP {resp.status_code} {reason}", once_a_day=allowance, counted=False)
    elif _allowance_only(block) and not _allowance_only(new):     # once per pause: other_refusal stays set
        _pause_email(
            f"IG login refusal changed ({reason}) - IG logins still paused",
            f"IG logins have been paused since {since} for IG's request limit on the API key. IG's latest refusal is "
            f"different: HTTP {resp.status_code}, errorCode {code}.\n"
            f"IG's answer: {answer}.\n"
            f"Job: {job}.\n\n"
            "Every job has stopped logging in to IG: no orders are placed or closed until IG accepts a login.\n"
            f"The next test login is after {_probe_due(new)}.\n"
            "If the account is locked or the password or API key changed, contact IG.",
            cause=f"HTTP {resp.status_code} {reason}")
    elif _allowance_only(new) and new["count"] == LONG_PAUSE_COUNT:
        _pause_email(
            "IG logins still paused after more than 2 hours",
            f"IG has refused logins for more than 2 hours: {new['count']} request-limit refusals in a row, paused "
            f"since {since} ({new['reason']}).\n"
            + (f"The latest refusal was IG's block page ('{DENY_PAGE_TITLE}'), not the request limit.\n" if deny else "")
            + f"Job: {job}.\n\n"
            "Every job has stopped logging in to IG: no orders are placed or closed until IG accepts a login.\n"
            f"One test login is now made every {_pause_s(new) // 60} minutes; the next after {_probe_due(new)}.\n"
            "When IG accepts it, the jobs resume by themselves and you get another email.",
            cause=f"HTTP {resp.status_code} {reason}")


def _lift_block(acct, block) -> None:
    _write_block(acct, None)
    log.info(f"IG accepted the login - pause since {block.get('since')} lifted")
    short_allowance = _allowance_only(block) and _allowance_count(block) < LONG_PAUSE_COUNT
    _pause_email(
        "IG accepting logins again - jobs resumed",
        f"IG accepted a login at {datetime.fromtimestamp(_now(), timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}.\n"
        f"IG logins had been paused since {block.get('since')} ({block.get('reason')}).\n"
        f"Job: {os.environ.get('GITHUB_WORKFLOW') or 'not run from GitHub Actions'}.\n"
        "Every job logs in again from now.",
        cause=f"HTTP {block.get('status')} {block.get('reason')}", once_a_day=short_allowance)


# ======================================================================================================================
# IG Session Management
# Handles authentication, token storage, and auto-refresh before 6hr expiry.
# ======================================================================================================================

class IGSession:
    """
    Manages a single authenticated IG API session.
    Automatically re-authenticates before the 6-hour session expiry.
    Used as a singleton — one session per process.
    """

    # IG sessions expire after 6 hours — refresh at 5.5 hours to be safe
    SESSION_TTL = IG_SESSION_TTL_SECONDS
    # Pacing for a bulk reader (run_ig_listing_evidence): seconds between the login / one GET and the next GET (0 = none,
    # every other caller), when the last was sent, and how many GETs have been sent.
    min_interval = 0.0
    last_call = 0.0
    calls = 0

    def __init__(self, api_key: str = None, username: str = None, password: str = None,
                 account_id: str = None, login: str = None):
        # Per-user IG credentials (user 2026-07-03 — "each user must use their own IG credentials").
        # Defaults to the process env creds, so the existing global singleton is byte-for-byte unchanged.
        self._api_key    = api_key    or IG_API_KEY
        self._username   = username   or IG_USERNAME
        self._password   = password   or IG_PASSWORD
        self._account_id = account_id or IG_ACCOUNT_ID
        self._login      = login                       # which web login this session belongs to (or None=global)
        self._token: Optional[str] = None
        self._cst: Optional[str] = None
        self._authenticated_at: Optional[float] = None

    # ------------------------------------------------------------------------------------------------------------------

    def _headers(self, version: str = "2") -> dict:
        """Build standard IG API request headers, including auth tokens if available."""
        h = {
            "Content-Type": "application/json",
            "Accept":       "application/json; charset=UTF-8",
            "X-IG-API-KEY": self._api_key,
            "Version":      version,
        }
        if self._token:
            h["X-SECURITY-TOKEN"] = self._token
            h["CST"]              = self._cst
        return h

    # ------------------------------------------------------------------------------------------------------------------

    def authenticate(self):
        """Authenticate with IG and store session tokens. While IG is refusing this account's login, every job is
        held to one test login per pause interval (see "Login pause" above); any other call raises IGLoginBlocked
        without contacting IG, and IGRunnerDenied on a runner IG's block page refused. A process that may not
        act on live data raises db_pool.LiveAccessRefused first."""
        _db_pool.live_access("IG login", write=False)
        acct = self._account_id
        denies = _read_deny(acct)
        refused = _runner_refused(denies)
        if refused:
            raise IGRunnerDenied(refused)
        block = _read_block(acct)
        if block and _now() - float(block.get("last_try") or 0) < _pause_s(block):
            raise IGLoginBlocked(block)
        log.info(f"Authenticating with IG API...{f' (login={self._login})' if self._login else ''}"
                 f"{' -- test login while paused' if block else ''}")
        resp = requests.post(
            f"{IG_BASE_URL}/session",
            headers=self._headers("2"),
            json={
                "identifier":        self._username,
                "password":          self._password,
                "encryptedPassword": False
            },
            timeout=15
        )
        if 400 <= resp.status_code < 500:
            _block_after_refusal(acct, block, resp)
        resp.raise_for_status()
        self._token              = resp.headers["X-SECURITY-TOKEN"]
        self._cst                = resp.headers["CST"]
        self._authenticated_at   = time.time()
        self.last_call           = time.monotonic()
        log.info("IG authentication successful")
        if block:
            _lift_block(acct, block)
        _stamp_accepted(acct, denies)

    # ------------------------------------------------------------------------------------------------------------------

    def ensure_authenticated(self):
        """Authenticate if not yet done, or refresh if session is approaching expiry."""
        if self._token is None:
            self.authenticate()
            return
        if time.time() - self._authenticated_at > self.SESSION_TTL:
            log.info("Session approaching expiry — refreshing...")
            self.authenticate()

    # ------------------------------------------------------------------------------------------------------------------

    def get(self, path: str, version: str = "1", params: dict = None) -> dict:
        """Authenticated GET request to the IG API."""
        self.ensure_authenticated()
        due = self.last_call + self.min_interval - time.monotonic() if self.min_interval else 0
        if due > 0:
            _wait(due)
        self.last_call = time.monotonic()
        self.calls += 1
        resp = requests.get(
            f"{IG_BASE_URL}{path}",
            headers=self._headers(version),
            params=params,
            timeout=15
        )
        if resp.status_code >= 400:
            # IG's own reason (owner 2026-10-11): the history calls were refused with a bare "403 Client Error:
            # Forbidden", so whether it was an allowance limit or something else could not be proved.
            try:
                code = (resp.json() or {}).get("errorCode")
            except Exception:
                code = None
            log.warning(f"IG GET {path} refused: HTTP {resp.status_code} errorCode={code}")
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------------------------------------------------------

    def post(self, path: str, body: dict, version: str = "1") -> dict:
        """Authenticated POST request to the IG API."""
        _db_pool.live_access("IG order write")
        self.ensure_authenticated()
        resp = requests.post(
            f"{IG_BASE_URL}{path}",
            headers=self._headers(version),
            json=body,
            timeout=15
        )
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------------------------------------------------------

    def delete(self, path: str, body: dict, version: str = "1") -> dict:
        """
        Authenticated DELETE request to the IG API.
        IG does not support HTTP DELETE directly — uses POST with _method header.
        """
        _db_pool.live_access("IG order write")
        self.ensure_authenticated()
        h = self._headers(version)
        h["_method"] = "DELETE"
        resp = requests.post(
            f"{IG_BASE_URL}{path}",
            headers=h,
            json=body,
            timeout=15
        )
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------------------------------------------------------

    def put(self, path: str, body: dict, version: str = "1"):
        """Authenticated PUT to the IG API (amend a working order or a position). Returns the response; the caller
        decides what a status means. Gated like post/delete: HVF_LIVE=read cannot send it."""
        _db_pool.live_access("IG order write")
        self.ensure_authenticated()
        return requests.put(f"{IG_BASE_URL}{path}", headers=self._headers(version), json=body, timeout=15)


# ----------------------------------------------------------------------------------------------------------------------
# Singleton session instance — shared across all calls in this process
# ----------------------------------------------------------------------------------------------------------------------
session = IGSession()


LOGIN_RETRIES = 2          # extra attempts, ONLY when the login never reached IG (owner 2026-10-18)
LOGIN_RETRY_WAIT_S = 30


def _wait(seconds):
    time.sleep(seconds)


def _never_reached_ig(e) -> bool:
    """True only when the login request provably never reached IG: the connection was not made (refused, DNS,
    connect timeout). A read timeout or a connection dropped mid-answer may mean IG received -- and refused -- the
    login, so those are never retried: a retried refusal is exactly the repeated failed login to avoid."""
    if isinstance(e, requests.ConnectTimeout):
        return True
    if isinstance(e, requests.ConnectionError):
        from urllib3.exceptions import NewConnectionError
        inner = e.args[0] if e.args else None
        return isinstance(inner, NewConnectionError) or isinstance(getattr(inner, "reason", None), NewConnectionError)
    return False


def _try_login() -> tuple:
    """Log in on the shared session for a job that loops over many instruments. Returns (outcome, detail, reached),
    reached = logins that REACHED IG (a connection never made is not counted; a dropped answer is):
      "ok"          -- logged in;
      "refused"     -- IG answered 4xx (detail carries IG's errorCode); never retried;
      "blocked" / "denied" -- nothing sent: logins paused, or IG's block page refused this runner;
      "unreachable" -- no usable answer: connection not made, IG 5xx, timeout, dropped answer;
                       retried only when the connection was never made;
      "error"       -- a code or configuration fault, incl. an HTTP error with no status attached; never retried.
    Retried (LOGIN_RETRIES times, LOGIN_RETRY_WAIT_S apart) only for a connection that was never made. NOT for an
    IG 5xx: IG received that login and may have counted it as failed, so a refused account is sent at most ONE
    login per call (owner 2026-10-18: "please do not have 1140 login errors in such close proximity to each
    other" -- the 10-17 23:01 price audit logged in afresh per instrument, 1,140 times, all refused 401).
      "not_allowed" -- this process may not log in (db_pool.live_access); nothing was sent.
    Private: callers use login_for_job. Deliberately NOT a latch on the session: the order bridge uses it and
    must still be able to log in on its next call."""
    reached = 0
    for attempt in range(1, 2 + LOGIN_RETRIES):
        try:
            session.ensure_authenticated()
            return "ok", "", reached + 1
        except IGRunnerDenied as e:                       # this runner was refused: nothing was sent to IG
            log.error(f"IG login not attempted: {e}")
            return "denied", str(e), reached
        except IGLoginBlocked as e:                       # paused after a refusal: nothing was sent to IG
            log.error(f"IG login not attempted: {e}")
            return "blocked", str(e), reached
        except _db_pool.LiveAccessRefused as e:           # developer shell: nothing sent, and no fault to email
            log.error(f"IG login not attempted: {e}")
            return "not_allowed", str(e), reached
        except requests.HTTPError as e:
            status = getattr(e.response, "status_code", None)
            if status is None:
                log.error(f"IG login failed (HTTPError with no status: {e}) - no further attempt")
                return "error", f"HTTPError with no status: {e}", reached
            reached += 1
            code = None
            try:
                code = (e.response.json() or {}).get("errorCode")
            except Exception:
                pass
            detail = f"HTTP {status}, errorCode {code}"
            if status < 500:
                log.error(f"IG login refused ({detail}) - no further attempt")
                return "refused", detail, reached
            outcome = "unreachable"                       # IG 5xx: IG received it, so it is never resent
            break
        except requests.RequestException as e:
            detail, outcome = type(e).__name__, "unreachable"
            if not _never_reached_ig(e):
                reached += 1                              # it may have reached IG: counted, never resent
                break
        except Exception as e:
            log.error(f"IG login failed ({type(e).__name__}: {e}) - no further attempt")
            return "error", f"{type(e).__name__}: {e}", reached
        if attempt > LOGIN_RETRIES:
            break
        log.warning(f"IG login attempt {attempt} failed ({detail}) - retrying in {LOGIN_RETRY_WAIT_S}s")
        _wait(LOGIN_RETRY_WAIT_S)
    log.error(f"IG unreachable after {attempt} attempt(s) ({detail})")
    return outcome, detail, reached


_LOGIN_NOTES = {"refused": "IG LOGIN REFUSED", "unreachable": "IG UNREACHABLE", "error": "IG LOGIN ERROR",
                "blocked": "IG LOGINS PAUSED", "denied": "IG REFUSED THIS RUNNER", "not_allowed": "IG ACCESS NOT ALLOWED"}


def login_for_job(job: str):
    """The ONE place a job that loops over instruments logs in. Returns None if logged in, else the note the job
    records, e.g. "IG LOGIN REFUSED (HTTP 401, errorCode error.security.invalid-details)". Never raises.
    EMAILS (Slack is unused, owner 2026-10-08) a code/configuration fault, which would otherwise switch the IG check
    off silently every night. A refusal is emailed once by IGSession.authenticate, which pauses IG logins for every
    job (owner 2026-10-19), so it is not emailed again here."""
    outcome, detail, reached = _try_login()
    if outcome == "ok":
        return None
    note = f"{_LOGIN_NOTES[outcome]} ({detail})"
    if outcome == "error":
        try:
            from notify import _email_alert
            if not _email_alert(
                    f"IG login fault - {job}",
                    (f"The IG login failed with a code/config fault for {job}: {detail}.\n"
                     f"Logins that reached IG this run: {reached}.\n"
                     "This run skips its IG check.\n"
                     f"Workflow: {os.environ.get('GITHUB_WORKFLOW') or 'not run from GitHub Actions'}"),
                    bucket="ig_login_fault_emails", kind="ig_login_fault", reserved=True):
                log.error(f"IG login fault email not sent for {job}: {detail} (why is logged above)")
        except Exception as e:
            log.error(f"IG login email failed: {e}")
    return note


# ----------------------------------------------------------------------------------------------------------------------
# Per-user IG credentials (user 2026-07-03 — "each user must use their own IG credentials — imperative")
# ----------------------------------------------------------------------------------------------------------------------
_OWNER_LOGIN = "Alex"          # owner's stored IG creds == process env creds (verified byte-identical)
_SESSION_POOL: dict = {}       # login -> IGSession (lazy, kept for the process lifetime)

# Safety hold (2026-08-21): the historical "Let winners run" replay remains available, but live execution
# is deliberately disabled until the runner has verified per-user account routing, a real scheduler and a
# confirmed target-protection handover.  Never remove a take-profit merely because a report setting is on.
LIVE_LET_WINNERS_RUN_ENABLED = False

# Observe-only mode (2026-08-23). Runs the COMPLETE let-winners-run decision path against the real
# account -- same owner-scoped sessions, same live quotes, same target and handover arithmetic -- and
# records what it WOULD have done, without calling a single mutating IG endpoint.
#
# It exists because the live path has never executed: it has been safety-disabled since it was written,
# so every assurance about it is from tests and historical replay rather than from the broker. Observing
# converts that into evidence from the real account at no risk, which is the only way to judge the live
# path without first taking it.
#
# Independent of LIVE_LET_WINNERS_RUN_ENABLED on purpose: turning observation on can never place, amend
# or close anything, so the two switches cannot be confused for one another.
LWR_OBSERVE_ONLY = False


def _lwr_account_fingerprint(account_id: str | None) -> str | None:
    """Stable non-display identifier used only to prevent cross-account LWR routing."""
    value = str(account_id or "").strip()
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if value else None


def _ensure_lwr_owner_columns():
    """Additive schema support for owner-scoped LWR. Never rewrites legacy rows."""
    db = get_db()
    try:
        for table in ("working_orders", "positions"):
            db.run(f"alter table {table} add column if not exists lwr_owner_login text")
            db.run(f"alter table {table} add column if not exists lwr_account_fingerprint text")
    finally:
        db.close()


def _web_login_for_trading_profile(profile_id: str | None) -> str | None:
    """Return the web login authorised to manage this legacy trading profile.

    The historic trading tables use `user_profiles` UUIDs (Owner/Wife/Son), whereas web settings use
    login names.  They must never be treated as interchangeable.  Only the established Owner profile
    maps to Alex today; unknown profiles are deliberately unmanaged until an explicit binding is added.
    """
    # Kept as an explicit compatibility mapping rather than renaming the database profile or rewriting
    # positions/trade history. The binding itself lives in account_scope, which is the one definition of
    # the owner identity -- this file held a third copy of that UUID until 2026-09-12.
    from account_scope import login_for_profile
    return login_for_profile(profile_id)


def _resolve_ig_creds(login: str):
    """Return that web login's own IG credentials. The app's encrypted store is the source of truth
    (seeded once from GitHub Secrets, then editable); the owner falls back to process env creds when
    the store isn't populated (e.g. inside GitHub Actions, which has no local store). Returns None for
    a non-owner who hasn't supplied their own creds — they must not trade on anyone else's account."""
    try:
        from hvf_web import web_users as _wu
        api = _wu.get_secret(login or _OWNER_LOGIN, "ig_api_key")
        usr = _wu.get_secret(login or _OWNER_LOGIN, "ig_username")
        pwd = _wu.get_secret(login or _OWNER_LOGIN, "ig_password")
        acct = _wu.get_secret(login or _OWNER_LOGIN, "ig_account_id")
        if api and usr and pwd:
            return {"api_key": api, "username": usr, "password": pwd, "account_id": acct or IG_ACCOUNT_ID}
    except Exception as e:
        log.warning(f"IG credential lookup failed for {login}: {e}")
    if not login or login == _OWNER_LOGIN:
        return {"api_key": IG_API_KEY, "username": IG_USERNAME,
                "password": IG_PASSWORD, "account_id": IG_ACCOUNT_ID}   # owner env fallback
    return None


def session_for(login: str = None) -> Optional["IGSession"]:
    """Pooled IGSession authenticated with THAT login's own IG credentials. Returns None when a
    non-owner login has not supplied their own credentials — the caller must then NOT trade on
    anyone else's account (imperative). Owner/None returns the shared global session."""
    if not login or login == _OWNER_LOGIN:
        return session
    if login in _SESSION_POOL:
        return _SESSION_POOL[login]
    creds = _resolve_ig_creds(login)
    if not creds:
        log.warning(f"{login} has no IG credentials of their own — no session created (will not trade).")
        return None
    s = IGSession(api_key=creds["api_key"], username=creds["username"],
                  password=creds["password"], account_id=creds["account_id"], login=login)
    _SESSION_POOL[login] = s
    return s


# All local (web-server) IG access is serialised through this lock so the module-global `session`
# can be temporarily swapped to a specific user's session for the duration of one operation without
# leaking to a concurrent request/thread (user 2026-07-03, per-user live routing). The GitHub-Actions
# monitors run in a separate process with only the global session, so they're unaffected.
import threading as _threading
_IG_LOCK = _threading.RLock()
_CLOSE_OUTCOME = _threading.local()


def _set_close_outcome(deal_id: str, closed: bool, reason: str = "", deal_reference: str = "") -> None:
    """Keep the most recent broker-close outcome for the calling request thread."""
    _CLOSE_OUTCOME.value = {"deal_id": str(deal_id), "closed": bool(closed),
                            "reason": str(reason or ""), "deal_reference": str(deal_reference or "")}


def last_close_outcome() -> dict:
    """Return a copy of the current thread's latest close result, if one exists."""
    return dict(getattr(_CLOSE_OUTCOME, "value", {}) or {})


import contextlib as _contextlib


@_contextlib.contextmanager
def acting_session(login: str = None):
    """Run an IG operation as `login`: swap the module-global `session` to that login's own session
    for the duration, under _IG_LOCK. Owner/None is a no-op swap (already the global). Raises if a
    non-owner has no credentials of their own — so an order is NEVER placed on someone else's account."""
    global session
    s = session_for(login)
    if s is None:
        raise RuntimeError(f"{login} has no IG credentials of their own")
    with _IG_LOCK:
        orig = session
        session = s
        try:
            yield s
        finally:
            session = orig


# ======================================================================================================================
# Account
# ======================================================================================================================

# Records WHY the last size calc returned 0 for an epic, so callers can resolve the right response
# (user 2026-06-24). ACCOUNT_TOO_SMALL = the account cannot meet IG's minimum deal margin for this
# instrument (a STANDING fact for the current balance — e.g. crypto minimums vs a small account), to be
# summarised with its funding gap, not paged every cycle. ERROR = an exception (genuine missed trade).
# Keyed by epic; (reason, needed_margin_gbp, available_gbp). Cleared when a real size is produced.
#
# PER THREAD (security review 2026-10-22). The web process serves every account, and an ACCOUNT_TOO_SMALL entry
# names that account's free margin. With one dict per process, a second account sizing the same market between
# another's write and read swapped the two refusals. Each writer and its reader run in the same thread (a web
# request, a session run), so a store private to the thread is the same dict to them and invisible to anyone else.
class _PerThread:
    """A dict private to the calling thread (get / pop / [k] / [k] = v / in / clear)."""

    def __init__(self):
        self._local = _threading.local()

    def _d(self):
        d = getattr(self._local, "d", None)
        if d is None:
            d = self._local.d = {}
        return d

    def get(self, key, default=None):
        return self._d().get(key, default)

    def pop(self, key, default=None):
        return self._d().pop(key, default)

    def __getitem__(self, key):
        return self._d()[key]

    def __setitem__(self, key, value):
        self._d()[key] = value

    def __contains__(self, key):
        return key in self._d()

    def clear(self):
        self._d().clear()


LAST_SIZE_SKIP = _PerThread()
# ticker -> the REAL error text when sizing failed (not 'no epic exists'); describe_size_skip() reports it verbatim.
LAST_SIZE_ERROR = _PerThread()
# ticker -> WHY get_epic returned nothing (what it tried and why it refused); describe_size_skip() reports it, so an alert
# never says 'no IG epic' without saying what was checked (owner 2026-11-15: no due diligence was shown).
LAST_EPIC_WHY = _PerThread()
# Filled only by get_epic(store=False) (run_ig_listing_evidence): the search terms it sent IG, and every market IG
# returned for them.
LAST_EPIC_TERMS = _PerThread()
LAST_EPIC_SEEN = _PerThread()
# ticker -> the reason place_hvf_order_from_sig refused this thread's order on size; order_skip_reason() reads it.
LAST_ORDER_SKIP = _PerThread()
# P-178: longest limit evidence ("rvol=1.2/1.0 vs=...") appended to a placed order's working_orders.signal_summary.
# A normal evidence string is under 200 chars (test_public_log_p178_evidence); 400 leaves room for long float reprs.
ORDER_EVIDENCE_MAX_CHARS = 400
# epic -> IG's minimum deal size, from this thread's last calculate_position_size for it ("Create an order"
# checks a typed volume against it before anything is sent to IG).
LAST_MIN_SIZE = _PerThread()


def order_skip_reason(ticker):
    """The reason this thread's last order for `ticker` was refused on size, and forget it; None if none."""
    return LAST_ORDER_SKIP.pop(ticker, None)


# Owner 2026-11-01 ("please progress with this"): no order risks more than RISK_CAP_MULT x the risk per trade
# because IG's minimum deal size forces it up. Measured that day on the 43 filled bridge trades: +4.70R but
# -£16.84; the 10 placed at IG's minimum with > 2x the 2% risk held 73% of all £ at risk and returned -0.79R.
RISK_CAP_MULT = 2.0


def _profile_recipients(profile):
    """[the email held in the user's configuration] for the login that owns this engine profile, or None (the
    global EMAIL_RECIPIENTS). Owner 2026-11-11: an order's emails go to the user of the order.
    A profile with no name is a bare user_id: a bound profile id resolves to its login through account_scope. An
    id that resolves to no login is NOT guessed to be one (Security 2026-12-15) -- None, the global list -- except
    when the caller marks "uid_may_be_login" (a working_orders.user_id, which holds login names too)."""
    try:
        em = (profile or {}).get("email")
        if not em:
            from hvf_web import web_users
            if (profile or {}).get("name"):
                import trading_limits
                login = trading_limits.login_for_profile(profile)
            else:
                uid = str((profile or {}).get("user_id") or "")
                login = _account_scope.login_for_profile(uid)
                if login is None and (profile or {}).get("uid_may_be_login"):
                    login = uid          # a working_orders.user_id carries both namespaces (account_scope.identities)
                if login is None:
                    log.warning(f"no login is bound to user id {uid[:8]!r}; using the global recipient list")
                    return None
            em = web_users.email_for(login)
        return [em] if em else None
    except Exception as e:
        log.warning(f"the account holder's email could not be read ({type(e).__name__}); "
                    f"using the global recipient list")
        return None


def _order_gate(ticker, session_name, bull, market=None, location=None):
    """THE pre-order gate (Config switches + trade filters), shared by open_trade and place_hvf_order_from_sig.
    Returns None when the order may go on, else the refusal reason (owner 2026-12-11, P-118). The execution switch and the
    direction/location filters fail OPEN on a config error (config_store); the MARKET gate fails CLOSED: a market that
    cannot be named, a deny-list that cannot be read, or anything in this function raising refuses the order, with a
    reason starting config_store.GATE_FAIL_CLOSED that names the cause."""
    try:
        from config_store import (GATE_FAIL_CLOSED, monitor_enabled, trade_allowed, location_of_ticker,
                                  market_of_ticker, no_market_reason)
        if not monitor_enabled(session_name):
            return f"trade execution for {session_name} is switched OFF (Config) — no order placed"
        market = market or market_of_ticker(ticker)
        if not market:
            return no_market_reason(ticker)
        _ok, _why = trade_allowed(direction=("BULL" if bull else "BEAR"), market=market,
                                  location=location or location_of_ticker(ticker))
        if not _ok:
            return _why if _why.startswith(GATE_FAIL_CLOSED) else f"blocked by trade filters (Config) — {_why}"
        return None
    except Exception as e:
        # Only the type goes into the reason: it reaches the page and an email, and an error's text can carry the
        # database host or user. The full error is in the log.
        log.error(f"{hide(ticker)}: the trade gate raised {type(e).__name__}: {hide_in(e, ticker)}")
        return f"market gate failed closed: the trade gate raised {type(e).__name__}"


def _refuse_on_gate(ticker, direction, why, signal_summary, recipients, order, email=True, user_id="",
                    daily_cap=False):
    """Refuse an order on the gate: record why for the order page, log it (ERROR when it failed closed, INFO otherwise)
    and, only for a fail-closed or no-market refusal and email=True, email the account holder the order details
    (CLAUDE.md failed-order alert rule; one email per ticker/direction/day, owner 2026-12-15, P-141). No IG call, no
    get_epic. The ERROR line is public (Actions logs): it names no instrument and no raw exception text; the page
    (LAST_ORDER_SKIP) and the email carry the cause.
    With no known account holder (recipients empty) the owner alone is told, with no order details (security SME).
    daily_cap (P-396): a refusal by _daily_cap_refusal, always emailed; its values are not logged in Actions."""
    LAST_ORDER_SKIP[ticker] = why
    failed_closed = why.startswith("market gate failed closed")
    if failed_closed:
        _kind = re.search(r"\b\w*(?:Error|Exception)\b", why)
        log.error(f"<instrument>: order refused, market gate failed closed"
                  f"{f' ({_kind.group(0)})' if _kind else ''}; the cause is on the order page and in the alert email.")
    elif daily_cap:
        log.info(f"{hide(ticker)}: order refused by the daily trade cap"
                 + ("" if in_actions() else f" -- {why}"))     # the count and cap are the user's own values (P-178)
    else:
        # `why` can quote the instrument itself (config_store.no_market_reason: "market of <ticker> unknown ...").
        log.info(f"{hide(ticker)}: {hide_in(why, ticker)}.")
    from config_store import NO_MARKET_NEEDLE
    if (failed_closed or NO_MARKET_NEEDLE in why or daily_cap) and email:
        try:
            from notify import alert_missed_trade
            if not recipients:
                from config import EMAIL_RECIPIENTS
                recipients, signal_summary, order = list(EMAIL_RECIPIENTS), "", None
            alert_missed_trade(ticker, direction, why, signal_summary, recipients=recipients, email=True,
                               order=order, user_id=user_id)
        except Exception as e:
            log.error(f"<instrument>: {'daily-cap' if daily_cap else 'market-gate'} refusal email failed "
                      f"({type(e).__name__}) -- the reason is on the order page")


class _BadCapSetting(ValueError):
    """The saved daily cap cannot be used. The text is our own, so it is safe to quote in an email; `log_safe` is the
    same cause without the saved value, for a log."""

    def __init__(self, cause, log_safe=None):
        super().__init__(cause)
        self.log_safe = log_safe or cause


def _saved_daily_cap(ids: list) -> int:
    """min(saved, MAX_TRADES_PER_INSTRUMENT_PER_DAY) for the account's "Max trades per instrument / day"; unset or 0
    is the maximum. Reads the stored user settings themselves and RAISES when they cannot be read, or hold no record for
    any of the account's ids: web_users falls back to a local copy and then to defaults, which would read as "unset"
    (P-396). The entry, its `settings` and its `limits`: absent or {} is nothing saved; present but not a dict (null,
    [], text, number) is damaged and RAISES."""
    import web_store
    available, users, _revision = web_store.read_json_store_versioned("web_users")
    if not available or not isinstance(users, dict):
        raise _BadCapSetting("the stored user settings could not be read")
    records = [name for name in ids if isinstance(users.get(name), dict)]   # the account's ids; only the login has a user record
    if not records:
        raise _BadCapSetting("no stored settings record for this account")
    saved = None
    for name in records:
        block = users[name]
        for level in ("settings", "limits"):
            block = block.get(level, {})
            if not isinstance(block, dict):
                raise _BadCapSetting(f"the stored {level} record for this account is damaged")
        saved = block.get("max_trades_per_instrument_per_day")
    if saved is None:
        return MAX_TRADES_PER_INSTRUMENT_PER_DAY
    if isinstance(saved, bool) or not isinstance(saved, (int, float)) or saved < 0 or not float(saved).is_integer():
        raise _BadCapSetting(f"the saved Max trades per instrument / day is {saved!r}, not a whole number of 0 or more",
                             "the saved value is not a whole number of 0 or more")
    return min(int(saved) or MAX_TRADES_PER_INSTRUMENT_PER_DAY, MAX_TRADES_PER_INSTRUMENT_PER_DAY)


def _trades_today(ticker: str, user_ids: list, replacing: str = None) -> int:
    """The account's distinct IG deals on `ticker` opened or filled this UTC day, plus PENDING orders sent this day,
    across positions, trade_log (a partial close is the same deal) and working_orders. Paper, WATCHING, cancelled,
    expired and deleted rows are not trades. `replacing`: the pending order a new one is about to replace. A failed
    read RAISES (P-396)."""
    since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    db = get_db()
    try:
        return int(db.run(
            """select count(distinct d.k) from (
                   select coalesce(deal_id, 'p:' || cast(id as text)) as k from positions
                     where ticker = :t and cast(user_id as text) = any(:ids)
                       and not coalesce(paper_trade, false) and opened_at >= :since
                   union all
                   select coalesce(deal_id, 't:' || cast(id as text)) from trade_log
                     where ticker = :t and cast(user_id as text) = any(:ids)
                       and not coalesce(paper_trade, false) and opened_at >= :since
                   union all
                   select coalesce(fill_deal_id, deal_id, 'w:' || cast(id as text)) from working_orders
                     where ticker = :t and user_id = any(:ids) and not coalesce(paper_trade, false)
                       and ((status = 'FILLED' and filled_at >= :since) or (status = 'PENDING' and placed_at >= :since))
               ) d where d.k <> coalesce(cast(:skip as text), '')""",
            t=ticker, ids=list(user_ids), since=since, skip=replacing)[0][0])
    finally:
        db.close()


def _daily_cap_refusal(ticker: str, user_id: str, replacing: str = None) -> Optional[str]:
    """THE daily-cap check, asked before every new order sent to IG (P-396, owner 2026-12-28 "8 - yes"). None when
    one more trade is within the account's cap, else the refusal reason: the cap is reached, or it cannot be checked."""
    what = "the login/profile bindings could not be read"
    try:
        ids = _account_scope.identities_for_order(user_id)
        what = "the saved Max trades per instrument / day could not be read"
        cap = _saved_daily_cap(ids)
        what = "our record of today's trades could not be read"
        n = _trades_today(ticker, ids, replacing)
    except Exception as e:
        cause = str(e) if isinstance(e, _BadCapSetting) else f"{what} ({type(e).__name__})"
        detail = e.log_safe if isinstance(e, _BadCapSetting) else hide_in(e, ticker)
        log.error(f"{hide(ticker)}: the daily trade cap could not be checked, {what} ({type(e).__name__}): {detail}")
        return f"daily trade cap could not be checked: {cause} -- nothing sent to IG"
    if n >= cap:
        return (f"max trades per instrument / day reached: {n} of {cap} trades on {ticker} today (UTC) "
                f"-- nothing sent to IG")
    return None


def calculate_position_size(epic: str, stop_distance: float,
                            risk_amount: float,
                            available_funds: float = None) -> tuple[float, float]:
    """
    Calculate position size that satisfies BOTH risk management AND IG margin.

    Returns (size, adjusted_stop_distance).

    Two constraints:
      1. Risk constraint:  size × stop_distance = risk_amount  (2% rule)
      2. Margin constraint: size × price × margin_factor ≤ available_funds

    Uses the tighter of the two. If the resulting size is below IG's minimum
    deal size, the function tries the minimum deal size — but ONLY if the
    account has enough margin to support it. If not, returns (0.0, stop_distance).

    Why not just force min_size always?
      Forcing max(size, min_size) without checking margin caused IBM (IBM Corp)
      to be submitted at size=1.0 when margin only supported ~0.24, producing
      an INSUFFICIENT_FUNDS rejection from IG (2026-06-03). The margin check
      here is what separates a safe fallback from that failure.
    """
    try:
        mkt      = session.get(f"/markets/{epic}", version="3")
        snap     = mkt.get("snapshot", {})
        inst     = mkt.get("instrument", {})
        rules    = mkt.get("dealingRules", {})

        price    = float(snap.get("offer", 0) or snap.get("bid", 0) or 1)
        margin_factor = float(inst.get("marginFactor", 20)) / 100.0
        min_size = float((rules.get("minDealSize") or {}).get("value", 0.04))
        LAST_MIN_SIZE[epic] = min_size
        min_stop = float((rules.get("minNormalStopOrLimitDistance") or {}).get("value", 0))

        # Enforce minimum stop distance
        if min_stop > 0 and stop_distance < min_stop:
            stop_distance = round(min_stop * 1.05, 4)

        # Risk-based size
        risk_size = risk_amount / stop_distance if stop_distance > 0 else 0

        # Margin-based size: how much stake can we afford given available funds?
        # Use the caller-supplied balance when available — avoids a redundant
        # IG API call when the caller already fetched the balance to compute
        # risk_amount (e.g. run_monitor rescan calls get_account_balance() once
        # to derive risk_amount; passing that value here saves a second call and
        # prevents a race where a concurrent fill changes available between the
        # two reads, causing the margin check to use a stale balance).
        if available_funds is not None:
            available = available_funds
        else:
            # A failed balance read must not become 'available = 0' (shown as a too-small account): let it reach
            # the handler below, which records the real error (owner 2026-11-13: every error 100% clear).
            try:
                available = get_account_balance()["available"]
            except Exception as e:
                raise RuntimeError(f"could not read IG available funds: {type(e).__name__}: {e}") from e
        # ⚠️ DO NOT add an FX conversion here. SPREAD-BET margin = size × level ×
        # margin_factor, in GBP DIRECTLY — the £/point stake already encodes the
        # GBP exposure, so the underlying currency (USD for DELL, GBX for RR.L)
        # and the pence/cents quoting are all absorbed by the £/point convention.
        # Verified empirically against the live account 2026-06-13: RR.L size 1.0
        # @ level 1310.3 @ 20% → computed £262.06, and IG's actual held margin
        # (account deposit) was £261.60 — a match with no FX. Applying the USD→GBP
        # rate (≈0.77) would UNDER-reserve ~23% and bring INSUFFICIENT_FUNDS
        # rejections / margin-call risk straight back. (Considered + rejected
        # 2026-06-13.)
        margin_size = (available * 0.9) / (price * margin_factor) if price > 0 else 0

        # Use the tighter of the two constraints — do NOT blindly force up to min_size.
        # See docstring for why the naive max(size, min_size) approach was dangerous.
        size = round(min(risk_size, margin_size), 2)

        if size < min_size:
            # Calculated size is below IG's minimum deal size.
            # Before giving up, check whether the account can actually afford the
            # minimum deal size from a margin perspective.
            # Margin cost of minimum deal = min_size × price × margin_factor
            min_size_margin_cost = min_size * price * margin_factor

            min_size_risk = min_size * stop_distance
            if risk_amount > 0 and min_size_risk > RISK_CAP_MULT * risk_amount:
                # IG's minimum would risk more than the cap allows (owner 2026-11-01) -- no order.
                log.warning(
                    f"{epic}: IG minimum size {min_size} risks {min_size_risk:.2f} at stop distance "
                    f"{stop_distance}, above the cap {RISK_CAP_MULT:g} x {risk_amount:.2f} -- skipping trade"
                )
                LAST_SIZE_SKIP[epic] = ("RISK_CAP", round(min_size_risk, 2),
                                        round(RISK_CAP_MULT * risk_amount, 2), min_size)
                return 0.0, stop_distance

            if available > 0 and (available * 0.9) >= min_size_margin_cost:
                # Account CAN support the minimum deal — use it.
                # The trade will slightly exceed the configured risk_per_trade
                # (actual risk = min_size × stop_distance in currency terms),
                # but this is preferable to missing a valid signal entirely.
                actual_risk_currency = round(min_size * stop_distance, 2)
                actual_risk_pct      = round(actual_risk_currency / available * 100, 2) if available > 0 else 0
                log.info(
                    f"{epic}: calculated size {size:.4f} below IG minimum {min_size} — "
                    f"using minimum deal size instead. "
                    f"Actual risk: {actual_risk_currency} ({actual_risk_pct:.2f}% of available). "
                    f"Margin cost: {min_size_margin_cost:.2f} vs available: {available:.2f}"
                )
                LAST_SIZE_SKIP.pop(epic, None)
                return min_size, stop_distance

            else:
                # Account cannot afford even the minimum deal margin — skip. STRUCTURAL, not
                # transient: it recurs every cycle until the balance rises or the instrument is
                # removed from the universe. Record the funding gap so the caller summarises it
                # (once/day, with the gap) rather than paging an un-actionable alert each cycle.
                log.warning(
                    f"{epic}: calculated size {size:.4f} below IG minimum {min_size} "
                    f"AND minimum margin cost ({min_size_margin_cost:.2f}) exceeds "
                    f"available funds ({available:.2f}) — skipping trade"
                )
                # The 4th field is IG's own minimum for THIS market (owner 2026-10-21: the refusal must show
                # the volume -- MSCI's is 0.04, not the 0.01 the message used to state for every market).
                LAST_SIZE_SKIP[epic] = ("ACCOUNT_TOO_SMALL",
                                        round(min_size_margin_cost, 2), round(available, 2), min_size)
                return 0.0, stop_distance

        log.info(f"{epic}: size={size} (risk={risk_size:.3f} margin={margin_size:.3f}) "
                 f"stop={stop_distance} margin_factor={margin_factor*100:.0f}%")
        LAST_SIZE_SKIP.pop(epic, None)
        return size, stop_distance

    except Exception as e:
        log.warning(f"Position size calculation failed for {epic}: {e}")
        LAST_SIZE_SKIP[epic] = ("ERROR", f"{type(e).__name__}: {e}", None)
        return 0.0, stop_distance   # skip trade on error — 0.5 fallback was unsafe


def describe_size_skip(ticker: str, epic: str) -> str:
    """Plain-English Slack explanation for a size<=0 skip, from LAST_SIZE_SKIP (user 2026-06-26:
    "give a better explanation in slack"). THE single source for the wording, used by every size<=0
    path. Each ACCOUNT_TOO_SMALL branch keeps the literal "account too small" so notify still classes
    it ACCOUNT_TOO_SMALL (silenced -> daily summary). notify also classes on "step FAILED" (STEP_FAILED),
    "order hold: " (ORDER_HOLD) and "no IG epic" (NO_EPIC), so each gets advice about its own cause; the generic
    branch keeps "calculated size is 0" (SIZE_ZERO). Distinguishes three cases:
      • margin DEFICIT (free balance < 0)  • IG-minimum unaffordable  • generic zero-size."""
    _err = LAST_SIZE_ERROR.pop(ticker, None)   # consumed once: a later, different skip must not repeat a stale failure
    if _err:
        return (f"{ticker}: order size could not be calculated because a step FAILED -- {_err}. This is a failure, "
                f"not a zero-size result. No order placed.")
    _sk = LAST_SIZE_SKIP.get(epic or "")
    if _sk and _sk[0] == "ERROR":
        return (f"{ticker}: order size could not be calculated because a step FAILED -- {_sk[1]}. This is a failure, "
                f"not a zero-size result. No order placed.")
    if not epic:
        # No IG epic was found (get_epic refused or found nothing). notify classes it on "no IG epic" / "order hold: "
        # / "identity check: ", never as a stop-distance problem. Owner 2026-11-09: a wrong or missing instrument is for finding BEFORE an order.
        _why = epic_missing_why(ticker)
        if _why.startswith(_HOLD):
            return f"{ticker}: calculated size is 0 because of an {_why}. No order placed."
        return f"{ticker}: calculated size is 0 because no IG epic was found -- {_why}. No order placed."
    skip = LAST_SIZE_SKIP.get(epic or "")
    if skip and skip[0] == "RISK_CAP":
        # Keeps the literal "risk cap" so notify classes it RISK_CAP (daily digest, owner policy -- not paged).
        risk, cap, _min = skip[1], skip[2], (skip[3] if len(skip) > 3 else None)
        _sz = f"size {_min:g}" if isinstance(_min, (int, float)) else "position"
        return (f"{ticker}: over the risk cap -- IG's smallest allowed {_sz} would risk £{risk:.2f} at this "
                f"stop, more than the £{cap:.2f} cap ({RISK_CAP_MULT:g} x the risk per trade; owner 2026-11-01). "
                f"No order placed.")
    if skip and skip[0] == "ACCOUNT_TOO_SMALL":
        needed, have = skip[1], skip[2]
        if isinstance(have, (int, float)) and have < 0:
            return (f"{ticker}: account too small — in fact in MARGIN DEFICIT (only £{have:.2f} free). "
                    f"Open positions are using more margin than the balance, so NO new trade can be "
                    f"placed on ANY instrument until it recovers. Fix: close a position or add funds.")
        _n = f"£{needed:.2f}" if isinstance(needed, (int, float)) else "the IG minimum"
        _h = f"£{have:.2f}"   if isinstance(have, (int, float)) else "the free balance"
        _min = skip[3] if len(skip) > 3 and skip[3] is not None else None
        _sz = f"size {_min:g}" if isinstance(_min, (int, float)) else "position"
        return (f"{ticker}: account too small for IG's minimum deal. Its smallest allowed {_sz} "
                f"needs ~{_n} of FREE MARGIN (a deposit to hold the trade, not the trade's "
                f"value), but only {_h} is free. This is IG's minimum bet size, not our 2% risk rule, "
                f"and recurs every scan until the balance covers it. Fix: fund above {_n} (+ a "
                f"buffer), or remove {ticker} from the trade universe (publishing is unaffected).")
    return (f"{ticker}: calculated size is 0 and no failure was recorded -- the risk-based size rounded to 0 at this "
            f"stop distance (epic {epic}). Review the stop distance.")


def get_account_balance() -> dict:
    """
    Return balance details for the configured IG account.
    Raises ValueError if the account ID is not found in the response.
    """
    data = session.get("/accounts", version="1")
    for acct in data.get("accounts", []):
        if acct["accountId"] == IG_ACCOUNT_ID:
            return {
                "balance":     acct["balance"]["balance"],
                "available":   acct["balance"]["available"],
                "profit_loss": acct["balance"]["profitLoss"],
                "deposit":     acct["balance"]["deposit"],
                "currency":    acct["currency"],
            }
    raise ValueError(f"Account {IG_ACCOUNT_ID} not found in IG response")


def _parse_money(v) -> float:
    """Parse an IG money string like '£-0.25' / '1,234.50' to a float (currency symbol + thousands
    separators stripped). Returns 0.0 on anything unparseable."""
    if v is None:
        return 0.0
    cleaned = "".join(ch for ch in str(v) if ch.isdigit() or ch in ".-")
    try:
        return float(cleaned) if cleaned not in ("", "-", ".", "-.") else 0.0
    except ValueError:
        return 0.0


def get_transactions(from_iso: str, to_iso: str = None, strict: bool = False) -> list:
    """The account's transaction history over [from_iso, to_iso] (IG /history/transactions, v2), normalised
    and CLASSIFIED (user 2026-08-02, P-06). Each row:
      {date, open_date, instrument, type, pnl, open_level, close_level, size, currency, kind}
    where kind is:
      'TRADE'  — a closed deal (has numeric open & close levels); pnl = realised P&L (net of spread)
      'CHARGE' — an IG cost that hits P&L: overnight funding/interest, borrowing, dividends adj, fees
      'CASH'   — a deposit/withdrawal of funds (excluded from both trade P&L and charges)
    Best-effort by default; returns [] on failure. ``strict=True`` re-raises a broker/API
    failure so user-facing reports can distinguish missing data from a confirmed empty history.
    The caller runs it inside the acting user's session."""
    params = {"type": "ALL", "from": from_iso, "pageSize": 500, "pageNumber": 1}
    if to_iso:
        params["to"] = to_iso
    raw = []
    while True:
        try:
            data = session.get("/history/transactions", version="2", params=params) or {}
        except Exception as e:
            log.warning(f"get_transactions failed: {e}")
            if strict:
                raise
            if not raw:
                return []
            break
        raw.extend(data.get("transactions", []) or [])
        page = ((data.get("metadata") or {}).get("pageData") or {})
        current = int(page.get("pageNumber") or params["pageNumber"])
        total = int(page.get("totalPages") or current)
        if current >= total:
            break
        params["pageNumber"] = current + 1
    out = []
    for t in raw:
        name = str(t.get("instrumentName") or "")
        up = name.upper()
        ol = str(t.get("openLevel") or "").strip()
        cl = str(t.get("closeLevel") or "").strip()
        sz = str(t.get("size") or "").strip()
        is_cash = bool(t.get("cashTransaction"))
        # A real closed deal carries numeric open + close levels and a size.
        def _num(x):
            return x not in ("", "-", "0") and _parse_money(x) != 0.0
        if is_cash and not (_num(ol) and _num(cl)):
            kind = "CASH"
        elif any(k in up for k in ("INTEREST", "FUNDING", "DIVIDEND", "BORROW", "COMMISSION", "FEE", "CHARGE")):
            kind = "CHARGE"
        elif _num(ol) and _num(cl):
            kind = "TRADE"
        else:
            kind = "CHARGE"
        out.append({
            # `date` may be IG's locale display form (e.g. 31/07/26), which cannot be compared with an
            # ISO period boundary. `dateUtc` is stable and sortable, so always prefer it (Fees P-03).
            "date": t.get("dateUtc") or t.get("date"),
            "open_date": t.get("openDateUtc") or t.get("dateUtc") or t.get("date"),
            "instrument": name,
            "type": t.get("transactionType"),
            "pnl": _parse_money(t.get("profitAndLoss")),
            "open_level": _parse_money(ol) if _num(ol) else None,
            "close_level": _parse_money(cl) if _num(cl) else None,
            "size": _parse_money(sz) if sz not in ("", "-") else None,
            "currency": t.get("currency"),
            "kind": kind,
            "reference": t.get("reference"),   # = the close activity's dealId (measured 2026-12-06, 153 of 153)
        })
    return out


def get_activity(from_iso: str, gap_s: float = 6.0) -> list:
    """The acting account's activity since from_iso (IG /history/activity v3, detailed), every page. RAISES on any
    failure or on a history it could not read to the end: a partial history must never read as "nothing happened".
    gap_s spaces the pages (IG allows 30 non-trading requests a minute per account; stay at or under 10)."""
    from urllib.parse import parse_qs, urlparse
    params = {"from": from_iso, "detailed": True, "pageSize": 500}
    out, seen = [], set()
    for _page in range(20):
        data = session.get("/history/activity", version="3", params=params) or {}
        new = 0
        for act in data.get("activities") or []:
            key = (act.get("dealId"), act.get("date"), act.get("description"))
            if key not in seen:
                seen.add(key)
                out.append(act)
                new += 1
        nxt = ((data.get("metadata") or {}).get("paging") or {}).get("next")
        if not nxt:
            return out
        to = (parse_qs(urlparse(nxt).query).get("to") or [""])[0]
        if not to or not new:
            raise RuntimeError(f"IG activity history since {from_iso} could not be paged past {len(out)} records")
        params = dict(params, to=to[:19])
        time.sleep(gap_s)
    raise RuntimeError(f"IG activity history since {from_iso} has more than 20 pages")


def get_account_info() -> dict:
    """Name + id of the account the CURRENT session is acting on (user 2026-07-20, IG Account tab header).
    Uses the acting session's own account id (so it is correct for non-owner users under acting_session),
    falling back to the 'preferred' account. Best-effort — returns {} on any failure so the page still
    renders. The caller is responsible for obfuscating the id before sending it to the browser."""
    try:
        acct_id = getattr(session, "_account_id", None) or IG_ACCOUNT_ID
        accts = (session.get("/accounts", version="1") or {}).get("accounts", []) or []
        match = next((a for a in accts if str(a.get("accountId")) == str(acct_id)), None)
        if match is None:
            match = next((a for a in accts if a.get("preferred")), accts[0] if accts else None)
        if match:
            bal = (match.get("balance") or {}).get("balance")
            return {"account_id":   str(match.get("accountId") or ""),
                    "account_name": match.get("accountName") or "",
                    # The cash balance now, for "Open over time" % against the balance at the period start.
                    "balance":      float(bal) if bal is not None else None,
                    "currency":     match.get("currency") or ""}
    except Exception:
        pass
    return {}


# ======================================================================================================================
# Epic Lookup
# Checks Supabase cache first. Falls back to IG market search on cache miss.
# New epics found via search are written back to the cache automatically.
# ======================================================================================================================

_NAME_STOPWORDS = {"plc", "the", "inc", "corp", "corporation", "group", "ltd", "limited",
                   "holdings", "holding", "trust", "ord", "and", "of", "co", "24",
                   "hours", "adr", "sa", "nv", "se", "ag", "class"}
# Legal-form words only: dropped from BOTH names before the whole-name equality test ("NN Group N.V." == "NN Group NV");
# "group" stays, because NN's only other word is two letters and the word-overlap test ignores those.
_NAME_LEGAL = {"plc", "inc", "corp", "corporation", "ltd", "limited", "co", "company", "nv", "sa", "se", "ag",
               "spa", "sas", "gmbh", "kgaa", "llc", "lp", "oyj", "asa", "bv", "srl", "and", "the", "ord", "&"}
_NAME_LETTERS = {"ß": "ss", "ø": "o", "æ": "ae", "œ": "oe", "ł": "l", "đ": "d"}


def _strip_marks(s: str) -> str:
    import unicodedata
    s = "".join(_NAME_LETTERS.get(c, c) for c in s)
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _name_variants(name: str) -> list:
    """The name as word lists under two foldings: umlaut -> digraph (Yahoo "Börse" = IG "Boerse", MEASURED on the live
    row 'Deutsche Boerse AG') and umlaut -> base letter ("Münchener" = "Munchener"). Apostrophes stay (Domino's != Dominos). Dotted
    abbreviations lose their dots first, so "N.V." and "S.p.A." are the words "nv" and "spa"."""
    s = (name or "").lower().replace(chr(0x2019), "'")
    out = []
    for fold in (s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue"), s):
        f = re.sub(r"\b(?:[a-z]\.)+[a-z]?(?![a-z])", lambda m: m.group(0).replace(".", ""), _strip_marks(fold))
        out.append([w for w in re.sub(r"[.,()]", " ", f).split()])
    return out


# Words IG adds to a name that say nothing about which company it is (strict mode only).
_STRICT_NOISE = re.compile(r"\((?:24 hours|au|asx|fr)\)| - us\b|/the\b|\bincorporated\b", re.I)


# proof=True (strict mode only; used by name_confirmed, never on the order path). Data-quality's five normalisations
# (2026-12-18, measured on the evidence rows): S1 abbreviations, S2 trust words, S3 initials run together, S4 whole legal
# phrases, S5 an IG venue tag that agrees with the ticker's suffix is dropped and one that does not refuses the pair.
# "(WI)" (when issued) is deliberately NOT a venue tag: it stays, so both names must carry it.
_PROOF_PHRASES = ("public limited company", "aktiengesellschaft", "societe anonyme", "societe europeenne",
                  "societe en commandite par actions", "sa/nv")
_PROOF_ABBREVIATIONS = {"cos": "companies", "cie": "compagnie", "mkts": "markets", "invmt": "investment", "glb": "global"}
_PROOF_TRUST_WORDS = frozenset({"investment", "investments", "fund", "reit", "tr"})
_PROOF_VENUES = {"lse": (".L",), "de": (".DE",), "xetra": (".DE",), "ger": (".DE",), "nl": (".AS",),
                 "france": (".PA",), "fr": (".PA",), "euronext dublin": (".IR",), "us": ("",), "nasdaq": ("",),
                 "24 hours": None, "reit": None, "au": (".AX",), "asx": (".AX",)}    # None: agrees with any suffix
_PROOF_PAREN = re.compile(r"\([^)]*\)")
_PROOF_DASH_VENUE = re.compile(r"\s-\s(lse|us)\s*$", re.I)


def _ticker_suffix(ticker: str) -> str:
    """The Yahoo exchange suffix ('.L', '.DE'); '' for a plain or class-share ticker (BRK.B)."""
    m = re.search(r"\.([A-Z]{1,3})$", ticker)
    return "." + m.group(1) if m and (len(m.group(1)) > 1 or ticker.endswith((".L", ".T"))) else ""


def _venue_disagrees(venue: str, suffix: str) -> bool:
    agrees = _PROOF_VENUES.get(venue.strip().lower())
    return agrees is not None and suffix not in agrees


def _proof_venue(name: str, suffix: str) -> tuple:
    """(the name without its venue tags, True when a tag names another exchange than `suffix`)."""
    wrong = any(_venue_disagrees(m.group(0)[1:-1], suffix) for m in _PROOF_PAREN.finditer(name))
    name = _PROOF_PAREN.sub(lambda m: " " if m.group(0)[1:-1].strip().lower() in _PROOF_VENUES else m.group(0), name)
    tail = _PROOF_DASH_VENUE.search(name)
    if tail:
        wrong = wrong or _venue_disagrees(tail.group(1), suffix)
        name = name[:tail.start()]
    return name, wrong


def _proof_words(words: list) -> list:
    """One variant's words after S1, S2, S4 and the legal-form and stop-word drop; single letters run together (S3)."""
    text = " ".join(words)
    for phrase in _PROOF_PHRASES:
        text = text.replace(phrase, " ")
    kept = [w for w in (_PROOF_ABBREVIATIONS.get(w, w) for w in text.split())
            if w not in _NAME_LEGAL and w not in _NAME_STOPWORDS and w not in _PROOF_TRUST_WORDS]
    out, run = [], False
    for w in kept:
        single = len(w) == 1 and w.isalpha()
        if single and run:
            out[-1] += w
        else:
            out.append(w)
        run = single
    return out


def _proof_variants(name: str, suffix: str) -> tuple:
    """(the name's variants as proof words, True when its venue tag disagrees with `suffix`)."""
    name, wrong = _proof_venue(name or "", suffix)
    return [_proof_words(ws) for ws in _name_variants(_STRICT_NOISE.sub(" ", name))], wrong


def instrument_names_match(ticker: str, ig_name: str, yahoo_name: str, strict: bool = False,
                           proof: bool = False) -> bool:
    """
    True when an IG instrument name and a Yahoo company name plausibly refer to
    the SAME company for this ticker. Shared by get_epic verification and the
    nightly identity sweep so the rule cannot drift. Matches on:
    - any significant word in common ("Land Securities Group PLC" <-> "Land Securities")
    - the two names equal once legal forms are dropped ("NN Group N.V." <-> "NN Group NV")
    - the ticker itself appearing as a word in either name ("IBM Corp" <-> ticker IBM)
    - the acronym of either name equalling the ticker ("International Business
      Machines" -> IBM; false-positive fix 2026-06-12)
    Accents and transliterations are folded first (Ströer = Stroeer, L'Oréal = L'Oreal).
    strict=True: ONLY the two core names being equal once legal forms, stopwords and IG's noise are dropped.
    proof=True (with strict): the same after the five proof normalisations above. The default is the order-path rule.
    """
    if strict and proof:
        suffix = _ticker_suffix(ticker)
        (iv, wrong), (yv, _) = _proof_variants(ig_name, suffix), _proof_variants(yahoo_name, suffix)
        return not wrong and any(a and a == b for a in iv for b in yv)
    if strict:
        iv, yv = (_name_variants(_STRICT_NOISE.sub(" ", n or "")) for n in (ig_name, yahoo_name))

        def name(ws):
            return [w for w in ws if w not in _NAME_LEGAL and w not in _NAME_STOPWORDS]
        return any(name(a) and name(a) == name(b) for a in iv for b in yv)
    iv, yv = _name_variants(ig_name), _name_variants(yahoo_name)

    def sig(variants):
        return {w for ws in variants for w in ws if w not in _NAME_STOPWORDS and len(w) > 2}

    def core(ws):
        return [w for w in ws if w not in _NAME_LEGAL]

    if sig(iv) & sig(yv):
        return True
    if any(core(a) and core(a) == core(b) for a in iv for b in yv):
        return True
    # Ticker/acronym checks use the YAHOO side only — the IG candidate being
    # validated may be literally named after the ticker while being the wrong
    # company (ASX Ltd vs ticker ASX = ASE Technology; caught in unit checks).
    iw = {w for ws in iv for w in ws if w not in _NAME_STOPWORDS}
    yw = [w for w in yv[0] if w not in _NAME_STOPWORDS]
    t = ticker.lower().replace(".l", "").replace("-", "")
    if t in yw and t in iw:
        return True   # both names carry the ticker word (IBM Corp <-> IBM ...)
    if len(yw) >= 2 and "".join(w[0] for w in yw) == t and t in iw:
        return True   # Yahoo acronym == ticker and IG carries it (Intl Business Machines -> IBM Corp)
    return False


def _name_search_term(yahoo_name: str) -> str:
    """A clean IG search term from a Yahoo company name — legal-suffix stopwords dropped, first few
    significant words kept ('Astellas Pharma Inc.' -> 'Astellas Pharma'). Used as a fallback when the
    ticker itself can't be resolved at IG (numeric-coded foreign tickers, e.g. Tokyo .T / Shenzhen .SZ,
    which IG lists by NAME, not by their local code). User 2026-08-01."""
    _sw = {"plc", "the", "inc", "corp", "corporation", "group", "ltd", "limited", "holdings", "holding",
           "trust", "ord", "and", "of", "co", "adr", "sa", "nv", "se", "ag", "class", "company", "co.,"}
    ws = [w for w in (yahoo_name or "").lower().replace(".", " ").replace(",", " ").split()
          if w not in _sw and len(w) > 1]
    return " ".join(ws[:3])


# Search-term aliases (user 2026-07-03): some index tickers can't be found by their raw symbol at IG.
# get_epic tries these name terms in order when the ticker matches. e.g. ^NSEI: try "India 50" then "NIFTY".
_SEARCH_TERM_ALIASES = {
    "^NSEI": ["India 50", "NIFTY"],
}

# Heuristic Yahoo->IG epic mapping (user 2026-07-04). FX "<PAIR>=X" maps to CS.D.<PAIR>.CFD.IP;
# indices use IG's known IX.D.* epics. UNLIKE the human-verified pins below, each heuristic pin is
# VALIDATED against IG (/markets/{epic} must answer) the first time it's used — on failure we fall
# through to the normal search, so a wrong guess can never route to the wrong instrument.
def _fx_heuristics():
    m = {}
    for pair in ("EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "NZDUSD", "USDCAD",
                 "EURGBP", "EURJPY", "GBPJPY", "EURCHF", "AUDJPY", "CADJPY", "CHFJPY",
                 "NZDJPY", "EURAUD", "GBPAUD", "EURCAD", "GBPCAD", "AUDNZD", "AUDCAD",
                 "EURNZD", "USDSGD", "USDHKD", "USDNOK", "USDSEK", "USDMXN", "USDZAR",
                 "USDCNY", "USDINR", "USDTRY", "USDPLN"):
        m[pair] = m[pair + "=X"] = f"CS.D.{pair}.CFD.IP"
    return m


_EPIC_HEURISTIC_PINS = {
    **_fx_heuristics(),
    # Indices (user-supplied + IG-standard epics)
    "^GSPC": "IX.D.SPTRD.CASH.IP", "SPX500": "IX.D.SPTRD.CASH.IP",     # S&P 500
    "^DJI": "IX.D.DOW.DAILY.IP",                                        # Dow
    "^IXIC": "IX.D.NASDAQ.CASH.IP", "NASDAQ": "IX.D.NASDAQ.CASH.IP",   # Nasdaq
    "^FTSE": "IX.D.FTSE.CASH.IP", "UK100": "IX.D.FTSE.CASH.IP",        # FTSE 100
    "^GDAXI": "IX.D.DAX.CASH.IP",                                       # DAX
    "^FCHI": "IX.D.CAC.CASH.IP",                                        # CAC 40
    "JPN225": "IX.D.NIKKEI.CASH.IP", "^N225": "IX.D.NIKKEI.CASH.IP",   # Nikkei
    "HK50": "IX.D.HANGSENG.CASH.IP", "^HSI": "IX.D.HANGSENG.CASH.IP",  # Hang Seng
    "^AXJO": "IX.D.ASX.CASH.IP",                                        # ASX 200
    "^STOXX50E": "IX.D.STXE.CASH.IP",                                   # Euro Stoxx 50
}
_HEURISTIC_VALIDATED: dict = {}    # epic -> True/False after the one-time IG check


def _heuristic_epic(ticker: str):
    """Return a VALIDATED heuristic epic for the ticker, or None (then normal search applies)."""
    epic = _EPIC_HEURISTIC_PINS.get(ticker)
    if not epic:
        return None
    if epic in _HEURISTIC_VALIDATED:
        return epic if _HEURISTIC_VALIDATED[epic] else None
    try:
        session.get(f"/markets/{epic}", version="3")
        _HEURISTIC_VALIDATED[epic] = True
        log.info(f"Heuristic epic validated: {hide(ticker)} -> {hide(epic)}")
        return epic
    except Exception as e:
        _HEURISTIC_VALIDATED[epic] = False
        log.warning(f"Heuristic epic REJECTED by IG ({hide(ticker)} -> {hide(epic)}): {hide_in(e, ticker, epic)} "
                    f"— falling back to search")
        return None


_EPIC_VERIFIED_OVERRIDES = {
    # ticker -> epic that the name-matcher CANNOT confirm but a human has verified correct
    # (user 2026-06-19). get_epic returns these DIRECTLY (Step 0) — authoritative pins.
    "ETH":  "CS.D.ETHUSD.TODAY.IP",   # spot Ether; Yahoo 'ETH' returns a Grayscale ETF name
    "SPCX": "UD.D.SPCXUS.DAILY.IP",   # SpaceX vs 'Space Exploration Technologies Corp.'
    # Pinned 2026-06-24 (user) from a verified IG /markets name lookup. Several CANNOT be
    # auto-resolved — a ticker search returns the wrong instrument (e.g. "PYPL" -> a YieldMax ETF,
    # "QBTS"/"RGTI" -> Defiance 2x-short ETFs), the real equity only surfaces on a NAME search.
    "PYPL": "UC.D.PYPLVUS.DAILY.IP",  # PayPal Holdings Inc (24 Hours)   — NOT the YieldMax PYPL ETF
    "MSTR": "UC.D.MSTR.DAILY.IP",     # Strategy Inc (ex-MicroStrategy)  — NOT the Morningstar AU ETF
    "SYM":  "UD.D.SVFCUS.DAILY.IP",   # Symbotic Inc                     — NOT Symphony/Symrise
    "FLY":  "UB.D.FLYUS.DAILY.IP",    # Firefly Aerospace Inc
    "FTAI": "SC.D.FTAIUS.DAILY.IP",   # FTAI Aviation (IG: Fortress Transportation & Infrastructure)
    "LUNR": "UB.D.LUNRUS.DAILY.IP",   # Intuitive Machines Inc
    "QBTS": "SH.D.XPOAUUS.DAILY.IP",  # D-Wave Quantum Inc               — NOT the Defiance 2x short
    "RGTI": "SG.D.SNIIUS.DAILY.IP",   # Rigetti Computing Inc            — NOT the Defiance 2x short
    "GLD":  "SI.D.GLDUS.DAILY.IP",    # SPDR Gold Shares (US)            — NOT NewGold (JSE)
    # Pinned 2026-10-27 (owner: "yes"). IG names it "Apache Corp", which fails the name check against
    # "APA Corporation"; IG's price 5167.8/5179.2 is 0.997x the last close 51.90 at scale 100. NOT APA Group (ASX).
    "APA":  "SA.D.APA.DAILY.IP",      # APA Corporation (ex-Apache)
    # Pinned 2026-11-21 (Architect ruling): Yahoo has no company name for a commodity, so the name check can never confirm
    # it. Same epic as the cached epic_lookup row ("Oil - US Crude") and config.EPIC_MAP ("US Crude Oil (WTI)"); Yahoo OIL
    # is CL=F (WTI futures). Old epic == new epic, measured.
    "OIL":  "CC.D.CL.USS.IP",         # US crude (WTI)
}


# Right epics the identity rules would otherwise call WRONG (epic code differs from the ticker AND the name is not the
# same core name). Each pair is the stored epic_lookup row, read 2026-11-30: 'Nebius Group NV (24 Hours) - uses old Yandex
# epic', 'MGM Resorts - SP (24 Hours)', 'Fox Corporation - A (24 Hours)', 'Marsh (24 Hours)'. Not pins: get_epic still
# reads the cached row, so an order_hold on it still applies. A pair (or a pin) waives the NAME rules only, never the
# family, share-type, Tokyo-code or depositary rules (architect 2026-11-30). THE release for a false NAME refusal: add the
# pair here with data-quality's evidence (docs/OPS_RUNBOOK.md, "Order holds").
_IDENTITY_CONFIRMED = {
    "NBIS": "UD.D.YNDX.DAILY.IP",
    "MGM":  "SE.D.MGG.DAILY.IP",
    "FOXA": "UB.D.FOXCAUS.DAILY.IP",
    "MRSH": "SE.D.MMC.DAILY.IP",
    # data-quality 2026-11-30: Eurowag is the trading name of W.A.G payment solutions PLC, which is what the stored row
    # says ('W.A.G payment solutions PLC'; Yahoo: 'Eurowag Group plc'). The two share no word, so the name match refused it.
    "EWG.L": "KA.D.WPSLN.DAILY.IP",
    # ig-integration 2026-12-08: IG lists Compagnie de Saint-Gobain S.A. as 'Cie de St-Gobain', priced in cents. Waives
    # the name rule on a STORED row only; the cache-miss name match does not read this table.
    "SGO.PA": "EC.D.SGO.DAILY.IP",
}


def _is_verified_epic(ticker: str, epic: str) -> bool:
    return _EPIC_VERIFIED_OVERRIDES.get(ticker) == epic or _IDENTITY_CONFIRMED.get(ticker) == epic


_YNAME_CACHE: dict = {}
# ticker -> WHY _yahoo_name gave '' (set whenever it returns ''; removed when it finds a name). get_epic reads it so a
# refusal says whether Yahoo was unreachable (retry later) or has no name for the symbol.
_YNAME_WHY: dict = {}
_WHY_UNREACHABLE = "Yahoo was unreachable (retry later)"
_WHY_NO_NAME = "Yahoo has no company name for this symbol (a 404, or neither longName nor shortName)"
_WHY_WEB_NO_NAME = "web tier: no scan name; identity not checked"


def _yahoo_name(ticker: str) -> str:
    """Company name for the EXACT ticker -- used to verify an IG epic is the right instrument. Memoised per process
    (one yfinance call per ticker). '' when there is none, and then _YNAME_WHY[ticker] says why: the lookup ended in an HTTP
    or transport error (unreachable: not cached, retried on the next call) or Yahoo ANSWERED with no name (a 404 "Quote not
    found", or neither longName nor shortName; cached). yfinance swallows HTTP errors unless hide_exceptions is off: 520 x 401
    'Invalid Crumb' read as "no name" on 2026-12-16 (P-95). On the website the name the scan stored is used instead
    (the GitHub jobs do not read the snapshot: that read reaches the database)."""
    if ticker in _YNAME_CACHE:
        return _YNAME_CACHE[ticker]
    # THE WEBSITE MUST NOT IMPORT yfinance (2026-10-21). It imports numpy, which is fatal on the IONOS host:
    # "Create an order" hung inside this import (stack dump on the host, measured) and the page reported
    # "Placement failed - no answer from server". The scan stored the same fact in the snapshot; with no name
    # the identity check fails open there, exactly as when Yahoo is unreachable.
    if os.environ.get("HVF_WEB_TIER") == "1":
        from instrument_name import scan_name
        name = scan_name(ticker)
        _set_name_why(ticker, name, _WHY_WEB_NO_NAME)
        _YNAME_CACHE[ticker] = name
        return name
    name, why, unreachable = "", _WHY_NO_NAME, False
    try:
        import yfinance as _yf
        debug = _yf.config.debug        # yfinance's process-wide switch: set for this lookup only, then put back
        hidden = debug.hide_exceptions
        debug.hide_exceptions = False
        try:
            info = _yf.Ticker(ticker).info or {}
        finally:
            debug.hide_exceptions = hidden
        name = info.get("longName") or info.get("shortName") or ""
    except Exception as e:
        response = getattr(e, "response", None)
        status = getattr(response, "status_code", None)
        named = " -- run this lookup outside GitHub Actions to see which instrument" if in_actions() else ""
        if status == 404 and "Quote not found" in response.text:
            log.warning(f"Yahoo name lookup for {hide(ticker)}: 404 Quote not found (no company name){named}")
        else:
            http = f" (HTTP {status})" if status else ""
            log.warning(f"Yahoo name lookup failed for {hide(ticker)}{http}: {type(e).__name__}: {hide_in(e, ticker)} "
                        f"(not cached; will retry){named}")
            why, unreachable = f"{_WHY_UNREACHABLE}: {type(e).__name__}{http}", True
    _set_name_why(ticker, name, why)
    if not unreachable:
        _YNAME_CACHE[ticker] = name
    return name


def _set_name_why(ticker: str, name: str, why: str) -> None:
    if name:
        _YNAME_WHY.pop(ticker, None)
    else:
        _YNAME_WHY[ticker] = why


# The IG share-code families of each Yahoo exchange suffix, from epic_lookup 2026-11-21 (.L 325 KA, .T 172 AJ, .HK 94 AC,
# .DE 16 ED) and 2026-11-30 (.AX 75 AA, 78 AB, 33 AF and 1 AJ, which is PDI.AX on a Japanese code; .AS 12 EG; .BR 8 EA;
# .PA 11 EC); .LS PO and .OL EL from ig-integration, P-417. A family belongs to one exchange and no other ticker may take
# it. A suffix not listed is never proven (proof_family_refusal), and an order is not judged on its own family.
_SUFFIX_FAMILY = {".L": ("KA.D.",), ".T": ("AJ.D.",), ".HK": ("AC.D.",), ".DE": ("ED.D.",),
                  ".AX": ("AA.D.", "AB.D.", "AF.D."), ".AS": ("EG.D.",), ".BR": ("EA.D.",), ".PA": ("EC.D.",),
                  ".LS": ("PO.D.",), ".OL": ("EL.D.",)}
_FAMILY_SUFFIX = {f: s for s, families in _SUFFIX_FAMILY.items() for f in families}
# A German preference share's IG name (P-417: a .DE ticker ending 3 is taken to be one).
_PREFERENCE_NAME = re.compile(r"\b(pfd|pref|preferred|vz|vorzug\w*)\b")
# IG's country code that ends a share's code body for each suffix (measured by data-quality 2026-12-18 on the evidence
# rows: a German share ends GY, a UK share LN, and FP, NA, BB for the others).
# Read only by epic_body_match(country=True), i.e. by the proof, never by an order.
_SUFFIX_COUNTRY = {".L": "LN", ".DE": "GY", ".PA": "FP", ".AS": "NA", ".BR": "BB"}
_US_FAMILIES = tuple(f"S{c}.D." for c in "ABCDEFGHI") + tuple(f"U{c}.D." for c in "ABCD")


def _is_suffixed(ticker: str) -> bool:
    """A Yahoo exchange suffix: .L, .T or two or three letters (.HK .NS .AX); a class share (BRK.B) is not one."""
    return ticker.endswith((".L", ".T")) or re.search(r"\.[A-Z]{2,3}$", ticker) is not None


def _depositary(name: str) -> bool:
    return re.search(r"\b(adr|gdr|ads)\b|\bh[- ]shares?\b|\bdepositary (receipt|interest|share)s?\b",
                     (name or "").lower()) is not None


# Symbols of ours that look like US tickers but are no US share: OIL (our Commodities market) and ETH (crypto, the spot
# Ether pin). test_identity_sweep.py fails if a non-equity market gains a plain-looking symbol that is not here.
_NOT_US_SHARES = frozenset({"OIL", "ETH"})


def _is_plain_us(ticker: str) -> bool:
    """A US share as the scanner writes it: one to five letters, perhaps a share class (BRK.B, BF-B)."""
    return ticker not in _NOT_US_SHARES and re.fullmatch(r"[A-Z]{1,5}([.-][A-KM-Z])?", ticker) is not None


def _share_code_differs(ticker: str, body: str) -> bool:
    """True when a US epic's code does not start with the ticker, nor the ticker with the code."""
    code, own = (re.sub(r"[^A-Z0-9]", "", s.upper()) for s in (re.sub(r"US$", "", body), ticker))
    return not (code.startswith(own) or own.startswith(code))


def _wrong_market(ticker: str, epic: str, ig_name: str = None, yahoo_name: str = "") -> bool:
    """True when `epic` is another market's listing of this ticker and must never be traded for it.
    - A share family belongs to one exchange (_FAMILY_SUFFIX) and is refused for any other ticker. MEASURED
      2026-10-26 on the UK share code (KA.D.): every one of the 61 non-.L
      rows on KA.D. codes was another listing -- 56 a different company or product (TSMC -> TomCo Energy, PRU (US
      Prudential Financial) -> Prudential plc, FOUR (Shift4) -> 4imprint), 5 the same company listed elsewhere (HSBC,
      0005.HK, S32.AX, FERG, WPM). Even those are wrong for an order: the levels come from the scanned listing's prices --
      0005.HK closed 142.50 HKD the day HSBA.L closed 1,352.00p (2026-10-23) -- so they would be placed ~9.5x away.
    - The converse for a listed suffix (_SUFFIX_FAMILY): such a ticker takes only its own families.
    - A plain US ticker takes only a US share family (SA-SI, UA-UD).
    - A .T ticker's own code is in the epic (9147.T on AJ.D.9062JT is not it).
    - With both names: a plain US ticker whose epic code differs AND whose core name differs (strict) is another company.
      This NAME rule is the only one a pin or _IDENTITY_CONFIRMED pair waives.
    - A suffixed ticker never takes a US line (epic body ends US: ABB.NS on 'ABB Ltd - ADR', SA.D.ABBUS) -- MEASURED
      2026-11-21: 0 of 653 suffixed epic_lookup rows has one.
    - With `ig_name`: a depositary name (ADR, GDR, ADS, H shares) when the Yahoo name has none (M&M.NS on
      'Mahindra & Mahindra Ltd - GDR', PK.D.MHID: the one such suffixed row, 11.5% off its close).
    - A .DE ticker ending 3 is a preference share (P-417: VOW3.DE was on the Volkswagen ordinary line): an IG name
      saying (Ord) is wrong; otherwise the code must be the ticker's (with or without GY) or the name say preference."""
    epic = str(epic or "")
    owner = _FAMILY_SUFFIX.get(epic[:5])
    if owner and not ticker.endswith(owner):
        return True
    family = next((f for sfx, f in _SUFFIX_FAMILY.items() if ticker.endswith(sfx)), None)
    if family and not epic.startswith(family):
        return True
    parts = epic.split(".")
    body = parts[2] if len(parts) > 2 else ""
    if _is_suffixed(ticker) and body.endswith("US"):
        return True
    if ticker.endswith(".T") and ticker[:-2] not in body:
        return True
    if ticker.endswith("3.DE"):
        name, stem = (ig_name or "").lower(), ticker[:-3]
        if "(ord)" in name or not (body in (stem, stem + "GY") or _PREFERENCE_NAME.search(name)):
            return True
    if _is_plain_us(ticker):
        if not epic.startswith(_US_FAMILIES):
            return True
        if (ig_name and yahoo_name and not _is_verified_epic(ticker, epic) and _share_code_differs(ticker, body)
                and not instrument_names_match(ticker, ig_name, yahoo_name, strict=True)):
            return True
    return (ig_name is not None and _is_suffixed(ticker)
            and _depositary(ig_name) and not _depositary(yahoo_name))


_SHARE_FAMILIES = tuple(f for families in _SUFFIX_FAMILY.values() for f in families) + _US_FAMILIES


def name_confirmed(ticker: str, epic: str, ig_name: str, yahoo_name: str, proof: bool = False) -> bool:
    """The name rule: the same core name (strict), from two sources -- or waived, by a pin or _IDENTITY_CONFIRMED pair,
    or by a heuristic pin outside the share families (FX, indices: there is no company to name).
    proof=True (only the evidence verdict and the evidence job ask): the strict match also takes the proof
    normalisations, and the code being the ticker's own with the lenient name match is enough too (data-quality
    2026-12-18). Without it the sweep's answers are unchanged (a plain-US code with a differing name is NAME_REVIEW)."""
    if _is_verified_epic(ticker, epic) or (_EPIC_HEURISTIC_PINS.get(ticker) == epic
                                           and not epic.startswith(_SHARE_FAMILIES)):
        return True
    if _names_unusable(ig_name, yahoo_name):
        return False
    if not proof:
        return instrument_names_match(ticker, ig_name, yahoo_name, strict=True)
    if instrument_names_match(ticker, ig_name, yahoo_name, strict=True, proof=True):
        return True
    # The code is the ticker's own (with IG's country code for a suffix, or a plain US share's) and the names share a word.
    own_code = (any(ticker.endswith(sfx) for sfx in _SUFFIX_COUNTRY) or _is_plain_us(ticker)) \
        and epic_body_match(ticker, epic, country=True)
    return bool(own_code) and instrument_names_match(ticker, ig_name, yahoo_name)


def _names_unusable(ig_name: str, yahoo_name: str) -> bool:
    """A name is missing -- or, on the website only, the two are the same string: there our name is the scan's stored one,
    which may have been copied from IG. A job asks Yahoo itself, so equal names are two sources agreeing. The caller has
    already blanked a name that is only the symbol."""
    ig, yahoo = (ig_name or "").strip().lower(), (yahoo_name or "").strip().lower()
    return not ig or not yahoo or (os.environ.get("HVF_WEB_TIER") == "1" and ig == yahoo)


def identity_verdict(ticker: str, epic: str, ig_name: str, yahoo_name: str, ig_type: str = None,
                     expected_type: str = None, price_match: bool = None, listing_ok: bool = None) -> str:
    """THE verdict on a (ticker, epic) pair. 'WRONG' (_wrong_market), 'UNVERIFIED' (_names_unusable, or a name that is
    only the symbol: never OK), 'OK' (confirmed pair or the same core name) or 'NAME_REVIEW'. Only the
    evidence job gives IG's type, the expected type and whether the price matched, and only then can the answer be
    'PROVEN' (else 'NOT_PROVEN', or one of the failures above); there a pin or confirmation waives the name rule, a
    missing name included. PROVEN also needs listing_ok True (a code that does not expire, on a market not OFFLINE);
    None is not True."""
    if is_placeholder_name(yahoo_name, ticker):
        yahoo_name = ""
    if _wrong_market(ticker, epic, ig_name, yahoo_name):
        return "WRONG"
    evidence = not (ig_type is None and expected_type is None and price_match is None and listing_ok is None)
    unusable = _names_unusable(ig_name, yahoo_name)
    if unusable and not (evidence and name_confirmed(ticker, epic, ig_name, yahoo_name, proof=evidence)):
        return "UNVERIFIED"
    if not name_confirmed(ticker, epic, ig_name, yahoo_name, proof=evidence):
        return "NAME_REVIEW"
    if not evidence:
        return "OK"
    return "PROVEN" if ig_type and ig_type == expected_type and price_match and listing_ok is True else "NOT_PROVEN"


# THE switch for automatic order_hold writing (the identity sweep and get_epic's wrong-name cache hit). OFF until the
# test specialist and the owner have seen the list it would hold. Off: the finding is logged and nothing is written.
IDENTITY_AUTO_HOLD = False


def hold_wrong_identity(ticker: str, epic: str, why: str) -> bool:
    """Set epic_lookup.order_hold on this ticker's row (never delete it; an existing hold is kept). True when written,
    False when IDENTITY_AUTO_HOLD is off. A database error raises."""
    if not IDENTITY_AUTO_HOLD:
        log.warning(f"identity {hide(ticker)}: WOULD set order_hold on {hide(epic)} ({hide(why)}); automatic holds are "
                    f"OFF, not written")
        return False
    text = f"{datetime.now(timezone.utc).date()}: {_IDENTITY}{why}"
    db = get_db()
    try:
        db.run("update epic_lookup set order_hold = :h where ticker = :t and epic = :e "
               "and coalesce(order_hold, '') = ''", h=text, t=ticker, e=epic)
    finally:
        db.close()
    log.error(f"identity {hide(ticker)}: order_hold set on {hide(epic)}: {hide(why)}")
    return True


PRICE_CHECK_CLOSES = 5     # P-05: the price check allows any of the last 5 stored closes (a trigger day moves 10-15%)


def _last_close(ticker: str):
    """The ticker's last PRICE_CHECK_CLOSES stored closes from the last 14 days (a list, oldest first; P-05, owner
    2026-11-11 -- was the single latest close: 360.AX fell 15% on its trigger day and rose 10% the next, so the one-close
    8% check refused its correct IG epic and the order was lost). Read through price_bars (the price bars file
    when it is current, else at most ~10 rows of price_history). None when there is none -- never scanned, or no recent
    bar. A database or file error RAISES (it used to be swallowed and read as "no close, skip the check"); get_epic names
    it in the refusal."""
    import price_bars
    start = (datetime.now(timezone.utc) - timedelta(days=14)).date()
    db = get_db()
    try:
        rows = price_bars.ohlcv(db, ticker, start, None, lambda: db.run(
            "select bar_date, open, high, low, close, volume from price_history "
            "where ticker = :t and bar_date >= :s order by bar_date", t=ticker, s=start))
    finally:
        db.close()
    closes = [float(r[4]) for r in rows or () if r[4] is not None]
    return closes[-PRICE_CHECK_CLOSES:] or None


def _price_matches(market: dict, close) -> bool:
    """True when _price_match finds a close."""
    return _price_match(market, close) is not None


PROOF_MIN_CLOSES = 5          # the proof needs a full run of stored closes
PROOF_MAX_SPREAD = 1.5        # ... that agree: highest / lowest close. MEASURED 2026-12-18 on 459 share rows with 2 or more
#                               closes, genuine series reach 1.264; the one inconsistent series (one close 100x another) is 100.
PROOF_BAND = (0.92, 1.08)     # IG's mid over the latest close, after the scale (the same 8% as the order-path check)


def _proof_scale(currency: str) -> int:
    """IG quotes a share in pence when its first currency is GBP (scale 1) and in cents or the like otherwise (100).
    MEASURED 2026-12-18 over 300 proven rows: GBP first 243 at scale 1; USD 38, EUR 14, NOK 5 at scale 100."""
    return 1 if str(currency or "").split(",")[0].strip() == "GBP" else 100


def _proof_price(market: dict, closes, currency: str) -> tuple:
    """(latest close, scale) or (None, the cause) -- the stricter price test a proof needs (see _price_match)."""
    px = [float(p) for p in (market.get("bid"), market.get("offer")) if p]
    closes = [float(c) for c in (closes if isinstance(closes, (list, tuple)) else [closes]) if c]
    if not px:
        return None, "IG gives no price"
    if not str(currency or "").strip():
        return None, "IG gives no currency, so the price scale is unknown"
    if len(closes) < PROOF_MIN_CLOSES:
        return None, f"{len(closes)} stored closes, {PROOF_MIN_CLOSES} needed"
    if min(closes) <= 0 or max(closes) == min(closes):
        return None, "the stored closes are a flat series" if min(closes) > 0 else "a stored close is not above zero"
    if max(closes) / min(closes) > PROOF_MAX_SPREAD:
        return None, f"the stored closes disagree (highest {max(closes)} is more than {PROOF_MAX_SPREAD}x lowest {min(closes)})"
    scale, mid = _proof_scale(currency), sum(px) / len(px)
    if not PROOF_BAND[0] <= mid / closes[-1] / scale <= PROOF_BAND[1]:
        return None, f"IG's mid {mid:g} is not within 8% of the latest close {closes[-1]:g} at scale {scale}"
    return closes[-1], scale


_NON_EXPIRING_CODES = ("DAILY", "CFD", "CASH", "TODAY", "USS")    # MEASURED 2026-12-18 (see listing_refusal)
_EXPIRING_CODE = re.compile(r"(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC|MONTH\d*|\d+)", re.I)


def proof_family_refusal(ticker: str, epic: str, expected_type: str) -> Optional[str]:
    """Why `epic`'s family cannot prove `ticker`, else None (P-417, fails closed, first match): an index takes IX.D.; a
    suffixed ticker takes its suffix's families, and a suffix with none (.SS .SZ .NS .BO .MI .IR ...) is never proven;
    a plain US ticker takes a US share family; anything else is not judged here. Proof only."""
    epic = str(epic or "")
    if expected_type == "INDICES":
        return None if epic.startswith("IX.D.") else "an index needs an IX.D. code"
    if _is_suffixed(ticker):
        suffix = ticker[ticker.rindex("."):]
        if suffix not in _SUFFIX_FAMILY:
            return f"no IG family is known for {suffix}, so it cannot be proven"
        if not epic.startswith(_SUFFIX_FAMILY[suffix]):
            return f"not an IG code family of {suffix}"
    elif _is_plain_us(ticker) and not epic.startswith(_US_FAMILIES):
        return "not a US share code family"
    return None


def listing_refusal(epic: str, market_status: str, ticker: str, expected_type: str) -> Optional[str]:
    """Why this listing cannot be proven, else None: first proof_family_refusal, then the expiry and status rules. An
    ALLOW-list: only a code whose fourth part is one of the forms
    MEASURED 2026-12-18 on non-expiring codes (_NON_EXPIRING_CODES) can be shown not to expire; any other part -- a
    month, MONTHn, a number, or a dated form nobody measured -- is refused and named. IG's own `expiry` field was not
    read: its encoding for a share is UNVERIFIED. Also refused: a code with no fourth part, and a market IG reports
    OFFLINE. Proof only: the order path never calls this."""
    family = proof_family_refusal(ticker, epic, expected_type)
    if family:
        return family
    parts = str(epic or "").split(".")
    if len(parts) < 4 or not parts[3]:
        return "the code has no expiry part, so it cannot be shown not to expire"
    if parts[3] not in _NON_EXPIRING_CODES:
        if _EXPIRING_CODE.fullmatch(parts[3]):
            return "the code expires"
        return (f"the code's fourth part {parts[3]!r} is not one of {', '.join(_NON_EXPIRING_CODES)}, "
                f"so it cannot be shown not to expire")
    return "the market is OFFLINE" if market_status == "OFFLINE" else None


def _price_match(market: dict, close, currency: str = None) -> Optional[tuple]:
    """(close, scale) that IG's mid price matched, else None. With `currency` (only the evidence job's check_pair gives
    it) it is the proof's test instead and returns (None, cause) on failure: see _proof_price.
    The order-path test, without `currency`: IG's mid price matched, else None. IG's price for a search result sits within 8% of ONE of the ticker's recent closes (`close` is a float or a
    list of them), in the same units or x100 either way (pence/cents). P-05 2026-11-11 MEASURED over the 39 removed
    wrong-instrument epics that had IG prices and stored closes: 0 accepted by the last close, 0 by any of the last 5;
    the nearest sat 11.5% (M&M.NS) and 13.2% (3382.T, best of 5) from a close, outside the 8% band. MEASURED 2026-10-26: 13 scanned tickers sat on another instrument's code that the name check let
    through -- APA (Apache, close 51.90) on APA Group at 1,148 (22x); ICGT.L (1,374p) on ICG PLC at 1,799 (1.31x);
    ISHG on SHY's code (1.10 after /100). Apache's own code was 5,173.5 (0.997 after /100). False when IG gives no
    price or there is no close: nothing then confirms the instrument, so it is not used (2026-11-21: it used to read
    "no evidence" as a pass; the China A50 index IX.D.XINHUA.DFB.IP has no price)."""
    if currency is not None:
        return _proof_price(market, close, currency)
    bid, offer = market.get("bid"), market.get("offer")
    px = [float(p) for p in (bid, offer) if p]
    if not px or not close:
        return None
    mid = sum(px) / len(px)
    closes = close if isinstance(close, (list, tuple)) else [close]
    return next(((c, scale) for c in closes if c for scale in (1, 100, 0.01) if 0.92 <= mid / c / scale <= 1.08), None)


def tickers_for_epics(epics, every: bool = False) -> dict:
    """{epic: ticker} from epic_lookup for ONLY the given epics -- the IG positions/orders in hand. Six readers each
    read the whole table (2,199 rows) to name a handful of positions: 336,368 rows in 153 calls over 17 h, the
    biggest query by rows (MEASURED 2026-10-27, pg_stat_statements). `order by ctid` keeps the whole-table scan's
    answer where several tickers share an epic (last row wins): MEASURED identical for all 2,164 epics, and for each
    of the 27 shared epics asked alone. Raises on a database error, as the whole-table read did.
    every=True (the duplicate-order guard): {epic: set of ALL its tickers}, each shared epic logged -- last row
    wins left a held instrument unskipped (USDCAD and LDO share one epic; only LDO was named)."""
    epics = sorted({str(e) for e in epics or () if e})
    if not epics:
        return {}
    from db_pool import get_db
    db = get_db()
    try:
        rows = db.run("select ticker, epic from epic_lookup where epic = any(:e) order by ctid", e=epics) or []
    finally:
        db.close()
    missing = len(epics) - len({str(e) for _, e in rows if e})
    if missing:
        log.warning(f"epic_lookup: {missing} of {len(epics)} epic(s) asked for are not in epic_lookup")
    if not every:
        return {str(e): t for t, e in rows if e}
    held_by = {}
    for t, e in rows:
        if e:
            held_by.setdefault(str(e), set()).add(t)
    for e, tickers in held_by.items():
        if len(tickers) > 1:
            log.warning(f"epic_lookup: {e} is shared by {hide(', '.join(sorted(tickers)))}; all are treated as held")
    return held_by


def live_tickers() -> set:
    """Tickers with a live working order or a tracked open position. The one definition of "live": the Data Quality
    Audit and the get_epic alerts both use it (owner 2026-11-06: only a finding on a live order or position is
    emailed)."""
    db = get_db()
    try:
        rows = db.run("select ticker from working_orders where status in ('PENDING','WATCHING') "
                      "union select ticker from positions") or []
    finally:
        db.close()
    return {r[0] for r in rows}


def _epic_alert(ticker: str, summary: str, detail: str = "", always: bool = False) -> None:
    """get_epic's alerts about an epic it REFUSED (no name match, not near the price, a non-UK epic for a .L share: the
    ticker is untradeable, not wrong) are emailed ONLY when the ticker has a live order or position. always=True is for
    a true wrong-instrument finding -- a CACHED epic that is another company -- which is emailed regardless (owner
    2026-11-09: "if the instrument is incorrect it must be found before a live order"). The refusals (owner 2026-11-06:
    "I am still getting email each night about 100's of instruments - please resolve them yourself"; owner 2026-11-09:
    "I'm still getting many daily system alerts"). MEASURED 2026-11-09, Morning Chain 03:30: the price step asked for
    an epic for every ticker, 42 had none (FTSE 250 shares IG does not list, US names with no matching code), each
    raised this alert -- 10 emailed, 32 held back by the daily cap, none on a live order. A miss is not cached, so it
    repeats every run. Everyone still gets the run-log line and the Slack post. If the live set cannot be read the
    alert is not emailed and the error is logged, as the audit does."""
    normalized = ticker[:-2] if ticker.endswith(".L") and len(ticker) > 2 else ticker
    live = always
    if not always:
        try:
            live = bool({ticker, normalized} & live_tickers())
        except Exception as e:
            log.error(f"get_epic {hide(ticker)}: alert not checked against live orders: {hide_in(e, ticker, normalized)}")
    try:
        from notify import alert_system_error
        alert_system_error("EPIC_LOOKUP", "get_epic", summary, detail, email=live)
    except Exception:
        pass


def _own_market(ticker: str, markets: list, y_name: str, alert: bool = True) -> list:
    """The search results that can be this ticker's listing: not another market's family, not a US line for a suffixed
    ticker, not a depositary receipt the Yahoo name does not describe (_wrong_market). Filtered BEFORE the best is
    chosen, so a refused code can never win on score. When everything is refused, one alert goes through the live gate."""
    kept = [m for m in markets if not _wrong_market(ticker, m.get("epic", ""), m.get("instrumentName", ""), y_name)]
    if markets and not kept:
        log.error(f"get_epic {hide(ticker)}: all {len(markets)} IG results are another market's listing -- refusing")
        if alert:
            _epic_alert(ticker, f"{ticker}: every IG result is another market's listing (non-UK epic, US line or ADR/GDR) -- "
                            f"NOT cached, instrument skipped. Verify manually.",
                        detail=str([(m.get("epic"), str(m.get("instrumentName")).replace("<", "(").replace(">", ")"))
                                for m in markets[:6]]))   # IG's names go into an HTML email part: no tags
    return kept


# Step 1c guard (P-26): an epic instrument-master removed as the wrong instrument must not be re-resolved by an IG search
# until instrument-master clears the row (epic_lookup_removed.cleared_at). ENFORCED (owner 2026-12-01: "enforce the
# block"); False = log-only, it says what it WOULD refuse and counts it. The evidence search, get_epic(store=False), is exempt.
EPIC_REMOVED_ENFORCE = True
EPIC_REMOVED_WOULD_REFUSE = 0
# P-407 (P-96 D2=A): the order path, get_epic(store=True), uses only a pinned or stored epic and never searches IG for
# one; False = the live search as before. The evidence search, get_epic(store=False), still searches.
EPIC_STORED_ONLY = True


_REMOVED_UNREADABLE = "epic_lookup_removed could not be read"


def _said_of_removed(text: str) -> str:
    """The removed-row refusal as a LOG says it: the epic and the free-text reason name the instrument."""
    if not in_actions() or text.startswith(_REMOVED_UNREADABLE):    # a failed read names no instrument, and is not a row
        return text
    return "an uncleared epic_lookup_removed row exists (its reason is in that table)"


def _removed_epic_refusal(ticker: str, enforce: bool = None) -> Optional[str]:
    """The text to refuse `ticker` with because an uncleared epic_lookup_removed row exists, else None. A read error
    never passes silently: log-only mode logs its TYPE and carries on; ENFORCE mode refuses and names the type.
    enforce=True (the promotion step, which writes the cache): refuse on a read error whatever the switch says."""
    global EPIC_REMOVED_WOULD_REFUSE
    enforce = EPIC_REMOVED_ENFORCE if enforce is None else enforce
    try:
        db = get_db()
        try:
            rows = db.run("select removed_at, reason, epic from epic_lookup_removed "
                          "where ticker = :t and cleared_at is null order by removed_at desc limit 1", t=ticker)
        finally:
            db.close()
    except Exception as e:
        kind = type(e).__name__
        if not enforce:
            log.warning(f"get_epic {hide(ticker)}: epic_lookup_removed could not be read ({kind}); log-only mode, continuing")
            return None
        # Type only in the message (it reaches the browser); the full error is in the traceback, which getMessage never sees.
        log.error(f"get_epic {hide(ticker)}: refused -- epic_lookup_removed could not be read ({kind}), so IG was not searched",
                  exc_info=True)
        return f"{_REMOVED_UNREADABLE} ({kind}; the log has the full error)"
    if not rows:
        return None
    removed_at, reason, epic = rows[0][0], rows[0][1], rows[0][2]
    text = (f"this ticker's epic {epic} was removed from the cache as the wrong instrument on {removed_at} ({reason}); "
            f"instrument-master has not cleared it, so IG was not searched")
    if not enforce:
        EPIC_REMOVED_WOULD_REFUSE += 1
        log.warning(f"get_epic {hide(ticker)}: LOG-ONLY, would refuse: {_said_of_removed(text)}")
    return text


def _said_why(why: str) -> str:
    """get_epic's cause as the order path's LOG says it. A cause can quote the company, the epic or a removed row's free
    text, so in Actions it is not repeated. get_epic has logged its own line; a missing epic is NOT emailed, and the full
    cause is kept only if alert_missed_trade can write missed_trade_log."""
    return ("the get_epic line above says which check refused; the full cause is not emailed, and is kept in "
            "missed_trade_log.last_reason only if that write succeeds") if in_actions() else why


def _no_epic(ticker: str, why: str):
    """get_epic gives up: remember WHY for the alert, return None."""
    LAST_EPIC_WHY[ticker] = why
    return None


def _no_market(ticker: str, sent: list):
    """get_epic's refusal when IG's search returned nothing. It names the terms asked, so the email claims no more than
    that. run_ig_listing_evidence reads the opening words."""
    log.warning(hide_in(f"No IG market found for ticker: {ticker} (tried {sent})", ticker, *sent))
    return _no_epic(ticker, f"IG's market search returned no market for {', '.join(map(repr, sent))}; this does not show "
                            "IG does not list it")


def epic_missing_why(ticker: str) -> str:
    """WHY get_epic returned None for `ticker` on this thread (what _no_epic recorded), or the line saying it recorded
    none. CONSUMES the entry: call it once per failure and keep the string."""
    return LAST_EPIC_WHY.pop(ticker, None) or ("get_epic returned nothing and recorded no reason (it did not raise); "
                                               "check the run log")


# Starts every identity refusal reason (and, in hold_wrong_identity's text, an automatic hold): notify classes it
# WRONG_INSTRUMENT, so the email does not give the account-size advice.
_IDENTITY = "identity check: "
_HOLD = "order hold: "   # starts the _no_epic reason for epic_lookup.order_hold; the alerts then say that, not "no epic"


_NO_EPIC_ADVICE = ("Check IG working orders and positions for this instrument first; no order was sent, so nothing needs "
                   "undoing. Then find the market on IG by its name and check it is the same listing.")


def _missing_epic_alert(why: str, advice: str) -> str:
    """The missed-order reason when get_epic gave None: a hold stands alone, a missing epic keeps its wording."""
    return why if why.startswith(_HOLD) else f"No IG epic found -- {why}. {advice}"


def _epic_row(ticker: str):
    """(epic_lookup rows for ticker, the hold reason or None). THE one order-hold decision: get_epic and the WATCHING
    promotion both read it here. A held row moved to epic_lookup_removed holds until cleared. A database error
    raises."""
    db = get_db()
    try:
        rows = db.run("select epic, description, order_hold from epic_lookup where ticker = :t "
                      "union all select null, null, order_hold from epic_lookup_removed "
                      "where ticker = :t and cleared_at is null and order_hold is not null", t=ticker)
    finally:
        db.close()
    held = [r[2] for r in rows if r[2]]
    return [r for r in rows if r[0]], (f"{_HOLD}{held[0]}" if held else None)


def _lse_normalized(ticker: str) -> str:
    """The ticker without Yahoo's London suffix: LAND.L -> LAND, BA..L -> BA., BT-A.L -> BT-A."""
    return ticker[:-2] if ticker.endswith('.L') and len(ticker) > 2 else ticker


def stored_epic(ticker: str, cached: dict) -> Optional[str]:
    """The code get_epic would use without searching -- verified pin, then heuristic pin, then the epic_lookup row
    (`cached`: ticker -> epic) -- or None. Asks IG nothing and ignores order holds: run_ig_listing_evidence checks it."""
    keys = (ticker, _lse_normalized(ticker))
    for table in (_EPIC_VERIFIED_OVERRIDES, _EPIC_HEURISTIC_PINS):
        for key in keys:
            if table.get(key):
                return table[key]
    return cached.get(ticker)


def cache_epic(ticker: str, epic: str, description: str, market_type: str) -> bool:
    """THE writer of an epic_lookup row (get_epic's Step 3 and the evidence job's promotion). Inserts a new row, or fills
    a row whose epic is empty (its description and market type are kept when it has them). A row that already has an
    epic is never changed. True when exactly this one row was written or filled, False when the ticker already had an
    epic. A database error raises."""
    db = get_db()
    try:
        rows = db.run(
            """insert into epic_lookup (ticker, epic, description, market_type)
               values (:v_ticker, :v_epic, :v_desc, :v_mtype)
               on conflict (ticker) do update set epic = excluded.epic,
                 description = coalesce(nullif(epic_lookup.description, ''), excluded.description),
                 market_type = coalesce(nullif(epic_lookup.market_type, ''), excluded.market_type)
               where epic_lookup.epic = '' returning ticker""",
            v_ticker=ticker, v_epic=epic, v_desc=description, v_mtype=market_type   # key = ORIGINAL ticker (.L kept)
        )
    finally:
        db.close()
    if len(rows or []) != 1:
        return False
    log.info(f"Epic cached: {hide(ticker)} → {hide(epic)} (the row is in epic_lookup)")
    return True


def epic_code_confirmed(ticker: str, epic: str) -> bool:
    """The code-form rule, waived where the pair is already confirmed: IG's code carries the ticker's own code
    (epic_body_match), or the pair is a verified pin or a heuristic pin (EWG.L, NBIS, MGM have codes of another form).
    Waives ONLY the code form: never an order hold, a removed row, a shared epic, the same company or a different epic."""
    return bool(epic_body_match(ticker, epic) or _is_verified_epic(ticker, epic)
                or _EPIC_HEURISTIC_PINS.get(ticker) == epic)


def epic_body_match(ticker: str, epic: str, country: bool = False) -> Optional[str]:
    """Whether IG's code carries the ticker's own code: 'exact' (KA.D.LAND. for LAND.L), 'us' (UC.D.AAPLUS. for AAPL),
    else None. One definition: get_epic's scoring and the promotion step.
    country=True (only name_confirmed asks; get_epic and the promotion step never do, so their answers are unchanged):
    a suffixed ticker's own code, punctuation ignored, is 'stem' bare (ED.D.ZZZ. for ZZZ.DE) or 'country' when IG's country code for its suffix
    (_SUFFIX_COUNTRY) follows it (data-quality measured both forms on the German rows)."""
    normalized = _lse_normalized(ticker)
    body = normalized.replace(".", "").replace("-", "")
    hk = re.fullmatch(r"0*(\d+)\.HK", normalized)
    if hk:
        body = f"{int(hk.group(1))}HK"  # IG writes Hong Kong codes without the leading zeros: 0836.HK is AC.D.836HK
    parts = str(epic or "").split(".")
    mid = parts[2] if len(parts) > 2 else ""
    answer = "exact" if mid == body else "us" if mid == body + "US" else None
    suffix = next((s for s in _SUFFIX_COUNTRY if ticker.endswith(s)), None)
    if answer or not country or not suffix:
        return answer
    alnum = (re.sub(r"[^A-Z0-9]", "", x.upper()) for x in (mid, ticker[:-len(suffix)]))
    code, own = alnum
    if not own:
        return None
    return "stem" if code == own else "country" if code == own + _SUFFIX_COUNTRY[suffix] else None


def get_epic(ticker: str, store: bool = True) -> Optional[str]:
    """
    Return the IG epic code for a given ticker symbol.

    Lookup order:
      1. A pinned epic, then the Supabase epic_lookup table
      2. IG /markets?searchTerm= API -- only with store=False, or with EPIC_STORED_ONLY off (the result is then cached).
         Otherwise a ticker with no pinned or stored epic is refused without asking IG.

    Returns None if the instrument cannot be found, or its epic_lookup row carries an order_hold (pins and heuristics
    return first, so a hold does not reach them). A database error raises.

    store=False (evidence search, nothing is acted on): no cache write, no purge of a bad row, no alert; a suffixed
    ticker is searched without its suffix; the company name is searched even when the ticker search returns nothing;
    the terms sent and markets returned go in LAST_EPIC_TERMS / _SEEN; and a failed name search raises instead of
    reading as "no match"; and the removed-epic block (Step 1c) is not applied, so a removed ticker can earn clearance.
    """
    if not store:
        LAST_EPIC_TERMS.pop(ticker, None)
        LAST_EPIC_SEEN.pop(ticker, None)

    # Normalize Yahoo Finance LSE suffix before lookup.
    # Yahoo appends .L for LSE stocks (LAND.L, BA..L, RR.L, BT-A.L).
    # EPIC_MAP and the DB are keyed without .L (LAND, BA., RR, BT-A).
    # Strip the trailing .L so the cache always hits the right key.
    normalized = _lse_normalized(ticker)

    # Step 0 — human-verified PIN (user 2026-06-24). A ticker in _EPIC_VERIFIED_OVERRIDES has a
    # hand-verified epic; return it DIRECTLY, bypassing cache/IG-search/identity-check. This is what
    # makes a pin authoritative — essential for tickers the auto-resolver CANNOT find (a "PYPL" search
    # returns a YieldMax ETF, "QBTS"/"RGTI" return Defiance 2x-short ETFs; the real equity only
    # surfaces on a name search). Checked on both the raw and .L-normalised key.
    _pin = _EPIC_VERIFIED_OVERRIDES.get(ticker) or _EPIC_VERIFIED_OVERRIDES.get(normalized)
    if _pin:
        log.info(f"Epic pin (verified override): {hide(ticker)} → {hide(_pin)}")
        return _pin

    # Step 0b — heuristic Yahoo->IG mapping (FX =X pairs, indices), validated against IG on first use.
    _h = _heuristic_epic(ticker) or _heuristic_epic(normalized)
    if _h:
        return _h

    # Yahoo company name for identity checks. (Bug fix, user 2026-06-19: y_name was referenced
    # below and on the miss path but NEVER assigned — the wrong-instrument guard NameError'd, so
    # it never ran. That is how rows like AXP→AXP Energy persisted.)
    y_name = _yahoo_name(ticker)
    if y_name and is_placeholder_name(y_name, ticker):
        _YNAME_WHY[ticker] = f"the name source gave only the symbol ({y_name!r}), which is no company name"
        y_name = ""

    # Step 1 — Check Supabase cache. The cache key IS the original ticker:
    # UK rows are keyed WITH the .L suffix (migrated 2026-06-12) because bare
    # keys collide across markets — 'TSCO' is Tesco PLC in London and Tractor
    # Supply in New York; 'LAND' is Land Securities and Gladstone Land. A .L
    # ticker must therefore NEVER fall back to a bare-key row.
    try:
        rows, hold = _epic_row(ticker)
    except Exception as e:
        e.hold_unread = True      # size_working_order says the ticker may be on hold
        raise
    if hold:
        # Keyed on the TICKER, not the epic (3407.T shares 2502.T's epic and stays tradable). Before the identity
        # check, so a held row is never purged or re-searched.
        log.warning(f"get_epic {hide(ticker)}: "
                    + ("refused by epic_lookup.order_hold (its text is in that row)" if in_actions() else hold))
        return _no_epic(ticker, hold)
    if rows:
        cached_epic, cached_desc = rows[0][0], rows[0][1]
        # Validate identity on the cache HIT too (user 2026-06-19). Previously a hit was returned
        # unchecked, so stale wrong rows (AXP→AXP Energy, SPGI→Spain 35, TGT→11880 SA …) were
        # served and could be TRADED. Trust the row only when: Yahoo has no name (FX/index/
        # commodity), it's a verified override, or the IG and Yahoo names match.
        verified = _is_verified_epic(ticker, cached_epic)
        named_alike = not y_name or instrument_names_match(ticker, cached_desc or "", y_name)
        # A row only the NAMES condemn (no listing or code rule without them) whose names share nothing is another
        # company: it takes the wrong-instrument path below, which alerts and holds.
        # For a verified pair the name rules are waived, so anything still wrong is a listing or type rule: refused here.
        if _wrong_market(ticker, cached_epic, cached_desc, y_name) \
                and (verified or named_alike or _wrong_market(ticker, cached_epic)):
            # Refused, NOT purged: removing the existing wrong rows is the owner's call (2026-10-26).
            log.error(f"get_epic {hide(ticker)}: cached epic {hide(cached_epic)} ({hide(cached_desc)!r}) is another market's listing "
                      f"(wrong family or code, a US line or a depositary receipt) -- wrong listing, refusing")
            return _no_epic(ticker, f"{_IDENTITY}the cached epic is another market's listing for this ticker (wrong listing) or "
                                    "another company's share code, so it was refused")
        if verified or named_alike:
            if not y_name:
                # Fail-open on a HIT (Architect 2026-11-21): the row works today; refusing it for want of a name would
                # turn a Yahoo outage into no orders at all. Say why the identity was not checked.
                log.warning(f"get_epic {hide(ticker)}: cached epic {hide(cached_epic)} used UNCHECKED -- "
                            f"{hide_in(_YNAME_WHY.get(ticker, 'no company name'), ticker, normalized)}")
            log.info(f"Epic cache hit: {hide(ticker)} → {hide(cached_epic)}")
            return cached_epic
        # Mismatch → never trade the wrong instrument. The row is KEPT (it was deleted until 2026-11-30): refuse, set
        # order_hold when the switch is on, alert. No IG re-search: its write-back would overwrite the row.
        why = f"cached epic {cached_epic} ({cached_desc}) does not match '{y_name}'"
        log.error(f"get_epic {hide(ticker)}: "
                  + ("the cached epic's name does not match Yahoo's company name (run this outside GitHub Actions to see "
                     "which)" if in_actions() else why) + " — wrong-instrument, refusing")
        if not store:
            return _no_epic(ticker, f"{_IDENTITY}{why} (wrong instrument), so it was refused")
        try:
            done = ("order hold written" if hold_wrong_identity(ticker, cached_epic, why)
                    else "no order hold written (automatic holds are off)")
        except Exception as e:
            # Type only: this line and the refusal reach the order page, and a connect error can name the host or user.
            log.error(f"get_epic {hide(ticker)}: the order hold could not be written: {type(e).__name__}", exc_info=True)
            done = f"the order hold could NOT be written ({type(e).__name__}; the log has the full error)"
        # always=True: a CACHED epic that is another company is a true wrong-instrument finding, emailed whether or
        # not the ticker has a live order (owner 2026-11-09: "if the instrument is incorrect it must be found before a
        # live order"). MEASURED: 0 occurrences in every log read, so no noise.
        _epic_alert(ticker,
                    f"{ticker}: {why} — wrong instrument; refused, the row is kept; {done}.", always=True)
        return _no_epic(ticker, f"{_IDENTITY}{why} (wrong instrument), so it was refused; {done}")


    # Step 1c — instrument-master removed this ticker's epic as the wrong instrument and has not cleared it: do not let
    # an IG search put a (possibly the same) wrong epic back. Keyed on the ORIGINAL ticker; pins and heuristics returned above.
    # Not asked for the evidence search (store=False): it acts on nothing, and its evidence is how clearance is earned.
    _blocked = _removed_epic_refusal(ticker) if store else None
    if _blocked and EPIC_REMOVED_ENFORCE:
        log.error(f"get_epic {hide(ticker)}: {_said_of_removed(_blocked)}")
        _epic_alert(ticker, f"{ticker}: {_blocked}")
        return _no_epic(ticker, _blocked)

    # P-407: no search at order time. No _epic_alert: the order path emails the refused order itself.
    if store and EPIC_STORED_ONLY:
        why = ("no IG epic is stored for this ticker, so IG was not searched at order time; it needs a proven mapping "
               "first")
        log.warning(f"get_epic {hide(ticker)}: {hide_in(why, ticker)}")
        return _no_epic(ticker, why)

    # Step 1b — no company name and no pin: an IG search result cannot be identity-checked, and choosing from it
    # unchecked is how AXP became AXP Energy (Architect 2026-11-21). The website cannot ask Yahoo (numpy), so there it
    # stays open, with the cause logged; everywhere else the miss is refused and says why.
    if not y_name:
        why = _YNAME_WHY.get(ticker, "no company name")
        if os.environ.get("HVF_WEB_TIER") == "1":
            log.warning(f"get_epic {hide(ticker)}: {hide_in(why, ticker, normalized)}")
        else:
            log.error(f"get_epic {hide(ticker)}: not in the cache and {hide_in(why, ticker, normalized)} -- cannot check an IG result's identity, refusing")
            return _no_epic(ticker, f"not in the cache, and {why}, so an IG search result could not be identity-checked")

    # Step 2 — Cache miss: search IG. Try any human-provided name aliases first (user 2026-07-03),
    # then the normalized ticker — the first term that returns markets wins.
    # The evidence search drops an exchange suffix (SAP.DE -> SAP); the live search's term is unchanged.
    code_term = normalized.rsplit(".", 1)[0] if not store and _is_suffixed(normalized) else normalized
    _terms = (_SEARCH_TERM_ALIASES.get(ticker) or _SEARCH_TERM_ALIASES.get(normalized) or []) + [code_term]
    markets = []
    sent = []                               # every term sent to IG, a failing one included
    if not store:
        LAST_EPIC_TERMS[ticker] = sent
    for _term in _terms:
        sent.append(_term)
        log.info(hide_in(f"Epic cache miss for {ticker} — searching IG markets (term='{_term}')...", ticker, _term))
        data = session.get("/markets", params={"searchTerm": _term}, version="1")
        markets = data.get("markets", [])
        if markets:
            if _term != code_term:
                log.info(f"{hide(ticker)}: found via alias search term '{hide(_term)}'")
            break
    # The evidence search goes on to the company name; without a name there is nothing else to try.
    name_still_to_try = not store and bool(y_name)
    if not markets and not name_still_to_try:
        return _no_market(ticker, sent)
    seen = list(markets)
    if not store:
        LAST_EPIC_SEEN[ticker] = seen

    # ── Pick the RIGHT market, not the first one (user 2026-06-12: search for
    # 'LAND' returned Gladstone Land Corporation [US, UB.D.LANDUS] first, and
    # Land Securities [UK, KA.D.LAND] fifth — a .L ticker mapped to the WRONG
    # COMPANY, which would have traded the wrong instrument).
    # IG epic anatomy: <family>.D.<TICKER>.<expiry>.IP — UK shares are
    # KA.D.<TICKER>., US shares <fam>.D.<TICKER>US. Scoring: exact ticker
    # match in the epic body, DFB (no expiry) preferred; .L tickers strongly
    # prefer KA.D. and penalise US epics.
    is_uk = ticker.endswith(".L")

    def _epic_score(m):
        epic_str = m.get("epic", "")
        match = epic_body_match(ticker, epic_str)
        s = 0
        if match == "exact":
            s += 4                      # exact ticker in epic body
        elif match == "us":
            s += 2 if not is_uk else -8 # US listing of the same ticker
        elif epic_code_confirmed(ticker, epic_str):
            s += 4                      # a pinned or verified pair whose code has another form (EWG.L, NBIS, MGM)
        if m.get("expiry") == "DFB":
            s += 2                      # rolling daily bet, what we trade
        if is_uk and epic_str.startswith("KA.D."):
            s += 8                      # UK share family
        return s

    markets = _own_market(ticker, markets, y_name, alert=store)
    if not markets and not name_still_to_try:
        return _no_epic(ticker, f"{_IDENTITY}every IG result is another market's listing of this ticker (wrong family, a US line "
                                "or a depositary receipt), so none was used")
    best = max(markets, key=_epic_score, default={})

    # ── Identity verification (ASX 2026-06-12: ticker 'ASX' = ASE Technology
    # on Yahoo but the search's best score was ASX Ltd, the Australian
    # exchange — wrong company queued 54% from entry; same class as
    # LAND→Gladstone and SNOW→SnowWorld). The IG instrument NAME must share
    # at least one significant word with the Yahoo company name for this
    # ticker. If the best-scored candidate fails, prefer the best candidate
    # that DOES match; if none match, refuse + alert rather than guess.
    # Skipped only on the website with no scan name (a miss with no name is refused above; a pin returned at Step 0).
    if y_name:
        if not instrument_names_match(ticker, best.get("instrumentName", ""), y_name):
            matching = [m for m in markets
                        if instrument_names_match(ticker, m.get("instrumentName", ""), y_name)]
            if matching:
                best = max(matching, key=_epic_score)
                log.warning(f"get_epic {hide(ticker)}: best-scored epic was a different company — "
                            f"overridden by name match → {hide(best.get('epic'))} "
                            f"({hide(best.get('instrumentName'))})")
            else:
                # Fallback — retry the IG search by COMPANY NAME (user 2026-08-01). The ticker-based
                # search returned no name match; this is normal for numeric-coded foreign tickers (Tokyo
                # .T, Shenzhen .SZ …) that IG doesn't index by their local code but DOES list by name
                # ('4503.T' finds nothing; 'Astellas Pharma' finds the epic). Still gated by
                # instrument_names_match, so there is no wrong-instrument risk.
                name_term = _name_search_term(y_name)
                name_markets = []
                already = [normalized] if store else sent
                if name_term and name_term.lower() not in [t.lower() for t in already]:
                    try:
                        log.info(f"get_epic {hide(ticker)}: no ticker-name match — retrying IG search by name "
                                 f"'{hide_in(name_term, name_term)}'")
                        sent.append(name_term)
                        name_markets = session.get("/markets", params={"searchTerm": name_term},
                                                   version="1").get("markets", [])
                    except Exception as e:
                        log.warning(f"get_epic {hide(ticker)}: name search '{hide(name_term)}' failed: "
                                    f"{hide_in(e, ticker, name_term, quote_plus(name_term))}")
                        if not store:
                            raise      # a failed search is not "no match", and a 403 must stop the evidence run
                seen.extend(name_markets)
                own_by_name = _own_market(ticker, name_markets, y_name, alert=store)
                name_match = [m for m in own_by_name
                              if instrument_names_match(ticker, m.get("instrumentName", ""), y_name)]
                if name_match:
                    markets = own_by_name            # so the price check below sees the right set
                    best = max(name_match, key=_epic_score)
                    log.info(f"get_epic {hide(ticker)}: resolved via company-name search '{hide(name_term)}' → "
                             f"{hide(best.get('epic'))} ({hide(best.get('instrumentName'))})")
                else:
                    try:
                        if store:
                            _epic_alert(ticker,
                                           f"{ticker} ({y_name}): no IG search result matches this "
                                           f"company's name (by ticker OR by name) — wrong-instrument "
                                           f"risk, NOT cached, instrument skipped.",
                                           detail=str([(m.get('epic'), m.get('instrumentName'))
                                                       for m in markets[:6]]))
                    except Exception:
                        pass
                    if not seen:
                        return _no_market(ticker, sent)
                    log.error(f"get_epic {hide(ticker)}: no candidate matches Yahoo name '{hide(y_name)}' "
                              f"(ticker + name search) — refusing")
                    return _no_epic(ticker, f"{_IDENTITY}IG returned markets but none matches the company name Yahoo gives")

    # Price check (owner 2026-10-26, "ok, please progress"): a name that shares one word is not the instrument. Only
    # when the ticker has a recent stored close; the candidates are the same ones the name check allowed.
    try:
        close = _last_close(ticker)
    except Exception as e:
        # Only the exception TYPE goes into the refusal and the message: its text can carry the database host, port or user
        # (pg8000 connect errors), and the refusal reaches the browser ("Create an order") and the missed-trade email. The
        # full error is in the log via exc_info, which the web order page's log capture (getMessage) never sees.
        log.error(f"get_epic {hide(ticker)}: could not read the stored closes for the price check: {type(e).__name__} "
                  f"(full error in the traceback)", exc_info=True)
        return _no_epic(ticker, f"the stored closes for the price check could not be read ({type(e).__name__}; "
                                f"the log has the full error)")
    if not close:
        log.error(f"get_epic {hide(ticker)}: no stored close in the last 14 days -- the price check cannot confirm "
                  f"{hide(best.get('epic'))}; refusing (not cached)")
        return _no_epic(ticker, "there is no stored close in the last 14 days, so the IG price cannot confirm the instrument")
    if not _price_matches(best, close):
        priced = [m for m in markets if _price_matches(m, close)
                  and (not y_name or instrument_names_match(ticker, m.get("instrumentName", ""), y_name))]
        if priced:
            wrong, best = best, max(priced, key=_epic_score)
            log.warning(f"get_epic {hide(ticker)}: {hide(wrong.get('epic'))} ({hide(wrong.get('instrumentName'))}) is not at "
                        f"the last close {close} -- taking {hide(best.get('epic'))} ({hide(best.get('instrumentName'))})")
        else:
            try:
                if store:
                    _epic_alert(ticker,
                                   f"{ticker}: no IG search result trades near its last close {close} -- "
                                   f"wrong-instrument risk, NOT cached, instrument skipped.",
                                   detail=str([(m.get('epic'), m.get('instrumentName'), m.get('bid'))
                                               for m in markets[:6]]))
            except Exception:
                pass
            log.error(f"get_epic {hide(ticker)}: best match {hide(best.get('epic'))} ({hide(best.get('instrumentName'))}, bid "
                      f"{best.get('bid')}) is not at the last close {close} (or IG gave no price) -- refusing (not cached)")
            return _no_epic(ticker, "the best IG match is not at the last close or has no IG price, so its identity is not confirmed")

    epic        = best["epic"]
    description = best.get("instrumentName", "")
    market_type = best.get("instrumentType", "")
    if not store:
        return epic

    # Step 3 — Write back to Supabase cache. A row that appeared while IG was being searched wins, and this call is
    # refused: two different answers for one ticker are not ordered on.
    if not cache_epic(ticker, epic, description, market_type):
        return _lost_insert(ticker, epic)
    return epic


def _lost_insert(ticker: str, epic: str):
    """Step 3's insert wrote nothing: read the row that won and decide. Its epic equal to this search's is used; a
    different one is refused and kept, with an alert; no usable row, or an unreadable one, is refused naming why. The
    unconfirmed epic is never returned without the row confirming it."""
    try:
        rows, hold = _epic_row(ticker)
    except Exception as exc:
        log.error(f"get_epic {hide(ticker)}: the insert wrote nothing and epic_lookup could not be read back "
                  f"({type(exc).__name__})")
        return _no_epic(ticker, f"the insert wrote nothing and epic_lookup could not be read back to confirm the search "
                                f"result {epic} ({type(exc).__name__}), so it was not used")
    if hold:
        return _no_epic(ticker, hold)
    if not rows:
        why = (f"the insert of the search result {epic} wrote nothing and no epic_lookup row with an epic was found, "
               "so it was not used")
        log.error(f"get_epic {hide(ticker)}: {hide_in(why, ticker, epic)}")
        return _no_epic(ticker, why)
    if rows[0][0] == epic:
        log.info(f"get_epic {hide(ticker)}: another process cached the same epic {hide(epic)} during this search; using it")
        return epic
    why = (f"{_IDENTITY}epic_lookup holds {rows[0][0]} for this ticker but this search proved {epic}; two answers for "
           "one ticker are not ordered on")
    log.error(f"get_epic {hide(ticker)}: {hide_in(why, ticker, epic, rows[0][0])}")
    _epic_alert(ticker, f"two IG epics for {ticker}", why)
    return _no_epic(ticker, why)


# ======================================================================================================================
# Open Positions
# ======================================================================================================================

def _ig_list(path: str, version: str, key: str) -> list:
    """The list IG holds at `key` of GET `path`, only when IG answered HTTP 200 with a JSON dict holding a list there
    (an empty list is a flat account / no orders). Anything else is not proof of "none" and raises IGReadUnproven:
    HTTP 404, and a 200 whose body is not a dict, lacks the key or holds a non-list (P-175). Other 4xx/5xx and
    IGLoginBlocked propagate unchanged from IGSession.get. The message names the path, status and key names only."""
    try:
        data = session.get(path, version=version)
    except requests.HTTPError as e:
        resp = e.response
        if isinstance(e, IGLoginBlocked) or resp is None or resp.status_code != 404:
            raise
        try:
            body = resp.json()
        except ValueError:      # IG's own refusal text was not JSON: there is no errorCode to name
            body = None
        code = body.get("errorCode") if isinstance(body, dict) else None
        raise IGReadUnproven(f'GET {path} answered HTTP 404 (errorCode={code}); IG answers a flat account with 200 '
                             f'and an empty list, so "none" is not proven', response=resp) from e
    found = data.get(key) if isinstance(data, dict) else None
    if not isinstance(found, list):
        keys = sorted(str(k) for k in data) if isinstance(data, dict) else f"not a JSON object: {type(data).__name__}"
        raise IGReadUnproven(f"GET {path} answered 200 without a '{key}' list (keys: {keys})")
    return found


def get_open_positions() -> list:
    """
    Return all currently open positions for the account.

    Uses GET /positions (v2) — the list-all endpoint. BUG FIX (user 2026-08-01: "I have open positions
    but you NEVER return them"): this previously called GET /positions/otc, which is only valid for POST
    (create) / DELETE (close). A GET on it returns 404, and the 404 was being swallowed as "no positions",
    so every real open position was invisible on the IG Account page. GET /positions returns 200 with an
    empty list for a flat account, so only that answer means "none": a 404, or a 200 without a 'positions'
    list, raises IGReadUnproven (P-175, 2026-12-18) instead of returning [].
    """
    return _ig_list("/positions", "2", "positions")


def get_position_by_deal(deal_id: str) -> Optional[dict]:
    """Return a single open position dict by deal ID, or None if not found."""
    for pos in get_open_positions():
        if pos["position"]["dealId"] == deal_id:
            return pos
    return None


def get_closed_trades(from_iso: str, transactions: list = None) -> list:
    """Recently CLOSED trades for the acting account, each with the REASON it closed (user 2026-08-03,
    P-10/P-12 — "see closed trades e.g. China Mengniu, and understand WHY it closed").

    Built from the TESTED get_transactions() closed-deal rows (reliable instrument / P&L / open+close
    levels / dates), enriched best-effort with a close REASON from ONE /history/activity fetch. Each row:
      {date, opened, instrument, direction, size, open_level, close_level, pnl, currency, reason}
    reason: STOP_HIT | TARGET_HIT | MANUAL | SYSTEM | UNKNOWN (same mapping as get_close_reason). The
    reason is matched to a trade by (instrument-name, close-day); an unmatched trade still shows with
    reason UNKNOWN, so the list never depends on the activity parse. Best-effort; [] on failure."""
    # `transactions`: get_transactions(from_iso) already fetched by the caller, so IG is not asked twice.
    trades = [t for t in ((get_transactions(from_iso) if transactions is None else transactions) or [])
              if t.get("kind") == "TRADE"]
    if not trades:
        return []
    # Build a (name-upper, YYYY-MM-DD) -> reason map from a single detailed activity fetch.
    reason_by = {}
    try:
        data = session.get("/history/activity", version="3",
                           params={"from": from_iso, "detailed": True}) or {}
        for act in (data.get("activities", []) or []):
            det = act.get("details") or {}
            actions = det.get("actions") or []
            atypes = [str(a.get("actionType") or "").upper() for a in actions]
            if not any("CLOSE" in a for a in atypes):
                continue                                   # only position closes
            reason = "MANUAL"
            for a in atypes:
                if "STOP" in a:
                    reason = "STOP_HIT"; break
                if "LIMIT" in a or "PROFIT" in a:
                    reason = "TARGET_HIT"; break
            if reason == "MANUAL" and str(act.get("channel") or "").upper() in ("SYSTEM", "DEALER"):
                reason = "SYSTEM"
            nm = str(det.get("marketName") or act.get("description") or "").upper()
            day = str(act.get("date") or "")[:10]
            if nm and day:
                reason_by[(nm, day)] = reason
    except Exception as e:
        log.warning(f"get_closed_trades activity enrich failed (trades still returned): {e}")
    out = []
    for t in trades:
        ol, cl = t.get("open_level"), t.get("close_level")
        # Direction of the ORIGINAL position: a BUY closes lower->higher for profit; infer from P&L vs move.
        direction = ""
        if ol is not None and cl is not None and t.get("pnl") is not None:
            moved_up = cl > ol
            made_money = t["pnl"] > 0
            direction = "BUY" if (moved_up == made_money) else "SELL"
        nm = str(t.get("instrument") or "").upper()
        day = str(t.get("date") or "")[:10]
        out.append({
            "date": str(t.get("date") or "")[:19],
            # When it OPENED (IG openDateUtc), for the IG Account "Open over time" bars (owner 2026-10-11).
            "opened": str(t.get("open_date") or "")[:19],
            "instrument": t.get("instrument"),
            "direction": direction,
            "size": t.get("size"),
            "open_level": ol, "close_level": cl,
            "pnl": t.get("pnl"), "currency": t.get("currency"),
            "reason": reason_by.get((nm, day), "UNKNOWN"),
        })
    return out


def get_close_reason(deal_id: str) -> tuple[str, float]:
    """
    Query the IG activity history to determine why a position was closed.

    Returns (reason, close_level) where:
        reason:      STOP_HIT | TARGET_HIT | MANUAL | SYSTEM | UNKNOWN
        close_level: actual closing price from IG activity (0.0 if not found)
    """
    try:
        data = session.get(
            "/history/activity",
            version="3",
            params={"from": "2020-01-01T00:00:00", "detailed": True, "dealId": deal_id}
        )
        import working_order_state as wos
        for act in data.get("activities", []):
            # Only the close itself. The opening record also carries STOP_ORDER_FILLED, and the price is in
            # details.level -- the top-level `level` does not exist (P-68).
            if str(act.get("status") or "ACCEPTED").upper() != "ACCEPTED":
                continue
            det = act.get("details") or {}
            if not any(wos.is_close(str(a.get("actionType") or "").upper()) for a in det.get("actions") or []):
                continue
            return wos.close_reason(act), float(det.get("level") or 0)

    except Exception as e:
        log.warning(f"Could not determine close reason for {deal_id}: {e}")

    # Fallback: try transaction history for the close price
    try:
        from datetime import datetime, timedelta, timezone
        since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")
        txn_data = session.get("/history/transactions", version="2",
                               params={"type": "ALL", "from": since})
        for txn in txn_data.get("transactions", []):
            ref = txn.get("reference", "")
            if deal_id in str(txn.get("reference", "")) or deal_id in str(txn.get("dealId", "")):
                close_level = float(str(txn.get("closeLevel", 0) or 0).replace(",", ""))
                log.info(f"Close price from transaction history: {close_level}")
                return "SYSTEM", close_level
        # No fallback by price-level match — that path had zero identity check
        # and would return the first transaction with any non-zero open/close,
        # silently logging the wrong trade's close price.
    except Exception as e:
        log.warning(f"Transaction history fallback failed: {e}")

    return "UNKNOWN", 0.0


# ======================================================================================================================
# Circuit Breakers
# Enforced before every trade attempt. Blocks trades that violate risk rules.
# ======================================================================================================================

def check_circuit_breakers(user_id: str, ticker: str, session_name: str = None,
                           skip_spread: bool = False) -> tuple[bool, str]:
    """
    Run all circuit breaker checks for a user before placing a trade.

    Checks:
        1. Daily loss limit — has the user hit their daily loss limit today?
        2. Max open positions — is the user already at their position limit?
        3. Spread width — is the current spread abnormally wide (> 0.5% of mid)?
           SKIPPED when skip_spread=True (user 2026-06-22: "if an order is placed due to an HVF
           trigger there is no need to check price spread"). HVF working orders are pending STOP
           orders at the pattern's own entry/stop/target, so the spread at scan time doesn't gate
           them — set by place_working_order (the HVF path).
        4. Per-session daily trade cap. (The per-instrument daily cap is _daily_cap_refusal, P-396.)

    Returns:
        (True, "OK")           — trade is allowed
        (False, reason_string) — trade is blocked, reason explains why
    """

    # Retry up to 2 times on empty result or exception — guards against transient
    # Supabase connection drops that return no rows for a valid user_id.
    _MAX_RETRIES = 2
    _RETRY_DELAY = 2  # seconds
    rows = None
    for _attempt in range(1, _MAX_RETRIES + 2):  # attempts: 1, 2, 3
        db = get_db()
        try:
            rows = db.run(
                """select up.daily_loss_limit,
                          up.max_open_pos,
                          coalesce(dp.daily_loss_hit, false) as loss_hit,
                          coalesce(dp.total_pnl, 0)          as pnl,
                          (select count(*)
                           from   positions p
                           where  p.user_id    = up.id
                           and    p.paper_trade = up.paper_trade) as open_count
                   from   user_profiles up
                   left   join daily_pnl dp
                          on dp.user_id    = up.id
                          and dp.trade_date = current_date
                   where  up.id = :uid""",
                uid=user_id
            )
            if rows:
                break  # got a result — proceed
            log.warning(f"check_circuit_breakers: empty result for user {user_id} (attempt {_attempt})")
        except Exception as e:
            log.warning(f"check_circuit_breakers: DB error on attempt {_attempt}: {e}")
        finally:
            db.close()
        if _attempt <= _MAX_RETRIES:
            time.sleep(_RETRY_DELAY)

    if not rows:
        return False, "User profile not found in Supabase"

    daily_loss_limit, max_open_pos, loss_hit, total_pnl, open_count = rows[0]

    # Check 1 — daily loss limit
    # The daily_loss_hit flag is read here but was NEVER set anywhere in the
    # codebase, so the limit was effectively UNENFORCED — a user could exceed
    # their daily loss limit and keep trading. Enforce it directly: compare the
    # day's realised P&L to the limit (daily_loss_limit % of account balance) and
    # persist the flag on breach so the daily report + later opens short-circuit.
    if loss_hit:
        return False, "Daily loss limit already triggered for today"
    try:
        balance = float(get_account_balance().get("balance", 0) or 0)
        threshold = (float(daily_loss_limit) / 100.0) * balance   # daily_loss_limit is a %
        if threshold > 0 and float(total_pnl or 0) <= -threshold:
            try:
                db2 = get_db()
                db2.run("update daily_pnl set daily_loss_hit = true "
                        "where user_id = :uid and trade_date = current_date", uid=user_id)
                db2.close()
            except Exception:
                pass
            return False, (f"Daily loss limit reached: day P&L {float(total_pnl):.2f} "
                           f"<= -{threshold:.2f} ({daily_loss_limit}% of balance {balance:.2f})")
    except Exception as e:
        log.warning(f"Daily loss-limit compute failed for {user_id}: {e}")

    # Check 2 — max open positions
    if open_count >= max_open_pos:
        return False, f"Max open positions reached ({open_count}/{max_open_pos})"

    # Check 3 — spread width (skipped for HVF working orders — user 2026-06-22)
    if not skip_spread:
        try:
            epic = get_epic(ticker)
            if epic:
                market = session.get(f"/markets/{epic}", version="3")
                snap   = market.get("snapshot", {})
                bid    = snap.get("bid", 0)
                offer  = snap.get("offer", 0)
                if bid and offer:
                    spread = offer - bid
                    mid    = (bid + offer) / 2
                    if mid > 0 and (spread / mid) > MAX_SPREAD_PCT:
                        return False, f"Spread too wide: {spread:.4f} ({(spread/mid)*100:.2f}% of mid)"
        except Exception as e:
            log.warning(f"Spread check failed for {ticker}: {e}")

    # Check 4 — per-session daily trade cap (the per-instrument cap is _daily_cap_refusal, P-396).
    # Stops one session (Asia) consuming the whole day's budget and starving higher-conviction later setups.
    # Counts ALL of today's trade intents:
    #   trade_log       trades opened today and already closed
    #   positions       trades opened today and still open (was MISSING — caps
    #                   previously undercounted while positions stayed open)
    #   working_orders  pending HVF entry orders placed today (PENDING only —
    #                   FILLED ones already appear as positions/trade_log rows,
    #                   counting both would double-count one trade)
    try:
        grp = session_name.split("_")[0].upper() if session_name else None
        db = get_db()
        try:
            sess_n = db.run(
                # ALL THREE SUB-SELECTS ARE OWNER-SCOPED (2026-09-12). Another user's trade must not
                # consume this account's per-session cap -- the accounts are separate at IG
                # (ig_shim.session_for) and their books have no bearing on each other.
                # Note the two parameters: working_orders.user_id is TEXT and carries both identity
                # namespaces, while positions/trade_log.user_id are UUID. See account_scope.
                """select
                     (select count(*) from trade_log
                        where session like :g and date(opened_at) = current_date
                          and user_id = any(:uids))
                   + (select count(*) from positions
                        where session like :g and date(opened_at) = current_date
                          and user_id = any(:uids))
                   + (select count(*) from working_orders
                        where session like :g and status = 'PENDING'
                          and date(placed_at) = current_date
                          and user_id = any(:ids))""",
                g=(grp + "%") if grp else "%",
                ids=_account_scope.row_identities(), uids=_account_scope.row_profile_ids()
            )[0][0]
        finally:
            db.close()
        if grp:
            cap = SESSION_TRADE_CAPS.get(grp, MAX_TRADES_PER_SESSION)
            if sess_n >= cap:
                return False, (f"Per-session daily cap: {grp} session already placed "
                               f"{sess_n}/{cap} today")
    except Exception as e:
        log.warning(f"Trade-cap check failed for {ticker}/{session_name}: {e}")
        # No silent failures (user directive): a broken cap check means caps are
        # NOT being enforced — surface it. (Trade still proceeds: blocking every
        # trade on a transient DB blip would silently starve valid signals.)
        try:
            from notify import alert_system_error
            alert_system_error(session=session_name or "TRADING", component="check_circuit_breakers",
                               summary=f"Session trade-cap check failed for {ticker} — session cap not enforced this attempt",
                               detail=str(e))
        except Exception:
            pass

    return True, "OK"


# ======================================================================================================================
# Open a Trade
# ======================================================================================================================

def open_trade(
    user_id:        str,
    ticker:         str,
    direction:      str,        # "BUY" or "SELL"
    size:           float,
    stop_distance:  float,      # distance in points from entry to stop loss
    limit_distance: float,      # distance in points from entry to take profit
    session_name:   str,        # e.g. "US_OPEN", "UK_OPEN"
    signal_summary: str,        # human-readable description of signals that fired
    paper_trade:    bool = False
) -> Optional[str]:
    """
    Open a CFD position on IG.

    Process:
        1. Run circuit breaker checks
        2. Resolve epic from ticker
        3. For paper trades: log to Supabase only, do not call IG
        4. For live trades: place market order, confirm deal, log to Supabase

    Returns:
        deal_id (str) on success
        None on failure or circuit breaker block
    """

    # Step 0 — Per-source execution toggle + trade filters (user 2026-07-03, Config tab). CHECKED
    # LIVE on every trade (fresh DB read — the config can change while a user is online). The market gate FAILS
    # CLOSED (owner 2026-12-11, P-118): see _order_gate.
    _why = _order_gate(ticker, session_name, bull=(direction == "BUY"))
    if _why:
        _refuse_on_gate(ticker, direction, _why, signal_summary, _profile_recipients({"user_id": user_id}),
                        {"ticker": ticker, "epic": None, "direction": direction, "otype": "MARKET", "size": size,
                         "entry": None, "stop": None, "limit": None}, user_id=user_id)
        return None

    # Step 1 — Circuit breakers (session_name enables the per-session cap)
    ok, reason = check_circuit_breakers(user_id, ticker, session_name)
    if not ok:
        log.warning(f"Trade blocked — circuit breaker: {reason}")
        # Clear "tradeable signal not placed" alert — covers the per-session
        # cap, daily-loss, max-positions, wide-spread (user 2026-06-09: make cap blocks
        # impossible to miss). Shows the reason + the signals that fired.
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, reason, signal_summary)
        except Exception as e:
            log.warning(f"Could not send missed-trade alert: {e}")
        return None

    # Step 2 — Resolve epic
    epic = get_epic(ticker)
    if not epic:
        _why = epic_missing_why(ticker)
        log.error(f"Cannot trade {hide(ticker)} — no epic found: {_said_why(_why)}")
        alert_market_order_not_placed(ticker, direction, _missing_epic_alert(_why, _NO_EPIC_ADVICE), signal_summary,
                                      _profile_recipients({"user_id": user_id}), user_id, size, stop_distance,
                                      limit_distance)
        return None

    # Step 2b — Market hours guard for US equities
    # US equity CFDs (UA/UB/UC/UD/SE/SD/SB/SA/SG/SF/KN prefix) only trade during
    # NYSE hours: 14:30–21:00 UTC. Do not enter pre-market or after-hours —
    # spreads are wider and stops are prone to gap-slippage (proven: IBM today).
    # KN.D.* added 2026-06-06: covers Canadian/US cross-listed names (e.g. KEEL
    # Infrastructure Corp KN.D.BITFCN.DAILY.IP) that trade on NYSE hours only.
    US_EQUITY_PREFIXES = (
        "UA.D.", "UB.D.", "UC.D.", "UD.D.",   # standard US equity CFDs
        "SE.D.", "SD.D.", "SB.D.", "SA.D.",    # extended-hours / alternate prefix
        "SG.D.", "SF.D.", "SC.D.",
        "KN.D.",                               # Canadian/US cross-listed equities
    )
    if epic.startswith(US_EQUITY_PREFIXES):
        now_utc      = datetime.now(timezone.utc)
        market_open  = now_utc.replace(hour=14, minute=30, second=0, microsecond=0)
        market_close = now_utc.replace(hour=21, minute=0,  second=0, microsecond=0)
        if not (market_open <= now_utc <= market_close):
            log.info(
                f"Trade blocked — {hide(ticker)} ({hide(epic)}) is a US equity and the NYSE is closed "
                f"(current: {now_utc.strftime('%H:%M')} UTC, window: 14:30–21:00 UTC)"
            )
            return None

    # Step 3 — Paper trade: log only, skip IG
    if paper_trade:
        paper_id = f"PAPER-{int(time.time())}"
        log.info(f"[PAPER] {direction} {size} x {ticker} (epic={epic})")
        _log_position_to_db(
            user_id=user_id, epic=epic, ticker=ticker,
            direction=direction, size=size,
            open_price=0, stop_loss=0, take_profit=0,
            deal_id=paper_id,
            paper_trade=True, session_name=session_name,
            signal_summary=signal_summary
        )
        # Return a dict matching the live trade format so callers can treat
        # paper and live results identically. Previously returned a bare string
        # which caused TypeError when caller accessed trade_result["level"].
        return {"deal_id": paper_id, "level": 0.0, "stop_level": 0.0, "limit_level": 0.0}

    # Step 4 — Market checks: status, min stop, spread-to-stop ratio
    try:
        mkt     = session.get(f"/markets/{epic}", version="3")
        snap    = mkt.get("snapshot", {})
        rules   = mkt.get("dealingRules", {})
        inst    = mkt.get("instrument", {})

        # 4a — Market must be TRADEABLE
        mkt_status = snap.get("marketStatus", "TRADEABLE")
        if mkt_status != "TRADEABLE":
            reason = f"Market not tradeable (status: {mkt_status})"
            log.warning(reason)
            try:
                from notify import alert_missed_trade
                alert_missed_trade(ticker, direction, reason, signal_summary)
            except Exception:
                pass
            return None

        # 4b — Enforce IG minimum stop distance
        min_obj  = rules.get("minNormalStopOrLimitDistance", {})
        min_stop = float(min_obj.get("value", 0) or 0)
        if min_stop > 0 and stop_distance < min_stop:
            log.info(f"Stop distance {stop_distance} below IG minimum {min_stop} — adjusting")
            stop_distance  = round(min_stop * 1.05, 4)
            limit_distance = round(stop_distance * DEFAULT_TARGET_RR, 4)

        # 4c — Spread-to-stop ratio with retry
        # Spread must be < 50% of stop distance (negative expectancy otherwise).
        # If the market IS open but spread is temporarily wide (e.g. at the bell,
        # around news) retry up to SPREAD_RETRY_ATTEMPTS times before giving up.
        # Pre-market / closed markets are never retried — the monitor rescan
        # will re-evaluate the signal when the exchange opens.
        bid    = float(snap.get("bid",   0) or 0)
        offer  = float(snap.get("offer", 0) or 0)
        spread = offer - bid
        market_is_open = (mkt_status == "TRADEABLE")

        if spread > 0 and stop_distance > 0:
            ratio = spread / stop_distance
            if ratio > MAX_SPREAD_TO_STOP_RATIO:
                if market_is_open:
                    # Market is open — spread may narrow; retry a few times
                    for attempt in range(1, SPREAD_RETRY_ATTEMPTS + 1):
                        log.info(
                            f"{ticker}: spread {spread:.1f} is {ratio:.1f}x stop "
                            f"({stop_distance:.1f}) — waiting {SPREAD_RETRY_WAIT_SECS}s "
                            f"for spread to narrow (attempt {attempt}/{SPREAD_RETRY_ATTEMPTS})"
                        )
                        time.sleep(SPREAD_RETRY_WAIT_SECS)
                        snap2  = session.get(f"/markets/{epic}", version="3").get("snapshot", {})
                        bid    = float(snap2.get("bid",   0) or 0)
                        offer  = float(snap2.get("offer", 0) or 0)
                        spread = offer - bid
                        ratio  = spread / stop_distance if stop_distance > 0 else 999
                        log.info(f"{ticker}: spread now {spread:.1f} (ratio {ratio:.2f}x)")
                        if ratio <= MAX_SPREAD_TO_STOP_RATIO:
                            log.info(f"{ticker}: spread acceptable after {attempt} attempt(s) — proceeding")
                            break
                    else:
                        # All retries exhausted — spread still too wide
                        reason = (
                            f"Spread ({spread:.1f}) still {ratio:.1f}x stop ({stop_distance:.1f}) "
                            f"after {SPREAD_RETRY_ATTEMPTS} retries × {SPREAD_RETRY_WAIT_SECS}s — "
                            f"signal remains valid; monitor will re-evaluate"
                        )
                        log.warning(reason)
                        try:
                            from notify import alert_missed_trade
                            alert_missed_trade(ticker, direction, reason, signal_summary)
                        except Exception:
                            pass
                        return None
                else:
                    # Market closed / pre-market — no point retrying
                    reason = (
                        f"Spread ({spread:.1f}) is {ratio:.1f}x stop ({stop_distance:.1f}) "
                        f"and market is {mkt_status} — not retrying; "
                        f"monitor will re-evaluate when market opens"
                    )
                    log.warning(reason)
                    try:
                        from notify import alert_missed_trade
                        alert_missed_trade(ticker, direction, reason, signal_summary)
                    except Exception:
                        pass
                    return None

        # 4d — Tight-stop guard for expensive instruments (e.g. GBX-denominated UK equities).
        # A stop tighter than 0.5% of price on a ≥500pt instrument is hit by normal
        # tick movement within minutes (proven: SNDK 176054p stop 623p = 0.35%, 3-min
        # stop-out, -£19.20). The HVF stop may be valid for a daily timeframe but the
        # CFD spread + tick noise kills it intraday. Skip and alert.
        mid_price = (bid + offer) / 2 if bid > 0 and offer > 0 else offer or bid
        if mid_price >= 500 and stop_distance > 0:
            stop_pct = stop_distance / mid_price * 100
            if stop_pct < TIGHT_STOP_MIN_PCT:
                reason = (
                    f"Stop distance {stop_distance:.1f}pt is only {stop_pct:.2f}% of "
                    f"current price {mid_price:.1f}pt — minimum {TIGHT_STOP_MIN_PCT}% for instruments "
                    f"≥500pt. HVF stop too tight; pattern may need a wider L3 or "
                    f"more recent scan."
                )
                log.warning(reason)
                try:
                    from notify import alert_missed_trade
                    alert_missed_trade(ticker, direction, reason, signal_summary)
                except Exception:
                    pass
                return None

    except Exception as e:
        # FAIL CLOSED (was fail-open, user 2026-06-15). The market pre-checks (4a
        # tradeable status, 4b IG min-stop, 4c spread-to-stop, 4d tight-stop) are the
        # safety gates. If they can't COMPLETE, we have NOT verified the trade is safe
        # to place — so we must NOT place it. Previously this only logged a warning and
        # fell through to Step 5, placing an UNVERIFIED order: that is how a 0.098%-stop
        # AMD market order slipped past the 4d guard. Block + alert (visible, not silent).
        reason = (f"Market pre-checks could not complete ({type(e).__name__}: {e}) — "
                  f"trade NOT placed (fail-safe; spread/stop/status unverified)")
        log.error(f"{ticker}: {reason}")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, reason, signal_summary)
        except Exception:
            pass
        return None

    # The per-instrument daily cap (P-396): after the market checks, so the email carries the epic and final stop.
    _why = _daily_cap_refusal(ticker, user_id)
    if _why:
        _refuse_on_gate(ticker, direction, _why, signal_summary, _profile_recipients({"user_id": user_id}),
                        {"ticker": ticker, "epic": epic, "direction": direction, "otype": "MARKET", "size": size,
                         "entry": "market price", "stop": f"{stop_distance} points from the fill",
                         "limit": f"{limit_distance} points from the fill"}, user_id=user_id, daily_cap=True)
        return None

    # Step 5 — Live trade: build and submit order
    #
    # NOT the let-winners-run path. open_trade places an immediate MARKET order and is used by the session
    # monitors, which are OFF -- WEB_BRIDGE is the only enabled execution source, and it reaches IG through
    # place_working_order() below, where the take-profit is actually gated. An earlier version of this
    # change gated it here instead, which (a) would never have fired for a single real trade and (b)
    # referenced a `profile` this function does not take, so it would have raised NameError the first time
    # a session monitor was re-enabled. Left alone deliberately.
    body = {
        "epic":           epic,
        "direction":      direction,
        "size":           str(size),
        "orderType":      "MARKET",
        "timeInForce":    "FILL_OR_KILL",
        "guaranteedStop": False,
        "stopDistance":   str(stop_distance),
        "limitDistance":  str(limit_distance),
        "currencyCode":   "GBP",
        "expiry":         "DFB",    # Daily Funded Bet — correct expiry for rolling CFD contracts
        "forceOpen":      True,
    }

    log.info(
        f"Placing {direction} {size} x {ticker} (epic={epic}) | "
        f"stop={stop_distance} limit={limit_distance}"
    )

    try:
        # Place order
        resp     = session.post("/positions/otc", body=body, version="2")
        deal_ref = resp.get("dealReference")
        if not deal_ref:
            log.error(f"No deal reference returned by IG: {resp}")
            try:
                from notify import alert_missed_trade
                alert_missed_trade(ticker, direction, "IG returned no deal reference (order not accepted)", signal_summary)
            except Exception:
                pass
            return None

        # Confirm deal (wait briefly for IG to process)
        time.sleep(1)
        confirm    = session.get(f"/confirms/{deal_ref}", version="1")
        status     = confirm.get("dealStatus")
        deal_id    = confirm.get("dealId")
        level      = confirm.get("level", 0)
        stop_level = confirm.get("stopLevel", 0)
        limit_level = confirm.get("limitLevel", 0)

        if status != "ACCEPTED":
            reason_code = confirm.get("reason", "UNKNOWN")
            log.error(f"Deal rejected: {status} — {reason_code}")

            # INSUFFICIENT_FUNDS: retry once at half size before giving up.
            # Account balance may have changed since calculate_position_size ran
            # (e.g. a concurrent fill consumed margin). Halving avoids a hard skip.
            if reason_code == "INSUFFICIENT_FUNDS":
                retry_size = round(size / 2, 2)
                if retry_size >= 0.01:
                    log.warning(
                        f"{ticker}: INSUFFICIENT_FUNDS at size={size} — "
                        f"retrying at size={retry_size}"
                    )
                    body["size"] = str(retry_size)
                    try:
                        resp2     = session.post("/positions/otc", body=body, version="2")
                        deal_ref2 = resp2.get("dealReference")
                        if deal_ref2:
                            time.sleep(1)
                            confirm2   = session.get(f"/confirms/{deal_ref2}", version="1")
                            if confirm2.get("dealStatus") == "ACCEPTED":
                                # Retry succeeded — continue with the new confirm
                                deal_id     = confirm2.get("dealId")
                                level       = confirm2.get("level", 0)
                                stop_level  = confirm2.get("stopLevel", 0)
                                limit_level = confirm2.get("limitLevel", 0)
                                size        = retry_size
                                log.info(
                                    f"{ticker}: retry at size={retry_size} ACCEPTED — "
                                    f"deal={deal_id} level={level}"
                                )
                                # Fall through to the success path below
                                confirm = confirm2
                                status  = "ACCEPTED"
                    except Exception as retry_exc:
                        log.warning(f"{ticker}: INSUFFICIENT_FUNDS retry failed: {retry_exc}")

            if status != "ACCEPTED":
                try:
                    from notify import alert_system_error
                    alert_system_error(
                        session="IG_ORDER",
                        component="open_trade",
                        summary=f"Deal rejected for {ticker} {direction} — {reason_code}",
                        detail=f"epic={epic}  size={size}  stop={stop_distance}  limit={limit_distance}"
                    )
                except Exception as e:
                    log.warning(f"Could not send deal rejection alert: {e}")
                return None

        log.info(f"Deal confirmed: {deal_id} at level {level}  stop={stop_level}  limit={limit_level}")

        # Log confirmed position to Supabase
        _log_position_to_db(
            user_id=user_id, epic=epic, ticker=ticker,
            direction=direction, size=size,
            open_price=level, stop_loss=stop_level, take_profit=limit_level,
            deal_id=deal_id, paper_trade=paper_trade,
            session_name=session_name, signal_summary=signal_summary
        )
        return {
            "deal_id":     deal_id,
            "level":       float(level      or 0),
            "stop_level":  float(stop_level  or 0),
            "limit_level": float(limit_level or 0),
        }

    except requests.HTTPError as e:
        log.error(f"IG API error opening trade: {e.response.status_code} — {e.response.text}")
        return None


# ======================================================================================================================
# Close a Trade
# ======================================================================================================================

def close_trade(deal_id: str, reason: str = "MANUAL") -> bool:
    """
    Close an open CFD position by deal ID.

    If reason is "MANUAL", the actual close reason is determined by querying
    IG activity history (may return STOP_HIT, TARGET_HIT, SYSTEM, etc.).

    Returns True on successful close, False on failure.
    """

    # Find the open position
    pos = get_position_by_deal(deal_id)
    if not pos:
        log.warning(f"Position {deal_id} not found in open positions")
        _set_close_outcome(deal_id, False, "not currently open")
        return False

    epic      = pos["market"]["epic"]
    direction = pos["position"]["direction"]
    size      = pos["position"]["size"]
    close_dir = "SELL" if direction == "BUY" else "BUY"

    # DEAL ID *OR* EPIC+EXPIRY, NEVER BOTH. IG's DELETE /positions/otc identifies the position one way or
    # the other and rejects a body carrying both with HTTP 400 validation.mutual-exclusive-value.request.
    # This body sent dealId AND epic AND expiry together from the initial commit (29f33b1, 2026-06-01)
    # until 2026-09-25, so it had NEVER worked. MEASURED from the live DB on the day it was found: all 7
    # closes the auto-closer had ever attempted carried that identical 400 and none had ever succeeded --
    # 8002.T, DVN, AKE.PA, ARM, INTC and HLMA.L twice, back to 2026-09-17 -- and trade_log held 42 closes
    # with not one from AUTO_VOLUME_TEST_FAILED or WEB_USER_CONFIRMED. It is the measured form of the
    # AGENTS.md note that "the auto-closer ran 300 green passes and closed nothing".
    #
    # The dealId is the precise identifier and is what every caller already has, so that is the half kept;
    # epic is still read above for the log line, which is why it stays a local.
    body = {
        "dealId":      deal_id,
        "direction":   close_dir,
        "size":        str(size),
        "orderType":   "MARKET",
        "timeInForce": "FILL_OR_KILL",
    }

    log.info(f"Closing position {deal_id} ({direction} {size} x {epic})")

    try:
        # Submit close request
        resp     = session.delete("/positions/otc", body=body, version="1")
        deal_ref = resp.get("dealReference")

        if not deal_ref:
            _set_close_outcome(deal_id, False, "IG did not return a close deal reference")
            log.error(f"Close rejected: no deal reference for {deal_id}")
            return False

        # Confirm closure
        time.sleep(1)
        confirm = session.get(f"/confirms/{deal_ref}", version="1")
        status  = confirm.get("dealStatus")

        if status != "ACCEPTED":
            reject_reason = str(confirm.get("reason") or "UNKNOWN")
            _set_close_outcome(deal_id, False, reject_reason, deal_ref)
            log.error(f"Close rejected: {reject_reason}")
            return False

        close_price  = confirm.get("level")           # absent: not recorded (_log_trade_close_to_db), never 0
        close_reason = get_close_reason(deal_id)[0] if reason == "MANUAL" else reason
        log.info(f"Position {deal_id} closed at {close_price} — reason: {close_reason}")

        # Log closure to Supabase. IG has accepted the close whatever this returns: an unrecorded one keeps its
        # positions row, for the session monitor or reconcile_fills to record from IG's history.
        cause = _log_trade_close_to_db(
            deal_id=deal_id,
            close_price=close_price,
            close_reason=close_reason
        )
        if cause:
            log.error(f"Position {hide(deal_id)} closed at IG but NOT fully recorded: {cause.split(':')[0]}")
        _set_close_outcome(deal_id, True, "", deal_ref)
        return True

    except requests.HTTPError as e:
        status = getattr(e.response, "status_code", "unknown")
        body_text = str(getattr(e.response, "text", "") or "").strip()
        detail = f"IG HTTP {status}" + (f": {body_text[:300]}" if body_text else "")
        _set_close_outcome(deal_id, False, detail)
        log.error(f"IG API error closing trade: {e.response.status_code} — {e.response.text}")
        return False
    except Exception as e:
        detail = f"IG close request error: {e}"
        _set_close_outcome(deal_id, False, detail)
        log.exception("Unexpected IG close error for %s", deal_id)
        return False


# ======================================================================================================================
# Price Data
# ======================================================================================================================

def get_prices_df(epic: str, resolution: str = "DAY", count: int = 120):
    """
    Fetch IG candles as a pandas DataFrame (Open/High/Low/Close/Volume, date
    index) plus the remaining weekly historical-price allowance.

    IG broker data is the ARBITER for pattern levels (user 2026-06-12): Yahoo's
    LSE feed contains phantom prints (RR.L fake 1,420 high / 990 low) so UK HVF
    setups are re-validated against these candles before posting/trading.
    The weekly allowance is 10,000 data points (verified live 2026-06-12) —
    callers must budget via the returned remaining_allowance.

    Returns (df, remaining_allowance); (empty DataFrame, None) on failure.
    A failed read also carries its cause in df.attrs["failed"], which an empty answer from IG does not (P-300).
    The cause holds no URL or epic, so it can go in a public log.
    Prices are bid/ask midpoints, matching the scale Yahoo quotes (GBX for
    UK shares).
    """
    import pandas as pd
    try:
        data = session.get(
            f"/prices/{epic}",
            version="3",
            params={"resolution": resolution, "max": count, "pageSize": count}
        )
        remaining = (data.get("metadata", {}) or {}).get("allowance", {}).get("remainingAllowance")
        rows = []
        for c in data.get("prices", []):
            def _mid(k):
                b = (c.get(k) or {}).get("bid")
                a = (c.get(k) or {}).get("ask")
                if b is not None and a is not None:
                    return (b + a) / 2.0
                return b if b is not None else a
            o, h, l, cl = _mid("openPrice"), _mid("highPrice"), _mid("lowPrice"), _mid("closePrice")
            if None in (o, h, l, cl):
                continue
            rows.append({
                "Date":   pd.Timestamp(c.get("snapshotTime", "").replace("/", "-")[:10]),
                "Open":   o, "High": h, "Low": l, "Close": cl,
                "Volume": c.get("lastTradedVolume") or 0,
            })
        if not rows:
            return pd.DataFrame(), remaining
        df = pd.DataFrame(rows).set_index("Date").sort_index()
        log.info(f"IG prices {epic}: {len(df)} {resolution} candles "
                 f"(weekly allowance remaining: {remaining})")
        return df, remaining
    except Exception as e:
        log.warning(f"IG price fetch failed for {epic}: {e}")
        # IG's refusal for a spent allowance carries no remaining count, so callers that stop below a
        # reserve never stopped. MEASURED 2026-10-13: every Morning Chain price refresh since 2026-10-09
        # was refused this way on every one of ~1,700 instruments, ran ~3.2 s each instead of ~1 s, and hit
        # its time budget on 4 of 5 days. 0 is what IG is saying.
        response = getattr(e, "response", None)
        why, code = type(e).__name__, ""
        if response is not None:
            why = f"HTTP {response.status_code}"
            try:
                code = str((response.json() or {}).get("errorCode") or "")
            except Exception as body:
                why += f" with an unreadable body ({type(body).__name__})"
        failed = pd.DataFrame()
        failed.attrs["failed"] = why + (f" errorCode={code}" if code else "")
        return failed, (0 if "exceeded-account-historical-data-allowance" in code else None)


def get_snapshot(epic: str) -> dict:
    """Return the current market snapshot (bid, offer, high, low, net change) for an epic.

    Resilient per-epic (user 2026-08-03): a single market can return 403 (account not
    permissioned / restricted instrument — e.g. INVP) or 404 (retired epic). Previously the
    unhandled HTTPError from raise_for_status() propagated and killed the ENTIRE monitor loop,
    so one forbidden UK epic failed the whole UK Monitor run every 5 min. Now any fetch error is
    logged and returns an empty snapshot {} — every caller already treats a missing bid/offer as
    "skip this instrument" (`if not price: continue`), so the loop moves on instead of crashing."""
    try:
        data = session.get(f"/markets/{epic}", version="3")
        return data.get("snapshot", {})
    except Exception as e:
        log.warning(f"IG snapshot failed for {epic}: {e} — skipping this instrument")
        return {}


# ======================================================================================================================
# Working Orders — HVF pending entries (user 2026-06-10)
#
# An HVF setup pre-defines ENTRY (H3 breakout), STOP and TARGET. Instead of a
# market order at whatever price the scan happens to see, we place a PENDING
# working order at the exact entry level with the stop and target attached, so
# the trade triggers precisely at the breakout.
#
# Lifecycle:  place_working_order → IG holds the order → reconcile_working_orders
#             (called by the monitors) detects FILLED (→ row inserted into the
#             positions table so the monitor manages closure normally) or
#             CANCELLED / EXPIRED (surfaced to Slack — nothing ends silently).
#
# CRITICAL:   a pending order is NOT a position. It must NEVER be written to the
#             positions table while pending — run_monitor would see it missing
#             from IG /positions and falsely record it as a closed trade. All
#             pending state lives in the dedicated working_orders table.
#
# Re-signals: the same funnel fires on every scan while it remains valid. A new
#             signal for a ticker with a PENDING order is treated as an UPDATE:
#             levels moved materially → amend the IG order in place (never a
#             second order); levels unchanged → skip silently.
# ======================================================================================================================

# Amend (rather than skip) a pending order when any of entry/stop/target moved
# by more than this percentage — re-scans recompute HVF pivots slightly as new
# bars arrive; sub-threshold jitter is noise, beyond it the setup truly moved.
WO_UPDATE_THRESHOLD_PCT = 0.25

# Working-order proximity band (2026-06-11):
#   WO_PROXIMITY_PCT   — only place a live IG order when price is within this %
#                        of the entry level. Further away → logged as WATCHING.
#   WO_CANCEL_BAND_PCT — cancel an existing PENDING order when price has drifted
#                        beyond this % from entry (capital no longer committed
#                        to a setup that is now remote).
WO_PROXIMITY_PCT   = 1.5    # user 2026-06-29: place the IG order once price is within 1.5% of entry
WO_CANCEL_BAND_PCT = 2.5
# Only promote a scanned setup to a live IG working order when its pattern Quality exceeds this
# (user 2026-06-29: "ONLY if Q is over 50"). Below the floor the funnel is shown in the report but
# never becomes an order.
WO_MIN_QUALITY = 50


def _round_level(value, decimals: int):
    """Round a price level to the market's quoted decimal places (IG rejects
    levels with more precision than the instrument's step, e.g. 149.089996)."""
    try:
        return round(float(value), max(0, int(decimals)))
    except (TypeError, ValueError):
        return value


def detect_ig_scale(current: float, level: float) -> float:
    """
    Factor mapping signal units (Yahoo) → IG units. Returns 1.0 when already aligned.

    Two cases:
      FX (EURUSD/USDJPY): IG quotes in points — clean power-of-ten ratio (±25%).
        EURUSD Yahoo 1.1539 vs IG 11538.6 (×10⁴), USDJPY 155.1 vs IG 15512 (×10²).
      US equities on IG UK: quoted in USD cents OR GBX (pence). Both produce a ratio
        in the 50–250 range (cents=100 exactly; pence≈78–130 depending on GBP/USD).
        A dedicated GBX path in place_working_order reads baseExchangeRate from the IG
        market snapshot when available; this fallback handles the cents case and acts
        as a safety net for GBX when baseExchangeRate is absent/zero.
    """
    try:
        if current <= 0 or level <= 0:
            return 1.0
        ratio = current / level
        if 0.2 < ratio < 5:
            return 1.0
        # US equities (cents) and GBX equities (pence): ratio 50–250 → scale ×100.
        # Tolerance spans USD cents (ratio=100) through GBX pence at any FX rate (≈78–130).
        if 50 < ratio < 250:
            return 100.0
        # FX/other: strict power-of-ten detection (±25% of 10^n).
        power = round(math.log10(ratio))
        scale = 10.0 ** power
        return scale if abs(ratio / scale - 1.0) <= 0.25 else 1.0
    except Exception as e:
        log.warning(f"detect_ig_scale failed ({type(e).__name__}: {e}); using scale 1.0")
        return 1.0


def _price_units(current: float, entry: float, scale: float) -> dict:
    """What an order email may say about its levels' units. `scale` is the factor applied to the scanner's levels;
    ig_scale is None when IG's price was not read. ig_units (in line with IG's live price) only when NO factor was
    needed and the entry is within 2x of that price: a x100 guess always lands in that band, pence included."""
    return {"ig_scale": scale if current else None,
            "ig_units": bool(current) and scale == 1.0 and 0.5 < entry / current < 2}


def get_working_orders() -> list:
    """Return all working orders on the account (GET /workingorders v2). Only a 200 with a 'workingOrders' list
    counts; a 404 or a body without the list raises IGReadUnproven, never "no orders" (P-175)."""
    return _ig_list("/workingorders", "2", "workingOrders")


def _same_size(ig_size, size) -> bool:
    """IG's recorded size equals ours. A size we were not given, or IG did not report, does not rule a match out."""
    try:
        return size is None or ig_size is None or abs(float(ig_size) - float(size)) <= max(abs(float(size)) * 1e-6, 1e-9)
    except (TypeError, ValueError):
        return False


def find_live_working_order(epic: str, direction: str, level: float, size=None):
    """The IG working order for this epic + direction at this level (and size, when given), or None. Owner
    2026-11-14: before any re-attempt, or after an unconfirmed request, check the order is not already there.
    Raises if IG cannot be read -- the caller must then say the state is UNKNOWN, never 'not placed'."""
    for wo in get_working_orders():
        wod = wo.get("workingOrderData", {}) or {}
        try:
            same_level = abs(float(wod.get("orderLevel")) - float(level)) <= max(abs(float(level)) * 1e-4, 1e-9)
        except (TypeError, ValueError):
            continue
        if (wod.get("epic") == epic and str(wod.get("direction")).upper() == direction.upper()
                and same_level and _same_size(wod.get("orderSize"), size)):
            return wod
    return None


def check_ig_for_order(epic: str, direction: str, level: float, size=None):
    """Ask IG whether it already holds this order. Returns (state, record): LIVE_ORDER (a working order),
    LIVE_POSITION (it already filled -- an open position, same epic, direction and size), ABSENT (both lists read
    and neither has it) or UNKNOWN (record = the cause: IG could not be read, so nothing is proven either way).
    Owner 2026-11-14: never send an order again without checking it is not already there."""
    try:
        wod = find_live_working_order(epic, direction, level, size)
        if wod:
            return "LIVE_ORDER", wod
        for p in get_open_positions():
            pos, mkt = p.get("position", {}) or {}, p.get("market", {}) or {}
            if (mkt.get("epic") == epic and str(pos.get("direction")).upper() == direction.upper()
                    and _same_size(pos.get("size"), size)):
                return "LIVE_POSITION", pos
        return "ABSENT", None
    except Exception as e:
        return "UNKNOWN", f"{type(e).__name__}: {e}"


def _deal_recorded(deal_id) -> bool:
    """Is this IG deal id already a working_orders row? Used so an adopted order is never written twice."""
    try:
        db = get_db()
        try:
            return bool(db.run("select 1 from working_orders where deal_id = :d limit 1", d=deal_id))
        finally:
            db.close()
    except Exception as e:
        log.warning(f"_deal_recorded({deal_id}) lookup failed ({type(e).__name__}: {e}); treating as not recorded")
        return False


def _log_working_order_to_db(deal_ref, deal_id, user_id, ticker, epic, direction,
                             size, entry_level, stop_level, limit_level, otype,
                             hvf_type, good_till, paper_trade, session_name,
                             signal_summary, status="PENDING", proximity_pct=None,
                             lwr_owner_login=None, lwr_account_fingerprint=None):
    """Insert a new working-order record. status defaults to PENDING; pass WATCHING
    when price is not yet in range and no capital is committed. proximity_pct (user 2026-08-03, P-75)
    is the per-user placement band this row was queued under, so reconcile promotes a WATCHING row at
    the SAME threshold the acting user set (not the global default). Never raises."""
    # The owner binding is written ONLY when there is one, exactly as _log_position_to_db does. Naming the
    # LWR columns unconditionally meant every order insert depended on runtime DDL succeeding, and this
    # whole body is a "never raises" handler that only logs -- so an ALTER that failed (missing privilege,
    # lock timeout) turned into a live IG order with no working_orders row at all. The columns are now
    # declared in run_schema.py; this keeps the base insert independent of them regardless.
    try:
        common = dict(v_ref=deal_ref, v_deal=deal_id, v_uid=user_id, v_ticker=ticker,
                      v_epic=epic, v_dir=direction, v_size=size, v_entry=entry_level,
                      v_stop=stop_level, v_limit=limit_level, v_otype=otype, v_hvf=hvf_type,
                      v_till=good_till, v_status=status, v_paper=paper_trade,
                      v_session=session_name, v_signal=signal_summary, v_prox=proximity_pct)
        if lwr_owner_login:
            _ensure_lwr_owner_columns()
        db = get_db()
        try:
            if lwr_owner_login:
                db.run(
                    """insert into working_orders
                       (deal_ref, deal_id, user_id, ticker, epic, direction, size,
                        entry_level, stop_level, limit_level, otype, hvf_type, good_till,
                        status, paper_trade, session, signal_summary, proximity_pct,
                        lwr_owner_login, lwr_account_fingerprint)
                       values (:v_ref, :v_deal, :v_uid, :v_ticker, :v_epic, :v_dir, :v_size,
                               :v_entry, :v_stop, :v_limit, :v_otype, :v_hvf, :v_till,
                               :v_status, :v_paper, :v_session, :v_signal, :v_prox,
                               :v_lwr_owner, :v_lwr_account)""",
                    v_lwr_owner=lwr_owner_login, v_lwr_account=lwr_account_fingerprint, **common)
            else:
                db.run(
                    """insert into working_orders
                       (deal_ref, deal_id, user_id, ticker, epic, direction, size,
                        entry_level, stop_level, limit_level, otype, hvf_type, good_till,
                        status, paper_trade, session, signal_summary, proximity_pct)
                       values (:v_ref, :v_deal, :v_uid, :v_ticker, :v_epic, :v_dir, :v_size,
                               :v_entry, :v_stop, :v_limit, :v_otype, :v_hvf, :v_till,
                               :v_status, :v_paper, :v_session, :v_signal, :v_prox)""",
                    **common)
            log.info(f"Working order logged to Supabase [{status}]")       # no trade details: public log (P-78)
        finally:
            db.close()
    except Exception as ex:
        log.error(f"Failed to log working order to Supabase: {ex}")
        return f"{type(ex).__name__}: {ex}"      # the cause, so the caller can tell the user; None means it was written
    return None


def _set_working_order_status(deal_id: str, status: str, fill_deal_id: str = None,
                              notes: str = None):
    """Update a working-order row's lifecycle status. Never raises."""
    try:
        db = get_db()
        try:
            db.run(
                """update working_orders
                   set status = :v_status, updated_at = now(),
                       filled_at    = case when :v_status = 'FILLED' then now() else filled_at end,
                       fill_deal_id = coalesce(:v_fill, fill_deal_id),
                       notes        = coalesce(:v_notes, notes)
                   where deal_id = :v_deal""",
                v_status=status, v_fill=fill_deal_id, v_notes=notes, v_deal=deal_id
            )
        finally:
            db.close()
    except Exception as ex:
        log.error(f"Failed to update working order {deal_id} → {status}: {ex}")


def _get_pending_working_order(ticker: str, user_ids: list):
    """Return the most recent PENDING or WATCHING working-order row for ticker under any of the account's
    `user_ids` (account_scope.identities_for_order), or None when there is none.
    WATCHING rows have no capital committed but still block duplicate entries.
    A failed read RAISES: it must never look like "none pending" (P-375)."""
    db = get_db()
    try:
        rows = db.run(
            """select deal_id, entry_level, stop_level, limit_level, direction,
                      otype, good_till, size, status
               from   working_orders
               where  ticker = :t and user_id = any(:ids) and status in ('PENDING','WATCHING')
               order  by placed_at desc limit 1""",
            t=ticker, ids=user_ids
        )
    finally:
        db.close()
    if not rows:
        return None
    return {"deal_id": rows[0][0], "entry_level": float(rows[0][1] or 0),
            "stop_level": float(rows[0][2] or 0), "limit_level": float(rows[0][3] or 0),
            "direction": rows[0][4], "otype": rows[0][5], "good_till": rows[0][6],
            "size": float(rows[0][7] or 0), "status": rows[0][8]}


def _open_position_deal(ticker: str, user_ids: list):
    """The deal id of an open position on ticker under any of the account's `user_ids`, or None when there is none.
    A failed read RAISES: it must never look like "none held" (P-375)."""
    db = get_db()
    try:
        for uid in user_ids:
            # cast: positions.user_id is a uuid, and one of the identities is the login name (P-368).
            rows = db.run("select deal_id from positions where ticker = :t and cast(user_id as text) = :u limit 1",
                          t=ticker, u=uid)
            if rows:
                return rows[0][0] or "no deal id recorded"
        return None
    finally:
        db.close()


def _good_till_str(dt) -> str:
    """Format a datetime as IG's goodTillDate string (yyyy/MM/dd HH:mm:ss, UTC)."""
    return dt.strftime("%Y/%m/%d %H:%M:%S")


def _wo_lifespan_days(days=None) -> int:
    """A working order's lifespan in days: the caller's own value, else the configured one (default 28)."""
    if days is not None:
        return days
    try:
        from config_store import cfg_num
        return int(cfg_num("wo_lifespan_days", 28))
    except Exception as e:
        log.warning(f"wo_lifespan_days could not be read ({type(e).__name__}: {e}); using 28")
        return 28


# Appended where a refusal happens before, or instead of, the amend of an order that may already be at IG.
# Not the word "still": notify classes a reason containing it as SPREAD_VS_STOP.
_OLDER_PENDING = (" An older pending order for this instrument may remain live at IG at its old levels; it was not "
                  "changed or cancelled.")


def alert_market_order_not_placed(ticker: str, direction: str, reason: str, signal_summary: str, recipients,
                                  user_id: str, size, stop_distance, limit_distance, epic: str = None) -> None:
    """THE email for a market order that was not placed (open_trade and the session monitors' sizing)."""
    def points(x):
        return f"{x} points from entry" if x else None

    _alert_refused_order(ticker, direction, reason, signal_summary, recipients,
                         {"ticker": ticker, "epic": epic, "direction": direction, "size": size, "otype": "MARKET",
                          "entry": "at market", "stop": points(stop_distance), "limit": points(limit_distance)},
                         user_id)


def _without_holder(reason: str, user_id: str) -> dict:
    """alert_missed_trade's arguments when no account holder could be resolved (_profile_recipients gave None): the
    global list, no order details and no signals (security 2026-12-29). Only a no-epic or hold cause is quoted; any
    other cause can carry deal references, prices or balances, so it is named by its class alone."""
    from config import EMAIL_RECIPIENTS
    from notify import _classify_missed_trade
    cls = _classify_missed_trade(reason)[0]
    if cls not in ("NO_EPIC", "ORDER_HOLD", "HOLD_UNREAD"):
        reason = (f"Cause: {cls}. The detail behind it is not included."
                  + (_OLDER_PENDING if _OLDER_PENDING in reason else ""))
    closing = ("No email address could be resolved for the account holder, so the order details are not included. "
               "Check the holder's IG account. Account holder reference (first 8 characters of our user id): "
               f"{str(user_id or '')[:8] or 'none recorded'}")
    return {"recipients": list(EMAIL_RECIPIENTS), "signal_summary": "", "order": None,
            "email_reason": f"{reason}\n\n{closing}"}


def _alert_refused_order(ticker: str, direction: str, reason: str, signal_summary: str, recipients, order: dict,
                         user_id: str) -> None:
    """Email the account holder a refused order, with the order (CLAUDE.md failed-order alert rule). With no resolved holder see _without_holder. A failed
    alert is logged as one: nothing was emailed."""
    try:
        from notify import alert_missed_trade
        send = ({"recipients": recipients, "signal_summary": signal_summary, "order": order} if recipients
                else _without_holder(reason, user_id))
        alert_missed_trade(ticker, direction, reason, email=True, user_id=user_id, **send)
    except Exception as e:
        log.error(f"{hide(ticker)}: the refused-order alert FAILED ({type(e).__name__}) -- nothing was emailed: "
                  f"{hide_in(e, ticker)}")


def _refuse_working_order_no_epic(ticker: str, direction: str, action: str, signal_summary: str = "",
                                  recipients: list = None, order: dict = None, user_id: str = "") -> None:
    """A working order is never placed, amended or replaced without an epic (removed-row block or no
    mapping). Logs the real cause (epic_missing_why) and emails the account holder the order."""
    _why = epic_missing_why(ticker)
    log.error(f"Cannot {action} working order for {hide(ticker)} — no epic found: {_said_why(_why)}")
    tag = "[working order] " if action == "place" else f"[working order {action}] "
    kept = "" if action == "place" else _OLDER_PENDING
    _alert_refused_order(ticker, direction, tag + _missing_epic_alert(_why, _NO_EPIC_ADVICE) + kept, signal_summary,
                         recipients, order, user_id)


def place_working_order(
    user_id:        str,
    ticker:         str,
    direction:      str,            # "BUY" or "SELL"
    size:           float,
    entry_level:    float,          # HVF H3 breakout level (bearish: L3)
    stop_level:     float,          # HVF stop (just beyond L3/H3)
    limit_level:    float,          # HVF target
    session_name:   str,
    signal_summary: str,
    paper_trade:    bool = False,
    good_till_days: int = None,     # None -> configured lifespan (config_store wo_lifespan_days, default 28)
    hvf_type:       str = None,
    max_entry_distance_pct: float = 0.90,   # sanity guard: entry vs current price (after unit conversion)
    proximity_pct:  float = None,   # None -> per-user placement band (config_store wo_proximity_pct, default WO_PROXIMITY_PCT)
    let_run:        bool = False,   # omit the take-profit so a winner is not capped at target (see below)
    lwr_owner_login: str = None,    # immutable web-login binding for a future owner-scoped LWR manager
    watch:          bool = True,    # False: never defer as WATCHING -- "Create an order" goes to IG now
    recipients:     list = None,    # the account holder's address for this order's alert emails (None -> default list)
    setup:          dict = None,    # {"trig_date", "setup"} for the failure emails
) -> Optional[dict]:
    """
    Place (or amend) a PENDING entry order on IG at the HVF level.

    Order type (IG decides fill behaviour by which side of market the level is):
        BUY  → "STOP"  if entry >= current offer (breakout buy-stop above market)
               "LIMIT" if entry <  current offer (price already past H3 — wait for
                        the pullback to the planned entry; never chase at market)
        SELL → mirrored.

    UPDATE-not-duplicate: if a PENDING order already exists for this ticker+user,
    the new signal AMENDS it when any level moved > WO_UPDATE_THRESHOLD_PCT
    (otherwise skips). Never places a second order for the same ticker.

    Returns dict {deal_id, deal_ref, level, stop_level, limit_level, otype,
    working_order: True, updated: bool} on success, None when blocked/rejected/skipped.
    """
    # Working-order lifespan (user 2026-07-03): configurable via config_store (default 28 days),
    # so it's the same for the local bridge and the GitHub-Actions monitors. Fails safe to 28.
    good_till_days = _wo_lifespan_days(good_till_days)

    # Pre-order proximity band (user 2026-08-03, P-75): now PER-USER. When the caller doesn't pass one
    # (bridge / Actions / tests), fall back to the shared config_store value, then the module default. The
    # resolved value is stored on the row so reconcile promotes a WATCHING order at the SAME band.
    if proximity_pct is None:
        try:
            from config_store import cfg_num
            proximity_pct = float(cfg_num("wo_proximity_pct", WO_PROXIMITY_PCT))
        except Exception:
            proximity_pct = WO_PROXIMITY_PCT
    proximity_pct = float(proximity_pct or WO_PROXIMITY_PCT)

    def _unsent_order(epic=None, looked_up=False):
        """What the order would have carried, for a refusal made before IG's units and order type are known.
        looked_up: the epic lookup ran and gave none, so the email must not say it was not looked up."""
        _expiry = datetime.now(timezone.utc) + timedelta(days=good_till_days)
        _let_run = bool(let_run and LIVE_LET_WINNERS_RUN_ENABLED)   # as the placement path decides it
        order = {"ticker": ticker, "direction": direction, "otype": "STOP/LIMIT", "size": size,
                 "entry": entry_level, "stop": stop_level, "limit": None if _let_run else limit_level,
                 "target": limit_level, "let_run": _let_run, "good_till": _good_till_str(_expiry), **(setup or {})}
        order["epic"] = epic or order.get("epic") or (
            None if looked_up else "not looked up: the order was refused before the lookup")
        return order

    def _refuse_over_cap(why, order):
        """P-396: the daily cap refused a new order. Returns None, place_working_order's "not placed"."""
        _refuse_on_gate(ticker, direction, why, signal_summary, recipients, order, user_id=user_id, daily_cap=True)
        return None

    def _refuse_unchecked(what, e):
        """A read the duplicate checks need failed: no order (P-368, P-375; owner 2026-11-14: check it is not there
        first). `what` names the read. Returns None, place_working_order's "not placed"."""
        why = (f"{what} could not be read ({type(e).__name__}), so it cannot be checked whether "
               f"this account already holds an order or position on this instrument")
        LAST_ORDER_SKIP[ticker] = f"{why} -- nothing sent to IG"
        log.error(f"{hide(ticker)}: order refused, {what} could not be read "
                  f"({type(e).__name__}): {hide_in(e, ticker)}")
        to, summary = recipients, signal_summary
        try:
            from notify import alert_missed_trade
            # The epic is looked up only after this check: the caller's, if it sized one.
            order = _unsent_order()
            if not to:   # no known holder: the owner only, with no order details (as _refuse_on_gate)
                from config import EMAIL_RECIPIENTS
                to, summary, order = list(EMAIL_RECIPIENTS), "", None
            alert_missed_trade(ticker, direction, f"[working order] {why}", summary, recipients=to,
                               email=(session_name != "WEB_MANUAL"), order=order, user_id=user_id)
        except Exception as e:
            log.error(f"{hide(ticker)}: the refused-order alert FAILED ({type(e).__name__}) -- nothing was emailed")
        return None

    def _refuse_no_epic(action):
        _refuse_working_order_no_epic(ticker, direction, action, signal_summary, recipients,
                                      _unsent_order(looked_up=True), user_id)

    # P-368: both duplicate checks match every identity of the account. If they cannot be listed, no order.
    try:
        ids = _account_scope.identities_for_order(user_id)
    except Exception as e:
        return _refuse_unchecked("the login/profile bindings", e)

    # Step 0a — an open position on this ticker already carries the exposure;
    # do not stack a pending order on top of it.
    try:
        held = _open_position_deal(ticker, ids)
    except Exception as e:
        return _refuse_unchecked("our record of open positions", e)
    if held:
        log.info(f"{ticker}: open position exists ({held}) — not placing a working order")
        return None

    # Step 0b — UPDATE-not-duplicate (user 2026-06-10): re-signal for a ticker
    # with a PENDING order amends it (levels moved) or skips (unchanged). Runs
    # BEFORE circuit breakers — an amend adds no new exposure, so a full session
    # cap must not freeze an existing order on stale levels.
    try:
        existing = _get_pending_working_order(ticker, ids)
    except Exception as e:
        return _refuse_unchecked("our record of pending orders", e)
    flip_within_cap = False
    if existing:
        # No epic (removed-row block / no mapping): neither delete the old order nor amend it blind.
        epic = get_epic(ticker)
        if not epic:
            log.error(f"{ticker}: pending order {existing['deal_id']} left untouched — not deleted or amended without an epic")
            _refuse_no_epic("amend or replace")
            return None
        if existing["direction"] != direction:
            # Direction flipped (e.g. funnel re-classified) — replace the order.
            # The replacement is a new order, so the daily cap is asked BEFORE the old one is deleted (P-396):
            # a refusal leaves the old order as it is. The one being replaced does not count against it.
            if not paper_trade:
                why = _daily_cap_refusal(ticker, user_id, replacing=existing["deal_id"])
                if why:
                    why += f"; the pending {existing['direction']} order was left in place, not replaced"
                    return _refuse_over_cap(why, _unsent_order(epic))
            log.info(f"{ticker}: pending {existing['direction']} order exists but new signal is "
                     f"{direction} — deleting old order and placing fresh")
            # Not deleted: the old order may still stand or have filled, so the cap is asked again, counting it.
            flip_within_cap = delete_working_order(existing["deal_id"], reason=f"direction changed to {direction}")
        else:
            moved = max(
                abs(entry_level - existing["entry_level"]) / max(existing["entry_level"], 1e-9),
                abs((stop_level or 0) - existing["stop_level"]) / max(existing["stop_level"], 1e-9)
                    if existing["stop_level"] else 0,
                abs((limit_level or 0) - existing["limit_level"]) / max(existing["limit_level"], 1e-9)
                    if existing["limit_level"] else 0,
            ) * 100.0
            if moved <= WO_UPDATE_THRESHOLD_PCT:
                log.info(f"{ticker}: PENDING working order already at these levels "
                         f"(max move {moved:.3f}% <= {WO_UPDATE_THRESHOLD_PCT}%) — skipping (no duplicate)")
                return None
            log.info(f"{ticker}: HVF levels moved {moved:.2f}% — amending existing order "
                     f"{existing['deal_id']} instead of placing a new one")
            return update_working_order(
                existing["deal_id"], ticker, direction, entry_level, stop_level,
                limit_level, existing, session_name, user_id, paper_trade=paper_trade, recipients=recipients)

    # Step 1 — circuit breakers. The per-instrument daily cap IS applied, just before the order is sent (P-396).
    # The others are NOT APPLIED to the HVF working-order path (user 2026-07-11):
    # circuit breakers gate the Multi-Factor Momentum trading only; HVF pending orders (a STOP at the
    # pattern's own entry/stop/target) are not gated by daily-loss/max-position/daily-cap checks.
    # (Was: check_circuit_breakers(user_id, ticker, session_name, skip_spread=True).)
    ok, reason = True, ""
    if not ok:
        log.warning(f"Working order blocked — circuit breaker: {reason}")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, f"[working order] {reason}", signal_summary)
        except Exception as e:
            log.warning(f"Could not send missed-trade alert: {e}")
        return None

    # Step 2 — resolve epic
    epic = get_epic(ticker)
    if not epic:
        _refuse_no_epic("place")
        return None

    # Step 3 — paper trades: log the pending order only, never call IG
    if paper_trade:
        paper_id  = f"PAPER-WO-{int(time.time())}"
        good_till = datetime.now(timezone.utc) + timedelta(days=good_till_days)
        log.info(f"[PAPER] working order {direction} {size} x {ticker} @ {entry_level} (epic={epic})")
        _log_working_order_to_db(paper_id, paper_id, user_id, ticker, epic, direction,
                                 size, entry_level, stop_level, limit_level, "STOP",
                                 hvf_type, good_till, True, session_name, signal_summary)
        return {"deal_id": paper_id, "deal_ref": paper_id, "level": entry_level,
                "stop_level": stop_level, "limit_level": limit_level, "otype": "STOP",
                "working_order": True, "updated": False}

    # Step 4 — market snapshot: current price, decimal precision, order-type choice
    try:
        mkt      = session.get(f"/markets/{epic}", version="3")
        snap     = mkt.get("snapshot", {})
        bid      = float(snap.get("bid", 0) or 0)
        offer    = float(snap.get("offer", 0) or 0)
        decimals = int(snap.get("decimalPlacesFactor", 2) or 2)
    except Exception as e:
        log.error(f"{ticker}: market snapshot failed — cannot place working order: {e}")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, f"[working order] market snapshot failed: {e}",
                               signal_summary)
        except Exception:
            pass
        return None

    current = offer if direction == "BUY" else bid
    if not current:
        current = (bid + offer) / 2 if (bid or offer) else 0
    if not current:
        log.error(f"{ticker}: no current price in snapshot — skipping working order")
        return None

    # Align signal units → IG units.
    # Two cases handled:
    #   1. FX power-of-ten (EURUSD Yahoo 1.1539 vs IG 11538.6 ×10⁴): detect_ig_scale
    #   2. USD stock quoted on IG in GBX (pence): IG returns instrument.currencies[].
    #      baseExchangeRate = pence per USD. Yahoo levels are USD; multiply by that
    #      rate. detect_ig_scale fails here because the ratio (≈78–170) is not a
    #      clean power-of-ten (it includes the live GBP/USD FX factor).
    ig_ccy = ""
    usd_to_ig = 1.0
    scale = 1.0
    try:
        currencies = mkt.get("instrument", {}).get("currencies", [])
        if currencies:
            ig_ccy = currencies[0].get("code", "")
            if ig_ccy == "GBX":
                # baseExchangeRate: pence per 1 USD (e.g. ~127.x at GBP/USD 1.27)
                base_rate = float(currencies[0].get("baseExchangeRate", 0) or 0)
                if base_rate > 0:
                    usd_to_ig = base_rate
    except Exception:
        pass

    if usd_to_ig != 1.0:
        log.warning(f"{ticker}: GBX instrument — converting Yahoo USD levels ×{usd_to_ig:.2f} "
                    f"(IG price {current} vs raw entry {entry_level})")
        entry_level *= usd_to_ig
        stop_level  *= usd_to_ig
        limit_level *= usd_to_ig
    else:
        # FX instruments (EURUSD, USDJPY, etc.) — power-of-ten alignment
        scale = detect_ig_scale(current, entry_level)
        if scale != 1.0:
            log.warning(f"{ticker}: scaling HVF levels ×{scale:g} into IG units "
                        f"(IG price {current} vs signal entry {entry_level})")
            entry_level *= scale
            stop_level  *= scale
            limit_level *= scale

    entry_level = _round_level(entry_level, decimals)
    stop_level  = _round_level(stop_level,  decimals)
    limit_level = _round_level(limit_level, decimals)

    # Distance from current price — drives both the sanity guard and proximity band.
    dist_pct = abs(entry_level - current) / current * 100.0

    # Sanity guard — only fires if entry is >90% from live IG price AFTER unit
    # conversion. This catches a genuinely wrong epic (wrong instrument entirely)
    # or completely uncorrectable scale. Stale-but-valid setups (entry 10-90% from
    # current because the stock has moved since the HVF was computed) fall through
    # to the proximity band below, which queues them as WATCHING — they'll be
    # promoted when/if price returns to the entry. (Tests may override threshold.)
    if dist_pct > max_entry_distance_pct * 100.0:
        msg = (f"Entry {entry_level} is {dist_pct:.0f}% from live IG price {current} "
               f"after unit conversion — epic may be wrong or instrument has been renamed. "
               f"Order NOT placed.")
        log.error(f"{ticker}: {msg}")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, msg, signal_summary, silent=True)   # noise — log, don't Slack (user 2026-06-22)
        except Exception:
            pass
        return None

    # Pattern-invalidation guard (ASX 2026-06-12: a wrong-epic order queued
    # 54.2% from entry). A valid HVF has price INSIDE the funnel — never
    # further from the entry than the pattern's own stop distance. If price
    # sits beyond ~1.2× the stop distance, the pattern is already invalidated
    # (or the levels belong to a different instrument): nothing valid to watch.
    stop_dist_pct = abs(entry_level - stop_level) / current * 100.0 if current else 0.0
    max_watch_pct = max(proximity_pct, stop_dist_pct * 1.2)
    # Price already through the pattern's own stop is the same invalidation, with no tolerance (2026-10-31
    # review: 0016.HK SELL, stop 117.2, price 117.6 = 1.07x the stop distance, passed the 1.2x band above).
    # A long's stop is hit on the BID and a short's on the OFFER (2026-10-31 test review: a BUY with bid 97.40
    # under its 97.46 stop, offer 97.50 above it, was placed).
    through_stop = ((direction == "BUY" and (bid or current) <= stop_level)
                    or (direction == "SELL" and (offer or current) >= stop_level))
    if through_stop or dist_pct > max_watch_pct:
        msg = (f"Price {current} is already through the pattern's stop {stop_level} — the setup is invalidated. "
               f"NOT placed." if through_stop else
               f"Price is {dist_pct:.1f}% from entry {entry_level} but the pattern's own "
               f"stop is only {stop_dist_pct:.1f}% away — the setup is already invalidated "
               f"(price outside the funnel) or the levels belong to a different instrument. "
               f"NOT queued as WATCHING.")
        log.error(f"{ticker}: {msg}")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, msg, signal_summary, silent=True)   # noise — log, don't Slack (user 2026-06-22)
        except Exception:
            pass
        return None

    # Proximity band — only commit capital when price is close to the entry.
    # Beyond WO_PROXIMITY_PCT, log as WATCHING (no IG order placed, no margin
    # committed) and post a Slack alert. reconcile_working_orders will upgrade
    lwr_account_fingerprint = _lwr_account_fingerprint(
        getattr(session, "_account_id", None) or IG_ACCOUNT_ID) if lwr_owner_login else None
    # the WATCHING row to PENDING once price enters the band.
    # watch=False (the Scanner's "Create an order", owner 2026-10-10: "NOT use the pre-order system, this
    # renamed button is to create an order in IG"): no WATCHING deferral, the order is placed on IG now.
    if watch and dist_pct > proximity_pct:
        watch_id  = f"WATCH-{ticker}-{int(time.time())}"
        good_till = datetime.now(timezone.utc) + timedelta(days=good_till_days)
        _log_working_order_to_db(
            watch_id, watch_id, user_id, ticker, epic, direction,
            size, entry_level, stop_level, limit_level,
            "STOP" if direction == "BUY" else "STOP",   # placeholder — set at placement time
            hvf_type, good_till, paper_trade, session_name, signal_summary,
            status="WATCHING", proximity_pct=proximity_pct,
            lwr_owner_login=lwr_owner_login, lwr_account_fingerprint=lwr_account_fingerprint
        )
        try:
            from notify import working_order_watching
            working_order_watching(ticker, direction, entry_level, stop_level,
                                   limit_level, dist_pct, proximity_pct, session_name)
        except Exception as ne:
            log.warning(f"Watching notification failed for {ticker}: {ne}")
        log.info(f"{ticker}: entry {entry_level} is {dist_pct:.2f}% away — logged as WATCHING "
                 f"(will place order when within {proximity_pct}%)")
        return {"deal_id": watch_id, "watching": True, "level": entry_level,
                "stop_level": stop_level, "limit_level": limit_level,
                "current_price": current, "working_order": True}

    # Level geometry must match the direction or IG will reject the order.
    if direction == "BUY" and not (stop_level < entry_level < limit_level):
        log.error(f"{ticker}: invalid BUY levels stop={stop_level} entry={entry_level} "
                  f"limit={limit_level} — skipping")
        return None
    if direction == "SELL" and not (limit_level < entry_level < stop_level):
        log.error(f"{ticker}: invalid SELL levels limit={limit_level} entry={entry_level} "
                  f"stop={stop_level} — skipping")
        return None

    if direction == "BUY":
        otype = "STOP" if entry_level >= current else "LIMIT"
    else:
        otype = "STOP" if entry_level <= current else "LIMIT"

    good_till = datetime.now(timezone.utc) + timedelta(days=good_till_days)

    body = {
        "epic":           epic,
        "direction":      direction,
        "size":           str(size),
        "level":          str(entry_level),
        "type":           otype,
        "timeInForce":    "GOOD_TILL_DATE",
        "goodTillDate":   _good_till_str(good_till),
        "guaranteedStop": False,
        "stopLevel":      str(stop_level),
        "currencyCode":   "GBP",
        "expiry":         "DFB",
        "forceOpen":      True,
    }
    # Let winners run is simulation-only while live execution is under safety review.  Retain the IG
    # take-profit irrespective of the caller's historical-report preference.
    if let_run and not LIVE_LET_WINNERS_RUN_ENABLED:
        log.warning("Let winners run requested for %s but live execution is safety-disabled; retaining target.", ticker)
        let_run = False

    # LET WINNERS RUN (user 2026-08-17). With the caller's user opted in, the order carries NO take-profit,
    # so IG does not close the position at its target. run_let_winners_run() then moves the stop TO the
    # target once touched, and hands over to IG's native trailing stop once price is 5% beyond it.
    # Measured over 3,851 trades: closing at target averages +3.16% per trade, this +3.40%.
    #
    # limit_level is STILL written to the working_orders row below and still logged. That is deliberate and
    # load-bearing: when the order fills, reconcile reads the target from that row (IG reports no
    # limitLevel on an order that never had one) and writes it to positions.take_profit, which is the only
    # place the monitor can learn what this trade's target was.
    if not let_run:
        body["limitLevel"] = str(limit_level)

    deal_ref = None
    # Every failure email carries the order so the user can place it by hand (owner 2026-11-14), and goes to the
    # holder of the IG account the order was for (owner 2026-11-14: "email recipients must be the account holder").
    order = {"ticker": ticker, "epic": epic, "direction": direction, "otype": otype, "size": size,
             "entry": entry_level, "stop": stop_level, "limit": body.get("limitLevel"), "target": limit_level,
             "let_run": let_run, "good_till": body["goodTillDate"], **(setup or {}), "epic": epic}
    # The levels may already carry the factor size_working_order applied (setup); add the one applied here.
    order.update(_price_units(current, entry_level, (order.get("ig_scale") or 1.0) * usd_to_ig * scale))

    # Not asked again after a direction flip: it was asked before the old order was deleted.
    if not flip_within_cap:
        why = _daily_cap_refusal(ticker, user_id)
        if why:
            return _refuse_over_cap(why, order)

    log.info(f"Placing working order: {direction} {otype} {size} x {ticker} (epic={epic}) | "
             f"entry={entry_level} stop={stop_level} "
             + (f"target={limit_level}" if not let_run
                else f"NO take-profit, let winners run (target {limit_level} tracked for the stop) ")
             + f"current={current} goodTill={body['goodTillDate']}")

    def _uncertain(e):
        """The request may or may not have reached IG (timeout, 5xx, no deal reference, confirmation unreadable).
        Never retry blind (owner 2026-11-14): ask IG, then email which of four things is true."""
        cause = f"{type(e).__name__}: {e}"
        resp_ = getattr(e, "response", None)
        if resp_ is not None:                   # an HTTPError's own text is often empty: say what IG answered
            cause = f"{type(e).__name__}: IG answered HTTP {getattr(resp_, 'status_code', '?')} {(getattr(resp_, 'text', '') or '')[:160]}".strip()
        log.error(f"Working order for {ticker}: result unconfirmed -- {cause}")
        st, rec = check_ig_for_order(epic, direction, entry_level, size)
        if st == "LIVE_ORDER":
            state = (f"LIVE AT IG (deal {rec.get('dealId')}) -- the request failed ({cause}) but IG holds the order; "
                     f"recorded, NOT retried")
        elif st == "LIVE_POSITION":
            state = (f"LIVE AT IG (deal {rec.get('dealId')}) -- the request failed ({cause}) and the order has already "
                     f"filled as an open position; this run wrote no order record for it; NOT retried")
        elif st == "ABSENT":
            state = f"NOT PLACED -- the request failed ({cause}) and IG holds no such order or position; safe to retry"
        else:
            state = f"UNKNOWN -- the request failed ({cause}) and IG could not be read ({rec}); check IG before any retry"
        live_id = rec.get("dealId") if isinstance(rec, dict) else None
        if st == "LIVE_ORDER" and not _deal_recorded(live_id):
            try:
                rec_err = _log_working_order_to_db(deal_ref, live_id, user_id, ticker, epic, direction,
                                                   size, entry_level, stop_level, limit_level, otype,
                                                   hvf_type, good_till, False, session_name, signal_summary,
                                                   lwr_owner_login=lwr_owner_login,
                                                   lwr_account_fingerprint=lwr_account_fingerprint)
            except Exception as e4:
                rec_err = f"{type(e4).__name__}: {e4}"
            if rec_err:
                state = state.replace("recorded, NOT retried", f"our record was NOT written ({rec_err}), NOT retried")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, f"[working order] {state}", signal_summary, email=True,
                               recipients=recipients, order=order, user_id=user_id)
        except Exception as e3:
            log.warning(f"Working order {ticker}: alert was NOT sent: {type(e3).__name__}: {e3}")
        if st not in ("LIVE_ORDER", "LIVE_POSITION"):
            return None
        return {"deal_id": live_id, "deal_ref": deal_ref, "level": entry_level,
                "stop_level": stop_level, "limit_level": limit_level, "otype": otype,
                "good_till": body["goodTillDate"], "working_order": True, "updated": False,
                "current_price": current, "adopted": True, "filled": st == "LIVE_POSITION"}

    try:
        resp = session.post("/workingorders/otc", body=body, version="2")
    except requests.HTTPError as e:
        code = getattr(e.response, "status_code", None)
        if code is None or code >= 500:
            return _uncertain(e)            # IG may have accepted it before the gateway failed
        text = (getattr(e.response, "text", "") or "")[:160] or "(IG sent no text)"
        log.error(f"IG API error placing working order: {code} — {text}")   # a 4xx is IG's own answer: not placed
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction, f"[working order] IG API error {code}: {text}", signal_summary,
                               email=True, recipients=recipients, order=order, user_id=user_id)
        except Exception as e3:
            log.warning(f"Working order {ticker}: alert was NOT sent: {type(e3).__name__}: {e3}")
        return None
    except Exception as e:
        return _uncertain(e)

    deal_ref = resp.get("dealReference")
    if not deal_ref:
        return _uncertain(RuntimeError(f"IG returned no deal reference: {resp}"))
    try:
        time.sleep(1)
        confirm = session.get(f"/confirms/{deal_ref}", version="1")
    except Exception as e:
        return _uncertain(e)
    status  = confirm.get("dealStatus")
    deal_id = confirm.get("dealId")

    if status != "ACCEPTED":
        reason_code = confirm.get("reason", "UNKNOWN")
        log.error(f"Working order rejected: {status} — {reason_code}")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction,
                               f"[working order] IG rejected the pending order: {reason_code}",
                               signal_summary, email=True, recipients=recipients, order=order, user_id=user_id)
        except Exception as e3:
            log.warning(f"Working order {ticker}: alert was NOT sent: {type(e3).__name__}: {e3}")
        return None

    log.info("Working order confirmed by IG")                              # no trade details: public log (P-78)
    try:
        cause = _log_working_order_to_db(deal_ref, deal_id, user_id, ticker, epic, direction,
                                         size, entry_level, stop_level, limit_level, otype,
                                         hvf_type, good_till, False, session_name, signal_summary,
                                         lwr_owner_login=lwr_owner_login, lwr_account_fingerprint=lwr_account_fingerprint)
    except Exception as e:
        cause = f"{type(e).__name__}: {e}"
    if cause:
        # IG holds the order; only OUR record failed. Say so, and never write the row twice.
        log.error(f"Working order {ticker}: IG holds deal {deal_id} but the record was NOT written -- {cause}")
        try:
            from notify import alert_missed_trade
            alert_missed_trade(ticker, direction,
                               f"[working order] LIVE AT IG (deal {deal_id}) -- IG accepted it but our record was NOT "
                               f"written ({cause}); NOT retried", signal_summary, email=True,
                               recipients=recipients, order=order, user_id=user_id)
        except Exception as e3:
            log.warning(f"Working order {ticker}: alert was NOT sent: {type(e3).__name__}: {e3}")

    return {"deal_id": deal_id, "deal_ref": deal_ref, "level": entry_level,
            "stop_level": stop_level, "limit_level": limit_level, "otype": otype,
            "good_till": body["goodTillDate"], "working_order": True, "updated": False,
            "current_price": current}


def update_working_order(deal_id: str, ticker: str, direction: str,
                         entry_level: float, stop_level: float, limit_level: float,
                         existing: dict, session_name: str, user_id: str,
                         paper_trade: bool = False, recipients: list = None) -> Optional[dict]:
    """
    Amend an existing pending order to fresh HVF levels (PUT /workingorders/otc v2).
    Keeps the original good-till date. Returns a result dict on success, None on failure.
    """
    # Paper rows: update the DB record only.
    if paper_trade or str(deal_id).startswith("PAPER-"):
        try:
            db = get_db()
            try:
                db.run("""update working_orders set entry_level=:e, stop_level=:s,
                          limit_level=:l, updated_at=now() where deal_id=:d""",
                       e=entry_level, s=stop_level, l=limit_level, d=deal_id)
            finally:
                db.close()
        except Exception as ex:
            log.error(f"Paper working-order update failed for {deal_id}: {ex}")
        return {"deal_id": deal_id, "level": entry_level, "stop_level": stop_level,
                "limit_level": limit_level, "otype": existing.get("otype", "STOP"),
                "working_order": True, "updated": True}

    try:
        # Re-derive order type against the live price (entry may have crossed it).
        epic = get_epic(ticker)
        if not epic:
            _refuse_working_order_no_epic(
                ticker, direction, "amend", recipients=recipients, user_id=user_id,
                order={"ticker": ticker, "epic": None, "direction": direction, "otype": existing.get("otype", "STOP"),
                       "size": existing.get("size"), "entry": entry_level, "stop": stop_level, "limit": limit_level,
                       "good_till": existing.get("good_till")})
            return None
        snap = get_snapshot(epic)
        bid, offer = float(snap.get("bid", 0) or 0), float(snap.get("offer", 0) or 0)
        decimals   = int(snap.get("decimalPlacesFactor", 2) or 2)
        current    = offer if direction == "BUY" else bid
        # Same unit alignment as placement (FX Yahoo→IG points) — no-op when aligned.
        scale = detect_ig_scale(current, entry_level) if current else 1.0
        if scale != 1.0:
            log.warning(f"{ticker}: amend levels scaled ×{scale:g} into IG units")
            entry_level *= scale
            stop_level  *= scale
            limit_level *= scale
        entry_level = _round_level(entry_level, decimals)
        stop_level  = _round_level(stop_level,  decimals)
        limit_level = _round_level(limit_level, decimals)
        if direction == "BUY":
            otype = "STOP" if (not current) or entry_level >= current else "LIMIT"
        else:
            otype = "STOP" if (not current) or entry_level <= current else "LIMIT"

        good_till = existing.get("good_till")
        body = {
            "level":          str(entry_level),
            "type":           otype,
            "timeInForce":    "GOOD_TILL_DATE" if good_till else "GOOD_TILL_CANCELLED",
            "guaranteedStop": False,
            "stopLevel":      str(stop_level),
            "limitLevel":     str(limit_level),
        }
        if good_till:
            body["goodTillDate"] = _good_till_str(good_till)

        resp = session.put(f"/workingorders/otc/{deal_id}", body, version="2")
        resp.raise_for_status()
        deal_ref = resp.json().get("dealReference")
        time.sleep(1)
        confirm = session.get(f"/confirms/{deal_ref}", version="1")
        if confirm.get("dealStatus") != "ACCEPTED":
            log.error(f"Working-order amend rejected for {ticker}: {confirm.get('reason')}")
            return None

        new_deal_id = confirm.get("dealId") or deal_id
        try:
            db = get_db()
            try:
                db.run("""update working_orders set entry_level=:e, stop_level=:s,
                          limit_level=:l, otype=:o, deal_id=:nd, updated_at=now()
                          where deal_id=:d""",
                       e=entry_level, s=stop_level, l=limit_level, o=otype,
                       nd=new_deal_id, d=deal_id)
            finally:
                db.close()
        except Exception as ex:
            log.error(f"Working-order DB update failed for {deal_id}: {ex}")

        log.info(f"Working order amended: {ticker} {direction} entry "
                 f"{existing['entry_level']}→{entry_level} stop {existing['stop_level']}→{stop_level} "
                 f"target {existing['limit_level']}→{limit_level}")
        try:
            from notify import working_order_updated
            working_order_updated(ticker, direction,
                                  existing["entry_level"], entry_level,
                                  existing["stop_level"], stop_level,
                                  existing["limit_level"], limit_level, session_name,
                                  deal_ref=new_deal_id)
        except Exception as e:
            log.warning(f"Could not send working-order-updated notification: {e}")

        return {"deal_id": new_deal_id, "level": entry_level, "stop_level": stop_level,
                "limit_level": limit_level, "otype": otype,
                "working_order": True, "updated": True}

    except requests.HTTPError as e:
        log.error(f"IG API error amending working order {deal_id}: "
                  f"{e.response.status_code} — {e.response.text}")
        return None
    except Exception as e:
        log.error(f"Working-order amend failed for {deal_id}: {e}")
        return None


def delete_working_order(deal_id: str, reason: str = "") -> bool:
    """
    Cancel a pending working order (DELETE /workingorders/otc/{dealId} v2).
    Marks the DB row CANCELLED. Returns True on success.
    """
    if str(deal_id).startswith("PAPER-"):
        _set_working_order_status(deal_id, "CANCELLED", notes=reason or "paper cancel")
        return True
    try:
        resp     = session.delete(f"/workingorders/otc/{deal_id}", body={}, version="2")
        deal_ref = resp.get("dealReference")
        if deal_ref:
            time.sleep(1)
            confirm = session.get(f"/confirms/{deal_ref}", version="1")
            if confirm.get("dealStatus") != "ACCEPTED":
                log.error(f"Working-order delete rejected for {deal_id}: {confirm.get('reason')}")
                return False
        _set_working_order_status(deal_id, "CANCELLED", notes=reason or "deleted via API")
        log.info(f"Working order deleted: {deal_id}" + (f" ({reason})" if reason else ""))
        return True
    except requests.HTTPError as e:
        log.error(f"IG API error deleting working order {deal_id}: "
                  f"{e.response.status_code} — {e.response.text}")
        return False


def _promote_watching_order(row) -> bool:
    """
    Place a live IG order for a WATCHING row that has entered the proximity band.
    Updates the row in-place (deal_id, deal_ref, status → PENDING).
    Returns True on success, False on failure (row stays WATCHING for next cycle).
    """
    # *_extra ABSORBS ANY TRAILING COLUMNS. reconcile_working_orders selects 18 and this unpacked 16, so
    # every promotion raised ValueError: too many values to unpack (expected 16, got 18) -- proven by
    # execution against a real row, 2026-09-11. It was invisible because the call sits inside a bare
    # `except Exception` that logs "WATCHING check failed" and leaves the row watching, so the only thing
    # standing between this code and a live order placement was a bug. lwr_owner_login and
    # lwr_account_fingerprint were added to that SELECT and this was not updated; naming them here would
    # simply break again on the next column, so trailing fields are absorbed instead.
    (deal_id, deal_ref, user_id, ticker, epic, direction, size, entry,
     stop, limit, otype, sess, sig_sum, good_till, hvf_type, paper, *_extra) = row

    # A row with no deal_id CANNOT be promoted: the update below keys on it, so the order would be placed
    # at IG and the row would not be updated -- leaving it WATCHING to be promoted again next cycle, i.e.
    # duplicate live orders. Measured 2026-09-11: ^AXJO was a WATCHING row carrying NULL. Refused here,
    # BEFORE any broker call.
    if not deal_id:
        log.error(f"{ticker}: WATCHING row has no deal_id; refusing to promote (it could not be updated "
                  f"afterwards, which would risk a duplicate order)")
        return False

    # The same gate as every other order (P-137). working_orders has no market column, so _order_gate takes the market
    # from the report UNIVERSE. The row stays WATCHING; nothing is cancelled. A switched-off market is only logged (P-142).
    holder = {"user_id": user_id, "uid_may_be_login": True}
    why = _order_gate(ticker, sess, bull=(direction == "BUY"))
    if why:
        _refuse_on_gate(ticker, direction, why, str(sig_sum or ""), _profile_recipients(holder),
                        {"ticker": ticker, "epic": None, "direction": direction, "otype": otype, "size": size,
                         "entry": entry, "stop": stop, "limit": limit, "good_till": good_till, "setup": "WATCHING"},
                        user_id=user_id)
        return False

    # This path places from the epic STORED on the row, without get_epic, so it asks the same hold check. Fails closed.
    try:
        why = _epic_row(ticker)[1]
    except Exception as e:
        log.error(f"{ticker}: the order hold could not be read: {type(e).__name__}: {e}")
        why = f"the order hold could not be read ({type(e).__name__}; the log has the full error)"
    if why:
        log.error(f"{ticker}: WATCHING row not promoted -- {why}")
        try:
            from notify import alert_missed_trade
            # No epic in the email: the stored one is what the hold distrusts, or could not be checked.
            alert_missed_trade(ticker, direction, f"[watching order] {why}", str(sig_sum or ""),
                               recipients=_profile_recipients(holder), email=True, user_id=user_id,
                               order={"ticker": ticker, "epic": None, "direction": direction, "otype": otype,
                                      "size": size, "entry": entry, "stop": stop, "limit": limit,
                                      "good_till": good_till, "setup": "WATCHING"})
        except Exception as e:
            log.error(f"{ticker}: could not send the missed-order alert: {type(e).__name__}: {e}")
        return False

    if paper:
        _set_working_order_status(deal_id, "PENDING",
                                  notes="WATCHING promoted to PENDING (paper)")
        return True

    try:
        mkt      = session.get(f"/markets/{epic}", version="3")
        snap     = mkt.get("snapshot", {})
        bid      = float(snap.get("bid", 0) or 0)
        offer    = float(snap.get("offer", 0) or 0)
        decimals = int(snap.get("decimalPlacesFactor", 2) or 2)
        current  = offer if direction == "BUY" else bid
        if not current:
            current = (bid + offer) / 2 if (bid or offer) else float(entry)
    except Exception as e:
        log.warning(f"{ticker}: market snapshot failed in WATCHING promote: {e}")
        return False

    real_otype = "STOP" if (direction == "BUY" and float(entry) >= current) \
                 or (direction == "SELL" and float(entry) <= current) else "LIMIT"
    good_till_dt = good_till or datetime.now(timezone.utc) + timedelta(days=3)

    body = {
        "epic":           epic,
        "direction":      direction,
        "size":           str(float(size)),
        "level":          str(_round_level(float(entry), decimals)),
        "type":           real_otype,
        "timeInForce":    "GOOD_TILL_DATE",
        "goodTillDate":   _good_till_str(good_till_dt),
        "guaranteedStop": False,
        "stopLevel":      str(_round_level(float(stop),  decimals)),
        "limitLevel":     str(_round_level(float(limit), decimals)),
        "currencyCode":   "GBP",
        "expiry":         "DFB",
        "forceOpen":      True,
    }
    # P-396: the WATCHING row sent nothing yet; sending it is a new order. Refused, it stays WATCHING.
    why = _daily_cap_refusal(ticker, user_id)
    if why:
        _refuse_on_gate(ticker, direction, why, str(sig_sum or ""), _profile_recipients(holder),
                        {"ticker": ticker, "epic": epic, "direction": direction, "otype": real_otype, "size": size,
                         "entry": body["level"], "stop": body["stopLevel"], "limit": body["limitLevel"],
                         "good_till": body["goodTillDate"], "setup": "WATCHING"}, user_id=user_id, daily_cap=True)
        return False
    try:
        resp     = session.post("/workingorders/otc", body=body, version="2")
        new_ref  = resp.get("dealReference")
        if not new_ref:
            log.error(f"{ticker}: WATCHING promote — no deal reference returned: {resp}")
            return False
        time.sleep(1)
        confirm  = session.get(f"/confirms/{new_ref}", version="1")
        status_  = confirm.get("dealStatus")
        new_id   = confirm.get("dealId")
        if status_ != "ACCEPTED":
            log.error(f"{ticker}: WATCHING promote rejected: {confirm.get('reason')}")
            return False

        # Update the existing WATCHING row to PENDING with the real IG IDs
        db = get_db()
        try:
            db.run(
                """update working_orders
                   set deal_id = :v_new_id, deal_ref = :v_new_ref,
                       status = 'PENDING', otype = :v_otype, updated_at = now(), placed_at = now(),
                       notes = coalesce(notes || ' | ', '') || 'queued ' || coalesce(cast(placed_at as text), 'unknown')
                   where deal_id = :v_old_id""",
                v_new_id=new_id, v_new_ref=new_ref, v_otype=real_otype, v_old_id=deal_id
            )
        finally:
            db.close()

        log.info(f"{ticker}: WATCHING → PENDING — order placed {new_id} @ {entry}")
        try:
            from notify import working_order_watching_promoted
            working_order_watching_promoted(ticker, direction, float(entry), float(stop),
                                            float(limit), new_id, sess or "MONITOR")
        except Exception as ne:
            log.warning(f"Promote notification failed for {ticker}: {ne}")
        return True

    except Exception as e:
        log.error(f"{ticker}: WATCHING promote failed: {e}")
        return False


def reconcile_working_orders() -> dict:
    """
    Sync PENDING working orders against IG. Called by the session monitors.

    For each PENDING row:
      still in IG /workingorders → leave as is
      gone + matching NEW position in /positions → FILLED: insert into the
          positions table (monitor then manages closure normally), announce via
          notify.trade_opened + trade email
      gone + no matching position → left PENDING for reconcile_fills (it reads IG's history),

    Returns {"pending": n, "filled": [...], "cancelled": [...], "expired": [...]}.
    Never raises — monitors must not crash on a reconcile failure.
    """
    summary = {"pending": 0, "watching": 0, "filled": [], "cancelled": [], "expired": [],
               "promoted": []}
    try:
        db = get_db()
        try:
            rows = db.run(
                # SCOPED TO THE OWNER (2026-09-12). This reconciles against the module-global IG
                # session -- the owner's account -- and can mark a row CANCELLED or EXPIRED. Unscoped
                # it judged every user's rows against one account's book, so another user's live order
                # read as "gone from IG" purely because we asked the wrong broker. That exact mistake
                # was made by run_working_order_sweep on 2026-09-11. See account_scope.
                """select deal_id, deal_ref, user_id, ticker, epic, direction, size,
                          entry_level, stop_level, limit_level, otype, session,
                          signal_summary, good_till, hvf_type, paper_trade,
                          lwr_owner_login, lwr_account_fingerprint
                   from   working_orders where status in ('PENDING','WATCHING')
                     and  user_id = any(:ids)""",
                ids=_account_scope.row_identities())
        finally:
            db.close()
        if not rows:
            return summary

        now_utc = datetime.now(timezone.utc)

        # Separate WATCHING from PENDING. Query includes both statuses.
        watching_rows = []
        pending_rows  = []
        prox_by_deal  = {}   # deal_id -> per-user placement band this row was queued under (P-75)
        for r in rows:
            # Need status — fetch it (column not in original select; use deal_id prefix heuristic).
            # Also pull proximity_pct (P-75) so a WATCHING row promotes at the SAME band its acting user set.
            deal_id_val = str(r[0])
            db2 = get_db()
            try:
                st_rows = db2.run("select status, proximity_pct from working_orders where deal_id=:d",
                                  d=deal_id_val)
                row_status = st_rows[0][0] if st_rows else "PENDING"
                if st_rows and st_rows[0][1] is not None:
                    prox_by_deal[deal_id_val] = float(st_rows[0][1])
            except Exception:
                row_status = "PENDING"
            finally:
                db2.close()
            if row_status == "WATCHING":
                watching_rows.append(r)
            else:
                pending_rows.append(r)

        # ── Pass 0: WATCHING → PENDING upgrade ────────────────────────────────────────────────────────────────────────
        # For each WATCHING row, check if price has entered the proximity band.
        for r in watching_rows:
            deal_id, _, _, ticker, epic, direction, size, entry, stop, limit, _, sess, _, good_till, _, paper, _, _ = r
            if good_till and good_till < now_utc:
                _set_working_order_status(deal_id, "EXPIRED",
                                          notes="watching order expired without reaching entry range")
                summary["expired"].append(ticker)
                log.info(f"WATCHING order expired (never reached range): {ticker} @ {entry}")
                continue
            try:
                snap    = session.get(f"/markets/{epic}", version="3").get("snapshot", {})
                bid     = float(snap.get("bid", 0) or 0)
                offer   = float(snap.get("offer", 0) or 0)
                current = offer if direction == "BUY" else bid
                if not current:
                    current = (bid + offer) / 2 if (bid or offer) else 0
                if not current:
                    summary["watching"] += 1
                    continue
                dist_pct = abs(float(entry) - current) / current * 100.0
                row_prox = prox_by_deal.get(str(deal_id), WO_PROXIMITY_PCT)   # per-user band (P-75)
                if dist_pct <= row_prox:
                    ok = _promote_watching_order(r)
                    if ok:
                        summary["promoted"].append(ticker)
                    else:
                        summary["watching"] += 1
                else:
                    summary["watching"] += 1
                    log.debug(f"{ticker}: still WATCHING — {dist_pct:.2f}% from entry {entry}")
            except Exception as we:
                log.warning(f"WATCHING check failed for {ticker}: {we}")
                summary["watching"] += 1

        # Paper rows can't be reconciled against IG — just expire stale ones.
        live_rows = []
        for r in pending_rows:
            if str(r[0]).startswith("PAPER-"):
                good_till = r[13]
                if good_till and good_till < now_utc:
                    _set_working_order_status(r[0], "EXPIRED", notes="paper order expired")
                    summary["expired"].append(r[3])
                else:
                    summary["pending"] += 1
                continue
            live_rows.append(r)
        if not live_rows:
            return summary

        ig_pending = set()
        for wo in get_working_orders():
            wod = wo.get("workingOrderData", {}) or {}
            if wod.get("dealId"):
                ig_pending.add(wod["dealId"])

        ig_positions = get_open_positions()
        db = get_db()
        try:
            tracked = {r[0] for r in db.run("select deal_id from positions")}
        finally:
            db.close()

        for (deal_id, deal_ref, user_id, ticker, epic, direction, size, entry,
             stop, limit, otype, sess, sig_sum, good_till, hvf_type, paper, lwr_owner, lwr_account) in live_rows:

            if deal_id in ig_pending:
                # Still in IG — check if price has moved outside the cancel band.
                # If so, delete the order and alert: no point committing margin to
                # a setup the market has moved away from.
                try:
                    snap_r  = session.get(f"/markets/{epic}", version="3").get("snapshot", {})
                    bid_r   = float(snap_r.get("bid", 0) or 0)
                    offer_r = float(snap_r.get("offer", 0) or 0)
                    cur_r   = offer_r if direction == "BUY" else bid_r
                    if not cur_r:
                        cur_r = (bid_r + offer_r) / 2 if (bid_r or offer_r) else 0
                    if cur_r:
                        dist_r = abs(float(entry) - cur_r) / cur_r * 100.0
                        if dist_r > WO_CANCEL_BAND_PCT:
                            cancel_reason = (
                                f"price moved {dist_r:.1f}% from entry {entry} "
                                f"(threshold {WO_CANCEL_BAND_PCT}%)"
                            )
                            log.info(f"{ticker}: cancelling PENDING order — {cancel_reason}")
                            delete_working_order(deal_id, reason=cancel_reason)
                            try:
                                from notify import working_order_cancelled_proximity
                                working_order_cancelled_proximity(
                                    ticker, direction, float(entry), cur_r,
                                    dist_r, WO_CANCEL_BAND_PCT, deal_id)
                            except Exception as ne:
                                log.warning(f"Cancel-proximity notification failed for {ticker}: {ne}")
                            summary["cancelled"].append(ticker)
                            continue
                except Exception as ce:
                    log.debug(f"Out-of-band check failed for {ticker}: {ce}")

                summary["pending"] += 1
                continue

            # Gone from /workingorders — find the position it became, if any.
            match = None
            for p in ig_positions:
                pos  = p.get("position", {}) or {}
                pmkt = p.get("market", {}) or {}
                if pmkt.get("epic") != epic or pos.get("direction") != direction:
                    continue
                if pos.get("dealId") in tracked:
                    continue   # already a tracked position (opened by open_trade)
                p_size = float(pos.get("size") or pos.get("dealSize") or 0)
                if abs(p_size - float(size)) <= max(0.011, float(size) * 0.05):
                    match = p
                    break

            if match:
                pos        = match["position"]
                fill_deal  = pos.get("dealId")
                fill_level = float(pos.get("level") or pos.get("openLevel") or entry or 0)
                stop_lvl   = float(pos.get("stopLevel")  or stop  or 0)
                limit_lvl  = float(pos.get("limitLevel") or limit or 0)
                log.info(f"Working order FILLED: {ticker} {direction} {size} @ {fill_level} "
                         f"(order {deal_id} → position {fill_deal})")
                _log_position_to_db(user_id, epic, ticker, direction, float(size),
                                    fill_level, stop_lvl, limit_lvl, fill_deal,
                                    False, sess, sig_sum, lwr_owner, lwr_account)
                _set_working_order_status(deal_id, "FILLED", fill_deal_id=fill_deal)
                tracked.add(fill_deal)
                summary["filled"].append(ticker)
                try:
                    from notify import trade_opened
                    trade_opened(ticker, direction, float(size), fill_level, stop_lvl,
                                 limit_lvl, sess or "WORKING_ORDER",
                                 f"HVF pending order filled — {sig_sum}")
                except Exception as e:
                    log.warning(f"Fill notification failed for {ticker}: {e}")
                try:
                    from trade_email import send_trade_email
                    send_trade_email(
                        ticker, direction,
                        {"hvf_type": hvf_type, "hvf_signal": "TRIGGERED",
                         "primaries_fired": [f"HVF pending order filled at {fill_level}"],
                         "confirmations_fired": [sig_sum] if sig_sum else []},
                        {"level": fill_level, "stop_level": stop_lvl, "limit_level": limit_lvl,
                         "deal_id": fill_deal},
                        size=size, session_name=sess or "WORKING_ORDER",
                        event="Working order FILLED — trade opened")
                except Exception as e:
                    log.warning(f"Fill email failed for {ticker}: {e}")
            else:
                # Gone from IG with no open position is NOT dead: a fill that already closed looks the same (P-66).
                # reconcile_fills reads IG's history and decides; this leaves the row PENDING.
                summary["pending"] += 1
                log.info(f"{ticker}: order {deal_id} is gone from IG with no open position — left PENDING for "
                         f"reconcile_fills to settle from IG's history")

    except Exception as e:
        log.error(f"reconcile_working_orders failed: {e}")
    return summary


SIZING_ALERT_BELOW = 0.25    # alert when the risk used is under this share of balance x risk_per_trade (11-09 case: 14.5%)


def sizing_sanity_check(ticker: str, sized: dict, profile: dict) -> bool:
    """P-04 check 2 (owner 2026-11-11): email IG's available funds, the total balance and the risk this order is
    sized on when that risk is under SIZING_ALERT_BELOW of balance x the profile's risk_per_trade.
    The log says only that the check ran (P-129: the Actions log is public); the figures go in the email.
    Measured trigger: 2026-11-09 risk 1.57 against a 2.00% setting, i.e. sized on about GBP 78 available.
    Returns True when an alert was raised. Never raises."""
    try:
        bal, avail, risk = sized.get("balance"), sized.get("available"), sized.get("risk_amount")
        rpt = float((profile or {}).get("risk_per_trade", 0.02))
        if not (bal and risk is not None and rpt > 0):
            return False
        expected = float(bal) * rpt
        log.info("sizing checked")
        if risk >= SIZING_ALERT_BELOW * expected:
            return False
        from notify import alert_system_error
        alert_system_error("WEB_BRIDGE", "Order sizing", "order risk is under a quarter the risk_per_trade setting",
                           f"{ticker}: risk is {risk / expected:.0%} of the setting; the order is sized on risk {risk:.2f}; the profile's risk_per_trade "
                           f"{rpt:.2%} of the balance {bal} is {expected:.2f}. IG available funds: {avail}.\n"
                           "Risk is taken from available funds (margin left after open positions and working "
                           "orders), so it shrinks as the account fills.")
        return True
    except Exception as e:
        log.warning(f"sizing sanity check failed for {ticker}: {e}")
        return False


def size_working_order(ticker: str, direction: str, entry, stop, target, profile: dict,
                       stress_mult: float = 1.0) -> dict:
    """The size an HVF working order for `ticker` would be placed at, and the levels in IG's units:
    {"size", "epic", "entry", "stop", "target", "ig_units", "ig_scale"} (+ "no_distance" when entry == stop; ig_scale
    is the factor applied to the scanner's levels, None when IG's price was not read; ig_units: see _price_units). size 0.0 when it cannot be
    sized; LAST_SIZE_SKIP[epic] then says why (describe_size_skip). Reads IG (the epic, a price, the balance)
    and places nothing. THE ONE sizing path: place_hvf_order_from_sig places at this size, and "Create an
    order" shows it before you confirm (owner 2026-10-21: "volume (size) of order is still not available")."""
    entry, stop, target = float(entry), float(stop), float(target)

    size = 0.0
    epic = None   # defined before the try so the size<=0 reason lookup is NameError-safe
    units = {"ig_scale": None, "ig_units": False}
    LAST_SIZE_ERROR.pop(ticker, None)
    bal, risk_amount = None, None   # reported back for the sizing sanity check (P-04 check 2)
    try:
        try:
            epic = get_epic(ticker)
        except Exception as e:
            LAST_SIZE_ERROR[ticker] = f"IG epic lookup raised {type(e).__name__}: {e}" + (
                " -- the order hold could not be read, so this ticker may be on hold"    # notify: HOLD_UNREAD
                if getattr(e, "hold_unread", False) else "")
            raise
        if not epic:
            raise ValueError("no IG epic")
        # An earlier refusal for this market in this thread must not describe this one.
        LAST_SIZE_SKIP.pop(epic, None)
        # Align signal units → IG units BEFORE sizing: FX HVF levels come from
        # Yahoo (EURUSD 1.1539) while IG quotes points (11538.6). Sizing from the
        # unscaled distance would compute risk in the wrong units entirely.
        snap    = get_snapshot(epic)
        bid     = float(snap.get("bid", 0) or 0)
        offer   = float(snap.get("offer", 0) or 0)
        current = offer if direction == "BUY" else bid
        scale   = detect_ig_scale(current, entry) if current else 1.0
        if scale != 1.0:
            log.warning(f"{ticker}: HVF levels scaled ×{scale:g} into IG units for sizing/orders")
            entry, stop, target = entry * scale, stop * scale, target * scale
        units = _price_units(current, entry, scale)

        stop_distance = abs(entry - stop)
        if stop_distance <= 0:
            return {"size": 0.0, "epic": epic, "entry": entry, "stop": stop, "target": target,
                    "no_distance": True}

        bal         = get_account_balance()
        available   = bal["available"]
        risk_amount = available * float(profile.get("risk_per_trade", 0.02)) * stress_mult
        size, adj_stop_distance = calculate_position_size(
            epic, stop_distance, risk_amount, available_funds=available)
        # IG minimum stop distance may widen the stop — keep it anchored to ENTRY.
        # Guard: never accept a widening that dwarfs the entry price (that means
        # a unit mismatch slipped through, not a real minimum-distance rule).
        if adj_stop_distance > stop_distance and (adj_stop_distance / max(entry, 1e-9)) < 0.5:
            stop = entry - adj_stop_distance if direction == "BUY" else entry + adj_stop_distance
            log.info(f"{ticker}: working-order stop widened to IG minimum "
                     f"(distance {adj_stop_distance}) → stop level {stop}")
    except Exception as e:
        log.warning(f"Working-order size calc failed for {hide(ticker)}: {hide_in(e, ticker)}")
        if epic and not LAST_SIZE_ERROR.get(ticker) and not LAST_SIZE_SKIP.get(epic):
            LAST_SIZE_ERROR[ticker] = f"{type(e).__name__}: {e}"   # e.g. IG price/balance read failed after the epic resolved
    return {"size": size, "epic": epic, "entry": entry, "stop": stop, "target": target, **units,
            "balance": (bal or {}).get("balance"), "available": (bal or {}).get("available"),
            "risk_amount": risk_amount,
            "min_size": LAST_MIN_SIZE.get(epic),
            "reason": describe_size_skip(ticker, epic) if size <= 0 else None}


def place_hvf_order_from_sig(sig: dict, profile: dict, session_name: str,
                             stress_mult: float = 1.0, size_override=None, watch=None) -> Optional[dict]:
    """
    Route a scanned HVF signal to a pending working order (the entry/stop/target
    come from the pattern itself). Sizes from |entry − stop| — the actual risk
    of the pending order — using the same margin-aware sizing as market trades.
    Sends the working-order Slack notification + investment-case email on success.

    Returns the place/update result dict, or None when skipped/blocked.
    """
    ticker    = sig["ticker"]
    direction = sig.get("direction")
    entry     = sig.get("hvf_h3_level")     # entry level for BOTH directions (bearish = L3)
    stop      = sig.get("hvf_stop_level")
    target    = sig.get("hvf_target")
    if not all((ticker, direction, entry, stop, target)):
        return None

    # Per-source execution toggle + trade filters (user 2026-07-03, Config tab): a source switched
    # off, or a direction/market/location outside the configured lists, places NO orders. The market gate
    # FAILS CLOSED (owner 2026-12-11, P-118): an unreadable deny-list or a raising gate refuses the order.
    _why = _order_gate(ticker, session_name, bull=(sig.get("hvf_type") == "BULLISH"), market=sig.get("index"),
                       location=sig.get("location"))
    if _why:
        _refuse_on_gate(ticker, direction, _why, str(sig.get("primaries_fired") or ""), _profile_recipients(profile),
                        {"ticker": ticker, "epic": None, "direction": direction, "otype": "STOP/LIMIT", "size": None,
                         "entry": entry, "stop": stop, "limit": None, "target": target},
                        email=(session_name != "WEB_MANUAL"), user_id=profile.get("user_id"))
        return None

    # Quality floor (user 2026-06-29): only route a setup to a LIVE IG working order when its pattern
    # Quality is over WO_MIN_QUALITY (50). Below that it stays report-only — never becomes an order.
    _q = sig.get("hvf_quality")
    if _q is None:
        _q = sig.get("pattern_quality")
    try:
        from config_store import cfg_num
        _minq = float(cfg_num("bridge_min_quality", WO_MIN_QUALITY))
    except Exception:
        _minq = WO_MIN_QUALITY
    if not isinstance(_q, (int, float)) or _q <= _minq:
        _why = f"{ticker}: HVF quality {_q} not > {_minq} — no working order (below quality floor)."
        LAST_ORDER_SKIP[ticker] = _why
        log.info(f"{hide(ticker)}: below the quality floor — no working order" if in_actions() else _why)
        return None

    # Personal trading-limit floors (user 2026-08-11): until today this automated path only enforced the
    # SHARED admin quality floor above — a login's own "My trading limits" (R:R, Quality, VWAP, ATR-
    # expanding, RVOL, VolumeScore, instrument value, set in Configuration) only gated that same person's
    # OWN manual actions (/api/preorder-pin, /api/place-order in hvf_web/server.py), never this shared
    # engine. Verified by reading every caller before changing anything. profile["name"] is the account
    # owner this run is trading as (OWNER for the bridge/session jobs; the acting user for a manual place).
    # Fill every decision metric at this final chokepoint from Supabase. This covers both snapshot-bridge
    # and session signals and prevents an older/lightweight caller from silently bypassing a personal floor.
    try:
        import trading_limits
        import order_metrics
        # Two different sig shapes reach this function: hvf_web/build_snapshot.py's (order_bridge.py,
        # manual place-order) uses boolean above_vwap/atr_expanding; signals.scan_instrument's (the
        # session monitors/opens in run_session.py & intraday_signals.py) uses vwap_position
        # ("ABOVE"/"BELOW") and pa_atr_expanding instead. Check both so every automated caller is covered,
        # not just the ones that happen to use the web snapshot's field names.
        _above_vwap = sig.get("above_vwap")
        if _above_vwap is None and sig.get("vwap_position") in ("ABOVE", "BELOW"):
            _above_vwap = (sig.get("vwap_position") == "ABOVE")
        _atr_expanding = sig.get("atr_expanding")
        if _atr_expanding is None:
            _atr_expanding = sig.get("pa_atr_expanding")
        _metrics = order_metrics.live_order_metrics(
            ticker, bull=(sig.get("hvf_type") == "BULLISH"), quality=_q)
        if _above_vwap is None:
            _above_vwap = _metrics.get("above_vwap")
        if _atr_expanding is None:
            _atr_expanding = _metrics.get("atr_expanding")
        for _field in ("rvol", "volume_score", "mcap", "sector", "metric_date"):
            if sig.get(_field) is None:
                sig[_field] = _metrics.get(_field)
        # The WEB LOGIN, not the engine profile name. get_user_profile() returns "Owner"; the saved
        # limits live against web logins and the owner's is "Alex". Passing the former meant every
        # automated order was gated on the code baseline instead of the account's own criteria.
        _login = trading_limits.login_for_profile(profile)
        _reason = trading_limits.check_limits(
            _login, ticker, quality=_q, rr=sig.get("hvf_risk_reward"),
            volume_score=sig.get("volume_score"), rvol=sig.get("rvol"),
            above_vwap=_above_vwap, atr_expanding=_atr_expanding, mcap=sig.get("mcap"),
            require_data=True)
        # RECORD THE DECISION EITHER WAY (2026-09-04). This branch used to log only when it BLOCKED, so an
        # order that passed left no trace of what it passed on. On 2026-09-04 five orders were placed at
        # 18:00 and the account owner asked why; the answer was unrecoverable -- not hidden, never written
        # down. The gate demonstrably ran (it blocked G24.DE on VolumeScore at 20:04) but kept nothing.
        #
        # A gate that is silent on success cannot be audited, and "it must have passed the filters" is not
        # evidence. Both outcomes are now logged with the VALUES and the FLOORS they were tested against,
        # so the question "why was this ordered" is always answerable from the run log.
        _lim = trading_limits.user_limits(_login) or {}
        # If a money path ends up on the bare code baseline, say so at ERROR. That is what happened
        # silently until 2026-09-04, and "it must have passed the filters" is not evidence.
        if _lim == trading_limits.limit_defaults():
            # P-178: the login and profile names are personal; an Actions log is public. The cause is the same line.
            log.error("%s: no personal trading limits found for login %s (engine profile %s) -- "
                      "gating on CODE DEFAULTS, not the account's saved criteria",
                      hide(ticker), "<login>" if in_actions() else repr(_login),
                      "<profile>" if in_actions() else repr((profile or {}).get("name")))
        _evidence = (f"rvol={sig.get('rvol')}/{_lim.get('min_rvol')} "
                     f"vs={sig.get('volume_score')}/{_lim.get('min_volume_score')} "
                     f"rr={sig.get('hvf_risk_reward')}/{_lim.get('min_risk_reward')} "
                     f"q={_q}/{_lim.get('min_quality')} "
                     f"mcap={sig.get('mcap')}/{_lim.get('min_instrument_value')} "
                     f"above_vwap={_above_vwap}/req={bool(_lim.get('require_above_vwap'))} "
                     f"atr={_atr_expanding}/req={bool(_lim.get('require_atr_expanding'))}")
        # PUBLIC LOG (P-178): in a GitHub Actions run the repository's logs are public, so the line names no
        # instrument and no limit or signal value; a hand run keeps the full evidence. The refusal, WITH the values it
        # was tested against ("reason [evidence]"), is kept privately in LAST_ORDER_SKIP: the order page (WEB_MANUAL
        # only) and the bridge's unaccounted-trigger email read it. The bridge email is the only place the values of
        # a refused bridge order survive an Actions run, so they are stored there, not left only in the log.
        if _reason:
            LAST_ORDER_SKIP[ticker] = f"{_reason} [{_evidence}]"
            _detail = (": a personal limit refused it; the values are in the unordered-trigger email (bridge) or on the "
                       "order page (manual order), not in this log"
                       if in_actions() else f" — {_reason}. [{_evidence}]")
            log.info(f"{hide(ticker)}: blocked by personal trading limits{_detail}")
            return None
        log.info(f"{hide(ticker)}: PASSED personal trading limits" + ("" if in_actions() else f" [{_evidence}]"))
    except Exception as e:
        # This is the last checkpoint before the IG-facing path. An unavailable metric source cannot be
        # treated as evidence that every configured personal floor passed.
        log.warning(f"{hide(ticker)}: personal trading-limit evidence unavailable — no order: {hide_in(e, ticker)}")
        return None

    # Tight-stop skip (backlog #9b): a funnel whose stop is closer than
    # TIGHT_STOP_MIN_PCT of price is structurally untradeable at IG intraday — spread
    # + tick noise stop it out for pennies (SNDK 0.35%, AMD 0.098%). The flag is set
    # at pattern evaluation (price_action.get_hvf_signal_mtf). Skip SILENTLY here at
    # the decision point — no missed-trade alert (the daily SNDK/AMD-class noise this
    # flag exists to remove); the HVF report still shows the funnel, labelled.
    if sig.get("hvf_tight_stop_intraday"):
        _why = (f"{ticker}: HVF stop too tight for IG intraday "
                f"({sig.get('hvf_stop_pct')}% of price < {TIGHT_STOP_MIN_PCT}%) — no working order "
                f"(structurally untradeable; shown in report).")
        LAST_ORDER_SKIP[ticker] = _why
        log.info(f"{hide(ticker)}: stop too tight for IG intraday — no working order" if in_actions() else _why)
        return None

    # The pending order is directional — the funnel type must agree with the
    # signal-consensus direction (a BULLISH funnel can't back a SELL order).
    hvf_type = sig.get("hvf_type")
    if (hvf_type == "BULLISH" and direction != "BUY") or \
       (hvf_type == "BEARISH" and direction != "SELL"):
        _why = (f"{ticker}: HVF {hvf_type} conflicts with consensus {direction} — "
                f"falling back to market-order path")
        LAST_ORDER_SKIP[ticker] = _why
        log.info(f"{hide(ticker)}: funnel direction conflicts with the consensus — falling back to market-order path"
                 if in_actions() else _why)
        return None

    # What the failure emails say about the setup: only a Scanner Report trigger carries trig_date.
    setup = {"trig_date": sig.get("trig_date"), "setup": sig.get("hvf_signal")}
    sized = size_working_order(ticker, direction, entry, stop, target, profile, stress_mult)
    if sized.get("no_distance"):
        return None
    setup.update(ig_units=sized.get("ig_units", False), ig_scale=sized.get("ig_scale"))
    setup["epic"] = sized.get("epic")
    if size_override is None:
        sizing_sanity_check(ticker, sized, profile)
    size, epic = sized["size"], sized["epic"]
    entry, stop, target = sized["entry"], sized["stop"], sized["target"]
    # "Create an order" with the volume the user typed (owner 2026-10-21: "I want the option to override the
    # volume"). It replaces the calculated size; it is never below IG's minimum for this market, and IG itself
    # refuses one the account cannot cover. Only the web page passes it -- the bridge and sessions never do.
    if size_override is not None and epic:
        _min = sized.get("min_size")
        try:
            _ov = float(size_override)
        except (TypeError, ValueError):
            _ov = float("nan")
        if not (_ov > 0 and _ov != float("inf")):
            LAST_ORDER_SKIP[ticker] = f"{ticker}: the size {size_override!r} is not a positive number -- nothing sent to IG."
            return None
        if _min and _ov < _min:
            LAST_ORDER_SKIP[ticker] = (f"{ticker}: size {_ov:g} is below IG's minimum for this market ({_min:g}) "
                                       f"-- nothing sent to IG.")
            return None
        log.info(f"{ticker}: size {_ov:g} entered by the user (calculated {size:g}, IG minimum {_min})")
        size = _ov

    if size <= 0:
        # Plain-English, context-aware reason from the single source (user 2026-06-26). A structural
        # ACCOUNT_TOO_SMALL / margin-deficit skip is summarised daily; a generic zero-size pages.
        _reason = sized["reason"]
        # For "Create an order": the page shows THIS reason, not whichever log line came last (owner
        # 2026-10-21 -- it showed notify's "occurrence #2 today, alert suppressed (deduped)" and no volume).
        LAST_ORDER_SKIP[ticker] = _reason
        try:
            from notify import alert_missed_trade
            # The take-profit and good-till are what the order would have carried to IG.
            _let_run = bool(LIVE_LET_WINNERS_RUN_ENABLED and _lwr_cfg(profile.get("name"))[0])
            _till = datetime.now(timezone.utc) + timedelta(days=_wo_lifespan_days(profile.get("wo_lifespan_days")))
            # This returns before place_working_order, so an order already pending is never looked at or amended.
            said, to = _reason + _OLDER_PENDING, _profile_recipients(profile)
            send = ({"recipients": to, "signal_summary": str(sig.get("primaries_fired") or ""),
                     "order": {"ticker": ticker, "epic": epic, "direction": direction, "otype": "STOP/LIMIT",
                               "size": size if size > 0 else None, "entry": entry, "stop": stop,
                               "limit": None if _let_run else target, "target": target, "let_run": _let_run,
                               "good_till": _good_till_str(_till), **setup}}
                    if to else _without_holder(said, profile.get("user_id")))
            alert_missed_trade(ticker, direction, said, email=(session_name != "WEB_MANUAL"),
                               user_id=profile.get("user_id"), **send)
        except Exception as e:
            log.error(f"{hide(ticker)}: the skipped-order alert FAILED ({type(e).__name__}) -- the account holder "
                      f"was not emailed that this order was not placed; the reason is in LAST_ORDER_SKIP")
        return None

    signal_str = (f"HVF {hvf_type} {sig.get('hvf_signal','')} "
                  f"R:R {sig.get('hvf_risk_reward','—')} quality {sig.get('hvf_quality','—')} | "
                  f"P:{sig.get('primary_count',0)} C:{sig.get('confirmation_count',0)} "
                  f"[{session_name}]")
    # P-178: a PLACED order's pass evidence (the values and floors it passed on) goes into working_orders.signal_summary
    # (unbounded text; reconcile_fills copies it on to positions/trade_log) so "why was this ordered" is answerable
    # from the database, as the 2026-09-04 comment above requires, while the Actions log carries none of it.
    # signal_str, WITHOUT the evidence, is what notify.working_order_placed posts (an alerts-channel message that is
    # emailed to the global list): a personal limit never goes to that list. Capped so a bad value cannot bloat the row.
    signal_db = f"{signal_str} | limits {_evidence[:ORDER_EVIDENCE_MAX_CHARS]}"

    result = place_working_order(
        user_id=profile["user_id"], ticker=ticker, direction=direction, size=size,
        entry_level=entry, stop_level=stop, limit_level=target,
        session_name=session_name, signal_summary=signal_db,
        recipients=_profile_recipients(profile), setup=setup,
        paper_trade=profile.get("paper_trade", False), hvf_type=hvf_type,
        # Per-user IG working-order lifespan (user 2026-08-01): the web place path carries the acting
        # user's own value; None here falls back to the shared config_store default (bridge / Actions).
        good_till_days=profile.get("wo_lifespan_days"),
        # Per-user Pre-order proximity band (user 2026-08-03, P-75): same pattern — the web place path
        # carries the acting user's own %; None falls back to the shared config_store default.
        proximity_pct=profile.get("preorder_threshold_pct"),
        # Let winners run, gated on THIS user's own switch (Configuration -> My Trading Filters), never an
        # app-wide flag -- user 2026-08-17: "let winners run settings must only be used if that setting is
        # enabled in settings for a user", "by default let winners run is off and is user specific".
        # profile["name"] is the account owner this run trades as: 'Owner' for the bridge and session
        # jobs, the acting login for a manual place. The decision is made HERE, where the profile is
        # known, rather than inside place_working_order, which only ever receives a user_id.
        let_run=_lwr_cfg(profile.get("name"))[0], lwr_owner_login=profile.get("name"),
        # "Create an order" places on IG now; only the automated paths defer far-from-entry setups. The bridge
        # passes watch=False for a Scanner Report trigger (owner 2026-10-31): nothing promotes a WATCHING row
        # while the session monitors are off (reconcile_fills.py header), so deferring one parks it for ever.
        watch=(session_name != "WEB_MANUAL") if watch is None else bool(watch))

    if result and not result.get("updated") and not result.get("watching"):
        try:
            from notify import working_order_placed
            working_order_placed(ticker, direction, size, result["level"],
                                 result["stop_level"], result["limit_level"],
                                 result.get("otype", "STOP"), result.get("good_till", "—"),
                                 session_name, signal_str, user=profile.get("name", "Owner"),
                                 deal_ref=result.get("deal_id", ""))
        except Exception as e:
            log.warning(f"Working-order notification failed for {ticker}: {e}")
        try:
            from trade_email import send_trade_email
            # Send to the ACCOUNT HOLDER when we know them (web place carries profile['email']); otherwise
            # fall back to the global EMAIL_RECIPIENTS (bridge / Actions runs). User 2026-08-01, P-12.
            _rcpts = [profile["email"]] if profile.get("email") else None
            send_trade_email(ticker, direction, sig, result, size=size,
                             session_name=session_name, event="Working order placed",
                             deal_ref=result.get("deal_id", ""), recipients=_rcpts)
        except Exception as e:
            log.warning(f"Working-order email failed for {ticker}: {e}")
    if result is not None and "size" not in result:
        result["size"] = size   # the volume sent to IG, for the "Create an order" status (owner 2026-10-21)
    return result


# ======================================================================================================================
# Trailing Stop Update
# ======================================================================================================================

def attach_trailing_stop(deal_id: str, trail_distance: float, increment: float | None = None) -> bool:
    """Hand the stop over to IG's NATIVE trailing stop, `trail_distance` points behind the price.

    Why native rather than our own trailing (user 2026-08-17): IG moves the level tick by tick, including
    overnight and across weekends. Our own trail only moves when a job happens to run, and the gap is
    exactly where an adverse move lands. A trailing stop only ever ratchets in the favourable direction,
    so once it is set above the target the target gain can no longer be given back.

    ONLY call this once the trail level already clears the target -- attaching it earlier sets the stop
    BELOW the target and hands back the gain it was meant to protect. run_let_winners_run() enforces that.

    IG takes the distance in POINTS, fixed at the moment it is set; it does not re-derive a percentage as
    price climbs. Measured over 3,851 trades that costs nothing worth having (+3.40% either way), so the
    distance is set once and left alone rather than re-amended on a schedule.
    """
    step = increment if increment is not None else max(round(trail_distance / 20.0, 2), 0.01)
    body = {
        "trailingStop":          True,
        "trailingStopDistance":  str(round(trail_distance, 2)),
        "trailingStopIncrement": str(step),
        "stopLevel":             None,     # IG rejects an absolute level alongside a trailing distance
        "limitLevel":            None,
        "guaranteedStop":        False,    # mutually exclusive with a trailing stop
    }
    try:
        resp = session.put(f"/positions/otc/{deal_id}", body, version="2")
        resp.raise_for_status()
        log.info(f"Trailing stop attached for {deal_id}: {trail_distance} pts (step {step})")
        return True
    except requests.HTTPError as e:
        log.error(f"Failed to attach trailing stop for {deal_id}: "
                  f"{e.response.status_code} — {e.response.text}")
        return False


def update_stop(deal_id: str, new_stop_level: float) -> bool:
    """
    Move the stop loss to a new absolute price level for an open position.
    Used by the monitor routine to implement trailing stop logic.
    Note: Only call this to move the stop in the profitable direction —
    never widen a stop.

    Returns True on success, False on failure.
    """
    body = {
        "stopLevel":    new_stop_level,
        "limitLevel":   None,
        "trailingStop": False,
    }
    try:
        resp = session.put(f"/positions/otc/{deal_id}", body, version="2")   # authenticates first (stop updates run outside the health_check cadence)
        resp.raise_for_status()
        log.info(f"Stop updated for {deal_id} → new stop level: {new_stop_level}")
        return True
    except requests.HTTPError as e:
        log.error(f"Failed to update stop: {e.response.status_code} — {e.response.text}")
        return False


# ======================================================================================================================
# Automated Stop-Loss Amendment (user 2026-07-18)
# ----------------------------------------------------------------------------------------------------------------------
# As a position moves into profit, lock some of that gain in by trailing the stop up (a long) / down (a short).
#   gain     = favourable % move from entry
#   locked   = entry * gain * threshold           (threshold is a fraction; 0.9 = keep 90% of the run)
#   new_stop = entry + locked                     (BUY; entry - locked for SELL)
# The stop is only ever TIGHTENED, never widened. OFF unless the `stop_amend_threshold` config value > 0.
# Examples (BUY): entry105/price120/thr50% -> 112.5 (keeps 7.5 of the 15 points) ; thr0% -> none ;
#                 price85 -> none (never trail at a loss).
#
# CORRECTED 2026-08-16. The rule was `new_stop = current_stop + entry*gain*threshold`, an increment added
# to the previous stop. It let a 31% gain give back to 13% (user 600048.SS, 2025-09-03), because the stop
# was anchored below entry and the increment accumulated per bar. The original worked example recorded
# here — stop100/entry105/price120/thr50% -> 107.5 — was itself derived from that model and protected
# only 2.4 of 14.3 points, 17% of the run, not the 50% the setting claimed. The user's requirement of
# 2026-08-16 ("if we achieved 31% ... we must get at least 28%") settles it in favour of the documented
# INTENT: threshold now means the share of the run actually retained, so 0.9 turns +31% into +27.9% and
# 0.92 into +28.5%. Setting `stop_amend_threshold` to 90+ is what delivers that requirement.
# ======================================================================================================================

def compute_trailing_stop(direction, entry, current_stop, price, threshold, min_move_pct: float = 0.0):
    """New absolute stop level per the rule above, or None if no amendment applies. `threshold` is a
    fraction (0.5 = 50%). `min_move_pct` (a %, default 0 = off) optionally requires the move to exceed that
    % of the current stop before amending — the user's ">1% of the stop price" guard, wired off for now."""
    try:
        entry = float(entry); current_stop = float(current_stop); threshold = float(threshold)
        price = float(price)
    except (TypeError, ValueError):
        return None
    if not entry or not current_stop or threshold <= 0 or price is None:
        return None
    buy = str(direction).upper() in ("BUY", "BULL", "BULLISH")
    gain = (price - entry) / entry if buy else (entry - price) / entry
    if gain <= 0:                                   # only trail once in profit
        return None
    # An absolute LEVEL that keeps `threshold` of the run measured from entry, ratcheted by the
    # never-widen check below.
    #
    # Until 2026-08-16 this was `current_stop + entry*gain*threshold` -- an increment added to the
    # PREVIOUS STOP -- which was wrong twice over (user: "the stop loss is set incorrectly if I've gone
    # from 31% gain to 13%"):
    #   * anchored to the stop, not the price. The stop starts BELOW entry, so it lagged permanently:
    #     entry 100, stop 95, price 131, threshold 0.25 put the stop at 102.75 -- protecting 2.8% of a
    #     31% run.
    #   * cumulative. Each bar added another increment, so the level became entry*threshold*SUM(gain per
    #     bar) -- the stop depended on how many bars the position was held rather than on the peak, and
    #     the same price path sampled at a different frequency produced a different stop.
    # As a level it now delivers the documented meaning of the setting ("% of the profit run to lock in"):
    # entry 100, price 131, threshold 0.9 -> stop 127.9, keeping 27.9 of the 31 points.
    locked = entry * gain * threshold
    new_stop = entry + locked if buy else entry - locked
    better = new_stop > current_stop if buy else new_stop < current_stop
    if not better:                                  # never widen
        return None
    if min_move_pct and abs(new_stop - current_stop) < abs(current_stop) * (min_move_pct / 100.0):
        return None                                 # move too small to bother
    rounded = round(new_stop, 4)
    # Rounding must never loosen the stop it just tightened.
    if (rounded < current_stop) if buy else (rounded > current_stop):
        return None
    return rounded


def stop_amend_threshold() -> float:
    """Configured Automated Stop-Loss Amendment threshold as a FRACTION (0 = OFF). Stored in config as a
    percent (0-100, e.g. 50 = keep half the run), so divide by 100 here."""
    try:
        import config_store
        return float(config_store.get_value("stop_amend_threshold", "0") or 0) / 100.0
    except Exception as e:
        log.warning(f"stop_amend_threshold unreadable ({type(e).__name__}: {e}); trailing-stop amendment treated as OFF")
        return 0.0


def amend_open_stops(min_move_pct: float = 0.0) -> dict:
    """Trail the stop on every open position by the configured threshold. Never widens a stop.

    NOT WIRED TO THE LIVE MONITOR (user 2026-07-18): the stop-amendment skill is illustration-only in the
    Performance tab for now — update_stop must not move real IG stops until the user explicitly enables it.
    Kept here (uncalled) for when it does go live. The reusable formula is compute_trailing_stop()."""
    threshold = stop_amend_threshold()
    out = {"threshold": threshold, "amended": [], "skipped": 0, "checked": 0}
    if threshold <= 0:
        return out
    for p in get_open_positions():
        out["checked"] += 1
        pos = p.get("position", {}) or {}
        mkt = p.get("market", {}) or {}
        deal_id = pos.get("dealId")
        direction = pos.get("direction")
        try:
            entry = float(pos.get("openLevel") or pos.get("level") or 0)
            stop = float(pos.get("stopLevel") or 0)
            bid = float(mkt.get("bid") or 0); offer = float(mkt.get("offer") or 0)
        except (TypeError, ValueError):
            out["skipped"] += 1; continue
        buy = str(direction).upper() == "BUY"
        price = (bid if buy else offer) or ((bid + offer) / 2 if (bid or offer) else 0)   # exit price side
        if not (deal_id and stop and entry and price):
            out["skipped"] += 1; continue
        new_stop = compute_trailing_stop(direction, entry, stop, price, threshold, min_move_pct)
        if new_stop is None:
            out["skipped"] += 1; continue
        if update_stop(deal_id, new_stop):
            log.info(f"Stop trailed: {mkt.get('epic')} {direction} {stop} -> {new_stop} "
                     f"(entry {entry}, price {price}, threshold {threshold})")
            out["amended"].append({"epic": mkt.get("epic"), "deal_id": deal_id,
                                   "old_stop": stop, "new_stop": new_stop})
        else:
            out["skipped"] += 1
    return out


# ======================================================================================================================
# Let winners run — live (user 2026-08-17: "wire in to stop costing money")
# ----------------------------------------------------------------------------------------------------------------------
# A winner used to be closed at its target by the take-profit on the order. This lets it keep running while
# guaranteeing it can never finish below the target gain. Three phases, run by run_let_winners_run() on the
# Order Bridge's existing 2-hourly pass:
#
#   1. entry           original hard stop, NO take-profit, so the position is not closed at target
#   2. target touched   stop moved TO the target -- the guarantee, locked the moment it is earned
#   3. price >= target x (1 + uplift)   hand over to IG's native trailing stop, `trail_pct` behind price
#
# WHY PHASE 3 WAITS. At target x1.05 a 4% trail sits at target x1.008, already above the target, and a
# trailing stop only ratchets upward -- so the guarantee survives the handover. Attaching the trail at
# target instead would place it 4% BELOW target and give back the gain phase 2 just locked.
#
# WHY PHASE 2 EXISTS. Without it, a trade that touches target but stalls short of target x1.05 keeps only
# its original hard stop and can round-trip into a loss. Measured over 3,851 trades that leaves 265
# target-hitters worse off than simply banking the target; with phase 2, 17 (same-bar target-and-stop
# touches, which no stop placement can avoid).
#
# MEASURED, 3,851 trades / 12 months: as traded today +3.16% average per trade, this design +3.40%.
# ======================================================================================================================

def _lwr_cfg(user: str | None) -> tuple:
    """(enabled, uplift_fraction, trail_fraction) for ONE user.

    PER-USER, and it always was (user 2026-08-17: "the gate was always per user - you only need to look
    in user config to see that"). BOTH values come from the login's own Configuration -> My Trading
    Filters, which already carries them:
        let_winners_run        on/off switch
        let_winners_run_trail  trailing %, the same `thr` the Performance tab simulates with
    Reading the user's own trail percentage is what makes the live account and the report agree: whatever
    figure they modelled against is the figure IG is given. An earlier draft of this added an app-wide
    lwr_enabled and lwr_trail_pct, which would have let one app setting override somebody's own choice
    and quietly diverge from the numbers they reviewed. Removed.

    Only the handover point (how far beyond target the trail switches on) is app-level: it is measured
    geometry, not preference.

    Unknown user, unreadable settings, switch off, or a nonsensical trail all mean OFF -- the take-profit
    stays on the order and nothing trails. Fail closed: this decides real stops.
    """
    off = (False, 0.05, 0.04)
    if not user:
        return off
    try:
        import config_store
        uplift = float(config_store.cfg_num("lwr_target_uplift_pct", 5)) / 100.0
    except Exception as exc:
        log.warning(f"let-winners-run geometry unavailable ({exc}); treating as OFF")
        return off
    try:
        from hvf_web import web_users as _wu
        limits = (_wu.get_settings(user) or {}).get("limits") or {}
    except Exception as exc:
        log.warning(f"let-winners-run: could not read settings for {user} ({exc}); treating as OFF")
        return off
    if not int(limits.get("let_winners_run") or 0):
        return off
    trail = float(limits.get("let_winners_run_trail") or 0) / 100.0
    if not 0 < trail < 1:
        log.warning(f"let-winners-run: {user} has let_winners_run on but trail={trail}; treating as OFF")
        return off
    # THE INVARIANT. Handover happens at target x (1 + uplift); the stop then sits trail% below that. For
    # the guarantee to survive, that level must clear the target:
    #     target x (1+uplift) x (1-trail) > target      <=>      trail < uplift / (1 + uplift)
    # At a 5% uplift that means under 4.76%. A 25% trail -- which is what was actually saved before the
    # user caught it -- would put the stop at target x 1.05 x 0.75 = target x 0.7875, TWENTY-ONE PERCENT
    # BELOW the target. That does not merely weaken the "can never finish below target" guarantee, it
    # inverts it, and it is precisely the give-back this whole feature exists to stop.
    #
    # Checked here rather than trusted to the setting: a number that breaks the invariant is a bug, not a
    # preference, and the first version of this code would have accepted 25 and silently shipped it.
    if trail >= uplift / (1 + uplift):
        log.error(f"let-winners-run OFF for {user}: trail {trail:.0%} is too wide for a {uplift:.0%} "
                  f"uplift -- the stop would land {(1 - (1 + uplift) * (1 - trail)):.1%} BELOW target, "
                  f"breaking the guarantee. Needs trail < {uplift / (1 + uplift):.2%}.")
        return off
    return (True, uplift, trail)


def _lwr_targets() -> dict:
    """{deal_id: immutable owner/target binding} for open positions we recorded.

    Both halves are needed: the IG position carries no target once the take-profit is gone, and the
    per-user switch means the owner decides whether this position is managed at all. Unknown legacy
    profile IDs are omitted (fail closed) rather than guessed as another web user.
    """
    out = {}
    try:
        _ensure_lwr_owner_columns()
        db = get_db()
        try:
            for deal, tp, uid, stored_login, stored_account in (db.run(
                    "select deal_id, take_profit, user_id, lwr_owner_login, lwr_account_fingerprint from positions "
                    "where deal_id is not null and take_profit is not null") or []):
                # New positions retain both bindings from the order that created them.  Legacy rows
                # have no account fingerprint and are only admitted through the deliberately narrow
                # Owner -> Alex compatibility mapping; unknown legacy owners are never guessed.
                login = str(stored_login or "").strip() or _web_login_for_trading_profile(uid)
                if login:
                    out[str(deal)] = {"target": float(tp), "owner": login,
                                      "account_fingerprint": str(stored_account or "").strip() or None}
                else:
                    log.warning("let-winners-run: no web-user binding for trading profile %s; skipping %s", uid, deal)
        finally:
            db.close()
    except Exception as exc:
        log.warning(f"let-winners-run: could not read targets: {exc}")
    return out


def _lwr_heartbeat(out: dict, observe: bool) -> None:
    """Record that a management pass completed, for run_lwr_watchdog.py.

    Let Winners Run places orders with NO take-profit, so the gain is protected only while this manager
    keeps running. With a take-profit the broker holds it even if every system of ours is down; without
    one, a bridge that stops leaves an open winner able to round-trip to its original stop. The Order
    Bridge runs every two hours on weekdays, so positions are unmanaged overnight and at weekends.

    `managed` is what makes the watchdog useful rather than noisy: it distinguishes "stale and positions
    were relying on it" from "stale and there was nothing to manage".

    NEVER raises. A failed heartbeat must not disturb a trading pass -- the watchdog going quiet is a
    smaller problem than the manager falling over.
    """
    try:
        import web_store
        web_store.save_json_store("lwr_last_pass", {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "mode": "observe" if observe else "live",
            "checked": out.get("checked", 0), "managed": out.get("managed", 0),
            "locked": len(out.get("locked") or []), "trailing": len(out.get("trailing") or []),
            "users_on": sorted(out.get("users_on") or [])})
    except Exception as exc:
        log.warning("let-winners-run: heartbeat not recorded (%s); the watchdog may report a stale pass", exc)


def run_let_winners_run() -> dict:
    """One pass of phases 2 and 3 over every open position. Never widens a stop; never closes anything.

    Each position is judged against ITS OWNER's `let_winners_run` switch, so one login enabling the
    feature never changes how another login's positions are managed.
    """
    observe = bool(LWR_OBSERVE_ONLY) and not LIVE_LET_WINNERS_RUN_ENABLED
    if not LIVE_LET_WINNERS_RUN_ENABLED and not observe:
        log.warning("let-winners-run live management is safety-disabled; no IG stops will be changed.")
        return {"checked": 0, "locked": [], "trailing": [], "skipped": 0, "users_on": [],
                "disabled": True}
    if observe:
        log.warning("let-winners-run OBSERVE ONLY: every decision below is recorded, none is sent to IG.")
    out = {"checked": 0, "locked": [], "trailing": [], "skipped": 0, "users_on": set(),
           "observe_only": observe, "would": []}
    targets = _lwr_targets()
    if not targets:
        return out
    cfg_cache = {}
    targets_by_owner = {}
    for deal_id, record in targets.items():
        # Accept the former (target, owner) shape in test and compatibility callers while all database
        # reads use the stronger record above.  Legacy has no fingerprint and is still constrained to
        # the owner-scoped session.
        if isinstance(record, tuple):
            record = {"target": float(record[0]), "owner": record[1], "account_fingerprint": None}
        targets_by_owner.setdefault(record["owner"], {})[deal_id] = record
    for owner, owner_targets in targets_by_owner.items():
        if owner not in cfg_cache:
            cfg_cache[owner] = _lwr_cfg(owner)
        enabled, uplift, trail = cfg_cache[owner]
        if not enabled:
            out["skipped"] += len(owner_targets)
            continue
        # A position is fetched only through its bound user's authenticated session.  This prevents a
        # setting for one login changing a stop in another IG account even if deal IDs happen to collide.
        try:
            with acting_session(owner) as owner_session:
                live_account = _lwr_account_fingerprint(getattr(owner_session, "_account_id", None))
                positions = get_open_positions()
        except Exception as exc:
            log.warning("let-winners-run: cannot enter %s's IG session; skipping their positions: %s", owner, exc)
            out["skipped"] += len(owner_targets)
            continue
        out["users_on"].add(owner)
        for p in positions:
            out["checked"] += 1
            pos, mkt = p.get("position", {}) or {}, p.get("market", {}) or {}
            deal_id = pos.get("dealId")
            rec = owner_targets.get(str(deal_id))
            if not (deal_id and rec):
                out["skipped"] += 1
                continue
            if rec["account_fingerprint"] and rec["account_fingerprint"] != live_account:
                log.error("let-winners-run: account binding mismatch for %s/%s; skipping", owner, deal_id)
                out["skipped"] += 1
                continue
            out["managed"] = out.get("managed", 0) + 1   # bound to this owner and currently open at IG
            target = rec["target"]
            buy = str(pos.get("direction") or "").upper() == "BUY"
            try:
                stop = float(pos.get("stopLevel") or 0)
                bid, offer = float(mkt.get("bid") or 0), float(mkt.get("offer") or 0)
            except (TypeError, ValueError):
                out["skipped"] += 1
                continue
            # Price on the side the position would EXIT at, so neither phase triggers on a spread artefact.
            price = (bid if buy else offer) or ((bid + offer) / 2 if (bid or offer) else 0)
            if not price:
                out["skipped"] += 1
                continue
            epic = mkt.get("epic")

            # Phase 3 first: if the trail already clears the target, hand straight over to IG.
            handover = target * (1 + uplift) if buy else target * (1 - uplift)
            if (price >= handover) if buy else (price <= handover):
                if pos.get("trailingStep") or pos.get("trailingStopDistance"):
                    out["skipped"] += 1
                    continue
                # The quote was read through this owner's session above. Re-enter the same owner-bound
                # session for the mutation: acting_session restores the module-global session after a
                # context exits, so calling this bare would otherwise risk amending the default account.
                if observe:
                    out["would"].append({"action": "attach_trailing_stop", "owner": owner, "epic": epic,
                                         "deal_id": deal_id, "price": price, "target": target,
                                         "distance": round(price * trail, 2)})
                    log.info("let-winners-run WOULD hand %s/%s to an IG trailing stop %.2f behind %.2f",
                             owner, deal_id, price * trail, price)
                    continue
                try:
                    with acting_session(owner):
                        changed = attach_trailing_stop(deal_id, price * trail)
                except Exception as exc:
                    log.error("let-winners-run: trailing handover failed safely for %s/%s: %s", owner, deal_id, exc)
                    changed = False
                if changed:
                    out["trailing"].append({"epic": epic, "deal_id": deal_id,
                                            "price": price, "distance": round(price * trail, 2)})
                else:
                    out["skipped"] += 1
                continue

            # Phase 2: target touched but not yet 5% beyond -- park the stop ON the target.
            reached = (price >= target) if buy else (price <= target)
            better = (target > stop) if buy else (target < stop or stop == 0)
            if reached and better:
                if observe:
                    out["would"].append({"action": "update_stop", "owner": owner, "epic": epic,
                                         "deal_id": deal_id, "old_stop": stop, "new_stop": target})
                    log.info("let-winners-run WOULD move %s/%s stop %.2f -> %.2f (target locked)",
                             owner, deal_id, stop, target)
                    continue
                try:
                    with acting_session(owner):
                        changed = update_stop(deal_id, target)
                except Exception as exc:
                    log.error("let-winners-run: target lock failed safely for %s/%s: %s", owner, deal_id, exc)
                    changed = False
                if changed:
                    out["locked"].append({"epic": epic, "deal_id": deal_id,
                                          "old_stop": stop, "new_stop": target})
                else:
                    out["skipped"] += 1
            else:
                out["skipped"] += 1
    out["users_on"] = sorted(out["users_on"])
    out.setdefault("managed", 0)
    _lwr_heartbeat(out, observe)
    if out["locked"] or out["trailing"]:
        log.info(f"let-winners-run: {len(out['locked'])} stop(s) moved to target, "
                 f"{len(out['trailing'])} handed to IG trailing (users: {', '.join(out['users_on'])})")
    return out


# ======================================================================================================================
# Supabase Logging Helpers (private)
# ======================================================================================================================

def _log_position_to_db(
    user_id, epic, ticker, direction, size,
    open_price, stop_loss, take_profit, deal_id,
    paper_trade, session_name, signal_summary,
    lwr_owner_login=None, lwr_account_fingerprint=None, opened_at=None
):
    """Insert a new open position record into the Supabase positions table. opened_at: IG's own time when the
    row is written after the fact (reconcile_fills); None means now."""
    if lwr_owner_login:
        _ensure_lwr_owner_columns()
    db = get_db()
    try:
        if lwr_owner_login:
            db.run(
            """insert into positions
               (user_id, epic, ticker, direction, size, open_price,
                stop_loss, take_profit, deal_id, paper_trade, session, signal_summary,
                lwr_owner_login, lwr_account_fingerprint)
               values (:v_uid, :v_epic, :v_ticker, :v_dir, :v_size, :v_open,
                       :v_stop, :v_tp, :v_deal, :v_paper, :v_session, :v_signal,
                       :v_lwr_owner, :v_lwr_account)""",
            v_uid=user_id, v_epic=epic, v_ticker=ticker, v_dir=direction, v_size=size,
            v_open=open_price, v_stop=stop_loss, v_tp=take_profit,
            v_deal=deal_id, v_paper=paper_trade, v_session=session_name, v_signal=signal_summary,
            v_lwr_owner=lwr_owner_login, v_lwr_account=lwr_account_fingerprint)
        else:
            db.run(
            """insert into positions
               (user_id, epic, ticker, direction, size, open_price,
                stop_loss, take_profit, deal_id, paper_trade, session, signal_summary)
               values (:v_uid, :v_epic, :v_ticker, :v_dir, :v_size, :v_open,
                       :v_stop, :v_tp, :v_deal, :v_paper, :v_session, :v_signal)""",
            v_uid=user_id, v_epic=epic, v_ticker=ticker, v_dir=direction, v_size=size,
            v_open=open_price, v_stop=stop_loss, v_tp=take_profit,
            v_deal=deal_id, v_paper=paper_trade, v_session=session_name, v_signal=signal_summary
            )
        if opened_at:
            db.run("update positions set opened_at = :o where deal_id = :d", o=opened_at, d=deal_id)
        log.info(f"Position logged to Supabase: {deal_id}")
        return None
    except Exception as ex:
        log.error(f"Failed to log position to Supabase: {ex}")
        return f"{type(ex).__name__}: {ex}"
    finally:
        db.close()


def _post_trade_review(pos: dict, pnl: float, close_reason: str):
    """
    Post a structured post-trade verdict to #alerts after every close.

    Checks three things in priority order:
      1. R:R — was the reward worth the risk on paper?
      2. Stop tightness — was the stop wider than the bid-ask spread?
      3. Minimum meaningful risk — was the £ at risk worth placing the trade?

    Verdict is GOOD / MARGINAL / POOR with specific flags so bad entries are
    surfaced immediately and can inform sizing/stop adjustments.
    """
    try:
        from notify import _send

        open_price  = float(pos["open_price"])
        stop_loss   = float(pos["stop_loss"]) if pos.get("stop_loss") else None
        take_profit = float(pos["take_profit"]) if pos.get("take_profit") else None
        size        = float(pos["size"])
        direction   = pos["direction"]
        ticker      = pos["ticker"]
        epic        = pos["epic"]

        flags   = []
        verdict = "GOOD"

        # ── R:R check ─────────────────────────────────────────────────────────────────────────────────────────────────
        rr = None
        if stop_loss and take_profit and open_price:
            stop_dist   = abs(open_price - stop_loss)
            target_dist = abs(take_profit - open_price)
            if stop_dist > 0:
                rr = round(target_dist / stop_dist, 2)

        if rr is None:
            flags.append("No R:R — take_profit or stop not set")
            verdict = "MARGINAL"
        elif rr < 1.5:
            flags.append(f"Low R:R {rr:.1f}:1 (target {target_dist:.1f} pts vs stop {stop_dist:.1f} pts)")
            verdict = "POOR"
        elif rr < 2.0:
            flags.append(f"Marginal R:R {rr:.1f}:1")
            if verdict == "GOOD":
                verdict = "MARGINAL"

        # ── Stop tightness: fetch live spread and compare ─────────────────────────────────────────────────────────────
        try:
            mkt  = session.get(f"/markets/{epic}", version="3")
            snap = mkt.get("snapshot", {})
            bid  = float(snap.get("bid") or 0)
            ask  = float(snap.get("offer") or snap.get("ask") or 0)
            spread = round(ask - bid, 4) if bid and ask else None
            if stop_loss and spread and spread > 0:
                stop_dist_chk = abs(open_price - stop_loss)
                if stop_dist_chk < spread:
                    flags.append(
                        f"Stop ({stop_dist_chk:.2f} pts) LESS than spread ({spread:.2f} pts) "
                        f"— stop was inside the spread, fill impossible at intended level"
                    )
                    verdict = "POOR"
                elif stop_dist_chk < 2 * spread:
                    flags.append(
                        f"Stop ({stop_dist_chk:.2f} pts) < 2× spread ({spread:.2f} pts) "
                        f"— very likely to be clipped by normal bid/ask movement"
                    )
                    if verdict == "GOOD":
                        verdict = "MARGINAL"
        except Exception as se:
            log.debug(f"Post-trade review: spread check failed for {epic}: {se}")

        # ── Minimum meaningful risk ───────────────────────────────────────────────────────────────────────────────────
        if stop_loss:
            risk_gbp = round(abs(open_price - stop_loss) * size, 2)
            if risk_gbp < 3.0:
                flags.append(
                    f"Tiny risk £{risk_gbp:.2f} — position too small to be meaningful. "
                    f"Review position sizing or minimum account balance."
                )
                if verdict == "GOOD":
                    verdict = "MARGINAL"

        # ── Actual outcome vs expectation ─────────────────────────────────────────────────────────────────────────────
        outcome = "profit" if pnl >= 0 else "loss"
        if close_reason == "STOP_HIT" and rr and rr >= 2.0 and verdict == "GOOD":
            pass   # stopped out on a good setup — no additional flag needed

        # ── Build Slack message ───────────────────────────────────────────────────────────────────────────────────────
        verdict_emoji = {"GOOD": "✅", "MARGINAL": "⚠️", "POOR": "❌"}.get(verdict, "ℹ️")
        rr_str = f"{rr:.1f}:1" if rr else "—"
        pnl_str = f"£{pnl:+.2f}"

        flag_text = "\n".join(f"• {f}" for f in flags) if flags else "No issues identified."

        blocks = [
            {"type": "header",
             "text": {"type": "plain_text",
                      "text": f"{verdict_emoji} Post-trade review — {ticker} ({direction}) — {verdict}"}},
            {"type": "section",
             "fields": [
                 {"type": "mrkdwn", "text": f"*R:R:*\n{rr_str}"},
                 {"type": "mrkdwn", "text": f"*P&L:*\n{pnl_str}"},
                 {"type": "mrkdwn", "text": f"*Close reason:*\n{close_reason}"},
                 {"type": "mrkdwn", "text": f"*Session:*\n{pos.get('session', '—')}"},
             ]},
            {"type": "section",
             "text": {"type": "mrkdwn", "text": f"*Flags:*\n{flag_text}"}},
            {"type": "context",
             "elements": [{"type": "mrkdwn",
                           "text": (f"Entry {open_price} | Stop {stop_loss or '—'} | "
                                    f"Target {take_profit or '—'} | Size {size} | "
                                    f"Deal {pos.get('deal_id', '—')}")}]},
        ]
        # A routine per-trade report, not an alert: not emailed (it would email on every close and use up the alert cap)
        _send("alerts", blocks, email=False)
        log.info(f"Post-trade review posted for {ticker}: {verdict} | R:R {rr_str} | P&L {pnl_str}")

    except Exception as e:
        log.warning(f"Post-trade review failed for {pos.get('deal_id', '?')}: {e}")


TRADE_CLOSE_COLUMNS = (("trade_log", "deal_id"), ("trade_log", "close_deal_id"),
                       ("trade_log", "repair_original"), ("daily_pnl", "repair_original"))


def ensure_trade_close_columns(db) -> None:
    """The columns repeat-safe close logging needs (also in run_schema). Additive; alters only what is missing."""
    have = {(r[0], r[1]) for r in db.run(
        "select table_name, column_name from information_schema.columns "
        "where table_schema = 'public' and table_name in ('trade_log','daily_pnl')") or []}
    for table, column in TRADE_CLOSE_COLUMNS:
        if (table, column) not in have:
            db.run(f"alter table {table} add column if not exists {column} text")


# trade_log.session of a close nothing of this system ordered (a hand-placed IG trade). Owner 2026-12-06: its money
# COUNTS in daily_pnl.total_pnl (so toward the daily loss limit); it is in no win/loss count, win rate or R figure.
HAND_SESSION = "IG_UNMATCHED"


def pnl_pct(direction: str, open_price: float, close_price: float) -> float:
    """The price move as a percentage in the trade's favour."""
    if not open_price:
        return 0
    move = close_price - open_price if direction == "BUY" else open_price - close_price
    return round(move / open_price * 100, 4)


def rebuild_daily_pnl(db, user_id, day) -> None:
    """One user's daily_pnl row for one UTC day, REBUILT from trade_log -- never incremented, so repeating it
    changes nothing. daily_loss_hit is left as it is. total_pnl is every trade; the counts leave out HAND_SESSION."""
    db.run("""insert into daily_pnl (user_id, trade_date, total_pnl, trade_count, win_count, loss_count)
              select cast(:v_uid as uuid), cast(:v_day as date), coalesce(sum(pnl), 0),
                     count(*) filter (where session is distinct from :v_hand),
                     count(*) filter (where pnl > 0 and session is distinct from :v_hand),
                     count(*) filter (where pnl < 0 and session is distinct from :v_hand)
                from trade_log
               where user_id = cast(:v_uid as uuid) and (closed_at at time zone 'UTC')::date = cast(:v_day as date)
              on conflict (user_id, trade_date) do update
              set total_pnl = excluded.total_pnl, trade_count = excluded.trade_count,
                  win_count = excluded.win_count, loss_count = excluded.loss_count""",
           v_uid=user_id, v_day=str(day), v_hand=HAND_SESSION)


NO_CLOSE_PRICE = "IG gave no close price"


def _log_trade_close_to_db(deal_id: str, close_price: float, close_reason: str, close_deal_id: str = None,
                           closed_at: str = None, pnl: float = None, pos: dict = None, review: bool = True,
                           keep_open: bool = False, original: str = None, adopt_id=None) -> Optional[str]:
    """
    Record a closed position in trade_log, remove its positions row and rebuild that day's daily_pnl.
    SAFE TO REPEAT: one trade_log row per IG close (close_deal_id), or per position when IG's close id is not
    known yet (the close button) -- reconcile_fills then fills that row with IG's figures.

    close_deal_id / closed_at (UTC ISO) / pnl: IG's own, when read from history; else computed and now.
    pos: the trade as IG reports it, when there may be no positions row. keep_open: a partial close.
    review=False: no slippage alert or post-trade review (history read after the fact).
    adopt_id: a trade_log row written without IG ids that reconcile_fills matched to this close; completed, not
    added again. Its old figures are kept in repair_original.
    close_price: IG's own only. Missing or zero is refused (NO_CLOSE_PRICE) before anything is read or written; the
    open price is never put in its place (a true breakeven from IG is recorded).
    Returns None when recorded, else the cause.
    """
    if not close_price:
        log.error(f"Close of {hide(deal_id)} NOT recorded: {NO_CLOSE_PRICE}; the positions row is kept")
        return NO_CLOSE_PRICE
    db = get_db()
    try:
        ensure_trade_close_columns(db)
        if pos is None:
            rows = db.run("select id, user_id, epic, ticker, direction, size, open_price, stop_loss, take_profit, "
                          "atr_multiplier, deal_id, paper_trade, opened_at, session, signal_summary "
                          "from positions where deal_id = :d", d=deal_id)
            if not rows:
                log.warning(f"Position {deal_id} not found in Supabase for close logging")
                return "no positions row"
            # Map row tuple to named dict
            cols = [
                "id", "user_id", "epic", "ticker", "direction", "size",
                "open_price", "stop_loss", "take_profit", "atr_multiplier",
                "deal_id", "paper_trade", "opened_at", "session", "signal_summary"
            ]
            pos    = dict(zip(cols, rows[0]))
        open_price = float(pos["open_price"])
        size       = float(pos["size"])
        direction  = pos["direction"]

        # P&L: IG's own figure when we have it, else computed from the levels
        if pnl is None:
            pnl = (close_price - open_price) * size if direction == "BUY" \
                  else (open_price - close_price) * size

        # ── Stop slippage detection ───────────────────────────────────────────────────────────────────────────────────
        # Was the position closed significantly worse than the stop level?
        # If so, override the close_reason and alert — this is actionable information.
        stop_loss = float(pos["stop_loss"]) if pos["stop_loss"] else None
        if review and stop_loss and stop_loss > 0:
            stop_dist = abs(open_price - stop_loss)
            if direction == "BUY" and close_price < stop_loss and stop_dist > 0:
                # Closed below where the stop was set
                slippage_pts   = stop_loss - close_price
                slippage_ratio = slippage_pts / stop_dist
                if slippage_ratio > 1.5:   # actual close > 1.5× further from entry than stop
                    expected_loss = round(stop_dist * size, 2)
                    log.warning(
                        f"Stop slippage on {deal_id}: closed at {close_price} "
                        f"vs stop {stop_loss} — {slippage_ratio:.1f}× stop distance. "
                        f"Expected loss £{expected_loss:.2f}, actual £{abs(pnl):.2f}"
                    )
                    close_reason = f"STOP_SLIPPAGE_{slippage_ratio:.1f}x"
                    try:
                        from notify import alert_stop_slippage
                        alert_stop_slippage(
                            ticker=pos["ticker"], direction=direction,
                            open_price=open_price, stop_level=stop_loss,
                            close_price=close_price, size=size,
                            expected_loss=expected_loss, actual_loss=round(abs(pnl), 2),
                            slippage_ratio=slippage_ratio, original_reason=close_reason
                        )
                    except Exception as ae:
                        log.warning(f"Could not send slippage alert: {ae}")
            elif direction == "SELL" and close_price > stop_loss and stop_dist > 0:
                slippage_pts   = close_price - stop_loss
                slippage_ratio = slippage_pts / stop_dist
                if slippage_ratio > 1.5:
                    expected_loss = round(stop_dist * size, 2)
                    log.warning(
                        f"Stop slippage on {deal_id}: closed at {close_price} "
                        f"vs stop {stop_loss} — {slippage_ratio:.1f}× stop distance. "
                        f"Expected loss £{expected_loss:.2f}, actual £{abs(pnl):.2f}"
                    )
                    close_reason = f"STOP_SLIPPAGE_{slippage_ratio:.1f}x"
                    try:
                        from notify import alert_stop_slippage
                        alert_stop_slippage(
                            ticker=pos["ticker"], direction=direction,
                            open_price=open_price, stop_level=stop_loss,
                            close_price=close_price, size=size,
                            expected_loss=expected_loss, actual_loss=round(abs(pnl), 2),
                            slippage_ratio=slippage_ratio, original_reason=close_reason
                        )
                    except Exception as ae:
                        log.warning(f"Could not send slippage alert: {ae}")

        if close_deal_id:
            found = db.run("select id from trade_log where close_deal_id = :c", c=close_deal_id)
            # A row the close button wrote for this position, still waiting for IG's figures.
            waiting = [] if found else (db.run("select id from trade_log where deal_id = :d "
                                               "and close_deal_id is null", d=deal_id)
                                        or ([[adopt_id]] if adopt_id is not None else []))
        else:
            found, waiting = db.run("select id from trade_log where deal_id = :d", d=deal_id), []
        values = dict(v_close=close_price, v_pnl=round(pnl, 2), v_pnl_pct=pnl_pct(direction, open_price, close_price),
                      v_closed=closed_at, v_reason=close_reason, v_cid=close_deal_id)
        old_day = None
        if waiting:
            old_day = db.run("select (closed_at at time zone 'UTC')::date from trade_log where id = :i",
                             i=waiting[0][0])[0][0]
            db.run("""update trade_log set
                             repair_original = coalesce(repair_original, json_build_object('close_price', close_price,
                                 'pnl', pnl, 'pnl_pct', pnl_pct, 'closed_at', closed_at,
                                 'close_reason', close_reason)::text),
                             deal_id = :v_deal, close_price = :v_close, pnl = :v_pnl, pnl_pct = :v_pnl_pct,
                             closed_at = coalesce(cast(:v_closed as timestamptz), closed_at),
                             close_reason = :v_reason, close_deal_id = :v_cid
                       where id = :v_id""", v_id=waiting[0][0], v_deal=deal_id, **values)
        elif not found:
            db.run(
                """insert into trade_log
                   (user_id, epic, ticker, direction, size, open_price, close_price,
                    stop_loss, pnl, pnl_pct, paper_trade, opened_at, closed_at,
                    session, close_reason, signal_summary, deal_id, close_deal_id, repair_original)
                   values
                   (:v_uid, :v_epic, :v_ticker, :v_dir, :v_size, :v_open, :v_close,
                    :v_stop, :v_pnl, :v_pnl_pct, :v_paper, :v_opened, coalesce(cast(:v_closed as timestamptz), now()),
                    :v_session, :v_reason, :v_signal, :v_deal, :v_cid, :v_original)""",
                v_uid=pos["user_id"], v_epic=pos["epic"], v_ticker=pos["ticker"],
                v_dir=direction, v_size=size, v_open=open_price,
                v_stop=pos["stop_loss"] or 0, v_paper=pos["paper_trade"], v_opened=pos["opened_at"],
                v_session=pos["session"], v_signal=pos["signal_summary"], v_deal=deal_id,
                v_original=original, **values
            )

        # Remove from open positions (a partial close leaves the position open)
        if not keep_open:
            db.run("delete from positions where deal_id = :d", d=deal_id)
        day = str(closed_at)[:10] if closed_at else datetime.now(timezone.utc).date().isoformat()
        for each in {day, str(old_day) if old_day else day}:
            rebuild_daily_pnl(db, pos["user_id"], each)
        # No money figure for a close read back from history: that run's log is public.
        log.info(f"Trade closed and logged: {deal_id}" + (f" | P&L = £{pnl:.2f}" if review else ""))

    except Exception as ex:
        log.error(f"Failed to log trade close to Supabase: {ex}")
        return f"{type(ex).__name__}: {ex}"
    finally:
        db.close()

    # Post-trade review — runs outside the DB transaction so a review failure
    # never prevents the close from being recorded.
    if review:
        try:
            _post_trade_review(pos, pnl, close_reason)
        except Exception as re:
            log.warning(f"Post-trade review raised unexpected error for {deal_id}: {re}")
    return None


def close_not_recorded(session_name, deal_id, ticker, direction, size, open_price, close_reason, user_id, cause):
    """A monitor saw a position closed at IG and _log_trade_close_to_db returned `cause`: log it and email the holder."""
    from notify import alert_system_error
    log.error(f"{session_name}: {hide(ticker)} closed at IG but NOT recorded -- {hide_in(cause, ticker, deal_id)}")
    try:
        holder = _profile_recipients({"user_id": str(user_id or "")})
        no_price = cause == NO_CLOSE_PRICE      # nothing was written; any other failure may have written some of it
        summary = (f"{ticker}: closed at IG but not recorded (no close price)" if no_price else
                   f"{ticker}: closed at IG but the record is incomplete (recording failed)")
        if holder:
            what = ("IG's history gave no close price, so the price and profit or loss are UNKNOWN and nothing was "
                    "written to the trade log." if no_price else
                    f"Recording the close failed ({cause}), so the trade log, our list of positions and the day's "
                    f"profit and loss may be incomplete.")
            listed = (f"The position is still listed in our records, which blocks new orders on {ticker}." if no_price
                      else f"If the position is still listed in our records, it blocks new orders on {ticker}.")
            detail = (
                f"Deal {deal_id}: {direction} {size:g} {ticker} opened at {open_price:g}, close reason "
                f"{close_reason}.\n"
                f"{what} Nothing was closed or changed at IG.\n"
                f"{listed}\n"
                f"Reconcile Fills normally records the close from IG's history on its next weekday run. If the "
                f"position is still listed after that, it needs a person.")
        else:   # security 2026-12-29: the global list gets no deal reference, size or prices
            ref = str(user_id or "")[:8] or "none recorded"
            summary += f"; account holder not resolved ({ref})"
            what = ("no close price could be read, so the close has NOT been recorded" if no_price else
                    f"recording the close failed ({cause.split(':')[0]}), so our records may be incomplete")
            listed = (f"Until it is recorded, our records still list the position, which blocks new orders on "
                      f"{ticker}." if no_price else
                      f"If our records still list the position, it blocks new orders on {ticker}.")
            detail = (
                f"{ticker} is no longer listed in IG's open positions and {what}. Nothing was closed or changed at "
                f"IG.\n"
                f"{listed}\n"
                f"No email address could be resolved for the account holder, so this message carries no deal "
                f"reference, size or prices. Check the holder's IG account.\n"
                f"Account holder reference (first 8 characters of our user id): {ref}")
        alert_system_error(session_name, "close recording", summary, detail, recipients=holder)
    except Exception as e:
        log.error(f"{hide(ticker)}: the unrecorded-close alert FAILED ({type(e).__name__}) -- nothing was emailed")


# ======================================================================================================================
# Health Check
# Verifies IG connectivity and returns current account state.
# Run manually to confirm the system is operational before market open.
# ======================================================================================================================

def health_check() -> dict:
    """
    Verify IG API connectivity and return a summary of account state.
    Safe to run at any time — read-only, no trades placed.
    """
    try:
        balance   = get_account_balance()
        positions = get_open_positions()
        return {
            "status":         "OK",
            "account_id":     IG_ACCOUNT_ID,
            "balance":        balance["balance"],
            "available":      balance["available"],
            "currency":       balance["currency"],
            "open_positions": len(positions),
            "timestamp":      datetime.now(timezone.utc).isoformat()
        }
    except IGLoginBlocked as e:             # logins are paused (or this runner refused): nothing was sent to IG
        return {"status": "PAUSED", "error": str(e)}
    except Exception as e:
        return {"status": "ERROR", "error": str(e)}


# ======================================================================================================================
# Entry point — run health check when executed directly
# Usage: python ig_shim.py
# ======================================================================================================================

if __name__ == "__main__":
    print(json.dumps(health_check(), indent=2))
