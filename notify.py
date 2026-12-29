# ======================================================================================================================
# File:         notify.py
# Author:       Alex Hind
# Created:      2026-05-30
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Slack notification module for the EndToEndTrading system.
# Sends richly formatted messages to the correct Slack channel based on
# the type of event (trade, signal, alert, or weekly digest).
#
# Channels:
#   #claude-trading-trades   — trade opened / closed events with P&L
#   #claude-trading-signals  — session scan summaries and signal breakdowns
#   #claude-trading-alerts   — circuit breakers, macro gate failures, loss limits
#   #claude-trading-weekly   — weekend digest: P&L, senator scores, superinvestors
#   #claude-trading-daily    — end-of-day executive report, UK morning brief
#
# All webhook URLs are loaded from environment variables.
# Messages use Slack Block Kit for structured, readable formatting.
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.13.0  2026-06-26  Alex Hind   (user 2026-06-26) Clearer ACCOUNT_TOO_SMALL corrective action in the daily missed-trade
#                                 digest: explains the £ is FREE MARGIN for IG's minimum 0.01 size (not our risk rule), that
#                                 a NEGATIVE free figure = margin deficit (nothing trades until a position closes / funds
#                                 added), and the fund-or-remove fix. Pairs with ig_shim.describe_size_skip.
# 1.12.0  2026-06-24  Alex Hind   (user 2026-06-24) Single source of truth for the instrument NAME: fmt()/_instrument_name
#                                 now resolve via instrument_name.company_name (yfinance-first) instead of the local
#                                 epic_lookup cache, which could serve a stale wrong-instrument name (MSTR -> Morningstar AU
#                                 ETF). Removed the now-duplicate _load_names / _clean_name / _NAME_CACHE.
# 1.11.0  2026-06-24  Alex Hind   (user 2026-06-24) INSUFFICIENT_FUNDS is now auto-silenced too (daily summary only, not
#                                 paged per occurrence): "DO NOT REPORT THESE INDIVIDUALLY — a daily summary is fine". Same
#                                 standing-account-fact class as ACCOUNT_TOO_SMALL; its summarize_missed_trades() line keeps
#                                 the corrective action. Any genuinely fixable block class still pages.
# 1.10.0  2026-06-24  Alex Hind   (user 2026-06-24) RESOLVE (not just silence) the size/margin skips. New ACCOUNT_TOO_SMALL
#                                 class = the account structurally cannot meet IG's minimum deal margin for an instrument
#                                 (crypto on a small account). It is the ONLY auto-silenced class now — its end-of-day
#                                 summary line carries the FUNDING GAP (needs £X, have £Y) and a concrete resolution (fund
#                                 to £X or drop the instrument from the universe). SIZE_ZERO from any OTHER cause is no
#                                 longer silenced — it pages as a genuine missed trade again (reverts the over-broad 1.9.0
#                                 blanket silence the operator pushed back on).
# 1.9.0   2026-06-24  Alex Hind   (user 2026-06-24) STOP flooding #alerts with un-actionable size/margin skips (SOLUSD /
#                                 XRPUSD / BTCUSD "calculated size is zero" every rescan). alert_missed_trade now
#                                 auto-silences the SIZE_ZERO class (_SILENT_MISSED_TRADE_CLASSES): the block is still
#                                 recorded to missed_trade_log and rolled into the once-a-day summarize_missed_trades()
#                                 digest, but no per-occurrence Slack post. The operator gets ONE daily summary line
#                                 ("SIZE_ZERO x N") instead of an alert per crypto per cycle. Single-source — every caller
#                                 (session-open + monitor-rescan) inherits it; no call-site changes needed.
# 1.8.0   2026-06-22  Alex Hind   (user 2026-06-22) alert_missed_trade gains silent=True: record to missed_trade_log + log
#                                 but DON'T post to Slack. Used for the "nonsensical order" guards (price outside the funnel /
#                                 wrong-epic) which the operator does nothing with — kept for diagnostics, not shouted.
# 1.0.0   2026-05-30  Alex Hind   Initial build. Four channels, Block Kit formatting, test harness included.
# 1.1.0   2026-06-05  Alex Hind   Added HVF R:R field to signal_detail Slack block. Shows calculated ratio (e.g. 2.73:1)
#                                 on every trade signal message.
# 1.2.0   2026-06-05  Alex Hind   Added fifth channel: #claude-trading-daily (SLACK_DAILY) for end-of-day reports and
#                                 morning briefs. Full instrument names in session_summary candidate lines.
# 1.2.1   2026-06-06  Alex Hind   Fix session_heartbeat lateness calculation: midnight-rollover was incorrectly applied
#                                 when session ran *before* scheduled time (e.g. Cloud Routines fired at 13:36 vs
#                                 scheduled 14:30 → showed "1386min late" instead of "on time"). Guard: only roll
#                                 midnight when late_mins < -120.
# 1.2.2   2026-06-07  Alex Hind   alert_watchdog_trigger: fix wording — said "GitHub Actions cron missed" but scheduling
#                                 is via cron-job.org. Now "Scheduled run for X was missed ... (cron-job.org trigger or
#                                 workflow failure)".
# 1.3.0   2026-06-09  Alex Hind   Full instrument name EVERY time a ticker is shown (memory/feedback_instrument_names).
#                                 New cached fmt() -> 'TICKER (Full Name)'; replaces per-call DB lookups (one
#                                 query/process, not one per message). Fixed 5 alerts that showed the bare ticker:
#                                 circuit_breaker, stop_slippage, position_deterioration, director_cluster,
#                                 weekly_digest. Names cleaned of IG suffixes ('CleanSpark Inc (24 Hours)' -> 'CLSK
#                                 (CleanSpark Inc)').
# 1.4.0   2026-06-10  Alex Hind   Working-order notifications (HVF pending entries → IG working orders, user
#                                 2026-06-10): working_order_placed, working_order_updated, working_order_outcome
#                                 (FILLED announced via trade_opened; CANCELLED/EXPIRED surfaced so nothing disappears
#                                 silently).
# 1.5.0   2026-07-09  Alex Hind   Trade reference (IG deal_id) added to all trade Slack blocks: trade_opened,
#                                 working_order_placed, working_order_updated, working_order_outcome. trade_closed: Held
#                                 duration now always shown (was conditional — omitted when opened_at was None).
# 1.6.0   2026-06-11  Alex Hind   trade_opened: add Distance to Stop and Distance to Target fields (absolute points + %
#                                 of entry) so a tight stop is immediately visible at entry time.
# 1.7.0   2026-06-11  Alex Hind   alert_missed_trade deduplication + corrective actions (user 2026-06-11 — #alerts
#                                 flooded, same 5 tickers re-alerting every 5-min monitor cycle). Block reasons are
#                                 classified (TIGHT_STOP / SPREAD_VS_STOP / SPREAD_TOO_WIDE / INSUFFICIENT_FUNDS /
#                                 SIZE_ZERO / CAP / REJECTED / OTHER) and upserted into missed_trade_log; only the FIRST
#                                 occurrence per (day, ticker, direction, class) posts to #alerts — now including a
#                                 specific CORRECTIVE ACTION line. Repeats bump occurrences silently. DB unavailable →
#                                 fail-open (alert posts anyway, never silent). New summarize_missed_trades() posts one
#                                 end-of-day digest of all blocked signals (called at SESSION_CLOSE).
# 1.7.2   2026-06-11  Alex Hind   Corrective actions rewritten in plain English with full mechanism context (user
#                                 2026-06-11 — "Structural — the HVF L3 sits too close to entry" was not
#                                 understandable): each class now explains what the numbers mean and why the trade was
#                                 blocked before saying what to do.
# 1.7.1   2026-06-11  Alex Hind   _SIGNAL_KEY abbreviation legend (PA/BB/COT/HVF/Confs/ R:R) appended to the context
#                                 footer of every message showing a signal summary: trade_opened, working_order_placed,
#                                 signal_detail, alert_missed_trade, summarize_missed_trades. Context block = zero chars
#                                 off the main message.
#
# Dependencies:
# ----------------------------------------------------------------------------------------------------------------------
#   pip install requests
#
# Environment Variables Required:
# ----------------------------------------------------------------------------------------------------------------------
#   SLACK_TRADES    Webhook URL for #claude-trading-trades
#   SLACK_SIGNALS   Webhook URL for #claude-trading-signals
#   SLACK_ALERTS    Webhook URL for #claude-trading-alerts
#   SLACK_WEEKLY    Webhook URL for #claude-trading-weekly
#   SLACK_DAILY     Webhook URL for #claude-trading-daily
# ======================================================================================================================

import os
from db_pool import get_db as _pool_get_db   # resilient session-pooler connection (timeout+retry)
from dotenv import load_dotenv; load_dotenv(override=True)
import logging
import re
import requests
import pg8000.native
from datetime import datetime, timezone


# ======================================================================================================================
# Logging
# ======================================================================================================================

log = logging.getLogger("notify")


# ======================================================================================================================
# Webhook Configuration — loaded from environment variables
# ======================================================================================================================

WEBHOOKS = {
    "trades":   os.environ.get("SLACK_TRADES",   ""),
    "signals":  os.environ.get("SLACK_SIGNALS",  ""),
    "alerts":   os.environ.get("SLACK_ALERTS",   ""),
    "weekly":   os.environ.get("SLACK_WEEKLY",   ""),
    "daily":    os.environ.get("SLACK_DAILY",    ""),
    "orders":   os.environ.get("SLACK_ORDERS",   ""),
    "twitter":  os.environ.get("SLACK_TWITTER",  ""),
}


# ======================================================================================================================
# Internal Helpers
# ======================================================================================================================

_SLACK_FLAGS = {}   # channel -> (ts, on)

# Channels that stay ON when unset: only the X-publication drafts / confirmations (publish_one_to_x, quality_report,
# intraday_signals X drafts). They are not alerts. Every other channel is an alert/report channel and is OFF unless
# switched on (owner 2026-11-14: "no alerts should currently use slack").
_SLACK_DEFAULT_ON = {"twitter"}


def slack_enabled(channel: str) -> bool:
    """PER-CHANNEL Slack on/off switch (user 2026-08-01): each webhook (alerts / signals / trades / daily /
    weekly / orders / twitter) can be silenced independently. Read from the shared app_config key
    'slack_ch_<channel>' (config_store) so it applies to BOTH the web server and the GitHub Actions
    monitors. Cached 30s per channel.

    Alert and report channels are OFF unless explicitly switched on (owner 2026-11-14: "no alerts should currently use
    slack"; the code stays because it may be used in future). Fail-CLOSED: an unset key or a config read error is OFF,
    never ON. Measured the same day: 'alerts' was unset and so ON, with a webhook configured -- missed-trade alerts were
    posting to Slack. The one exception, _SLACK_DEFAULT_ON, is the X-publication channel (not an alert)."""
    import time as _t
    now = _t.time()
    c = _SLACK_FLAGS.get(channel)
    if c and now - c[0] < 30:
        return c[1]
    default_on = channel in _SLACK_DEFAULT_ON
    on = default_on
    try:
        import config_store as _cs
        v = str(_cs.get_value(f"slack_ch_{channel}", "1" if default_on else "0")).strip().lower()
        on = v in ("1", "true", "on", "yes")
    except Exception as e:
        log.warning(f"slack_enabled({channel}): config unreadable ({type(e).__name__}: {e}); using the default "
                    f"({'ON' if default_on else 'OFF'})")
        on = default_on
    _SLACK_FLAGS[channel] = (now, on)
    return on


