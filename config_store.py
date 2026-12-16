# ======================================================================================================================
# File:         config_store.py
# Author:       Alex Hind
# Created:      2026-07-03
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Runtime application configuration in Supabase (user 2026-07-03, Application Focus - Configuration). Lives in the DB
# (not a file) so BOTH the local web server and the GitHub-Actions sessions read the same switches.
#
# Primary use: per-source trade-execution toggles ("exec_AUS_MONITOR" = 'false' stops that monitor placing trades —
# scanning/reporting continue). Enforced at the two order entry points in ig_shim (open_trade and
# place_hvf_order_from_sig), so every source — session monitors, the web bridge — passes through the same gate.
# Missing key = enabled (default true); the direction/location filters and the exec switch FAIL OPEN on a DB error so a
# Supabase blip cannot silently stop trading. The MARKET gate (Markets Admin deny-list) FAILS CLOSED (owner 2026-12-11,
# P-118: new orders must not go in when it cannot be read), and the web Config tab records who flipped what.
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.1.0   2026-07-06  Alex Hind   (user 2026-07-06) get_x_hvf_markets (morning HVF tweet markets); .DE + ^GDAXI
#                                 Location -> Germany. (Scanner-hide filter reverted same day: filters gate trading only.)
# 1.0.0   2026-07-03  Alex Hind   Initial build — app_config table, get/set, monitor_enabled gate.
# ======================================================================================================================

import logging
import os

log = logging.getLogger("config_store")

_DDL = ("create table if not exists app_config ("
        "key text primary key, value text not null, "
        "updated_by text, updated_at timestamptz not null default now())")
_schema_ready = False

# The momentum trade-execution sources the Config tab offers (the *_MONITOR sessions). The squeeze
# bridge (WEB_BRIDGE) is gated separately in Trading (Squeeze) — user 2026-07-03: not in Momentum.
EXEC_SOURCES = ["AUS_MONITOR", "UK_MONITOR", "US_MONITOR"]
# Manual IG orders from the website (WEB_MANUAL). Off 2026-08-20 (owner: "Disable Pre-orders to my IG for every
# user"); ON again 2026-10-10 for the Scanner's "Create an order" button -- owner chose "Re-enable, report levels".
PREORDERS_TO_IG_ENABLED = True
EXEC_DESCRIPTIONS = {
    "AUS_MONITOR": "Automatic trading in the Australian session (AUS equity market + overnight FX/commodities)",
    "UK_MONITOR":  "Automatic trading in the UK session (FTSE 100/250 equities)",
    "US_MONITOR":  "Automatic trading in the US session (NASDAQ / S&P 500 equities, every 5 minutes)",
}


class ConfigUnreadable(RuntimeError):
    """get_value(strict=True) could not read app_config (database unreachable, pool full, bad query). Distinct from an
    empty or missing key, which is a normal read."""


# Prefix of every refusal made because the market gate could not be read or decided (owner 2026-12-11, P-118).
# notify classifies on it (MARKET_GATE) and ig_shim logs at ERROR when a reason starts with it.
GATE_FAIL_CLOSED = "market gate failed closed"
# A ticker that is in no scanned market is a FIXED state, not a failed read (owner 2026-12-14, answer "a", P-140): it is
# refused for orders, with this wording, which notify classifies as NO_MARKET. Markets Admin cannot switch it, so
# nothing is retried. Build the reason with no_market_reason().
NO_MARKET_NEEDLE = "not in any scanned market"


def no_market_reason(ticker: str) -> str:
    return f"market of {ticker} unknown: {NO_MARKET_NEEDLE}, Markets Admin cannot switch it"


def _ensure(db):
    global _schema_ready
    # HVF_WEB_TIER (set only by cgi-bin/app.py, the IONOS adapter, 2026-10-09): the website does not run
    # schema DDL. MEASURED: ~20 create/alter-if-not-exists statements per web process start. The GitHub
    # jobs own the schema and still run it; the tables exist (they are read on every page load).
    if not _schema_ready and os.environ.get("HVF_WEB_TIER") != "1":
        import schema_once   # once across every job, not per process (174 runs 2026-10-23 -> 10-26)
        schema_once.ensure(db, "config_store.app_config", _DDL)
    _schema_ready = True


