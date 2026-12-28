# ======================================================================================================================
# File:         run_schema.py
# Author:       Alex Hind
# Created:      2026-06-02
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Idempotent schema migration script for the EndToEndTrading Supabase database.
# Safe to re-run at any time — all statements use IF NOT EXISTS / ON CONFLICT.
#
# Usage:
#   python run_schema.py
#
# Or trigger via GitHub Actions: "Run Schema (one-shot)" workflow (manual dispatch).
#
# Environment Variables Required:
#   SUPABASE_USER         Supabase PostgreSQL user (postgres.{project_id})
#   SUPABASE_DB_PASSWORD  Supabase database password
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.7.0   2026-08-17  Claude      Index hygiene (user: "apply the fixes if the database will let you"). Drop five
#                                 IDENTICAL duplicate indexes found by the Supabase performance linter and confirmed
#                                 against 87 days of pg_stat_user_indexes — a duplicate can never be chosen twice by
#                                 the planner but is maintained on every write. Add the one missing FK covering index
#                                 on scanner_snapshot_current(version_id). Supabase-managed schemas (auth/storage/
#                                 realtime) deliberately untouched. Ongoing drift is reported by the new weekly
#                                 run_db_index_audit.py rather than fixed blind.
# 1.6.0   2026-06-16  Alex Hind   x_publications table — dedup record for live X publications (publish_one_to_x skips
#                                 re-publishing a ticker within 12h). user 2026-06-16: duplicate publications.
# 1.5.0   2026-06-15  Alex Hind   signal_log: add analyst_signal + analyst_recommendation (broker recommendation, so the
#                                 X-draft tweet can surface it as a confirmation — user 2026-06-15).
# 1.3.0   2026-06-13  Alex Hind   signal_log: add vwap_pct (numeric) — % distance from intraday VWAP, shown on the X
#                                 post card (user 2026-06-13). Idempotent ADD COLUMN IF NOT EXISTS.
# 1.4.0   2026-06-13  Alex Hind   hvf_suppressed_log table — invariant-rejected HVF results logged for reporting
#                                 (user 2026-06-13), replacing the Slack alert for that bad-data class.
# 1.0.0   2026-06-02  Alex Hind   Initial build. Idempotent migrations for signal_log, positions, macro_snapshot,
#                                 hvf_scan_log, and epic_lookup tables.
# 1.2.0   2026-06-11  Alex Hind   missed_trade_log table — dedupes TRADEABLE SIGNAL NOT PLACED alerts: one row per (day,
#                                 ticker, direction, reason class), repeats bump occurrences.
# 1.1.0   2026-06-10  Alex Hind   working_orders table — pending HVF entry orders placed on IG (entry at H3 with
#                                 stop+target). Kept separate from positions: a pending order is NOT a position; putting
#                                 it in positions would make run_monitor falsely record it as closed. Status lifecycle
#                                 PENDING → FILLED/CANCELLED/EXPIRED.
# ======================================================================================================================

import os
import schema_once
from db_pool import get_db as _pool_get_db   # resilient session-pooler connection (timeout+retry)
import logging
import pg8000.native

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger("run_schema")

SUPABASE_HOST = "aws-0-eu-west-1.pooler.supabase.com"

# ----------------------------------------------------------------------------------------------------------------------
# Migrations — applied in order, each is idempotent
# ----------------------------------------------------------------------------------------------------------------------