def _blocks_text(blocks: list) -> tuple:
    """(title, plain text) of a Block Kit message, so the same alert can be emailed."""
    title, lines = "", []
    for b in blocks or []:
        t = b.get("type")
        if t == "header":
            title = b["text"]["text"]
        elif t == "section":
            for f in b.get("fields") or []:
                lines.append(f["text"].replace("*", "").replace("\n", ": ", 1))
            if b.get("text"):
                lines.append(b["text"]["text"].replace("*", "").replace("```", ""))
        elif t == "context":
            lines += [e["text"] for e in b.get("elements") or [] if e.get("text")]
    return title, "\n".join(lines)


def _send(channel: str, blocks: list, email: bool = None) -> bool:
    """
    POST a Block Kit message to the specified Slack channel via webhook.
    Returns True on success, False on failure.

    An "alerts" message is also EMAILED (owner 2026-11-14: "slack only alerts should go to email - if we get too much
    email then that will need to be managed"). It goes through _email_alert, so it is capped and sent once a UTC day per
    subject and recipients. Pass email=False for a caller that already emails the same message.
    """
    if (channel == "alerts") if email is None else email:
        try:
            title, text = _blocks_text(blocks)
            who = " ".join(l.split(": ", 1)[1].strip() for l in text.splitlines()[:2] if ": " in l)[:80]
            _email_alert(f"Alert: {title or 'trading system'} {who}".strip()[:200], text,
                         bucket="channel_alert_emails", cap=CHANNEL_ALERT_EMAILS_PER_DAY, kind="channel_alert")
        except Exception as e:
            log.error(f"alert email failed ({channel}): {type(e).__name__}: {e}")
    if not slack_enabled(channel):
        log.info(f"Slack channel '{channel}' disabled — skipping post")
        return False
    url = WEBHOOKS.get(channel)
    if not url:
        log.warning(f"No webhook URL configured for channel: {channel}")
        return False
    try:
        resp = requests.post(url, json={"blocks": blocks}, timeout=10)
        resp.raise_for_status()
        return True
    except Exception as e:
        log.error(f"Slack send failed ({channel}): {e}")
        return False


def _ts() -> str:
    """Return current UTC time as a formatted string for message footers."""
    return datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")


# Abbreviation key appended to the context footer of every message that shows a
# signal summary (user 2026-06-11). Context blocks are separate from the main
# message body, so this costs the summary itself zero characters.
_SIGNAL_KEY = ("PA = price action · BB = Bollinger Bands · COT = Commitment of Traders · "
               "HVF = Hunt Volatility Funnel · Confs = confirmations · R:R = risk:reward")



def fmt(ticker: str) -> str:
    """
    Canonical display label for an instrument: 'TICKER (Full Name)'.

    Use this EVERY time a ticker is shown to a human (Slack, reports) — never
    print the bare ticker. See memory/feedback_instrument_names. Falls back to
    just the ticker when no name is known.
        fmt('CLSK')   -> 'CLSK (CleanSpark Inc)'
        fmt('XAUUSD') -> 'XAUUSD (Spot Gold)'

    The name comes from instrument_name.company_name — the SINGLE source of truth (user 2026-06-24:
    "the correct name should only be in one place"). It is yfinance-first, so a stale wrong
    epic_lookup row can no longer mislabel an instrument (e.g. MSTR -> "Morningstar ... ETF").
    """
    if not ticker:
        return ticker or ""
    name = _instrument_name(ticker)
    return f"{ticker} ({name})" if name and name != ticker else ticker


def _instrument_name(ticker: str) -> str:
    """Clean name only (no ticker prefix), from the single source of truth. Prefer fmt()."""
    try:
        from instrument_name import company_name
        return company_name(ticker) or ticker
    except Exception:
        return ticker


def should_post_summary(min_hours: int = 2) -> bool:
    """
    Rate-limit the periodic monitor SUMMARY to at most once per `min_hours`.

    Monitoring now runs every 5 min for fresh prices/volume/HVF, but the full
    Slack summary must not spam #signals (user directive 2026-06-09: summaries
    every 2 hours or less). Each monitor run is a fresh process, so there is no
    in-process counter — gate on the wall clock instead: fire only in the first
    run of an aligned hour block (hour % min_hours == 0, minute < 5). Event
    alerts (new trade, closure, circuit breaker, deterioration) are NOT gated.
    """
    now = datetime.now(timezone.utc)
    return now.hour % max(1, min_hours) == 0 and now.minute < 5


def _format_duration(opened_at) -> str:
    """
    Human-readable hold time from an open timestamp to now, e.g. '2h 14m' or
    '1d 3h 5m'. Accepts a datetime or an ISO-8601 string. Returns '' if unknown.
    """
    if not opened_at:
        return ""
    try:
        if isinstance(opened_at, str):
            ts = datetime.fromisoformat(opened_at.replace("Z", "+00:00"))
        else:
            ts = opened_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        secs = max(0, int((datetime.now(timezone.utc) - ts).total_seconds()))
        d, rem = divmod(secs, 86400)
        h, rem = divmod(rem, 3600)
        m, _ = divmod(rem, 60)
        parts = []
        if d:
            parts.append(f"{d}d")
        if h:
            parts.append(f"{h}h")
        parts.append(f"{m}m")
        return " ".join(parts)
    except Exception:
        return ""


# ======================================================================================================================
# Trade Notifications → #claude-trading-trades
# Fired when a trade is opened or closed.
# ======================================================================================================================

def trade_opened(
    ticker:         str,
    direction:      str,        # "BUY" or "SELL"
    size:           float,
    entry:          float,
    stop:           float,
    target:         float,
    session:        str,        # e.g. "US_OPEN"
    signal_summary: str,        # e.g. "Options BULLISH | BB breakout | Senate: Tuberville"
    user:           str = "Owner",
    deal_ref:       str = "",   # IG deal reference / deal_id
):
    """Send a trade opened notification to #claude-trading-trades."""
    emoji          = "🟢" if direction == "BUY" else "🔴"
    stop_dist_pts  = abs(entry - stop)
    tgt_dist_pts   = abs(target - entry)
    rr             = round(tgt_dist_pts / max(stop_dist_pts, 0.0001), 2)
    stop_dist_pct  = round(stop_dist_pts  / entry * 100, 2) if entry else 0
    tgt_dist_pct   = round(tgt_dist_pts   / entry * 100, 2) if entry else 0
    title          = fmt(ticker)

    fields = [
        {"type": "mrkdwn", "text": f"*User:*\n{user}"},
        {"type": "mrkdwn", "text": f"*Session:*\n{session}"},
        {"type": "mrkdwn", "text": f"*Direction:*\n{direction}"},
        {"type": "mrkdwn", "text": f"*Size:*\n{size}"},
        {"type": "mrkdwn", "text": f"*Entry:*\n{entry}"},
        {"type": "mrkdwn", "text": f"*Stop:*\n{stop}  ({stop_dist_pts:.1f}pt / {stop_dist_pct:.2f}%)"},
        {"type": "mrkdwn", "text": f"*Target:*\n{target}  ({tgt_dist_pts:.1f}pt / {tgt_dist_pct:.2f}%)"},
        {"type": "mrkdwn", "text": f"*R:R:*\n{rr}:1"},
    ]
    if deal_ref:
        fields.append({"type": "mrkdwn", "text": f"*Trade Ref:*\n`{deal_ref}`"})

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"{emoji} Trade Opened — {title}"}
        },
        {
            "type": "section",
            "fields": fields
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Signals:* {signal_summary}"}
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"{_SIGNAL_KEY}\n{_ts()}"}]
        },
    ]
    _send("trades", blocks)


def trade_closed(
    ticker:       str,
    direction:    str,
    entry:        float,
    close:        float,
    pnl:          float,
    close_reason: str,          # STOP_HIT, TARGET_HIT, MANUAL, CIRCUIT_BREAKER, SYSTEM, UNKNOWN
    user:         str = "Owner",
    opened_at=None,             # open timestamp (datetime/ISO str) — shows hold duration
    rr:           float = None, # R:R ratio calculated from stop/target at entry
):
    """Send a trade closed notification to #claude-trading-trades."""

    pnl_emoji  = "✅" if pnl >= 0 else "❌"
    title      = fmt(ticker)

    # Human-readable labels for each close reason code
    reason_labels = {
        "STOP_HIT":        "🛑 Stop Loss Hit",
        "TARGET_HIT":      "🎯 Take Profit Hit",
        "MANUAL":          "👤 Manual Close",
        "CIRCUIT_BREAKER": "⚡ Circuit Breaker",
        "SYSTEM":          "⚙️ System Close",
        # Not a bug — IG's activity history did not link a reason to this deal id.
        "UNKNOWN":         "❓ Closed (reason unavailable from IG)",
    }
    reason_label = reason_labels.get(close_reason, close_reason)
    duration     = _format_duration(opened_at)

    rr_str = f"{rr:.1f}:1" if rr else "—"
    fields = [
        {"type": "mrkdwn", "text": f"*User:*\n{user}"},
        {"type": "mrkdwn", "text": f"*Direction:*\n{direction}"},
        {"type": "mrkdwn", "text": f"*Entry:*\n{entry}"},
        {"type": "mrkdwn", "text": f"*Close:*\n{close}"},
        {"type": "mrkdwn", "text": f"*P&L:*\n£{pnl:+.2f}"},
        {"type": "mrkdwn", "text": f"*R:R:*\n{rr_str}"},
        {"type": "mrkdwn", "text": f"*Reason:*\n{reason_label}"},
        {"type": "mrkdwn", "text": f"*Held:*\n{duration or '—'}"},
    ]

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"{pnl_emoji} Trade Closed — {title}"}
        },
        {
            "type": "section",
            "fields": fields
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("trades", blocks)


# ======================================================================================================================
# Working Orders → #claude-trading-trades
# HVF setups are placed as PENDING entry orders at the breakout level (H3) with
# the pattern's stop and target attached (user 2026-06-10). These notifications
# track the order lifecycle: placed → (updated) → filled / cancelled / expired.
# ======================================================================================================================

def working_order_placed(
    ticker:         str,
    direction:      str,        # "BUY" or "SELL"
    size:           float,
    entry:          float,      # pending entry level (HVF H3 breakout)
    stop:           float,
    target:         float,
    otype:          str,        # "STOP" (breakout) or "LIMIT" (pullback)
    good_till:      str,        # expiry of the order, display string
    session:        str,
    signal_summary: str,
    user:           str = "Owner",
    deal_ref:       str = "",   # IG deal reference / deal_id
):
    """Announce a new pending working order (NOT yet a position)."""
    emoji = "🟢" if direction == "BUY" else "🔴"
    rr    = round(abs(target - entry) / max(abs(entry - stop), 0.0001), 2)
    kind  = "breakout entry" if otype == "STOP" else "pullback entry"

    fields = [
        {"type": "mrkdwn", "text": f"*User:*\n{user}"},
        {"type": "mrkdwn", "text": f"*Session:*\n{session}"},
        {"type": "mrkdwn", "text": f"*Size:*\n{size}"},
        {"type": "mrkdwn", "text": f"*Entry (H3):*\n{entry}"},
        {"type": "mrkdwn", "text": f"*Stop:*\n{stop}"},
        {"type": "mrkdwn", "text": f"*Target:*\n{target}"},
        {"type": "mrkdwn", "text": f"*R:R:*\n{rr}:1"},
        {"type": "mrkdwn", "text": f"*Good till:*\n{good_till}"},
    ]
    if deal_ref:
        fields.append({"type": "mrkdwn", "text": f"*Trade Ref:*\n`{deal_ref}`"})

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text",
                     "text": f"{emoji}⏳ Working Order Placed — {fmt(ticker)}"}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn",
                     "text": (f"Pending *{direction} {otype}* order ({kind}) — fills only "
                              f"when price reaches the entry level. Not yet a position.")}
        },
        {
            "type": "section",
            "fields": fields
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Signals:* {signal_summary}"}
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"{_SIGNAL_KEY}\n{_ts()}"}]
        },
    ]
    _send("orders", blocks)