def _request_settings():
    """All of app_config, read ONCE per web request (2026-10-09). MEASURED: one Scanner page load issued 20
    single-key lookups. Memoised on flask.g, so it lives exactly one request -- a setting changed by an
    admin (an exec kill switch included) applies on the very next request, never minutes later. Outside a
    request (GitHub Actions jobs, the Order Bridge) this returns None and get_value reads as before."""
    try:
        from flask import g, has_request_context
    except Exception:
        return None
    if not has_request_context():
        return None
    cached = getattr(g, "_app_config_all", None)
    if cached is not None:
        return cached
    from db_pool import get_db
    db = get_db()
    try:
        _ensure(db)
        cached = {k: v for k, v in (db.run("select key, value from app_config") or [])}
    finally:
        db.close()
    g._app_config_all = cached
    return cached


def get_value(key: str, default: str = "", strict: bool = False) -> str:
    """Read one app_config value. A read error returns `default` (logged), unless strict=True (owner 2026-12-11, P-118:
    a caller that must not act on a guess): then it raises ConfigUnreadable naming the real cause. A missing key is a
    normal read in both modes."""
    try:
        settings = _request_settings()
        if settings is not None:
            return settings.get(key, default)
    except Exception as e:
        if strict:
            raise ConfigUnreadable(f"app_config '{key}' unreadable: {type(e).__name__}: {e}") from e
        log.warning(f"config read failed for {key} (default '{default}'): {e}")
        return default
    try:
        from db_pool import get_db
        db = get_db()
        try:
            _ensure(db)
            rows = db.run("select value from app_config where key = :k", k=key)
            return rows[0][0] if rows else default
        finally:
            db.close()
    except Exception as e:
        if strict:
            raise ConfigUnreadable(f"app_config '{key}' unreadable: {type(e).__name__}: {e}") from e
        log.warning(f"config read failed for {key} (default '{default}'): {e}")
        return default


def set_value(key: str, value: str, updated_by: str = "") -> bool:
    try:
        from db_pool import get_db
        db = get_db()
        try:
            _ensure(db)
            db.run("insert into app_config (key, value, updated_by) values (:k,:v,:u) "
                   "on conflict (key) do update set value = excluded.value, "
                   "updated_by = excluded.updated_by, updated_at = now()",
                   k=key, v=value, u=updated_by)
            try:                               # keep this request's memo (if any) in step with the write
                from flask import g, has_request_context
                if has_request_context() and getattr(g, "_app_config_all", None) is not None:
                    g._app_config_all[key] = value
            except Exception:
                pass
            return True
        finally:
            db.close()
    except Exception as e:
        log.warning(f"config write failed for {key}: {e}")
        return False


def get_num(key: str, fallback):
    """Read a numeric app-config value (Supabase), falling back to the given default. So the engine —
    local AND GitHub Actions — reads the same value (user 2026-07-03 config-to-DB migration)."""
    v = get_value(key, "")
    if v == "":
        return fallback
    try:
        f = float(v)
        return int(f) if float(f).is_integer() else f
    except Exception:
        return fallback


# App-wide engine settings migrated from config.py (user 2026-07-03). key -> config.py fallback name.
# Read at the use sites via cfg_num(); editable in Configuration → Engine (admin).
APP_ENGINE_KEYS = {
    "wo_lifespan_days": 28,          # IG working-order lifespan (was good_till_days=4)
    "x_max_per_day": 2,              # live X publications per UTC day (user 2026-07-10: 5 -> 2)
    "superinvestor_lookback_days": 90,
    "min_senator_trades": 1,
    "spread_retry_attempts": 3,
    "spread_retry_wait_secs": 2,
    "bridge_min_quality": 50,        # min pattern Quality for the bridge to auto-load a setup
    "stop_amend_threshold": 0,       # Automated Stop-Loss Amendment: % of the profit run to lock into the
                                     # stop each monitor pass (0 = OFF). e.g. 50 keeps half the gain.
    # ── Let winners run, live (user 2026-08-17) ──────────────────────────────────────────────────────
    # NO app-level on/off here, deliberately. The switch is the PER-USER `let_winners_run` that already
    # exists under Configuration -> My Trading Filters, alongside `let_winners_run_trail` (the trailing
    # %). A second app-wide flag would let one setting silently override somebody's own choice, and the
    # first draft of this feature added exactly that before the user pointed out the gate was already
    # per user. Only the handover point lives here, because it is geometry rather than preference:
    "lwr_target_uplift_pct": 5,      # start trailing only once price is this % BEYOND the target. At
                                     # target x1.05 a 4% trail sits at target x1.008, so a trade that
                                     # would have closed at target cannot finish worse (user 2026-08-17:
                                     # "we increased target by 5% so that a 4% stop loss would not
                                     # materially affect the original trade").
}


