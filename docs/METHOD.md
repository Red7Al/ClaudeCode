# The method — detection, scoring, ranking

How a setup is detected, scored, ranked and turned into an order. Read from the code on 2026-10-08:
`hvf_clean.detect_hvf` (detection), `price_action.get_hvf_signal_mtf` (timeframe choice),
`price_action.hvf_weight` (ranking), `config.py` (thresholds). **The code wins any disagreement** — three
of the numbers below are checked against `config.py`/`hvf_clean.py` by `test_hvf_method.py`, so this file
fails the suite if it drifts.

![The Squeeze geometry](img/hvf_funnel.png)

## The pattern

A continuation pattern. After a clear trend, price coils: three **lower highs** (H1 > H2 > H3) interleaved
with three **higher lows** (L1 < L2 < L3), then breaks out in the trend's direction.

## Detection — `hvf_clean.detect_hvf`, one engine for every timeframe

| # | Rule | Exactly as coded |
|---|---|---|
| 1 | Clear prior trend | `get_trend_structure` must say UPTREND/STRONG_UPTREND (→ bullish) or DOWNTREND/STRONG_DOWNTREND (→ bearish). Anything else is rejected. **No magnitude floor is applied**: `MIN_PRIOR_TREND_PCT` is imported but never checked (see `BACKLOG.md`, prior-trend gate). |
| 2 | Three alternating swings | Real swing pivots (±5 bars, and ±3 daily / ±2 weekly). **Strict** H1 > H2 > H3 and L1 < L2 < L3 < H3 — no flat-top tolerance, no synthetic L3. |
| 2a | Freshness and span | H3 within 60 daily / 40 weekly bars; H1→H3 spans at least 10 daily / 4 weekly bars. |
| 3 | Tightness | (H3 − L3) / AMP1 must be ≤ `HVF_TIGHTNESS_MAX`, currently **0.35** (`hvf_clean.py:46`). |
| 4 | Levels | AMP1 = H1 − L1. Mid = (H3 + L3) / 2. Bullish: entry H3, stop L3 × 0.998, target Mid + AMP1. Bearish: entry L3, stop H3 × 1.002, target Mid − AMP1. A non-positive target is rejected. |
| 5 | R:R | \|target − entry\| / \|entry − stop\|, from the ENTRY, never the current price. Below `MIN_RISK_REWARD` (currently **3.0**) the setup is DEVELOPING, not tradeable. |

**Signal state.** DEVELOPING if R:R is under the floor; otherwise TRIGGERED if the **latest close** is beyond
the entry (above H3 bullish, below L3 bearish), else READY. There is no weekly-close confirmation in the
code, despite the module header saying so.

**Quality (0–100)** = `(1 − tightness/0.35) × 50` + `max(0, 30 − bars since H3)` + up to 20 for swing
symmetry, capped at 100. It ranks; it does not gate detection.

**Removed on 2026-06-22**, still described in older notes: the exhaustion-AMP1 re-anchor
(`apply_exhaustion_amp1`), the 0.70 convergence ratio, flat-top/flat-base tolerance and the recent-trend
override. The clean engine replaced all of them.

## Choosing the timeframe — `get_hvf_signal_mtf`

Runs detection on daily-240, daily-180, daily-90, daily-60, daily-30 and weekly. Then:

1. Drops a TRIGGERED candidate whose price has run past its target or more than `STALE_TRIGGER_MAX_PCT`
   (20%) beyond its entry — the funnel resolved long ago. Logged to `hvf_suppressed_log`.
2. Keeps the best by signal state (TRIGGERED > READY > DEVELOPING), then quality.
3. `check_hvf_invariants` suppresses any result that breaks its own geometry (negative target, inverted
   funnel, stop on the wrong side). It never reaches Slack or an order.

## A triggered row is frozen (P-418, 2026-12-29)