def working_order_updated(
    ticker:    str,
    direction: str,
    old_entry: float, new_entry: float,
    old_stop:  float, new_stop:  float,
    old_target: float, new_target: float,
    session:   str,
    user:      str = "Owner",
    deal_ref:  str = "",    # IG deal reference / deal_id
):
    """Announce that an existing pending order was amended to fresher HVF levels."""
    def _chg(a, b):
        return f"{a} → *{b}*" if a != b else f"{b} (unchanged)"

    fields = [
        {"type": "mrkdwn", "text": f"*User:*\n{user}"},
        {"type": "mrkdwn", "text": f"*Session:*\n{session}"},
        {"type": "mrkdwn", "text": f"*Entry:*\n{_chg(old_entry, new_entry)}"},
        {"type": "mrkdwn", "text": f"*Stop:*\n{_chg(old_stop, new_stop)}"},
        {"type": "mrkdwn", "text": f"*Target:*\n{_chg(old_target, new_target)}"},
    ]
    if deal_ref:
        fields.append({"type": "mrkdwn", "text": f"*Trade Ref:*\n`{deal_ref}`"})

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text",
                     "text": f"🔄 Working Order Updated — {fmt(ticker)}"}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn",
                     "text": (f"Latest scan re-confirmed the {direction} HVF setup with moved "
                              f"levels — the pending order was amended (not duplicated).")}
        },
        {
            "type": "section",
            "fields": fields
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("trades", blocks)


def working_order_outcome(
    ticker:    str,
    direction: str,
    entry:     float,
    outcome:   str,             # "CANCELLED" or "EXPIRED"
    detail:    str = "",
    user:      str = "Owner",
    deal_ref:  str = "",        # IG deal reference / deal_id
):
    """
    Surface a pending order that ended WITHOUT filling (cancelled in IG, or its
    good-till date passed). Fills are announced separately via trade_opened().
    Posting this keeps the order lifecycle fully visible — no silent endings.
    """
    label = {"CANCELLED": "🚫 Working Order Cancelled",
             "EXPIRED":   "⌛ Working Order Expired"}.get(outcome, f"Working order {outcome}")
    ref_line = f"\nTrade ref: `{deal_ref}`" if deal_ref else ""
    text = (f"*{fmt(ticker)}* {direction} pending entry at *{entry}* ended without filling "
            f"({outcome.lower()})." + (f"\n{detail}" if detail else "") + ref_line)
    blocks = [
        {"type": "header",  "text": {"type": "plain_text", "text": f"{label} — {fmt(ticker)}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"User: {user} | {_ts()}"}]},
    ]
    _send("trades", blocks)


def working_order_watching(
    ticker:        str,
    direction:     str,
    entry:         float,
    stop:          float,
    target:        float,
    dist_pct:      float,
    proximity_pct: float,
    session_name:  str = "",
):
    """Price is not yet within the proximity band — order queued as WATCHING.
    No capital committed, NOT visible in IG platform."""
    rr = None
    if stop and target and entry:
        sd = abs(entry - stop); td = abs(target - entry)
        if sd > 0:
            rr = round(td / sd, 1)
    rr_str = f"{rr:.1f}:1" if rr else "—"
    blocks = [
        {"type": "header",
         "text": {"type": "plain_text",
                  "text": f"👁 Watching (NOT in IG) — {fmt(ticker)}"}},
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": (f"*{fmt(ticker)}* {direction} setup queued internally. "
                           f"*No IG order has been placed* — this will not appear in the IG platform. "
                           f"Price is *{dist_pct:.1f}%* from entry; order places automatically when within *{proximity_pct}%*.")}},
        {"type": "section",
         "fields": [
             {"type": "mrkdwn", "text": f"*Direction:*\n{direction}"},
             {"type": "mrkdwn", "text": f"*Entry:*\n{entry}"},
             {"type": "mrkdwn", "text": f"*Stop:*\n{stop}"},
             {"type": "mrkdwn", "text": f"*Target:*\n{target}"},
             {"type": "mrkdwn", "text": f"*R:R:*\n{rr_str}"},
             {"type": "mrkdwn", "text": f"*Distance from entry:*\n{dist_pct:.1f}%"},
         ]},
        {"type": "context",
         "elements": [{"type": "mrkdwn",
                       "text": f"Session: {session_name} | {_ts()}"}]},
    ]
    _send("orders", blocks)


def working_order_watching_promoted(
    ticker:       str,
    direction:    str,
    entry:        float,
    stop:         float,
    target:       float,
    deal_id:      str,
    session_name: str = "",
):
    """A WATCHING order has entered the proximity band and been placed on IG."""
    blocks = [
        {"type": "header",
         "text": {"type": "plain_text",
                  "text": f"✅ Order placed — {fmt(ticker)} (was watching)"}},
        {"type": "section",
         "fields": [
             {"type": "mrkdwn", "text": f"*Direction:*\n{direction}"},
             {"type": "mrkdwn", "text": f"*Entry:*\n{entry}"},
             {"type": "mrkdwn", "text": f"*Stop:*\n{stop}"},
             {"type": "mrkdwn", "text": f"*Target:*\n{target}"},
         ]},
        {"type": "context",
         "elements": [{"type": "mrkdwn",
                       "text": f"Price entered {entry} proximity band — order now live. "
                               f"Deal: `{deal_id}` | {session_name} | {_ts()}"}]},
    ]
    _send("orders", blocks)


def working_order_cancelled_proximity(
    ticker:        str,
    direction:     str,
    entry:         float,
    current_price: float,
    dist_pct:      float,
    threshold_pct: float,
    deal_id:       str,
):
    """A PENDING working order was cancelled because price moved outside the band."""
    blocks = [
        {"type": "header",
         "text": {"type": "plain_text",
                  "text": f"🚫 Working order cancelled — {fmt(ticker)}"}},
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": (f"*{fmt(ticker)}* {direction} order at *{entry}* cancelled.\n"
                           f"Price is now *{current_price}* — *{dist_pct:.1f}%* from entry "
                           f"(threshold {threshold_pct}%). No capital was lost.")}},
        {"type": "context",
         "elements": [{"type": "mrkdwn",
                       "text": f"Deal: `{deal_id}` | {_ts()}"}]},
    ]
    _send("orders", blocks)


# ======================================================================================================================
# Signal Summaries → #claude-trading-signals
# Fired at the end of each session scan.
# ======================================================================================================================

def session_summary(
    session_name: str,
    macro:        dict,     # from get_macro_gate() in signals.py
    scanned:      int,
    candidates:   list      # list of signal dicts with trade_signal=True
):
    """Send a session scan summary to #claude-trading-signals."""

    gate_emoji = "✅" if macro.get("macro_gate_pass") else "❌"

    # Build candidate lines — one per instrument with a trade signal
    if candidates:
        candidate_lines = ""
        for c in candidates:
            dir_emoji  = "🟢" if c.get("direction") == "BUY" else "🔴"
            name_str   = fmt(c["ticker"])
            candidate_lines += (
                f"{dir_emoji} *{name_str}* {c['direction']} — "
                f"{c['primary_count']} primaries, {c['confirmation_count']} confirmations\n"
            )
    else:
        candidate_lines = "_No trade candidates this session_"

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"📊 Session Scan — {session_name}"}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Macro Gate:*\n{gate_emoji} {macro.get('gate_reason', '—')}"},
                {"type": "mrkdwn", "text": f"*VIX:*\n{macro.get('vix', '—')}"},
                {"type": "mrkdwn", "text": f"*DXY:*\n{macro.get('dxy', '—')}"},
                {"type": "mrkdwn", "text": f"*Yield Spread:*\n{macro.get('yield_spread', '—')}%"},
            ]
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Instruments scanned:* {scanned}\n*Trade candidates:*\n{candidate_lines}"
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("signals", blocks)


def signal_detail(ticker: str, signal: dict):
    """
    Send a full signal breakdown for a specific instrument.
    Useful for understanding exactly which signals fired on a candidate trade.
    """
    title     = fmt(ticker)
    checks = {
        "Options flow":   signal.get("options_bias", "—"),
        "BB squeeze":     "Yes" if signal.get("bb_squeeze") else "No",
        "BB breakout":    signal.get("bb_breakout_dir") or "—",
        "GEX":            signal.get("gex_bias", "—"),
        "VWAP":           signal.get("vwap_position", "—"),
        "COT bias":       signal.get("cot_bias", "—"),
        "Director buys":  "✅" if signal.get("director_signal") else "—",
        "Activist (13D)": "✅" if signal.get("activist_signal") else "—",
        "Senate signal":  signal.get("senate_senator") or "—",
        "Superinvestor":  signal.get("notable_investor") or "—",
        "Social mention": signal.get("social_mention") or "—",
    }
    lines = "\n".join(f"• *{k}:* {v}" for k, v in checks.items())

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"🔍 Signal Detail — {title}"}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": lines}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*ATR:*\n{signal.get('atr', '—')}"},
                {"type": "mrkdwn", "text": f"*Stop distance:*\n{signal.get('stop_distance', '—')}"},
                {"type": "mrkdwn", "text": f"*Direction:*\n{signal.get('direction', '—')}"},
                {"type": "mrkdwn", "text": f"*Trade triggered:*\n{'Yes' if signal.get('trade_signal') else 'No'}"},
                {"type": "mrkdwn", "text": f"*HVF R:R:*\n{'{:.2f}:1'.format(signal.get('hvf_risk_reward')) if signal.get('hvf_risk_reward') else '—'}"},
            ]
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"{_SIGNAL_KEY}\n{_ts()}"}]
        },
    ]
    _send("signals", blocks)