def cfg_num(key: str, fallback=None):
    """App-wide engine setting with a code fallback (default from APP_ENGINE_KEYS if not given)."""
    return get_num(key, fallback if fallback is not None else APP_ENGINE_KEYS.get(key))


def get_engine_settings() -> dict:
    return {k: get_num(k, d) for k, d in APP_ENGINE_KEYS.items()}


def get_exec_flags() -> dict:
    """{source: bool} for every EXEC_SOURCES entry (missing key = enabled)."""
    flags = {s: True for s in EXEC_SOURCES}
    try:
        from db_pool import get_db
        db = get_db()
        try:
            _ensure(db)
            for k, v in (db.run("select key, value from app_config where key like 'exec_%'") or []):
                flags[k[5:]] = (str(v).lower() != "false")
        finally:
            db.close()
    except Exception as e:
        log.warning(f"exec flags read failed (all enabled): {e}")
    return flags


TRADE_FILTER_KEYS = {"directions": "trade_directions", "markets": "trade_markets", "locations": "trade_locations"}


def get_trade_filters() -> dict:
    """{directions:[...], markets:[...], locations:[...]} — empty list = no restriction (all allowed)."""
    out = {}
    for name, key in TRADE_FILTER_KEYS.items():
        v = get_value(key, "")
        out[name] = [x.strip() for x in v.split(",") if x.strip()] if (v and v != "ALL") else []
    return out


def get_disabled_markets(strict: bool = False) -> list:
    """Admin deny-list from the Markets (Admin) switch (user 2026-07-11): markets switched OFF for
    everyone. Unlike trade_markets (an owner allow-list), this is enforced in the order path so a
    disabled market is kept out of PROCESSING — not just hidden in the UI (user 2026-07-13).
    strict=True raises ConfigUnreadable when the list cannot be read (trade_allowed uses it)."""
    v = get_value("markets_disabled", "", strict=strict)
    return [x.strip() for x in v.split(",") if x.strip()]


def trade_allowed(direction: str = None, market: str = None, location: str = None) -> tuple:
    """Trade-filter gate (user 2026-07-03, Config tab): direction is BULL/BEAR; market/location as in
    the scanner. A missing/empty stored filter = allow all; unknown attribute values pass.
    A market in the admin deny-list (markets_disabled) is always blocked (user 2026-07-13).
    The MARKET check FAILS CLOSED (owner 2026-12-11, P-118): when `market` is given and the deny-list cannot be read,
    the order is refused with a reason starting GATE_FAIL_CLOSED that names the error's type (the reason reaches the page
    and an email, and a database error's text can carry the host or user; the full error is logged). The direction/location
    filters still fail OPEN on a read error. market=None skips the market check.
    Returns (allowed, reason)."""
    if market:
        # Admin market kill-switch first: a disabled market never reaches IG, regardless of the
        # owner allow-list below (user 2026-07-13 — keep filtered-out markets out of the order path).
        try:
            denied = get_disabled_markets(strict=True)
        except Exception as e:
            from log_mask import hide_in
            log.error(f"markets_disabled could not be read: {type(e).__name__}: {hide_in(e)}")
            # ConfigUnreadable wraps the driver's error: name that one.
            return False, (f"{GATE_FAIL_CLOSED}: market {market} not checked, the Markets Admin deny-list is "
                           f"unreadable ({type(e.__cause__ or e).__name__})")
        if market in denied:
            return False, f"market {market} is disabled (Markets Admin)"
    try:
        f = get_trade_filters()
        if direction and f["directions"] and direction not in f["directions"]:
            return False, f"direction {direction} not in allowed {f['directions']}"
        if market and f["markets"] and market not in f["markets"]:
            return False, f"market {market} not in allowed {f['markets']}"
        if location and f["locations"] and location not in f["locations"]:
            return False, f"location {location} not in allowed {f['locations']}"
    except Exception as e:
        log.warning(f"trade filters read failed (allowing): {e}")
    return True, ""