`squeeze_history` holds one row per (ticker, timeframe, h3_date, l3_date). The daily upsert (`squeeze_history.store`)
moves the row's direction (`hvf_type`), entry, stop, target, quality and R:R only until it has a `triggered_date`,
finished rows included. After that, a reading in the same direction still updates market, `last_seen` and
`first_seen` and fills an empty `ready_date`; the six columns stay. A reading in the opposite direction changes
nothing on the row (the run log counts them). The outcome refresh (`_apply_refresh`) is unchanged. New pivots make a
new row. The key has no direction, so the opposite reading is not stored in `squeeze_history`; `hvf_triggers` uses
the same key with `do nothing`, so it holds only the first triggered reading recorded for those pivots.
`triggered_date` is derived after the upsert in the same run, so the run that first derives it can still have replaced
the levels just before. Rows overwritten before this change were not restored.

## Ranking — one key everywhere

`price_action.hvf_weight(signal, quality, rr)` = `(-rr, state rank, -quality)`, sorted ascending:
**R:R first**, then TRIGGERED > READY > DEVELOPING, then quality. Every list — reports, X drafts, quality
threads — uses it, so they cannot disagree.

## Gates and publication

| Constant | Value | Effect |
|---|---|---|
| `MIN_RISK_REWARD` | 3.0 | below → DEVELOPING (watch only) |
| `MIN_PUBLISH_QUALITY` | 25 | below → not published to X. `MIN_PUBLISH_QUALITY`, currently **25** |
| `PER_MARKET_TOP_N` | 10 | per-market rows in the Slack report |
| `X_DRAFT_PER_MARKET` / `X_PUBLISH_TOP_N` | 5 / 2 | X drafts / auto-published per market |
| `bridge_min_quality` (`app_config`) | code default 50; the live value is DB state — read it, do not quote this | Order Bridge auto-load floor |

## From setup to order

The **Order Bridge** (`hvf_web/order_bridge.py`, cron `0 6-22/2 * * 1-5`) is the only enabled execution
source. READY setups within the proximity band and above `bridge_min_quality` become IG working orders at
the exact entry, with stop and target attached. A pass places nothing, and exits 1 naming the cause, when
`working_orders`, IG's working orders or IG's open positions cannot be read (positions since 2026-12-17). These working orders do not pass `ig_shim.check_circuit_breakers`
(exempt since 2026-07-11), except the daily cap below. Owner 2026-12-08: the daily loss limit is to apply to them, once `daily_pnl` is shown true;
the open-position limit stays exempt. Decided, not built (`CLAUDE.md` Constraints).
**Max trades per instrument / day** (P-396, owner 2026-12-28) is checked before every new IG order: market order,
working order (Order Bridge and website) and WATCHING promotion (`ig_shim._daily_cap_refusal`). The cap is the account's
saved number, never above 5; 0 or unset is 5. A trade is one IG deal opened or filled that UTC day, or a PENDING order
placed that day (partial closes once; WATCHING, cancelled, expired, deleted and paper rows not at all). Amendments are
exempt; a direction flip is checked before the old order is deleted, not counting that order. If IG does not delete it, the check runs again,
counting it. A promoted WATCHING row's `placed_at` becomes the time it was sent to IG, and its `notes` keep
"queued <earlier time>". An account with no stored settings record, or whose entry, `settings` or `limits` is present but not a set of named
values, is refused and emailed, not given 5. A refusal, or a setting or
count that cannot be read, sends nothing to IG and emails the account holder the order.
Lifecycle WATCHING → PENDING → FILLED / CANCELLED / EXPIRED lives in `working_orders`; only
`working_order_state.classify` may interpret a row's absence from IG's book.

Break-bar measures (RVOL, VolumeScore, above-VWAP, ATR-expanding) cannot gate a pre-placed order — orders
reach IG a median 8 days before the break. See `docs/ORDER_TIMING_AND_RVOL.md` before touching them.

## Fidelity to Francis Hunt's public method

The pattern, entry and target formula match Hunt's public definition word for word ("the distance between
the first high and the first low measured from the midpoint between the third high and the third low").
The 0.35 tightness and the 3.0 R:R floor are **house** numbers — Hunt publishes neither. A hard broker stop
(rather than weekly-close invalidation) is a deliberate risk choice. Detail: `skills_src/ah-hvf-analysis/`.