# ======================================================================================================================
# Alerts → #claude-trading-alerts
# Fired for risk events, system blocks, and conditions requiring attention.
# ======================================================================================================================

def alert_stop_slippage(
    ticker:          str,
    direction:       str,
    open_price:      float,
    stop_level:      float,
    close_price:     float,
    size:            float,
    expected_loss:   float,
    actual_loss:     float,
    slippage_ratio:  float,
    original_reason: str,
):
    """
    Alert when a position closes significantly worse than its stop level.

    Stop slippage happens when IG cannot fill the stop at the set price —
    usually because price gapped through it (pre-market hours, news event,
    thin liquidity) or because IG closed the position for system reasons.

    Example: IBM stop at 32362, closed at 32258 = 4.8× the stop distance.
    Expected loss £4.37, actual loss £21.12.

    Posted to #claude-trading-alerts — this is actionable: review whether
    the instrument should be traded at that time of day / market conditions.
    """
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text",
                     "text": f"⚠️ Stop Slippage — {fmt(ticker)} {direction}"}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Entry:*\n{open_price}"},
                {"type": "mrkdwn", "text": f"*Stop set at:*\n{stop_level}"},
                {"type": "mrkdwn", "text": f"*Actual close:*\n{close_price}"},
                {"type": "mrkdwn", "text": f"*Size:*\n{size}"},
                {"type": "mrkdwn",
                 "text": f"*Expected loss:*\n£{expected_loss:.2f}"},
                {"type": "mrkdwn",
                 "text": f"*Actual loss:*\n£{actual_loss:.2f}  ({slippage_ratio:.1f}× stop distance)"},
            ]
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*IG close reason:* `{original_reason}`\n"
                    f"The position closed {slippage_ratio:.1f}× further from entry than the stop was set. "
                    f"Likely cause: price gapped through the stop (pre-market / thin liquidity / news). "
                    f"Review whether {fmt(ticker)} should be traded outside regular market hours."
                )
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("alerts", blocks)


def alert_circuit_breaker(user: str, ticker: str, reason: str):
    """Notify that a circuit breaker has blocked a trade."""
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "⚡ Circuit Breaker Triggered"}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*User:*\n{user}"},
                {"type": "mrkdwn", "text": f"*Instrument:*\n{fmt(ticker)}"},
                {"type": "mrkdwn", "text": f"*Reason:*\n{reason}"},
            ]
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("alerts", blocks)


# ── Block-reason classification + corrective actions ──────────────────────────────────────────────────────────────────
# Each class maps to a specific corrective action so a blocked trade is reviewed
# like a closed trade is (user 2026-06-11): what would have made it tradeable?
# Corrective actions are written for a reader without the pattern jargon in their
# head (user 2026-06-11): each one explains the MECHANISM (what the numbers mean
# and why the trade was blocked) before saying what to do about it.
_UNCHECKED_ACTION = (
    "No order was sent to IG: the database could not be read (the error is named above), so it could not be checked "
    "whether this account already holds an order or position on this instrument. Check IG working orders and "
    "positions for this instrument first; place it by hand from the details below only if it is not there.")
_MISSED_TRADE_CLASSES = [
    # (class, substring matched in reason, corrective action)
    # P-396, ig_shim._daily_cap_refusal. FIRST: each names its own cause, so a quoted word cannot reclassify it.
    ("TRADE_CAP_UNREAD", "daily trade cap could not be checked",
     "No order was sent to IG: it could not be checked (the cause is named above) how many times this instrument has "
     "been traded today against your Max trades per instrument / day. Check IG working orders, positions and today's "
     "deals for this instrument first; then place it by hand from the details below only if you are within your cap. "
     "If the saved value is named as the cause, save it again under Configuration."),
    ("TRADE_CAP", "max trades per instrument / day reached",
     "No order was sent to IG: this account has already reached its Max trades per instrument / day for this "
     "instrument today (UTC). The setting is under Configuration; it cannot go above 5. Placing it by hand would go "
     "beyond the cap."),
    # Order request failed AFTER it may have reached IG (owner 2026-11-14): three distinct classes, listed FIRST so a word
    # in the quoted cause can never reclassify them, and so one state's alert never dedupes away another's escalation.
    # A ticker in no scanned market (owner 2026-12-14, P-140): a fixed state, so no "later pass will retry".
    ("NO_MARKET", "not in any scanned market",
     "No order was sent to IG: this ticker is in none of the scanned markets, so Markets Admin cannot switch it "
     "and the system will not order it. Check IG working orders and positions for this instrument first; then "
     "place the order by hand from the details below if you want it, or ask for the ticker to be added to a "
     "market."),
    # The market gate could not be read (owner 2026-12-11, P-118): FIRST, so a word in the quoted cause (cap, reject)
    # can never reclassify it. config_store.GATE_FAIL_CLOSED is the prefix.
    ("MARKET_GATE", "market gate failed closed",
     "No order was sent to IG: the Markets Admin deny-list (or the gate itself) could not be read, so the system "
     "refused the order rather than risk ordering a disabled market. The cause is quoted above. Check IG working "
     "orders and positions for this instrument first; an earlier run may already have placed it. Then place the order "
     "by hand from the details below if you want it; a later Order Bridge pass will try again once the database "
     "answers."),
    # P-368, P-375: the duplicate checks could not run. Before the classes below, so the quoted error cannot reclassify it.
    ("BINDINGS_UNREAD", "login/profile bindings could not be read", _UNCHECKED_ACTION),
    ("HOLDINGS_UNREAD", "cannot be checked whether this account already holds", _UNCHECKED_ACTION),
    ("ORDER_LIVE_AT_IG", "live at ig (deal",
     "IG holds this order: do NOT place it again. The reason above says whether our own record was written; if it "
     "was not, our pages may not show it."),
    ("ORDER_NOT_PLACED", "not placed -- the request failed",
     "IG holds no such order: its working orders and open positions were both read after the request failed. A "
     "later Order Bridge pass tries again only while the setup is still a candidate (a "
     "report trigger: its trigger day or the next trading day). To be sure of it, check IG working orders and "
     "positions for this instrument first, and place it yourself only if it is not there."),
    ("ORDER_UNKNOWN", "unknown -- the request failed",
     "IG's order list could not be read: open IG and check for the order BEFORE any retry."),
    # First: its reason also says "size is 0" and quotes company names. ig_shim._IDENTITY is the needle.
    ("WRONG_INSTRUMENT", "identity check: ",
     "IG's market for this ticker could not be confirmed as this instrument (the reason above says why), so it was "
     "refused and no order was sent. This is not an account size or stop problem. Check IG working orders and "
     "positions for this instrument first; then, to take the trade, find the market on IG by the company's name, check it is the same listing and its price units, and place it by hand. If our cache "
     "holds an epic for this ticker, do not use it until it has been checked (docs/OPS_RUNBOOK.md, Releasing a false "
     "refusal)."),
    # The next five name their own cause, so a word in the quoted text cannot reclassify them. After WRONG_INSTRUMENT:
    # an automatic hold's text carries "identity check: ".
    ("HOLD_UNREAD", "order hold could not be read",
     "Whether this ticker is on an order hold could not be read (the error is named above), so no order was sent to IG. "
     "Do not place it until it is known that the ticker is not on hold."),
    ("ORDER_HOLD", "order hold: ",
     "This ticker is on a hand-set order hold, so no order was sent to IG. This is not an account size or stop problem. "
     "Read the hold reason above before placing anything yourself."),
    ("STEP_FAILED", "because a step failed",
     "A step failed before the order could be sized (the error is quoted above), so no order was sent to IG. This says "
     "nothing about the stop distance, the account size or whether IG lists the instrument."),
    # The evidence job checks NO_EPIC and WRONG_INSTRUMENT tickers first (P-151).
    ("NO_EPIC", "no ig epic",
     "No order was sent or changed at IG: no IG code could be confirmed for this instrument (the reason above says "
     "why). This is not a stop distance or account size problem. Check IG working orders and positions for this "
     "instrument first; then, to take the trade, find the market on IG by the company's name, check it is the same "
     "listing and its price units (pence or cents), and place it by hand."),
    ("IG_API_ERROR", "ig api error",
     "IG refused the request (its code and text are above), so no order was placed."),
    ("TIGHT_STOP", "minimum 0.5% for instruments",
     "The pattern dictates both levels: entry is its last swing high (H3), stop is "
     "its last swing low (L3) — and here the gap between them is under 0.5% of the "
     "instrument's price. That is smaller than its normal tick-to-tick movement plus "
     "the dealing spread, so the stop would be hit by random noise within minutes, "
     "not by the trade being wrong (this is what stopped SNDK out in 3 minutes). "
     "Retrying cannot fix it — the pattern's shape is the problem. Fix: use a "
     "longer-timeframe pattern on the same instrument (wider funnel = wider stop), "
     "or skip it."),
    ("SPREAD_VS_STOP", "still",          # "Spread (X) still N.Nx stop (Y) after 15 retries"
     "The broker's spread (the cost paid just to enter) is more than half the stop "
     "distance — e.g. spread 117 vs stop 63 means the trade starts ~1.8× its entire "
     "risk budget offside, so even a good entry likely stops out. Spreads usually "
     "narrow mid-session, so this often clears on a later scan. If it persists all "
     "day: the stop is too small for this instrument's spread — use a "
     "longer-timeframe pattern (wider stop) or skip."),
    ("SPREAD_TOO_WIDE", "Spread too wide",
     "The spread is more than 0.5% of the instrument's price — the market is "
     "illiquid right now, so the entry cost eats too much of the expected move. "
     "Usually narrows mid-session (often widest at the open). Persistent all day "
     "means the instrument is too illiquid to spread-bet at this size."),
    ("INSUFFICIENT_FUNDS", "INSUFFICIENT_FUNDS",
     "The account's free margin cannot cover this position — open positions are "
     "already using it (a half-size retry was attempted and also failed). Fix: add "
     "funds, close an existing position, or accept fewer concurrent trades."),
    # NB: ACCOUNT_TOO_SMALL must precede SIZE_ZERO — its reason can also contain "size is 0", and
    # _classify_missed_trade returns the FIRST matching needle. ACCOUNT_TOO_SMALL is the STRUCTURAL
    # "can't even afford the IG minimum deal margin" case (recurs every cycle); SIZE_ZERO is any other
    # zero-size cause (e.g. a bad/zero stop distance, a 404 epic) that may be transient/fixable.
    ("ACCOUNT_TOO_SMALL", "account too small",
     "The £ figure is the FREE MARGIN (a deposit to hold the position) IG needs to open its smallest "
     "allowed size (0.01) — IG's minimum bet size, NOT our 2% risk rule — so it recurs every scan "
     "until the free balance covers it. A NEGATIVE free figure means the account is in margin DEFICIT "
     "(open positions use more margin than the balance) — nothing can trade on ANY instrument until "
     "you close a position or add funds. Otherwise: fund above the largest gap (+ a buffer), or remove "
     "the instrument from the trade universe (it still publishes). NB Bitcoin's minimum alone is ~£600."),
    # Before CAP: its needle "cap" also appears in "risk cap".
    ("RISK_CAP", "over the risk cap",
     "IG's minimum bet size for this instrument would risk more than twice the risk per trade at this "
     "stop (owner 2026-11-01: on the 43 filled bridge trades, those placed this way held 73% of all £ at "
     "risk and returned -0.79R). Deliberate -- no action needed. It clears when the balance grows or the "
     "stop is tighter."),
    ("SIZE_ZERO", "calculated size is 0",
     "The risk-based position size (2% of available balance ÷ stop distance) was zero "
     "and no failed step was recorded (the reason above). Review the stop distance before "
     "placing it yourself. This does not show that the account is too small or the epic "
     "wrong."),
    ("CAP", "cap",
     "The configured maximum number of trades for this session/day was already "
     "reached when this valid signal fired. The cap limits how much can be risked "
     "at once. Fix: raise the cap in config if you genuinely want more concurrent "
     "exposure, or take the trade manually."),
    ("REJECTED", "reject",
     "IG's dealing system refused the order — the reason code in the alert says "
     "why (commonly: market closed for this instrument, the epic suspended, or an "
     "account restriction). Check the code; not usually fixable from our side."),
]


