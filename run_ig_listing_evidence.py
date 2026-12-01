"""What IG says about every scanned ticker. READ-ONLY on IG; writes only ig_listing_evidence (one row per ticker+epic).

A stored code (ig_shim.stored_epic) is read from IG ('listed', or 'code_unknown' on a 404). A ticker with none is searched
with ig_shim.get_epic(store=False) -- the one matcher, with no cache write, hold or alert -- and a candidate ('found') is
read the same way; otherwise 'not_found' (IG returned no market for the terms tried) or 'refused' (`why` says which check
and what IG returned). verdict is 'proven' only when ig_shim.identity_verdict answers PROVEN and the ticker carries no
order hold, else 'person'. 'error' did not complete: no verdict, and earlier evidence is kept. Any IG refusal or login
pause fails the job, so Cron Watch reports it. Sends no email of its own.

THE LOG IS PUBLIC (GitHub Actions on a public repository): it carries counts and error types only -- no ticker, epic,
price or name, and nothing from any other module's logger. The detail is in the table's why / last_error.
"""
import json
import logging
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone

import ig_shim
import price_bars
from db_pool import get_db
from instrument_name import is_placeholder_name

log = logging.getLogger("ig_listing_evidence")

SECONDS_PER_CALL = 6            # at most 10 IG GETs a minute
RUN_FROM = (0, 30)              # UTC: after the 23:00 Price History Audit (90-minute cap)
NO_NEW_TICKER_FROM = (3, 14)    # UTC: the last ticker's calls end before 03:15, ahead of the 03:30 Morning Chain
MAX_ERRORS_IN_A_ROW = 5
PROOF_DAYS = 8

# Owner 2026-11-21 "Asia last": non-Asian groups, then ASX, then Asia. A market not named here goes just before ASX.
MARKET_ORDER = ["FTSE 100", "NASDAQ 100", "S&P 500", "FTSE 250", "DAX", "Euronext", "S&P MidCap 400", "FX",
                "Commodities", "Indices", "Government Bonds", "Crypto"]
ASIA_LAST = ["ASX", "Hong Kong", "Nikkei 225", "BSE (India)", "NSE (India)", "SZSE (Shenzhen)", "SSE (Shanghai)"]

# The IG instrument type expected, keyed on OUR market; every market not listed is shares. A type that does not match is
# never proven: it goes to a person.
IG_TYPES = {"FX": "CURRENCIES", "Crypto": "CURRENCIES", "Indices": "INDICES", "Commodities": "COMMODITIES"}