MIGRATIONS = [

    # ── signal_log: columns written by signals.py but missing from live table ──
    #
    # signals.py INSERT targets these columns; without them every session scan
    # raises a column-not-found error and the signal row is never written.

    (
        "signal_log: add call_put_ratio",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS call_put_ratio numeric"
    ),
    (
        "signal_log: add primary_count",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS primary_count integer"
    ),
    (
        "signal_log: add direction",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS direction text"
    ),
    (
        "signal_log: add pa_verdict",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS pa_verdict text"
    ),
    (
        # user 2026-06-13: % distance from intraday VWAP, shown on the X post card.
        "signal_log: add vwap_pct",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS vwap_pct numeric"
    ),

    # ── signal_log: columns read by run_daily_report.py but missing from table ──
    #
    # Daily report's fetch_signal_log() queries these columns for the
    # "Notable Moves Not Traded" section. Without them the nightly report crashes.

    (
        "signal_log: add adx_signal",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS adx_signal text"
    ),
    (
        "signal_log: add analyst_signal (broker recommendation — user 2026-06-15)",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS analyst_signal text"
    ),
    (
        "signal_log: add analyst_recommendation (broker consensus key)",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS analyst_recommendation text"
    ),
    (
        "signal_log: add obv_signal",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS obv_signal text"
    ),
    (
        "signal_log: add volume_signal",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS volume_signal text"
    ),
    (
        "signal_log: add volume_ratio",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS volume_ratio numeric"
    ),

    # ── signal_log: HVF columns (added 2026-06-04) ────────────────────────────────────────────────────────────────────
    (
        "signal_log: add hvf_type",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS hvf_type text"
    ),
    (
        "signal_log: add hvf_signal",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS hvf_signal text"
    ),
    (
        "signal_log: add hvf_h3_level",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS hvf_h3_level numeric"
    ),
    (
        "signal_log: add hvf_stop_level",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS hvf_stop_level numeric"
    ),
    (
        "signal_log: add hvf_target",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS hvf_target numeric"
    ),
    (
        "signal_log: add hvf_risk_reward",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS hvf_risk_reward numeric"
    ),
    (
        "signal_log: add hvf_quality",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS hvf_quality integer"
    ),

    # ── signal_log: pa_score numeric (added 2026-06-04) ───────────────────────────────────────────────────────────────
    (
        "signal_log: add pa_score",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS pa_score numeric"
    ),

    # ── signal_log: new primary signal columns (added 2026-06-04) ─────────────────────────────────────────────────────
    # ADX directional primary (distinct from adx_signal which records strength)
    (
        "signal_log: add adx_dir",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS adx_dir text"
    ),
    # Opening Range Breakout
    (
        "signal_log: add orb_signal",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS orb_signal text"
    ),
    (
        "signal_log: add orb_dir",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS orb_dir text"
    ),
    # 52-week high/low breakout
    (
        "signal_log: add week52_signal",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS week52_signal text"
    ),
    (
        "signal_log: add week52_dir",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS week52_dir text"
    ),

    # ── signal_log: sector alignment columns (added 2026-06-04) ───────────────────────────────────────────────────────
    (
        "signal_log: add sector_etf",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS sector_etf text"
    ),
    (
        "signal_log: add sector_dir",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS sector_dir text"
    ),

    # ── signal_log: director cluster strong flag (added 2026-06-05) ───────────────────────────────────────────────────
    (
        "signal_log: add director_cluster_strong",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS director_cluster_strong boolean"
    ),

    # ── signal_log: elite senator / POTUS primary columns (added 2026-06-05) ──
    (
        "signal_log: add elite_senate_primary",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS elite_senate_primary boolean"
    ),
    (
        "signal_log: add elite_senator_name",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS elite_senator_name text"
    ),
    (
        "signal_log: add potus_primary",
        "ALTER TABLE signal_log ADD COLUMN IF NOT EXISTS potus_primary boolean"
    ),

    # ── senator_scores: add win_rate index for elite query performance ────────────────────────────────────────────────
    (
        "senator_scores: index on win_rate",
        "CREATE INDEX IF NOT EXISTS idx_senator_scores_win_rate ON senator_scores(win_rate DESC)"
    ),

    # ── hvf_scan_log table (added 2026-06-05) ─────────────────────────────────────────────────────────────────────────
    (
        "create hvf_scan_log",
        """CREATE TABLE IF NOT EXISTS hvf_scan_log (
            id              uuid primary key default gen_random_uuid(),
            scan_time       text not null,
            ticker          text not null,
            index_name      text,
            hvf_type        text,
            hvf_signal      text,
            hvf_timeframe   text,
            pattern_quality integer,
            risk_reward     numeric,
            entry_level     numeric,
            stop_level      numeric,
            target          numeric,
            recorded_at     timestamptz default now()
        )"""
    ),

    # ── working_orders table (added 2026-06-10) ───────────────────────────────────────────────────────────────────────
    # Pending HVF entry orders on IG. NOT positions — run_monitor must never see
    # these in the positions table or it would falsely log them as closed trades.
    # Lifecycle: PENDING → FILLED (reconcile inserts the positions row) /
    #            CANCELLED / EXPIRED. Caps count today's PENDING rows.
    (
        "create working_orders",
        """CREATE TABLE IF NOT EXISTS working_orders (
            id              bigserial primary key,
            deal_ref        text,
            deal_id         text unique,
            user_id         text not null,
            ticker          text not null,
            epic            text not null,
            direction       text not null,
            size            numeric not null,
            entry_level     numeric not null,
            stop_level      numeric,
            limit_level     numeric,
            otype           text,
            hvf_type        text,
            status          text not null default 'PENDING',
            paper_trade     boolean default false,
            session         text,
            signal_summary  text,
            good_till       timestamptz,
            placed_at       timestamptz default now(),
            updated_at      timestamptz default now(),
            filled_at       timestamptz,
            fill_deal_id    text,
            notes           text,
            proximity_pct   numeric
        )"""
    ),
    (
        # Per-user Pre-order proximity band (user 2026-08-03, P-75): idempotent add for existing tables —
        # records the placement band a WATCHING row was queued under so reconcile promotes it consistently.
        "working_orders: add proximity_pct",
        "ALTER TABLE working_orders ADD COLUMN IF NOT EXISTS proximity_pct numeric"
    ),
    (
        # ── user_profiles.login: the web login ↔ trading profile binding (2026-09-12) ──────────────
        #
        # There are TWO user registries and, until now, NO join between them: `user_profiles` holds the
        # trading identities (Owner / Wife / Son) and the web app holds the logins (Alex, Carl, Rich,
        # Red7dp, KathrynH). `user_profiles.name` is "Owner", not "Alex", so nothing in the data said
        # which login may act on which account -- the single binding existed only as a hard-coded UUID
        # in ig_shim and run_session.
        #
        # That is the same defect one level up from the one this change set fixes: a fact about the
        # system living in code, where adding a user means editing Python. It is now data.
        #
        # NULL means DELIBERATELY UNBOUND -- nobody may act on that profile. Wife and Son are unbound
        # (both carry PLACEHOLDER IG account ids), which preserves the rule ig_shim already stated:
        # "unknown profiles are deliberately unmanaged until an explicit binding is added".
        "user_profiles: add login binding",
        "ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS login text"
    ),
    (
        # Backfill the ONE binding that already existed in code, and only that one. Idempotent, and it
        # never overwrites a binding an administrator has since set.
        "user_profiles: bind the Owner profile to its web login",
        "UPDATE user_profiles SET login = 'Alex' "
        "WHERE id = '770a76b5-0e84-460b-b575-186c724dabdd' AND login IS NULL"
    ),
    # REMOVED 2026-09-13: "user_profiles: one profile per login" declared
    #     CREATE UNIQUE INDEX user_profiles_login_uniq ON user_profiles (login) WHERE login IS NOT NULL
    # on the reasoning that one login owning two profiles would merge two accounts' money totals.
    #
    # That forbids a case the account owner requires: A PERSON MAY HOLD MORE THAN ONE ACCOUNT, and that
    # was settled several sessions ago. Measured 2026-09-12 against live Supabase: the index does NOT
    # exist (user_profiles carries only the id PK and the ig_account_id UNIQUE), so the declaration had
    # never taken effect -- but run_schema is invoked by seven workflows, and the next run would have
    # created it and silently re-imposed one-account-per-login.
    #
    # The merged-totals worry is real and is answered by REPORTING PER ACCOUNT, never by making the
    # second account unrepresentable. account_scope.profile_ids() already returns a list for this reason.
    # Do not re-add this index. See docs/ACCOUNT_ISOLATION_ARCHITECTURE.md finding 2.
    (
        # Owner-scoped Let Winners Run binding (user 2026-08-22). ig_shim created these at RUNTIME, with a
        # DDL statement on the order-placement path, and they were declared in no schema file at all -- so a
        # database rebuilt from the schema of record had no column the working-order INSERT names, and that
        # INSERT sits inside a "never raises" handler that only logs. The failure mode was a live IG order
        # with no working_orders row. Declared here so the runtime DDL is a redundant safety net, not the
        # only thing standing between a placed order and its record.
        "working_orders: add Let Winners Run owner binding",
        "ALTER TABLE working_orders ADD COLUMN IF NOT EXISTS lwr_owner_login text"
    ),
    (
        "working_orders: add Let Winners Run account fingerprint",
        "ALTER TABLE working_orders ADD COLUMN IF NOT EXISTS lwr_account_fingerprint text"
    ),
    (
        "positions: add Let Winners Run owner binding",
        "ALTER TABLE positions ADD COLUMN IF NOT EXISTS lwr_owner_login text"
    ),
    (
        "positions: add Let Winners Run account fingerprint",
        "ALTER TABLE positions ADD COLUMN IF NOT EXISTS lwr_account_fingerprint text"
    ),
    # P-70 (2026-12-06): close logging safe to repeat, and originals kept by the history repair.
    (
        "trade_log: add IG position deal id",
        "ALTER TABLE trade_log ADD COLUMN IF NOT EXISTS deal_id text"
    ),
    (
        "trade_log: add IG close deal id",
        "ALTER TABLE trade_log ADD COLUMN IF NOT EXISTS close_deal_id text"
    ),
    (
        "trade_log: add repair_original",
        "ALTER TABLE trade_log ADD COLUMN IF NOT EXISTS repair_original text"
    ),
    (
        "daily_pnl: add repair_original",
        "ALTER TABLE daily_pnl ADD COLUMN IF NOT EXISTS repair_original text"
    ),
    (
        "working_orders: index on status",
        "CREATE INDEX IF NOT EXISTS idx_working_orders_status ON working_orders(status)"
    ),
    (
        "working_orders: index on ticker + placed_at",
        "CREATE INDEX IF NOT EXISTS idx_working_orders_ticker_placed ON working_orders(ticker, placed_at DESC)"
    ),
    # ── hvf_watch_state — stores last-posted HVF watch fingerprint for dedup ──
    (
        "create hvf_watch_state",
        """CREATE TABLE IF NOT EXISTS hvf_watch_state (
            id          bigserial primary key,
            key         text not null unique,
            fingerprint text not null,
            posted_at   timestamptz default now()
        )"""
    ),
    # ── data_quality_log — nightly Yahoo-vs-IG price audit (user 2026-06-12) ──
    (
        "create data_quality_log",
        """CREATE TABLE IF NOT EXISTS data_quality_log (
            id                  bigserial primary key,
            audit_date          date not null default current_date,
            ticker              text not null,
            days_compared       integer,
            close_max_dev_pct   numeric,
            phantom_high_wicks  integer,
            phantom_low_wicks   integer,
            verdict             text,
            detail              text,
            created_at          timestamptz default now(),
            unique (audit_date, ticker)
        )"""
    ),
    # ── hvf_suppressed_log — HVF results the runtime invariant guard rejected (user
    #    2026-06-13). Bad-data setups (e.g. absurd R:R from near-zero risk) that were
    #    never posted/traded; logged here for periodic reporting INSTEAD of a Slack
    #    #alerts ping (which was just noise). ──
    (
        "create hvf_suppressed_log",
        """CREATE TABLE IF NOT EXISTS hvf_suppressed_log (
            id            bigserial primary key,
            suppressed_at timestamptz default now(),
            ticker        text not null,
            hvf_timeframe text,
            hvf_type      text,
            risk_reward   numeric,
            violations    text
        )"""
    ),
    # ── ig_validation_log — daily cache of IG pivot validation results so the
    #    2-hourly watches reuse one fetch per ticker per day (allowance budget) ──
    (
        "create ig_validation_log",
        """CREATE TABLE IF NOT EXISTS ig_validation_log (
            id            bigserial primary key,
            trade_date    date not null default current_date,
            ticker        text not null,
            ig_validated  boolean,
            mismatch      text,
            entry_level   numeric,
            stop_level    numeric,
            target        numeric,
            risk_reward   numeric,
            created_at    timestamptz default now(),
            unique (trade_date, ticker)
        )"""
    ),
    # ── missed_trade_log — dedupes TRADEABLE-SIGNAL-NOT-PLACED alerts ─────────────────────────────────────────────────
    # One row per (day, ticker, direction, reason class). First occurrence posts
    # a full #alerts message with corrective action; repeats only bump the
    # counter. Session close posts one summary of the day's rows.
    (
        "create missed_trade_log",
        """CREATE TABLE IF NOT EXISTS missed_trade_log (
            id             bigserial primary key,
            trade_date     date not null default current_date,
            ticker         text not null,
            direction      text not null,
            reason_class   text not null,
            last_reason    text,
            signal_summary text,
            occurrences    integer not null default 1,
            first_seen     timestamptz default now(),
            last_seen      timestamptz default now(),
            unique (trade_date, ticker, direction, reason_class)
        )"""
    ),
    # P-154: the once-a-day "order NOT placed" email is claimed here (set when the send starts, cleared when it did not
    # go), so `occurrences` stays a pure count. P-370 moved the claim to missed_trade_email below; these two columns are no
    # longer written. Applied to the live database 2026-12-21 (Data Quality Audit run 50912170199 log).
    (
        "missed_trade_log: add email_claimed_at",
        "ALTER TABLE missed_trade_log ADD COLUMN IF NOT EXISTS email_claimed_at timestamptz"
    ),
    (
        "missed_trade_log: add email_sent_at",
        "ALTER TABLE missed_trade_log ADD COLUMN IF NOT EXISTS email_sent_at timestamptz"
    ),
    # P-370: the order-not-placed email claim, one per day, setup AND account holder. missed_trade_log is one row per
    # setup whoever the holder, so a claim there let one holder's email stop another's. user_id '' = no holder.
    # Apply before the code that claims here (until then the code sends, deduplicated per process, and logs why).
    (
        "create missed_trade_email",
        """CREATE TABLE IF NOT EXISTS missed_trade_email (
            trade_date     date not null,
            ticker         text not null,
            direction      text not null,
            reason_class   text not null,
            user_id        text not null,
            claimed_at     timestamptz,
            sent_at        timestamptz,
            primary key (trade_date, ticker, direction, reason_class, user_id)
        )"""
    ),
    (
        "missed_trade_email: row level security",
        "ALTER TABLE missed_trade_email ENABLE ROW LEVEL SECURITY"
    ),
    # ── x_publications — dedup record for LIVE X (Twitter) publications (added 2026-06-16) ──
    # publish_one_to_x.py records each live X publication here and skips re-publishing the same
    # ticker within 12h (user 2026-06-16: duplicate publications). The module also creates this
    # table defensively, so it works even if this migration hasn't been run.
    (
        "create x_publications",
        """CREATE TABLE IF NOT EXISTS x_publications (
            id           bigserial primary key,
            ticker       text not null,
            tweet_id     text,
            published_at timestamptz default now()
        )"""
    ),
    (
        "x_publications: index on ticker + time",
        "CREATE INDEX IF NOT EXISTS idx_x_pub_ticker_time ON x_publications(ticker, published_at DESC)"
    ),

    # ── price_history — golden daily OHLCV per instrument (added 2026-06-29) ──
    # The authoritative price store. price_store.py + price_audit.py also create these defensively, so
    # they work even if this migration hasn't been run. (ticker, bar_date) PK serves the charts'
    # single-instrument range scans AND the audit's per-day cross-instrument scans; source + recorded_at
    # / updated_at make every price traceable.
    (
        "create price_history",
        """CREATE TABLE IF NOT EXISTS price_history (
            ticker      text             NOT NULL,
            bar_date    date             NOT NULL,
            open        double precision,
            high        double precision,
            low         double precision,
            close       double precision,
            volume         bigint,
            source         text             NOT NULL,
            double_checked boolean          NOT NULL DEFAULT false,
            recorded_at    timestamptz      NOT NULL DEFAULT now(),
            updated_at     timestamptz      NOT NULL DEFAULT now(),
            PRIMARY KEY (ticker, bar_date)
        )"""
    ),
    (
        "price_history: add double_checked (legacy tables)",
        "ALTER TABLE price_history ADD COLUMN IF NOT EXISTS double_checked boolean NOT NULL DEFAULT false"
    ),
    (
        # Owner 2026-10-18 ("yes"): room for more instruments on the 500 MB free tier. This (ticker, bar_date
        # DESC) index duplicated the primary key (62 MB). MEASURED with it dropped inside rolled-back
        # transactions: every live read shape unchanged within a few ms, except server.py's `distinct on`
        # source lookup (12x slower), rewritten to a per-ticker LIMIT 1 first (identical rows, 1,767 tickers).
        "price_history: drop duplicate index on ticker + date desc",
        "DROP INDEX CONCURRENTLY IF EXISTS idx_price_history_ticker_date"   # no table lock: waits for readers, blocks none
    ),
    (
        "price_history: index on bar_date",
        "CREATE INDEX IF NOT EXISTS idx_price_history_bar_date ON price_history(bar_date)"
    ),
    # Every change to a bar stamps updated_at, whoever makes it (owner 2026-10-21: read files, not the
    # database). The bars file reads only rows stamped since it was built, so a write that does not stamp is a
    # change the file never sees. price_store.py stamps its own writes; a hand-written SQL fix did not --
    # MEASURED 2026-10-21 in a rolled-back transaction: `update price_history set high = high` left
    # updated_at unchanged. Plain `=` assignment, not `:=`, which pg8000 would read as a parameter.
    (
        "price_history: function that stamps updated_at",
        """CREATE OR REPLACE FUNCTION price_history_stamp_updated_at() RETURNS trigger
           LANGUAGE plpgsql AS $$
           BEGIN
               NEW.updated_at = now();
               RETURN NEW;
           END $$"""
    ),
    (
        # Created only when absent: CREATE OR REPLACE TRIGGER would take a SHARE ROW EXCLUSIVE lock on
        # price_history on every run of this script, including while the price refresh is writing.
        "price_history: trigger that stamps updated_at on every update",
        """DO $$
           BEGIN
               IF NOT EXISTS (SELECT 1 FROM pg_trigger
                              WHERE tgname = 'price_history_stamp_updated_at'
                                AND tgrelid = 'price_history'::regclass) THEN
                   CREATE TRIGGER price_history_stamp_updated_at
                       BEFORE UPDATE ON price_history
                       FOR EACH ROW EXECUTE FUNCTION price_history_stamp_updated_at();
               END IF;
           END $$"""
    ),
    (
        "create price_audit_log",
        """CREATE TABLE IF NOT EXISTS price_audit_log (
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
    ),

    # Scanner publication metadata. The large immutable JSON objects live in a PRIVATE Supabase Storage
    # bucket; these two tables provide an atomic current-version pointer and an auditable version history.
    (
        "create scanner_snapshot_versions",
        """CREATE TABLE IF NOT EXISTS scanner_snapshot_versions (
            id              bigserial primary key,
            generated_utc   timestamptz not null,
            object_path     text not null unique,
            sha256          text not null,
            record_count    integer not null check (record_count >= 0),
            byte_count      bigint not null check (byte_count > 0),
            schema_version  integer not null default 1,
            source          text not null default 'unknown',
            published_at    timestamptz not null default now()
        )"""
    ),
    (
        "scanner snapshot: index generated time",
        "CREATE INDEX IF NOT EXISTS idx_scanner_snapshot_generated ON scanner_snapshot_versions(generated_utc DESC)"
    ),
    (
        "create scanner_snapshot_current",
        """CREATE TABLE IF NOT EXISTS scanner_snapshot_current (
            singleton   boolean primary key default true check (singleton),
            version_id  bigint not null references scanner_snapshot_versions(id),
            updated_at  timestamptz not null default now()
        )"""
    ),
    # ── Index hygiene, 2026-08-17 (user: "apply the fixes if the database will let you") ──────────────
    # Supabase's performance linter found five pairs of IDENTICAL indexes. A duplicate earns nothing:
    # the planner can only use one, while EVERY insert and update has to maintain both. Verified over
    # 87 days of pg_stat_user_indexes before dropping, and in each pair the one dropped is the one with
    # ZERO scans (where both were unused the better-named survivor was kept). None of these is created
    # anywhere in this file, so re-running the migration will not resurrect them.
    #
    # Deliberately NOT touched: everything in the auth/storage/realtime schemas. Those are Supabase's
    # own, several are also flagged unused, and they are not ours to manage. Nor the remaining unused
    # PUBLIC indexes (idx_senator_scores_win_rate, idx_scanner_snapshot_generated, idx_positions_epic,
    # idx_social_mentions_author) -- ~56 kB between them, two of them created by this very file, and
    # "unused for 87 days" is not the same as "never needed" for a rarely-hit query path. They are
    # reported weekly by run_db_index_audit.py instead of being guessed at.
    (
        "index hygiene: drop duplicate index signal_log(ticker)",          # keeps idx_signal_log_ticker
        "DROP INDEX IF EXISTS idx_signal_ticker"                            # 2456 kB, the largest of the set
    ),
    (
        "index hygiene: drop duplicate index positions(user_id)",          # keeps idx_positions_user_id
        "DROP INDEX IF EXISTS idx_positions_user"
    ),
    (
        "index hygiene: drop duplicate index trade_log(user_id)",          # keeps idx_trade_log_user_id
        "DROP INDEX IF EXISTS idx_trade_log_user"
    ),
    (
        "index hygiene: drop duplicate index trade_log(closed_at)",        # keeps idx_trade_log_closed_at
        "DROP INDEX IF EXISTS idx_trade_log_closed"
    ),
    (
        "index hygiene: drop duplicate index social_mentions(tickers_found)",  # keeps idx_social_mentions_tickers
        "DROP INDEX IF EXISTS idx_social_tickers"
    ),
    (
        # Found by run_db_index_audit.py, not by Supabase's linter: idx_daily_pnl_user_date is byte-identical
        # to the index backing the UNIQUE(user_id, trade_date) constraint. The constraint index has to stay --
        # it enforces correctness, not just speed -- so the plain one is the redundant half.
        "index hygiene: drop duplicate index daily_pnl(user_id, trade_date)",
        "DROP INDEX IF EXISTS idx_daily_pnl_user_date"
    ),
    (
        # The linter's one MISSING index: a foreign key with no covering index makes the referenced-side
        # delete/update scan the whole child table, and cascades take a stronger lock while they do it.
        "index hygiene: cover scanner_snapshot_current.version_id FK",
        "CREATE INDEX IF NOT EXISTS idx_scanner_snapshot_current_version "
        "ON scanner_snapshot_current(version_id)"
    ),
    # ── Brute-force protection for /api/login (user 2026-08-18, SECURITY_RECOMMENDATIONS HIGH #1) ─────
    # api_login accepted unlimited password guesses: no per-IP cap, no per-account cap, no lockout, no
    # alert. Logins are guessable names (Alex, Owner, Rich) rather than emails, the site is now on a
    # stable public domain instead of a random tunnel hostname, and a successful guess reaches the order
    # path -- not just data.
    #
    # The counter has to be PERSISTED, not held in memory. The 2026-07-28 advice ("a small in-memory
    # counter is enough for a single-process app") is void: under CGI every request is a fresh Python
    # process, so an in-memory counter is created and destroyed inside one attempt. It counts to one
    # forever and looks like protection while providing none.
    (
        "create login_attempts (persisted brute-force counter)",
        """CREATE TABLE IF NOT EXISTS login_attempts (
            ip             text        not null,
            name           text        not null,
            attempts       integer     not null default 0,
            first_attempt  timestamptz not null default now(),
            last_attempt   timestamptz not null default now(),
            locked_until   timestamptz,
            primary key (ip, name)
        )"""
    ),
    (
        # Sweeping expired locks and counting a burst across many usernames from one IP both scan by
        # time, not by the primary key.
        "login_attempts: index last_attempt",
        "CREATE INDEX IF NOT EXISTS idx_login_attempts_last ON login_attempts(last_attempt DESC)"
    ),

    # ── epic_lookup_removed: rows get_epic's removal path keeps (live shape, 2026-11-22: all nullable, no key) ──
    # P-25. instrument-master clears a row with cleared_at; get_epic Step 1c reads the uncleared ones. NO primary key.
    (
        "epic_lookup_removed: create",
        "CREATE TABLE IF NOT EXISTS epic_lookup_removed (ticker text, epic text, description text, currency text, "
        "market_type text, last_seen timestamptz, removed_at timestamptz, reason text)"
    ),
    (
        "epic_lookup_removed: row level security",
        "ALTER TABLE epic_lookup_removed ENABLE ROW LEVEL SECURITY"
    ),
    (
        "epic_lookup_removed: add cleared_at, cleared_note",
        "ALTER TABLE epic_lookup_removed ADD COLUMN IF NOT EXISTS cleared_at timestamptz, "
        "ADD COLUMN IF NOT EXISTS cleared_note text"
    ),
    (
        "epic_lookup_removed: index uncleared by ticker",
        "CREATE INDEX IF NOT EXISTS epic_lookup_removed_ticker_open_idx ON epic_lookup_removed (ticker, removed_at DESC) "
        "WHERE cleared_at IS NULL"
    ),

    # Non-null = get_epic refuses this ticker (reason and date). Release: set it back to null (docs/OPS_RUNBOOK.md).
    (
        "epic_lookup: add order_hold",
        "ALTER TABLE epic_lookup ADD COLUMN IF NOT EXISTS order_hold text"
    ),
    # A held row moved out of epic_lookup keeps its hold here while uncleared (docs/OPS_RUNBOOK.md).
    (
        "epic_lookup_removed: add order_hold",
        "ALTER TABLE epic_lookup_removed ADD COLUMN IF NOT EXISTS order_hold text"
    ),

    # What IG answered about each scanned (ticker, epic) pair (run_ig_listing_evidence.py): a stored code checked
    # ('listed', 'code_unknown') or, with none, a search ('found', 'not_found', 'refused'; epic '' when there is none).
    # verdict 'proven' counts only while checked_at is at most 8 days old; 'person' needs a person. A failed attempt sets
    # only attempted_at and last_error.
    (
        "ig_listing_evidence: create",
        "CREATE TABLE IF NOT EXISTS ig_listing_evidence (ticker text NOT NULL, epic text NOT NULL, "
        "attempted_at timestamptz NOT NULL, checked_at timestamptz, outcome text NOT NULL CHECK (outcome IN "
        "('listed', 'code_unknown', 'found', 'not_found', 'refused', 'error')), verdict text CHECK (verdict IN "
        "('proven', 'person')), ig_name text, ig_type text, ig_currency text, ig_unit text, ig_status text, "
        "bid numeric, offer numeric, closes text, matched_close numeric, price_scale numeric, our_name text, "
        "our_name_source text, price_ok boolean, market_ok boolean, type_ok boolean, name_ok boolean, terms text, "
        "why text, last_error text, PRIMARY KEY (ticker, epic))"
    ),
    # The proof's listing rule (P-204): the code does not expire and IG's market status is not OFFLINE. Nullable: a row
    # checked before this column existed has none, and a null is never proof (identity_verdict needs True).
    (
        "ig_listing_evidence: add listing_ok",
        "ALTER TABLE ig_listing_evidence ADD COLUMN IF NOT EXISTS listing_ok boolean"
    ),
    (
        "ig_listing_evidence: row level security",
        "ALTER TABLE ig_listing_evidence ENABLE ROW LEVEL SECURITY"
    ),

]


# ----------------------------------------------------------------------------------------------------------------------
# Runner
# ----------------------------------------------------------------------------------------------------------------------

# Every migration re-runs on every job, and DDL takes an exclusive lock even when there is nothing to change. Waiting
# behind a long read of the same table, it sat past the client's socket timeout and the dead connection failed every
# later statement: Morning Chain 2026-10-23 04:03:54, `ALTER TABLE price_history` behind step 1b's price-file read
# (04:03:44-04:04:25), 18 failed, the chain stopped. While queued it also blocks every other reader of the table, the
# website included. So a statement gives up the lock wait after LOCK_TIMEOUT, cleanly (Postgres 55P03, connection
# intact), and is retried.
LOCK_TIMEOUT = "5s"
LOCK_RETRIES = 12          # x LOCK_RETRY_WAIT: up to ~3 minutes for a busy table
LOCK_RETRY_WAIT = 10


def _lock_timed_out(exc) -> bool:
    return "55P03" in str(exc) or "lock timeout" in str(exc)


def _apply(conn, name, sql, sleep=None):
    import time
    for attempt in range(LOCK_RETRIES + 1):
        try:
            return conn.run(sql)
        except Exception as e:
            if not _lock_timed_out(e) or attempt == LOCK_RETRIES:
                raise
            log.warning(f"  WAIT {name} — table busy, retry {attempt + 1}/{LOCK_RETRIES} in {LOCK_RETRY_WAIT}s")
            (sleep or time.sleep)(LOCK_RETRY_WAIT)


# Each migration is applied ONCE and recorded here, by name and the hash of its SQL (a changed statement runs again).
# Re-running every statement on every job made Supabase's REST layer reload its schema cache each time -- its
# pgrst_ddl_watch event trigger fires on ANY DDL, a no-op `ADD COLUMN IF NOT EXISTS` included (MEASURED 2026-10-23:
# 0 reloads in 20 s idle, 1 in the 20 s after one no-op ALTER) -- 516 reloads in 24.7 h, each returning the
# timezone list: 1.71 GB/30d of egress, 7%. SCHEMA_REAPPLY=1 runs every statement regardless.
# The record lives in schema_once (shared with every module's own schema statements).


def main():
    log.info(f"Connecting to {SUPABASE_HOST}...")
    conn = _pool_get_db()
    conn.run(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
    done = dict(schema_once.applied(conn, fresh=True))
    if os.environ.get("SCHEMA_REAPPLY") == "1":
        done = {}

    ok = failed = skipped = 0
    for name, sql in MIGRATIONS:
        h = schema_once.sql_hash(sql)
        if done.get(name) == h:
            skipped += 1
            continue
        try:
            _apply(conn, name, sql)
            schema_once.record(conn, name, h)
            log.info(f"  OK  {name}")
            ok += 1
        except Exception as e:
            log.error(f"FAIL  {name} — {e}")
            failed += 1

    conn.close()
    log.info(f"Schema run complete: {ok} applied, {skipped} already applied, {failed} failed")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