# Block classes that are NOISE per-occurrence — the operator cannot act on each one in real time
# (user 2026-06-24). They are recorded to missed_trade_log and surfaced ONCE in the end-of-day
# summarize_missed_trades() digest (which prints the funding gap + resolution), never paged to #alerts
# individually. The standing-account-fact classes are silenced — ACCOUNT_TOO_SMALL (can't meet IG min
# deal margin) and INSUFFICIENT_FUNDS (free margin already used) — both recur every cycle and the
# operator asked not to be paged per occurrence. Every OTHER block class (incl. a genuine SIZE_ZERO
# from a bad stop/epic) still pages, so we never hide a fixable failure.
_SILENT_MISSED_TRADE_CLASSES = {"ACCOUNT_TOO_SMALL", "INSUFFICIENT_FUNDS", "RISK_CAP"}


def _classify_missed_trade(reason: str):
    """Return (reason_class, corrective_action) for a block reason string."""
    r = (reason or "").lower()
    # ACCOUNT_TOO_SMALL is the standing-account class and its message is long plain English — match
    # it FIRST so an incidental word can't collide with an earlier class's needle (e.g. "still" in
    # SPREAD_VS_STOP), which would un-silence it and spam #alerts (user 2026-06-26).
    if "account too small" in r:
        for cls, needle, action in _MISSED_TRADE_CLASSES:
            if cls == "ACCOUNT_TOO_SMALL":
                return cls, action
    for cls, needle, action in _MISSED_TRADE_CLASSES:
        if needle.lower() in r:
            return cls, action
    return "OTHER", "Unclassified block reason — review manually."


_EMAILED_NO_DB = set()


ORDER_HEADING = "ORDER DETAILS (to place it yourself on IG -- first check IG working orders and positions for this instrument)"
# The heading by class, where "place it yourself" would be wrong or unsafe (owner 2026-11-14: never send it twice).
_ORDER_HEADINGS = {
    "ORDER_LIVE_AT_IG": "ORDER DETAILS (IG already holds this order -- do NOT place it again)",
    "ORDER_UNKNOWN": "ORDER DETAILS (place it ONLY after checking IG does not already hold it)",
    "ORDER_HOLD": "ORDER DETAILS (this ticker is on hold -- read the reason before placing anything)",
    "HOLD_UNREAD": "ORDER DETAILS (do NOT place it until you know this ticker is not on hold)",
    "BINDINGS_UNREAD": "ORDER DETAILS (place it ONLY after checking IG does not already hold it)",
    "HOLDINGS_UNREAD": "ORDER DETAILS (place it ONLY after checking IG does not already hold it)",
    "WRONG_INSTRUMENT": ("ORDER DETAILS (instrument not confirmed -- find it on IG by name, then check IG working orders "
                         "and positions before placing anything)"),
    "RISK_CAP": "ORDER DETAILS (not ordered on purpose -- placing it yourself would risk more than the cap)",
    "TRADE_CAP": "ORDER DETAILS (not ordered on purpose -- placing it yourself would go beyond your daily cap)",
    "TRADE_CAP_UNREAD": "ORDER DETAILS (place it ONLY after checking IG does not already hold it)",
}


def _price_units_line(o: dict) -> str:
    """The "Price units" line (ig_shim._price_units): no claim about IG's units where a factor was guessed."""
    scale = o.get("ig_scale")
    if scale is not None and scale != 1:
        return (f"the scanner's x{scale:g}. The factor was estimated from IG's live price, not read from IG (IG may "
                f"quote this market in cents or pence) -- compare with the price IG shows before typing a level")
    if o["ig_units"]:
        return "the scanner's, unchanged; they are in line with IG's live price"
    if scale is not None:
        return ("the scanner's, not converted; IG's live price is more than 2x away -- check before typing a level")
    return ("the scanner's, NOT converted to IG's (IG's price was not read) -- IG may quote this market in pence or "
            "cents, so check before typing a level")


def format_order_details(o: dict, heading: str = ORDER_HEADING) -> str:
    """Everything needed to place the order by hand on IG (owner 2026-11-14: an alert email is the user's chance to
    place the order, so it carries the order). One shared formatter; a missing value reads 'not set', never blank."""
    def v(k, none="not set"):
        x = o.get(k)
        if isinstance(x, float):
            x = round(x, 6)     # a scaled level otherwise prints as 3909.0000000000005
        return none if x in (None, "") else str(x)
    # "none -- let winners run" only when the order really carries no take-profit (let_run); a missing value is not one.
    no_limit = "not set"
    if o.get("let_run"):
        no_limit = "none -- let winners run" + (f" (target {v('target')})" if o.get("target") else "")
    elif o.get("target"):
        no_limit = f"not set (target {v('target')})"     # a gate refusal is made before the take-profit is decided
    rows = [("Instrument", f"{v('ticker')}  (IG epic {v('epic', 'none confirmed for this ticker')})"),
            ("Direction", v("direction")),
            ("Order type", v("otype")),
            ("Size", v("size", "not calculated -- see the reason above")),
            ("Entry (order level)", v("entry")),
            ("Stop level", v("stop")),
            ("Take-profit (limit)", v("limit", no_limit)),
            ("Good till", v("good_till"))]
    if o.get("ig_units") is not None:
        rows.append(("Price units", _price_units_line(o)))
    return f"{heading}:\n" + "\n".join(f"  {k}: {x}" for k, x in rows)


def _missed_order_email(ticker: str, direction: str, reason: str, reason_class: str, corrective: str,
                        order: dict = None) -> tuple:
    """(subject, text) of the missed-order email. "triggered" is said ONLY of a Scanner Report trigger (owner
    2026-12-08: "stop incorrect triggers and incorrect emails"): such a sig carries trig_date, from
    server._open_trigger_setups. SGO.PA, a READY setup, was mailed as "triggered" on 12-07 and 12-08."""
    o = order or {}
    gate = reason_class in ("MARKET_GATE", "NO_MARKET")   # the gate runs BEFORE the trading limits (P-118)
    if gate and o.get("setup") == "WATCHING":
        what = (f"{ticker} {direction} is a WATCHING order that was due to be sent to IG; it stays WATCHING and "
                f"is tried again each time working orders are checked. No order was placed.")
    elif gate:
        what = f"{ticker} {direction} was due to be ordered. Your trading limits were not checked. No order was placed."
    elif o.get("trig_date"):
        what = f"{ticker} {direction} triggered on {o['trig_date']} (a Scanner Report trigger) and passed your limits"
    elif o.get("setup") == "WATCHING":
        what = f"{ticker} {direction} is a WATCHING order that was due to be sent to IG"
    elif o.get("setup") == "READY":
        what = f"{ticker} {direction} is a READY setup (not a Scanner Report trigger) that passed your limits"
    elif o.get("otype") == "MARKET":     # never checked against the trading limits (P-407)
        what = f"{ticker} {direction} (a market order, not a Scanner Report trigger)"
    elif order:
        what = f"{ticker} {direction} (not a Scanner Report trigger) passed your limits"
    else:
        what = f"{ticker} {direction}"
    head, outcome = {
        "ORDER_LIVE_AT_IG": ("Order IS at IG", "IG holds the order -- do NOT place it again."),
        "ORDER_UNKNOWN": ("Order state UNKNOWN", "it is not known whether IG holds the order."),
    }.get(reason_class, ("Order NOT placed", "no order was placed."))
    label = "risk cap" if reason_class == "RISK_CAP" else reason_class
    lead = what if gate else f"{what}. Result: {outcome}"
    text = f"{lead}\n\n{reason}\n\nWhat to do: {corrective}\n"
    if order:
        text += f"\n{format_order_details(order, _ORDER_HEADINGS.get(reason_class, ORDER_HEADING))}\n"
    return f"{head}: {ticker} {direction} ({label})", text


_MISSED_CLAIM_STALE_MINUTES = 15     # P-154 (Postgres SME): a claim never marked sent or released (crash) is taken over after this
_MISSED_KEY = "trade_date = current_date and ticker = :t and direction = :d and reason_class = :c and user_id = :u"


def _missed_run(sql: str, ticker: str, direction: str, reason_class: str, user_id: str, **extra):
    """One statement on missed_trade_email for this key, on its own connection. pg8000.native commits each statement
    (db_pool opens no transaction), so a claim is committed before the email is sent. Raises."""
    from db_pool import get_db
    db = get_db()
    try:
        return db.run(sql, t=ticker, d=direction, c=reason_class, u=user_id, **extra)
    finally:
        db.close()