FIELDS = ["ticker", "epic", "outcome", "verdict", "ig_name", "ig_type", "ig_currency", "ig_unit", "ig_status", "bid",
          "offer", "closes", "matched_close", "price_scale", "our_name", "our_name_source", "price_ok", "market_ok",
          "type_ok", "name_ok", "terms", "why", "last_error"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _in_window(at: datetime) -> bool:
    return RUN_FROM <= (at.hour, at.minute) < NO_NEW_TICKER_FROM


def _db_run(sql: str, **params):
    db = get_db()
    try:
        return db.run(sql, **params)
    finally:
        db.close()


def _row(ticker: str, epic: str, outcome: str, **values) -> dict:
    row = dict.fromkeys(FIELDS)
    row.update(ticker=ticker, epic=epic, outcome=outcome, verdict=None if outcome == "error" else "person", **values)
    return row


def _markets_by_ticker() -> dict:
    """ticker -> its market, the earliest in the search order when it is in several."""
    from run_hvf_report import UNIVERSE
    order = MARKET_ORDER + [m for m in UNIVERSE if m not in MARKET_ORDER + ASIA_LAST] + ASIA_LAST
    out = {}
    for market in order:
        for ticker in UNIVERSE.get(market, []):
            out.setdefault(ticker, market)
    return out


def pending() -> list:
    """(ticker, stored epic or None, market) for every scanned ticker: never attempted first, in market order; then the
    oldest attempt. A stored code with no row of its own counts as never attempted."""
    markets = _markets_by_ticker()
    cached = {r[0]: r[1] for r in _db_run("select ticker, epic from epic_lookup where ticker = any(:t)",
                                           t=list(markets))}
    by_pair, by_ticker = {}, {}
    for ticker, epic, at in _db_run("select ticker, epic, attempted_at from ig_listing_evidence"):
        by_pair[ticker, epic] = at
        by_ticker[ticker] = max(at, by_ticker.get(ticker, at))
    never = datetime.min.replace(tzinfo=timezone.utc)
    todo = [(t, ig_shim.stored_epic(t, cached), m) for t, m in markets.items()]

    def attempted(item):
        ticker, epic, _ = item
        return by_pair.get((ticker, epic)) if epic else by_ticker.get(ticker)
    return sorted(todo, key=lambda i: (attempted(i) is not None, attempted(i) or never))


def _our_name(ticker: str) -> tuple:
    """(name, source): Yahoo's name, which is independent of IG. ('', why) when there is none."""
    name = ig_shim._yahoo_name(ticker)
    if not name:
        return "", ig_shim._YNAME_WHY.get(ticker, "no company name")
    if is_placeholder_name(name, ticker):
        return "", f"Yahoo gives only the symbol ({name})"
    return name, "Yahoo longName/shortName"


def check_pair(ticker: str, epic: str, market: str, outcome: str) -> dict:
    """What IG says `epic` is, and the four rules for (ticker, epic). Raises on any IG, Yahoo or database failure."""
    details = ig_shim.session.get(f"/markets/{epic}", version="3")
    instrument, snapshot = details.get("instrument") or {}, details.get("snapshot") or {}
    if not instrument:
        raise ValueError(f"IG answered /markets/{epic} with no instrument")
    name, source = _our_name(ticker)
    if ig_shim._WHY_UNREACHABLE in source:
        raise ConnectionError(source)
    closes = ig_shim._last_close(ticker)
    bid, offer = snapshot.get("bid"), snapshot.get("offer")
    matched = ig_shim._price_match({"bid": bid, "offer": offer}, closes)
    ig_name, ig_type = instrument.get("name"), instrument.get("type")
    expected = IG_TYPES.get(market, "SHARES")
    verdict = ig_shim.identity_verdict(ticker, epic, ig_name, name, ig_type=ig_type, expected_type=expected,
                                       price_match=matched is not None)
    # Each rule's own result, from the same functions identity_verdict asks.
    rules = {"price_ok": matched is not None,
             "market_ok": not ig_shim._wrong_market(ticker, epic, ig_name, name),
             "type_ok": ig_type == expected,
             "name_ok": ig_shim.name_confirmed(ticker, epic, ig_name, name)}
    failed = {"price_ok": f"price: bid {bid} offer {offer} against closes {closes}",
              "market_ok": "wrong market: another market's listing or another company's code",
              "type_ok": f"type: IG says {ig_type}, {market} needs {expected}",
              "name_ok": f"name: IG '{ig_name}' against '{name}' ({source})"}
    hold = ig_shim._epic_row(ticker)[1]           # THE order-hold decision: a held ticker is never proven
    proven = verdict == "PROVEN" and not hold
    why = "; ".join(([hold] if hold else []) + [f"verdict {verdict}"]
                    + [text for rule, text in failed.items() if not rules[rule]])
    row = _row(ticker, epic, outcome, ig_name=ig_name, ig_type=ig_type,
               ig_currency=",".join(str(c.get("code")) for c in instrument.get("currencies") or []) or None,
               ig_unit=instrument.get("unit"), ig_status=snapshot.get("marketStatus"), bid=bid, offer=offer,
               closes=json.dumps(closes), matched_close=matched[0] if matched else None,
               price_scale=matched[1] if matched else None, our_name=name or None, our_name_source=source,
               why=None if proven else why, **rules)
    if proven:
        row["verdict"] = "proven"
    return row


def _error_code(e) -> str:
    try:
        return str((e.response.json() or {}).get("errorCode") or "")
    except Exception as unreadable:
        return f"errorCode unreadable ({type(unreadable).__name__})"


def _status(e):
    return getattr(getattr(e, "response", None), "status_code", None)


def _cause(e) -> str:
    status = _status(e)
    return f"{type(e).__name__}" + (f": HTTP {status} {_error_code(e)}" if status else f": {e}")


def _kind(e) -> str:
    """The cause as the PUBLIC log may carry it: type, HTTP status, IG's errorCode. Never the message (it can name the
    epic in the URL)."""
    status = _status(e)
    return type(e).__name__ + (f" HTTP {status} {_error_code(e)}" if status else "")


def _must_stop(e) -> bool:
    """IG's allowance refusal (any 403 or 429), or logins paused: no further request may be sent."""
    status = _status(e)
    return (isinstance(e, ig_shim.IGLoginBlocked) or status in (403, 429)
            or (status is not None and "allowance" in _error_code(e)))


def _search(ticker: str, market: str) -> dict:
    """The evidence row for a ticker with no stored code."""
    epic = ig_shim.get_epic(ticker, store=False)
    terms = ", ".join(ig_shim.LAST_EPIC_TERMS.get(ticker) or [])
    if epic:
        row = check_pair(ticker, epic, market, "found")
    else:
        why = ig_shim.epic_missing_why(ticker)
        seen = ig_shim.LAST_EPIC_SEEN.get(ticker) or []
        if "could not be read" in why or ig_shim._WHY_UNREACHABLE in why:
            row = _row(ticker, "", "error", why=why, last_error=why, category="search not completed")
        elif terms and not seen and why.startswith("IG's market search returned no market"):
            row = _row(ticker, "", "not_found", why=why)
        else:
            returned = "; ".join(f"{m.get('epic')} ({m.get('instrumentName')})" for m in seen[:6])
            row = _row(ticker, "", "refused", why=why + (f". IG returned: {returned}" if returned else ""))
    row["terms"] = terms
    return row


def collect(ticker: str, epic: str, market: str) -> tuple:
    """(row, stop reason or None) for one ticker. A refusal or error is a row naming its cause, never a raise; a login
    pause says nothing about the ticker, so its row is None. The stop reason is safe for the public log."""
    ig_shim.LAST_EPIC_TERMS.pop(ticker, None)
    ig_shim.LAST_EPIC_SEEN.pop(ticker, None)
    try:
        return (check_pair(ticker, epic, market, "listed") if epic else _search(ticker, market)), None
    except Exception as e:
        if isinstance(e, ig_shim.IGLoginBlocked):
            return None, str(e)
        cause = _cause(e)
        if _must_stop(e):
            stop = f"IG refused: {_kind(e)}"
        elif epic and _status(e) == 404:
            return _row(ticker, epic, "code_unknown", why=cause), None
        else:
            stop = None
        log.error(f"A ticker was not completed: {_kind(e)} (the cause is in its row's last_error)")
        terms = ", ".join(ig_shim.LAST_EPIC_TERMS.get(ticker) or [])
        return _row(ticker, epic or "", "error", why=cause, last_error=cause, terms=terms,
                    category=type(e).__name__), stop


def save(row: dict) -> None:
    """Upsert one (ticker, epic) row. An error changes only attempted_at and last_error of a row already there."""
    at = _now()
    error = row["outcome"] == "error"
    columns = FIELDS + ["attempted_at", "checked_at"]
    changed = ["attempted_at", "last_error"] if error else [c for c in columns if c not in ("ticker", "epic")]
    _db_run(f"insert into ig_listing_evidence ({', '.join(columns)}) values ({', '.join(':' + c for c in columns)}) "
            f"on conflict (ticker, epic) do update set {', '.join(f'{c} = excluded.{c}' for c in changed)}",
            **{c: row.get(c) for c in FIELDS}, attempted_at=at, checked_at=None if error else at)


def _proven_now() -> int:
    return _db_run("select count(*) from ig_listing_evidence where verdict = 'proven' and checked_at >= :since",
                   since=_now() - timedelta(days=PROOF_DAYS))[0][0]


def _closes_source() -> str:
    """Where this run's stored closes came from, for the public log."""
    if price_bars.mode() == "on" and price_bars._STATE["current"]:
        return "the price bars file"
    return f"the database (price bars mode {price_bars.mode()}, file current: {price_bars._STATE['current']})"


def main() -> int:
    """0 = finished or out of time; 1 = outside the window, IG logins paused, login failed, IG refused, or too many errors
    in a row. A database error raises."""
    if not _in_window(_now()):
        log.error(f"Not run: {_now():%H:%M} UTC is outside {RUN_FROM[0]:02}:{RUN_FROM[1]:02}-03:15 UTC; nothing sent to IG")
        return 1
    block = ig_shim._read_block(ig_shim.session._account_id)
    if block:
        log.error(f"IG logins are paused since {block.get('since')} ({block.get('reason')}) - nothing checked")
        return 1
    todo = pending()
    ig_shim.session.min_interval = SECONDS_PER_CALL
    note = ig_shim.login_for_job("IG Listing Evidence")
    if note:
        log.error(f"{note.split(' (')[0]} - nothing checked")      # the detail can hold a message: not public
        return 1
    counts, kinds, errors, code = {}, Counter(), 0, 0
    for ticker, epic, market in todo:
        if not _in_window(_now()):
            log.info("Stop time reached")
            break
        row, stop = collect(ticker, epic, market)
        if row:
            save(row)
            counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
            errors = errors + 1 if row["outcome"] == "error" else 0
            if row["outcome"] == "error":
                kinds[row.get("category") or "uncategorised"] += 1
        if stop:
            log.error(f"Stopped: {stop}")
            code = 1
            break
        if errors >= MAX_ERRORS_IN_A_ROW:
            log.error(f"Stopped: {errors} errors in a row (causes in last_error): {dict(kinds)}")
            code = 1
            break
    log.info(f"Recorded {sum(counts.values())} of {len(todo)} with {ig_shim.session.calls} IG GETs: {counts}; "
             f"proven within {PROOF_DAYS} days: {_proven_now()}; closes from {_closes_source()}")
    return code


def public_log_only() -> None:
    """Emit this module's records and no other logger's: ig_shim and the libraries log epics, names and closes."""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    handler.addFilter(lambda record: record.name == log.name)
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.captureWarnings(True)          # warnings go to the "py.warnings" logger, which the filter drops


def run() -> int:
    """main(), with a crash reported as its type and code lines only: an exception's message can hold row values."""
    public_log_only()
    try:
        return main()
    except Exception as e:
        log.error(f"IG listing evidence failed: {type(e).__name__} at:\n{''.join(traceback.format_tb(e.__traceback__))}")
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