# Regional locations for index tickers (mirror hvf_web/build_snapshot._INDEX_REGION), user 2026-07-03.
_INDEX_REGION = {
    "SPX500": "US", "NASDAQ": "US", "^DJI": "US", "^RUT": "US", "^GSPTSE": "US", "^BVSP": "US", "^MXX": "US",
    "UK100": "Europe (West)", "^FTMC": "Europe (West)", "^GDAXI": "Germany", "^FCHI": "Europe (West)",
    "^STOXX50E": "Europe (West)", "^AEX": "Europe (West)", "^IBEX": "Europe (West)", "^SSMI": "Europe (West)",
    "JPN225": "Asia", "HK50": "Asia", "^AXJO": "Oceania", "^BSESN": "Asia", "^NSEI": "Asia", "^KS11": "Asia",
    "^TWII": "Asia", "^STI": "Asia", "000001.SS": "Asia",
}


def location_of_ticker(ticker: str) -> str:
    """Location bucket matching the web app (UK / US / FX / regional-index) for tickers at the order layer."""
    t = ticker or ""
    if ticker in _INDEX_REGION:
        return _INDEX_REGION[ticker]
    if "=X" in t or t in ("USDJPY", "GBPUSD", "EURUSD", "AUDUSD"):
        return "FX"
    if t.endswith(".L"):
        return "UK"
    if t.endswith(".DE"):
        return "Germany"          # German equities (user 2026-07-06: Location = Germany, Market = DAX)
    if t.endswith(".SS") or t.endswith(".HK") or t.endswith(".T") or t.endswith(".NS"):
        return "Asia"
    if t.endswith(".AX"):
        return "Oceania"
    # Euronext venues — Paris/Amsterdam/Milan/Brussels/Oslo/Lisbon/Dublin. MUST mirror
    # hvf_web/build_snapshot._location_of, which gained this branch with the Euronext universe
    # (user 2026-07-14). Without it every Euronext ticker fell through to "US" here while the web app
    # called it "Europe" — the order layer and the scanner disagreeing about the same instrument
    # (user 2026-07-17, P-27: UMG.AS).
    if t.endswith((".PA", ".AS", ".MI", ".BR", ".OL", ".LS", ".IR")):
        return "Europe"
    return "US"


def market_of_ticker(ticker: str):
    """The market of a ticker: the first market in run_hvf_report.UNIVERSE order that lists it (first wins, as in
    hvf_web/build_snapshot.py's record loop, so a share in two indices has one market). None if no market lists it."""
    from run_hvf_report import UNIVERSE
    for market, tickers in UNIVERSE.items():
        if ticker in tickers:
            return market
    return None


def monitor_enabled(session_name: str) -> bool:
    """The trade-execution gate for a source (session). Unknown/unset sources are ENABLED, and any
    DB failure fails OPEN — a config read error must never silently stop trading."""
    if not session_name:
        return True
    if session_name == "WEB_MANUAL" and not PREORDERS_TO_IG_ENABLED:
        return False
    return get_value(f"exec_{session_name}", "true").lower() != "false"


# Markets whose setups may be tweeted in the MORNING HVF batch (user 2026-07-06). Config -> X Posts.
X_HVF_MARKETS_DEFAULT = ["FTSE 100", "FTSE 250", "NASDAQ 100", "S&P 500"]


def get_x_hvf_markets() -> list:
    """Allowed markets for the morning HVF tweets. Unset (or a save that clears every box) falls back
    to the four defaults so the batch can never accidentally go silent (user 2026-07-06)."""
    v = get_value("x_hvf_markets", "")
    if v == "":
        return list(X_HVF_MARKETS_DEFAULT)
    picked = [x.strip() for x in v.split(",") if x.strip()]
    return picked or list(X_HVF_MARKETS_DEFAULT)