def _claim_missed_email(ticker: str, direction: str, reason_class: str, user_id: str):
    """P-154: claim the day's one order-not-placed email for this (ticker, direction, class, account holder). P-370: the
    claim is in missed_trade_email, keyed by user_id, so one holder's email never stops another's; '' is a call with no
    holder. Returns the claim's timestamp (truthy): send it. False: already sent or being sent by another process: send
    nothing. None: the claim could not be made (table missing, database refused): the cause is logged and the caller
    sends, deduplicated in this process only. A claim older than _MISSED_CLAIM_STALE_MINUTES that was never marked sent
    is taken over."""
    try:
        rows = _missed_run(
            "insert into missed_trade_email (trade_date, ticker, direction, reason_class, user_id, claimed_at) "
            "values (current_date, :t, :d, :c, :u, now()) "
            "on conflict (trade_date, ticker, direction, reason_class, user_id) do update set claimed_at = now() "
            "where missed_trade_email.sent_at is null and (missed_trade_email.claimed_at is null or "
            f"missed_trade_email.claimed_at < now() - interval '{_MISSED_CLAIM_STALE_MINUTES} minutes') "
            "returning claimed_at", ticker, direction, reason_class, user_id)
        return rows[0][0] if rows else False
    except Exception as e:
        import log_mask
        log.warning(f"order-not-placed email claim failed for {log_mask.hide(ticker)} {direction} ({reason_class}); "
                    f"sending it, deduplicated in this process only (is missed_trade_email migrated?): "
                    f"{type(e).__name__}: {log_mask.hide_in(e, ticker)}")
        return None


def _finish_missed_email(ticker: str, direction: str, reason_class: str, user_id: str, claim_ts, sent: bool) -> None:
    """P-154: sent: mark the claim sent (so the staleness rule never repeats the email). Not sent: clear the claim so a
    later refusal tries again. Only OUR claim (its timestamp) is touched, never another process's newer one."""
    col = "sent_at = now()" if sent else "claimed_at = null"
    try:
        _missed_run(f"update missed_trade_email set {col} where " + _MISSED_KEY + " and claimed_at = :ts",
                    ticker, direction, reason_class, user_id, ts=claim_ts)
    except Exception as e:
        import log_mask
        what = ("was sent but could not be marked sent -- it may be sent again once the claim goes stale" if sent else
                "was not sent and its claim could not be released -- it is not tried again until the claim goes stale")
        log.error(f"order-not-placed email {what} ({_MISSED_CLAIM_STALE_MINUTES} minutes, {reason_class}): "
                  f"{type(e).__name__}: {log_mask.hide_in(e, ticker)}")


# The first line of the unsent-email alert where the order is, or may be, at IG (owner 2026-11-14: never send it twice).
_UNSENT_LEADS = {
    "ORDER_LIVE_AT_IG": ("IG already holds this order. Do NOT place it again. Open IG and check the working order or "
                         "position for {ticker} there."),
    "ORDER_UNKNOWN": ("It is not known whether IG holds this order. Open IG and check working orders and positions for "
                      "{ticker} before any retry. Do not place it from this message."),
}


def _missed_email_not_sent(ticker: str, direction: str, reason_class: str, user_id: str, claim_ts,
                           no_db_key, cause: str = "", about: tuple = ("", "", None, None)) -> None:
    """P-154: the order-not-placed email did not go (send_simple_email returned False, or building it raised). Give the
    claim back (claimed: clear it; no claim: drop the in-process mark), say so in the log without the ticker, and
    send ONE system alert naming the cause through alert_system_error. cause: the real one when building it raised;
    otherwise trade_email's. about = (reason, corrective, recipients, order) of the unsent email: the alert goes to the
    same account holder and carries the order itself (email_log keeps no body of the unsent email)."""
    import log_mask
    import trade_email
    if claim_ts:
        _finish_missed_email(ticker, direction, reason_class, user_id, claim_ts, sent=False)
    elif no_db_key:
        _EMAILED_NO_DB.discard(no_db_key)
    cause = cause or trade_email.last_send_cause() or "not recorded"
    log.error(f"order-not-placed email NOT sent for {log_mask.hide(ticker)} {direction} ({reason_class}): "
              f"{log_mask.hide_in(cause, ticker)}")
    reason, corrective, recipients, order = about
    # A Resend timeout after the request was sent: the email may have gone (trade_email "failed-ambiguous").
    failed = "may not have been sent" if cause.startswith("failed-ambiguous") else "NOT sent"
    lead = _UNSENT_LEADS.get(reason_class, "No order was sent by this message. Check IG working orders and positions "
                                           "for {ticker} first.").format(ticker=ticker)
    detail = (f"The email to the account holder about this order {failed if failed != 'NOT sent' else 'could not be sent'}.\n"
              f"Instrument: {ticker} {direction}\nClass: {reason_class}\nCause: {cause}\n\n{lead}\n\n"
              f"{reason}\n\nWhat to do: {corrective}\n")
    if order:
        try:
            detail += "\n" + format_order_details(order, _ORDER_HEADINGS.get(reason_class, ORDER_HEADING)) + "\n"
        except Exception as e:      # the formatter may be what failed the email: the alert must still go, with the values
            detail += (f"\nThe order details could not be laid out ({type(e).__name__}: {e}). Check IG working orders "
                       f"and positions before using these values: {order}\n")
    alert_system_error("order bridge", "order-not-placed email", f"{ticker} {direction}: {failed} ({reason_class})",
                       detail=detail, reserved=True, recipients=recipients)


def alert_missed_trade(ticker: str, direction: str, reason: str, signal_summary: str = "",
                       silent: bool = False, recipients=None, email: bool = False, order: dict = None,
                       user_id: str = "", email_reason: str = None):
    """
    A TRADEABLE signal fired but the trade was NOT placed — surface it to #alerts
    so a missed opportunity is never silent. (User directive 2026-06-09.)

    silent=True (user 2026-06-22): record to missed_trade_log (kept for diagnostics / auto-fix)
    and log, but DO NOT post to Slack. Used for the "nonsensical order" guards (price outside the
    funnel / wrong-epic) — the operator does nothing with those alerts, they're noise; the order is
    still correctly blocked, it just isn't shouted about.

    Deduplicated (user 2026-06-11 — same blocked signal re-alerted every 5-min
    monitor cycle, flooding #alerts): the block reason is classified and upserted
    into missed_trade_log. Only the FIRST occurrence per (day, ticker, direction,
    reason class) posts a full alert — including its CORRECTIVE ACTION — while
    repeats bump the occurrence counter silently. The day's full picture is posted
    once by summarize_missed_trades() at session close. If the DB is unavailable
    the alert posts anyway (fail-open — never silent).

    Every refused order is mailed (owner 2026-12-15, P-141): a market-gate refusal (MARKET_GATE or NO_MARKET) uses this
    same per-ticker/direction/day path, with no daily cap on the count.

    email_reason: replaces `reason` in the email (and in the alert that it did not send) only; the class and
    missed_trade_log keep the real reason. For a send with no resolved account holder.

    user_id (P-370): the account holder the order was for. The email is once a day per holder; "" only where there is
    no holder. The missed_trade_log row and its count stay per ticker/direction/class, whoever the holder.
    """
    reason_class, corrective = _classify_missed_trade(reason)
    # Owner 2026-06-24: the account-size / funds skips stay in the daily digest, never mailed one by one.
    email = bool(email) and reason_class not in ("ACCOUNT_TOO_SMALL", "INSUFFICIENT_FUNDS")

    # Auto-silence noise classes (user 2026-06-24): record + roll into the daily digest, never page
    # #alerts per occurrence. The operator asked NOT to receive each size/margin skip individually.
    if reason_class in _SILENT_MISSED_TRADE_CLASSES:
        silent = True

    occurrences = 1
    _db_ok = False
    try:
        from db_pool import get_db
        db = get_db()
        try:
            rows = db.run(
                """insert into missed_trade_log
                       (trade_date, ticker, direction, reason_class,
                        last_reason, signal_summary)
                   values (current_date, :t, :d, :c, :r, :s)
                   on conflict (trade_date, ticker, direction, reason_class)
                   do update set occurrences = missed_trade_log.occurrences + 1,
                                 last_seen   = now(),
                                 last_reason = excluded.last_reason
                   returning occurrences""",
                t=ticker, d=direction, c=reason_class, r=reason,
                s=signal_summary or None)
            occurrences = rows[0][0]
            _db_ok = True
        finally:
            db.close()
    except Exception as e:
        log.warning(f"missed_trade_log upsert failed ({e}) — posting alert without dedupe")
    emailing = email or reason_class == "RISK_CAP"
    user_id = str(user_id or "")
    # P-154: with the database up, the email is claimed in missed_trade_email (cleared again if it did not go), so
    # `occurrences` is a pure count. claimed is None when no claim could be made (database down, claim refused): the
    # email goes, deduplicated in this process by holder, so a RISK_CAP email does not repeat every cycle.
    claimed = _claim_missed_email(ticker, direction, reason_class, user_id) if emailing and _db_ok else None
    _k = None
    repeat = not emailing and occurrences > 1
    if emailing and not claimed:
        repeat = claimed is False
        if claimed is None:
            _k = (str(__import__("datetime").date.today()), ticker, direction, reason_class, user_id)
            repeat = _k in _EMAILED_NO_DB
            _EMAILED_NO_DB.add(_k)
    if repeat:
        log.info(f"Missed trade {ticker} {direction} {reason_class} — "
                 f"occurrence #{occurrences} today, alert suppressed (deduped)")
        return

    if emailing:
        # P-04 (owner 2026-11-11): `email=True` is passed by the one caller that stands AFTER the trader's limits
        # (ig_shim.place_hvf_order_from_sig, size <= 0), so every miss there is mailed, not only the risk cap:
        # 360.AX and AAPL were missed 5 and 6 times on 11-11 as silent SIZE_ZERO rows nobody read.
        # Owner 2026-11-11: a trigger that passed every limit but was not ordered because IG's smallest size
        # breaks the risk cap is EMAILED AT THE TIME ("I would like to see the MISS at the time - not at end of a
        # working day"), to the email held in that user's configuration ("the email account used should be the one
        # for the user order"). Once per ticker/direction/day and account holder: a repeat returned above.
        said = email_reason or reason
        try:
            subject, body = _missed_order_email(ticker, direction, said, reason_class, corrective, order)
            from trade_email import send_simple_email
            if send_simple_email(subject, body, recipients=recipients, kind="order_not_placed"):
                if claimed:
                    _finish_missed_email(ticker, direction, reason_class, user_id, claimed, sent=True)
            else:
                _missed_email_not_sent(ticker, direction, reason_class, user_id, claimed, _k,
                                       about=(said, corrective, recipients, order))
        except Exception as e:
            _missed_email_not_sent(ticker, direction, reason_class, user_id, claimed, _k,
                                   cause=f"{type(e).__name__}: {e}",
                                   about=(said, corrective, recipients, order))
        if occurrences > 1:         # a retry of a released claim: the first occurrence already posted
            return
    if silent:
        log.info(f"Missed trade (silent, logged not alerted) {ticker} {direction} "
                 f"{reason_class}: {reason}")
        return

    fields = [
        {"type": "mrkdwn", "text": f"*Instrument:*\n{fmt(ticker)}"},
        {"type": "mrkdwn", "text": f"*Direction:*\n{direction}"},
        {"type": "mrkdwn", "text": f"*Why NOT placed:*\n{reason}"},
        {"type": "mrkdwn", "text": f"*Class:*\n{reason_class}"},
    ]
    blocks = [
        {"type": "header",
         "text": {"type": "plain_text", "text": "⚠️ TRADEABLE SIGNAL NOT PLACED"}},
        {"type": "section", "fields": fields},
        {"type": "section",
         "text": {"type": "mrkdwn", "text": f"*Corrective action:*\n{corrective}"}},
    ]
    if signal_summary:
        blocks.append({"type": "section",
                       "text": {"type": "mrkdwn", "text": f"*Signals that fired:*\n{signal_summary}"}})
    blocks.append({"type": "context",
                   "elements": [{"type": "mrkdwn",
                                 "text": "_First occurrence today — repeats are counted silently; "
                                         "see the session-close summary for totals._\n"
                                         f"{_SIGNAL_KEY}\n{_ts()}"}]})
    # Not emailed: a miss that is not one of the email classes was deliberately quiet (owner 2026-11-06, hundreds of
    # nightly findings); the daily digest (summarize_missed_trades) carries the totals.
    _send("alerts", blocks, email=False)


def summarize_missed_trades():
    """
    Post ONE end-of-day digest of every blocked tradeable signal to #alerts:
    instrument, direction, reason class, occurrence count, first/last seen and
    the corrective action. Called at SESSION_CLOSE. No blocked signals → no post.
    """
    try:
        from db_pool import get_db
        db = get_db()
        try:
            rows = db.run(
                """select ticker, direction, reason_class, occurrences,
                          to_char(first_seen at time zone 'UTC', 'HH24:MI'),
                          to_char(last_seen  at time zone 'UTC', 'HH24:MI'),
                          last_reason
                     from missed_trade_log
                    where trade_date = current_date
                    order by occurrences desc""")
        finally:
            db.close()
    except Exception as e:
        log.error(f"summarize_missed_trades: DB read failed — {e}")
        return

    if not rows:
        return

    corrective_by_class = {cls: act for cls, _, act in _MISSED_TRADE_CLASSES}
    lines = []
    for ticker, direction, cls, n, first, last, last_reason in rows:
        lines.append(f"• {fmt(ticker)} {direction} — *{cls}* ×{n} "
                     f"({first}–{last} UTC)\n    _{last_reason}_")
    actions = sorted({r[2] for r in rows} & set(corrective_by_class))
    action_lines = [f"• *{cls}:* {corrective_by_class[cls]}" for cls in actions]

    total = sum(r[3] for r in rows)
    blocks = [
        {"type": "header",
         "text": {"type": "plain_text",
                  "text": f"📋 Missed trades today: {len(rows)} signals, {total} blocks"}},
        {"type": "section",
         "text": {"type": "mrkdwn", "text": "\n".join(lines)[:2900]}},
    ]
    if action_lines:
        blocks.append({"type": "section",
                       "text": {"type": "mrkdwn",
                                "text": "*Corrective actions:*\n" + "\n".join(action_lines)[:2900]}})
    blocks.append({"type": "context",
                   "elements": [{"type": "mrkdwn", "text": f"{_SIGNAL_KEY}\n{_ts()}"}]})
    # A routine end-of-day digest, not an alert: not emailed (owner 2026-11-06: hundreds of missed-trade findings are noise;
    # the email classes are already mailed one by one at the time).
    _send("alerts", blocks, email=False)


def alert_daily_loss_limit(user: str, total_pnl: float, limit_pct: float):
    """Notify that a user has hit their daily loss limit — no more trades today."""
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"🚨 Daily Loss Limit Hit — {user}"}
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*{user}* has reached the daily loss limit.\n"
                    f"*Total P&L today:* £{total_pnl:+.2f}\n"
                    f"*Limit:* {limit_pct}%\n"
                    f"No further trades will be placed for this user today."
                )
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("alerts", blocks)


def alert_macro_gate_failed(reason: str, vix: float, yield_spread: float, session: str):
    """Notify that the macro gate has failed — no trades this session."""
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "🚧 Macro Gate Failed — No Trades This Session"}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Session:*\n{session}"},
                {"type": "mrkdwn", "text": f"*VIX:*\n{vix}"},
                {"type": "mrkdwn", "text": f"*Yield Spread:*\n{yield_spread}%"},
                {"type": "mrkdwn", "text": f"*Reason:*\n{reason}"},
            ]
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("alerts", blocks)    # emailed too, by _send


CHANNEL_ALERT_EMAILS_PER_DAY = 10   # the Slack-origin alerts' own bucket limit; the day's total below applies too
_ALERTED_NO_DB = set()   # (day key, entry) sent by THIS process while the shared count could not be recorded
ALERT_EMAILS_PER_DAY = 10     # owner 2026-10-27: "140 is way too many" -- a hard ceiling across every job AND bucket
ALERT_EMAILS_ORDINARY = 6     # P-160 (reliability): ordinary alerts stop here; reserved ones may use all 10


def _email_alert(subject: str, text: str, bucket: str = "alert_emails", cap: int = None, recipients=None,
                 on_send_failure=None, kind: str = "alert", reserved: bool = False, counted: bool = True) -> bool:
    """Email a system alert (2026-10-27): Slack is not used (owner 2026-10-08), so alerts that only posted there reached
    nobody. The same alert is emailed once per UTC day to the same recipients. All buckets share ONE count in app_config key
    alert_emails:<day> (entries "bucket/sig", shared by every job): a bucket stops at its cap; ordinary alerts stop when
    ALERT_EMAILS_ORDINARY have gone in all, reserved=True ones at ALERT_EMAILS_PER_DAY. The count is read then written,
    not atomically, so the limit is approximate. counted=False (IG's once-a-day pause start, P-86): deduplicated only,
    never capped or counted (entry starts "~"). kind: for trade_email.record_email. A withheld alert is recorded there
    WITH its body. The PUBLIC Actions log gets no subject and no body, only the reason, kind and ref (security
    2026-12-17); outside Actions the log has both. MEASURED 2026-10-27: no alert fired in 24 recent runs of
    Closing Window, Order Bridge, Session Close and State Audit; the ceiling is for a fault that repeats every run.
    recipients: the account holder, for an IG account alert; else the global list.
    on_send_failure: called when send_simple_email returns False (not when the alert is withheld), for a caller that
    must tell the two apart.
    No sender configured: nothing is sent. The count cannot be recorded (database down): sent anyway, but only ONE email per
    running process in total (_ALERTED_NO_DB; owner 2026-11-15, option B). The shared daily ceiling cannot hold then, because
    every job is a fresh process: at most one email per job run (specialist: ~45 identical emails an hour at peak without it).
    The claim is recorded BEFORE the send; a send that returns False releases it (the daily count and the one outage-time
    email), so a later call tries again. Returns True only when a sender accepted the email."""
    import log_mask
    import trade_email

    def withheld(outcome: str, why: str, level=log.warning) -> bool:
        ref = trade_email.record_email(kind, subject, recipients, outcome, why, body=text)
        if log_mask.in_actions():       # public: the subject and body can name a trade anywhere; they are in email_log
            level(f"{why} (kind={kind} ref={ref})")
        else:
            level(f"{why}: {subject} (kind={kind} ref={ref})\nalert body (not sent):\n{log_mask.without_diagnostic(text)}")
        return False

    if not (os.environ.get("RESEND_API_KEY")
            or (os.environ.get("YAHOO_USER") and os.environ.get("YAHOO_APP_PASSWORD"))):
        return withheld("no-sender", "alert not emailed -- no email sender configured")
    if not trade_email.email_allowed(subject):      # before the count is read: that read is a database connection
        return withheld("refused", "alert not emailed -- live access refused")
    import hashlib
    import json
    import config_store
    cap = ALERT_EMAILS_PER_DAY if cap is None else cap
    key = f"alert_emails:{datetime.now(timezone.utc):%Y-%m-%d}"
    holders = ",".join(sorted(r.strip().lower() for r in recipients or []))   # hashed with the subject, never stored
    digest = hashlib.sha1((f"{subject}\n{holders}" if holders else subject).encode("utf-8")).hexdigest()[:12]
    entry = ("" if counted else "~") + f"{bucket}/{digest}"
    try:
        sent = (json.loads(config_store.get_value(key, "") or "{}")).get("sent") or []
    except ValueError:
        sent = []
    if entry in sent:
        return withheld("duplicate", "alert already emailed today, not repeated", log.info)
    if counted:
        used = [e for e in sent if not e.startswith("~")]
        limit = ALERT_EMAILS_PER_DAY if reserved else ALERT_EMAILS_ORDINARY
        if sum(e.startswith(f"{bucket}/") for e in used) >= cap:
            return withheld("capped", f"{cap} {bucket} emails already sent today -- not emailed")
        if len(used) >= limit:
            return withheld("capped", f"{len(used)} alert emails already sent today, the limit for "
                                      f"{'reserved' if reserved else 'ordinary'} alerts is {limit} -- not emailed")
    claimed = config_store.set_value(key, json.dumps({"sent": sent + [entry]}), updated_by="notify")
    if not claimed:
        # The database refused: send anyway (owner 2026-11-15: an outage is exactly when the alert is wanted), but ONE
        # email per running process in total (owner 2026-11-15, option B: "too many emails and I will ignore them"), since
        # the shared count cannot be kept. Later alerts of this run are logged, not mailed.
        if _ALERTED_NO_DB:
            return withheld("capped", "alert email count could not be recorded; this process already sent its one "
                                      "outage-time email -- not mailed", log.error)
        _ALERTED_NO_DB.add((key, entry))
        log.error(f"alert email count could not be recorded -- sending anyway (database unreachable): {log_mask.hide(subject)}")
    from trade_email import send_simple_email
    sent_ok = send_simple_email(subject=subject, text=text, kind=kind,
                                **({"recipients": recipients} if recipients else {}))
    if not sent_ok:
        _ALERTED_NO_DB.discard((key, entry))
        # `sent` as read above, not read again: a second read that failed would come back empty and wipe the day's count.
        released = config_store.set_value(key, json.dumps({"sent": sent}), updated_by="notify")
        if claimed and not released:
            log.error(f"alert email was not sent and its claim could not be released -- it will NOT be tried again today: {log_mask.hide(subject)}")
        else:
            log.warning(f"alert email was not sent -- it will be tried again: {log_mask.hide(subject)}")
        if on_send_failure:
            on_send_failure()
    return sent_ok


def alert_system_error(session: str, component: str, summary: str, detail: str = "", email: bool = True,
                       reserved: bool = False, recipients=None):
    """
    Notify that a system-level error occurred during a session.
    Used for DB failures, scan errors, and unexpected zero-result scans.
    Posts to #claude-trading-alerts, and emails (capped, _email_alert) unless email=False -- for a caller that
    already emails the same message itself. reserved=True: may use the alert places kept back from ordinary ones.
    recipients: the account holder, for an alert about their order; else the global list.
    """
    if email:
        try:
            _email_alert(f"System alert: {component} - {summary}"[:200],
                         f"Session: {session}\nComponent: {component}\nSummary: {summary}\n\n{detail or ''}\n\n{_ts()}",
                         kind="system_alert", reserved=reserved,
                         **({"recipients": recipients} if recipients else {}))
        except Exception as e:
            log.error(f"system alert email failed: {e}")
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "🔧 System Error — Action Required"}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Session:*\n{session}"},
                {"type": "mrkdwn", "text": f"*Component:*\n{component}"},
                {"type": "mrkdwn", "text": f"*Summary:*\n{summary}"},
            ]
        },
    ]
    if detail:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Detail:*\n```{detail[:500]}```"}
        })
    blocks.append({
        "type": "context",
        "elements": [{"type": "mrkdwn", "text": _ts()}]
    })
    _send("alerts", blocks, email=False)      # emailed above, with its own subject


def session_heartbeat(
    session_name:       str,
    scheduled_utc:      str,       # e.g. "14:30"
    actual_utc:         str,       # e.g. "18:34"  (when the workflow actually ran)
    instruments_scanned: int,
    trades_placed:      int,
    gate_pass:          bool,
    gate_reason:        str,
    market_stress:      str = "NORMAL",     # NORMAL / STRESS / HIGH_STRESS
    spx_change_pct:     float = None,
):
    """
    Heartbeat posted to #claude-trading-signals at the END of every session,
    regardless of whether trades were placed.

    Purpose: gives you positive confirmation the session DID run, the exact
    time it ran (vs scheduled), and a one-line health status. Silence in Slack
    means the watchdog is already re-triggering — not that the system is stuck.
    """
    late_mins = None
    try:
        from datetime import datetime, timezone
        sch_h, sch_m  = int(scheduled_utc.split(":")[0]), int(scheduled_utc.split(":")[1])
        act_h, act_m  = int(actual_utc.split(":")[0]),   int(actual_utc.split(":")[1])
        sch_total = sch_h * 60 + sch_m
        act_total = act_h * 60 + act_m
        late_mins = act_total - sch_total
        # Handle midnight rollover in both directions:
        #   Late  rollover: scheduled 23:30, ran 00:15 → late_mins = -855 → +1440 → +585 (late)
        #   Early rollover: scheduled 00:00, ran 23:55 → late_mins = +1435 → -1440 → -5 (early)
        # Clamp: if still negative after rollover adjustments, ran early → treat as on time.
        if late_mins < -120:
            late_mins += 1440   # rolled midnight going forward (e.g. sched 23:30 → ran 00:15)
        elif late_mins > 1320:  # > 22 hours late is implausible — must have run previous day
            late_mins -= 1440
        if late_mins < 0:
            late_mins = 0       # ran early (any direction) → on time
    except Exception:
        pass

    timing_str = actual_utc
    if late_mins is not None and late_mins > 5:
        timing_str = f"{actual_utc} ⚠ {late_mins}min late"
    elif late_mins is not None:
        timing_str = f"{actual_utc} ✓ on time"

    stress_emoji = {"NORMAL": "🟢", "STRESS": "🟡", "HIGH_STRESS": "🔴"}.get(market_stress, "⚪")
    stress_str   = f"{stress_emoji} {market_stress}"
    if spx_change_pct is not None:
        stress_str += f" (SPX {spx_change_pct:+.2f}%)"

    gate_emoji = "✅" if gate_pass else "🚫"

    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*⏱ {session_name} heartbeat*  |  {timing_str}\n"
                    f"{gate_emoji} Gate: {gate_reason[:80]}  |  "
                    f"Market: {stress_str}  |  "
                    f"Scanned: {instruments_scanned}  |  "
                    f"Trades: {trades_placed}"
                )
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("signals", blocks)


def alert_director_cluster_developing(session: str, clusters: list):
    """
    Alert that one or more tickers have 3+ insider Form 4 purchases in 30 days
    but no full trade signal yet. These are DEVELOPING candidates — insiders are
    accumulating before the technical setup has confirmed. Watch for price action
    to form a tradeable entry.

    clusters: list of dicts with keys: ticker, director_count, director_detail
    Posts to #claude-trading-signals.
    """
    if not clusters:
        return
    lines = []
    for c in clusters:
        ticker  = c.get("ticker", "")
        count   = c.get("director_count", 0)
        detail  = c.get("director_detail", "")
        lines.append(f"• *{fmt(ticker)}* — {count} insider buys (Form 4)\n  _{detail}_")

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text",
                     "text": f"👥 Director Cluster — Developing Candidates ({session})"}
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*{len(clusters)} ticker(s)* with 3+ insider purchases in 30 days "
                    f"— no trade signal yet.\n"
                    f"Watch for technical setup (HVF, BB breakout, ORB) to confirm entry.\n\n"
                    + "\n".join(lines)
                )
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn",
                          "text": f"_Not traded until price action confirms._ | {_ts()}"}]
        },
    ]
    _send("signals", blocks)


def alert_position_deterioration(session: str, ticker: str, direction: str, reasons: str):
    """
    Alert that an open position is showing intraday deterioration signals.
    Posted to #claude-trading-alerts so the user can decide whether to tighten
    the stop or exit early. Does NOT close the position automatically.
    """
    dir_emoji = "📈" if direction == "BUY" else "📉"
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"⚠️ Position Deterioration — {fmt(ticker)}"}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Ticker:*\n{dir_emoji} {fmt(ticker)} {direction}"},
                {"type": "mrkdwn", "text": f"*Session:*\n{session}"},
            ]
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Intraday signals turning against position:*\n{reasons}"
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn",
                          "text": f"_Position not closed automatically — review stop level._ | {_ts()}"}]
        },
    ]
    _send("alerts", blocks)


def alert_watchdog_trigger(session_name: str, workflow: str, late_minutes: int):
    """Alert that watchdog auto-triggered a missed session."""
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"🔁 Watchdog Auto-Triggered — {session_name}"}
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"Scheduled run for {session_name} was missed by ~{late_minutes} min "
                    f"(cron-job.org trigger or workflow failure).\n"
                    f"Watchdog fired `{workflow}` automatically.\n"
                    f"_No action needed — session is recovering now._"
                )
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("alerts", blocks)


def alert_calendar_block(event: str, session: str):
    """Notify that trading has been paused due to an imminent high-impact economic event."""
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "📅 Trading Paused — High Impact Event"}
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*Session:* {session}\n"
                    f"*Event:* {event}\n"
                    f"No new positions within 30 minutes of a high-impact event."
                )
            }
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("alerts", blocks)


# ======================================================================================================================
# Weekly Digest → #claude-trading-weekly
# Fired by the weekend review routine every Saturday morning.
# ======================================================================================================================

def weekly_digest(stats: dict, top_senators: list, superinvestor_changes: list):
    """
    Send the weekly performance and intelligence digest.

    Args:
        stats:                  dict with keys: total_pnl, trade_count, win_rate, best_trade
        top_senators:           list of dicts with keys: name, score, win_rate, trade_count
        superinvestor_changes:  list of dicts with keys: investor, action, ticker
    """

    # Format senator table (top 5)
    senator_lines = "\n".join(
        f"• *{s['name']}* — score {s['score']:.4f} "
        f"(win rate {s['win_rate'] * 100:.1f}%, {s['trade_count']} trades)"
        for s in top_senators[:5]
    ) or "_No qualified senators scored yet_"

    # Format superinvestor changes (top 5)
    investor_lines = "\n".join(
        f"• *{i['investor']}* {i['action']} {fmt(i['ticker'])}"
        for i in superinvestor_changes[:5]
    ) or "_No changes this week_"

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "📈 Weekly Trading Digest"}
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Total P&L:*\n£{stats.get('total_pnl', 0):+.2f}"},
                {"type": "mrkdwn", "text": f"*Trades:*\n{stats.get('trade_count', 0)}"},
                {"type": "mrkdwn", "text": f"*Win Rate:*\n{stats.get('win_rate', 0):.1f}%"},
                {"type": "mrkdwn", "text": f"*Best Trade:*\n{stats.get('best_trade', '—')}"},
            ]
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Top Qualified Senators:*\n{senator_lines}"}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Superinvestor Changes This Week:*\n{investor_lines}"}
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _ts()}]
        },
    ]
    _send("weekly", blocks)


# ======================================================================================================================
# Entry point — send test messages to all four channels
# Usage: python notify.py
# ======================================================================================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Sending test messages to all Slack channels...")

    trade_opened(
        "NVDA", "BUY", 2.5, 135.40, 123.69, 158.20,
        "US_OPEN", "Options BULLISH | BB breakout | Senate: Tuberville"
    )

    trade_closed("NVDA", "BUY", 135.40, 152.80, 43.50, "TARGET_HIT")

    session_summary(
        "US_OPEN",
        {
            "macro_gate_pass": True,
            "gate_reason":     "All macro conditions normal",
            "vix":             15.32,
            "dxy":             98.91,
            "yield_spread":    0.46
        },
        scanned=12,
        candidates=[
            {"ticker": "NVDA",   "direction": "BUY", "primary_count": 2, "confirmation_count": 3},
            {"ticker": "XAUUSD", "direction": "BUY", "primary_count": 2, "confirmation_count": 2},
        ]
    )

    alert_circuit_breaker("Owner", "TSLA", "Spread too wide: 2.3% of mid price")

    alert_macro_gate_failed("VIX too high: 38.2", 38.2, -0.45, "UK_OPEN")

    weekly_digest(
        stats={
            "total_pnl":   312.50,
            "trade_count": 8,
            "win_rate":    62.5,
            "best_trade":  "NVDA +£143.20"
        },
        top_senators=[
            {"name": "Tommy Tuberville", "score": 0.0412, "win_rate": 0.68, "trade_count": 22}
        ],
        superinvestor_changes=[
            {"investor": "Pershing Square", "action": "NEW", "ticker": "GOOGL"}
        ]
    )

    print("Done — check your Slack channels.")
