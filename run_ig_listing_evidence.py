"""What IG says about every scanned ticker. READ-ONLY on IG; writes ig_listing_evidence (one row per ticker+epic) and,
only when PROMOTE_WRITE is on, new epic_lookup rows for proven 'found' epics (promote).

A stored code (ig_shim.stored_epic) is read from IG ('listed', or 'code_unknown' on a 404). A ticker with none is searched
with ig_shim.get_epic(store=False) -- the one matcher, with no cache write, hold or alert -- and a candidate ('found') is
read the same way; otherwise 'not_found' (IG returned no market for the terms tried) or 'refused' (`why` says which check
and what IG returned). verdict is 'proven' only when ig_shim.identity_verdict answers PROVEN and the ticker carries no
order hold, else 'person'. 'error' did not complete: no verdict, and earlier evidence is kept. Any IG refusal or login
pause fails the job, so Cron Watch reports it; an IG data refusal also sends one throttled email naming its HTTP status
and errorCode.

After the run, promote() checks again every proven 'found' row checked in that run and would copy it into epic_lookup,
only where IG's code carries the ticker's own. It asks IG nothing and never changes an existing row. PROMOTE_WRITE is False: it counts and refuses, and writes nothing. The only
email of its own is one a run listing the refusals that look wrong.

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
BACKOFF_DAYS = 30               # a ticker whose last completed outcome was not_found or refused waits this long (P-212 (9))
BACKOFF_OUTCOMES = ("not_found", "refused")
REFUSED_PREFIX = "IG refused: "  # collect()'s stop reason for an IG data refusal (a login pause has another text)
PROVEN_ANY_SQL = "verdict = 'proven' and checked_at >= :since"  # a proof lasts PROOF_DAYS (:since = _proof_since())
# A proof now also needs the listing rule (P-204): a legacy row with listing_ok NULL or false is not proven. The
# readers that only REFUSE (_proven_epic) and promote (whose 'failed rule' refusal counts a row without listing_ok) keep
# PROVEN_ANY_SQL, so the stricter test never weakens or hides a refusal. Only the proven COUNT reads PROVEN_SQL.
PROVEN_SQL = PROVEN_ANY_SQL + " and listing_ok is true"

PROMOTE_WRITE = False           # OFF: promote() writes nothing. Switching it on is instrument-master's decision.
QUEUE_FIRST_DAYS = 2            # a ticker an order was refused for this recently is checked first
# Refusals that say the code may be another instrument's: emailed. Every other refusal is only counted.
WRONG_LOOKING = {"failed rule", "identity verdict", "different epic", "shared epic", "same company",
                 "newer evidence differs"}
CODE_FORM = "code is not the ticker's"   # counted and logged, not emailed (data-quality): a person confirms it
WRONG_ALERT_EMAIL = False       # OFF: _alert_wrong logs and counts, sends nothing (owner 2026-12-17: logs first)
REMOVED_UNREADABLE = "epic_lookup_removed could not be read"    # how ig_shim._removed_epic_refusal starts that answer

# Owner 2026-11-21 "Asia last": non-Asian groups, then ASX, then Asia. A market not named here goes just before ASX.
MARKET_ORDER = ["FTSE 100", "NASDAQ 100", "S&P 500", "FTSE 250", "DAX", "Euronext", "S&P MidCap 400", "FX",
                "Commodities", "Indices", "Government Bonds", "Crypto"]
ASIA_LAST = ["ASX", "Hong Kong", "Nikkei 225", "BSE (India)", "NSE (India)", "SZSE (Shenzhen)", "SSE (Shanghai)"]

# The IG instrument type expected, keyed on OUR market; every market not listed is shares. A type that does not match is
# never proven: it goes to a person.
IG_TYPES = {"FX": "CURRENCIES", "Crypto": "CURRENCIES", "Indices": "INDICES", "Commodities": "COMMODITIES"}

FIELDS = ["ticker", "epic", "outcome", "verdict", "ig_name", "ig_type", "ig_currency", "ig_unit", "ig_status", "bid",
          "offer", "closes", "matched_close", "price_scale", "our_name", "our_name_source", "price_ok", "market_ok",
          "type_ok", "name_ok", "listing_ok", "terms", "why", "last_error"]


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


def _refused_lately() -> set:
    """Tickers an order was lately refused for because no epic was found or it looked wrong. An unreadable log keeps
    the normal queue order."""
    try:
        rows = _db_run("select distinct ticker from missed_trade_log where trade_date >= :since "
                       "and reason_class in ('NO_EPIC', 'WRONG_INSTRUMENT')",
                       since=(_now() - timedelta(days=QUEUE_FIRST_DAYS)).date())
    except Exception as e:
        log.warning(f"missed_trade_log could not be read ({type(e).__name__}); normal queue order")
        return set()
    return {r[0] for r in rows}


def pending() -> list:
    """(ticker, stored epic or None, market) for every scanned ticker except those backing off: those an order was
    lately refused for first (_refused_lately); within each group never attempted first, in market order, then the
    oldest attempt. A stored code with no row of its own counts as never attempted. Back-off (P-212 (9)): a ticker
    whose last attempt completed as not_found or refused, less than BACKOFF_DAYS ago, is left out; after that it is
    queued again by its attempt age, so the periodic re-check stays. An errored attempt (last_error set) is retried
    the next night; a ticker an order was lately refused for is never left out."""
    markets = _markets_by_ticker()
    cached = {r[0]: r[1] for r in _db_run("select ticker, epic from epic_lookup where ticker = any(:t)",
                                           t=list(markets))}
    by_pair, by_ticker = {}, {}
    for ticker, epic, at, outcome, error in _db_run(
            "select ticker, epic, attempted_at, outcome, last_error from ig_listing_evidence"):
        by_pair[ticker, epic] = (at, outcome, error)
        if ticker not in by_ticker or at > by_ticker[ticker][0]:
            by_ticker[ticker] = (at, outcome, error)
    never = datetime.min.replace(tzinfo=timezone.utc)
    todo = [(t, ig_shim.stored_epic(t, cached), m) for t, m in markets.items()]

    def last(item):
        ticker, epic, _ = item
        return by_pair.get((ticker, epic)) if epic else by_ticker.get(ticker)

    def attempted(item):
        return (last(item) or (None,))[0]
    first = _refused_lately()
    since = _now() - timedelta(days=BACKOFF_DAYS)

    def backing_off(item):
        at, outcome, error = last(item) or (None, None, None)
        return item[0] not in first and outcome in BACKOFF_OUTCOMES and not error and at > since
    return sorted((i for i in todo if not backing_off(i)),
                  key=lambda i: (i[0] not in first, attempted(i) is not None, attempted(i) or never))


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
    currency = ",".join(str(c.get("code")) for c in instrument.get("currencies") or [])
    matched, detail = ig_shim._price_match({"bid": bid, "offer": offer}, closes, currency=currency)
    price_cause, scale = (detail, None) if matched is None else (None, detail)   # (close, scale) or (None, cause)
    ig_name, ig_type = instrument.get("name"), instrument.get("type")
    expected = IG_TYPES.get(market, "SHARES")
    listing_cause = ig_shim.listing_refusal(epic, snapshot.get("marketStatus"), ticker, expected)
    verdict = ig_shim.identity_verdict(ticker, epic, ig_name, name, ig_type=ig_type, expected_type=expected,
                                       price_match=price_cause is None, listing_ok=listing_cause is None)
    # Each rule's own result, from the same functions identity_verdict asks.
    rules = {"price_ok": price_cause is None,
             "market_ok": not ig_shim._wrong_market(ticker, epic, ig_name, name),
             "type_ok": ig_type == expected,
             "name_ok": ig_shim.name_confirmed(ticker, epic, ig_name, name, proof=True),
             "listing_ok": listing_cause is None}
    failed = {"price_ok": f"price: {price_cause} (bid {bid} offer {offer}, closes {closes})",
              "market_ok": "wrong market: another market's listing or another company's code",
              "type_ok": f"type: IG says {ig_type}, {market} needs {expected}",
              "name_ok": f"name: IG '{ig_name}' against '{name}' ({source})",
              "listing_ok": f"listing: {listing_cause}"}
    hold = ig_shim._epic_row(ticker)[1]           # THE order-hold decision: a held ticker is never proven
    proven = verdict == "PROVEN" and not hold
    why = "; ".join(([hold] if hold else []) + [f"verdict {verdict}"]
                    + [text for rule, text in failed.items() if not rules[rule]])
    row = _row(ticker, epic, outcome, ig_name=ig_name, ig_type=ig_type,
               ig_currency=currency or None,
               ig_unit=instrument.get("unit"), ig_status=snapshot.get("marketStatus"), bid=bid, offer=offer,
               closes=json.dumps(closes), matched_close=matched,
               price_scale=scale, our_name=name or None, our_name_source=source,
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
            stop = f"{REFUSED_PREFIX}{_kind(e)}"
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


def _proof_since() -> datetime:
    return _now() - timedelta(days=PROOF_DAYS)


def _standing_proofs(where: str, **params) -> list:
    """(ticker, epic) of the stored proofs matching `where` that today's line rules still accept (P-417): a stored
    verdict was judged by the rules of its night. Nothing is written. A proven row's ig_type is the type expected."""
    rows = _db_run(f"select ticker, epic, ig_name, our_name, ig_type from ig_listing_evidence where {where} "
                   f"order by ticker, epic", since=_proof_since(), **params)
    return [(t, e) for t, e, ig_name, our_name, ig_type in rows
            if not ig_shim._wrong_market(t, e, ig_name or "", our_name or "")
            and not ig_shim.proof_family_refusal(t, e, ig_type)]


def _proven_now() -> int:
    return len({t for t, _ in _standing_proofs(PROVEN_SQL)})


def _proven_epic(ticker: str):
    rows = _standing_proofs(f"ticker = :t and {PROVEN_ANY_SQL}", t=ticker)
    return rows[0][1] if rows else None


def _same_company(ticker: str) -> list:
    """The other symbols the scanned company trades under (the one definition: the successor symbols)."""
    from scripts.repair_current_metric_gaps import _SUCCESSOR_SYMBOLS
    return [new if ticker == old else old for old, new in _SUCCESSOR_SYMBOLS.items() if ticker in (old, new)]


def _other_holders(ticker: str, epic: str) -> set:
    """Every other ticker that has `epic`: stored, pinned or confirmed by hand, or in any of its evidence rows."""
    own = {ticker, ig_shim._lse_normalized(ticker)}
    stored = ig_shim.tickers_for_epics([epic], every=True).get(epic, set()) - {ticker}
    pinned = {k for table in (ig_shim._EPIC_VERIFIED_OVERRIDES, ig_shim._EPIC_HEURISTIC_PINS,
                              ig_shim._IDENTITY_CONFIRMED)
              for k, v in table.items() if v == epic} - own
    seen = {r[0] for r in _db_run("select ticker from ig_listing_evidence where epic = :e and ticker <> :t",
                                  e=epic, t=ticker)}
    return stored | pinned | seen


def _promotion_refusal(row: dict, markets: list):
    """(rule, detail) refusing to copy this proven 'found' row into epic_lookup, or None. `markets`: every scanned
    market holding the ticker, the search order first."""
    ticker, epic = row["ticker"], row["epic"]
    if not markets:
        return "not scanned", "the ticker is in no scanned market"
    stored_rows, hold = ig_shim._epic_row(ticker)
    if hold:
        return "order hold", hold
    removed = ig_shim._removed_epic_refusal(ticker, enforce=True)
    if removed:
        return ("removed table unreadable" if removed.startswith(REMOVED_UNREADABLE) else "removed row"), removed
    failed = [c for c in ("price_ok", "market_ok", "type_ok", "name_ok", "listing_ok") if not row[c]]
    if failed:
        return "failed rule", ", ".join(failed)
    expected = {IG_TYPES.get(m, "SHARES") for m in markets}
    if len(expected) > 1:
        return "mixed IG types", f"{', '.join(markets)} need {', '.join(sorted(expected))}"
    verdict = ig_shim.identity_verdict(ticker, epic, row["ig_name"] or "", row["our_name"] or "",
                                       ig_type=row["ig_type"], expected_type=expected.pop(),
                                       price_match=bool(row["price_ok"]), listing_ok=bool(row["listing_ok"]))
    if verdict != "PROVEN":
        return "identity verdict", verdict
    if not ig_shim.epic_code_confirmed(ticker, epic):
        return CODE_FORM, "a person must confirm it"
    stored = ig_shim.stored_epic(ticker, {ticker: r[0] for r in stored_rows})
    if stored:
        return ("already stored", "") if stored == epic else ("different epic", f"{stored} is stored or pinned")
    others = _other_holders(ticker, epic)
    if others:
        return "shared epic", f"also {', '.join(sorted(others))}"
    for twin in _same_company(ticker):
        cached = dict(_db_run("select ticker, epic from epic_lookup where ticker = :t", t=twin))
        held = ig_shim.stored_epic(twin, cached) or _proven_epic(twin)
        if held:
            return "same company", f"{twin} already has {held}"
    if _db_run("select 1 from ig_listing_evidence where ticker = :t and epic <> :e and checked_at > :at limit 1",
               t=ticker, e=epic, at=row["checked_at"]):
        return "newer evidence differs", "a later check of this ticker gave another answer"
    if _db_run("select 1 from ig_listing_evidence where ticker = :t and last_error is not null and attempted_at > :at "
               "limit 1", t=ticker, at=row["checked_at"]):
        return "later attempt failed", "the latest attempt did not complete"
    return None


def _missing_backfills(tickers: list):
    """(tickers with no market cap, tickers with no sector entry or None when the sector cache could not be read)."""
    if not tickers:
        return [], []
    import web_store
    no_cap = [t for t in tickers
              if not _db_run("select 1 from instrument_mcap where ticker = :t and mcap is not null", t=t)]
    read, sectors = web_store.read_json_store("sector_cache")
    return no_cap, [t for t in tickers if t not in (sectors or {})] if read else None


def promote(run_start: datetime) -> int:
    """Copy the proven 'found' epics checked since `run_start` into epic_lookup (new rows only; nothing while
    PROMOTE_WRITE is False or the removed-epic block is off). Asks IG nothing. 0 = done; 1 = a table it must check
    could not be read. A database error raises. The log carries counts only."""
    from run_hvf_report import UNIVERSE
    order = list(_markets_by_ticker().items())
    markets = {t: [first] + [m for m, names in UNIVERSE.items() if t in names and m != first] for t, first in order}
    columns = ["ticker", "epic", "ig_name", "our_name", "ig_type", "price_ok", "market_ok", "type_ok", "name_ok",
               "listing_ok", "checked_at"]
    rows = [dict(zip(columns, r)) for r in _db_run(
        f"select {', '.join(columns)} from ig_listing_evidence where outcome = 'found' and epic <> '' and {PROVEN_ANY_SQL} "
        f"and checked_at >= :run_start order by ticker, epic", since=_proof_since(), run_start=run_start)]
    write = PROMOTE_WRITE and ig_shim.EPIC_REMOVED_ENFORCE
    if PROMOTE_WRITE and not write:
        log.error("Promotion writes nothing: the removed-epic block (ig_shim.EPIC_REMOVED_ENFORCE) is off")
    done, refused, wrong, code, backfills = [], Counter(), [], 0, None
    try:
        for row in rows:
            refusal = _promotion_refusal(row, markets.get(row["ticker"], []))
            if not refusal and write and not ig_shim.cache_epic(row["ticker"], row["epic"], row["ig_name"],
                                                               row["ig_type"]):
                refusal = "row not written", "epic_lookup already has a row for this ticker"
            if not refusal:
                done.append(row["ticker"])
                continue
            rule, detail = refusal
            refused[rule] += 1
            if rule == "removed table unreadable":
                log.error(f"Promotion refused a row: {detail}")     # names the error type, no ticker
                code = 1
            if rule in WRONG_LOOKING:
                wrong.append(f"{row['ticker']} {row['epic']}: {rule}: {detail}")
        backfills = no_cap, no_sector = _missing_backfills(done)
        if no_sector is None:
            log.error("Promotion: the sector cache could not be read, so missing sectors are not reported")
            code = 1
        log.info(f"Of those, without a market cap: {len(no_cap)}; without a sector: "
                 f"{'unknown' if no_sector is None else len(no_sector)}")
    finally:
        log.info(f"Promotion ({'writing' if write else 'write switch off'}): {len(rows)} proven 'found' rows checked "
                 f"in this run; {'written' if write else 'would be written'}: {len(done)}; "
                 f"refused by rule: {dict(refused)}")
        if wrong:
            _alert_wrong(wrong, backfills)
    return code


def _alert_wrong(wrong: list, backfills) -> None:
    """One email a run for the refusals that look wrong. `backfills`: _missing_backfills, None when not reached."""
    if not WRONG_ALERT_EMAIL:
        log.info(f"{len(wrong)} wrong-looking refusals; WRONG_ALERT_EMAIL is off, so no email was sent")
        return
    from notify import alert_system_error
    detail = "\n".join(wrong)
    no_cap, no_sector = backfills or (None, None)
    for what, tickers in (("market cap", no_cap), ("sector", no_sector)):
        detail += f"\n\nPromotable with no {what}: {'not read' if tickers is None else ', '.join(tickers) or 'none'}"
    alert_system_error("IG Listing Evidence", "epic promotion",
                       f"{len(wrong)} proven epic(s) refused as wrong-looking", detail, email=True)
    log.info(f"{len(wrong)} wrong-looking refusals passed to the alert email (this log cannot show delivery)")


def _alert_refusal(stop: str) -> None:
    """ONE email naming IG's data refusal (P-212 (8)): the HTTP status and errorCode only -- no ticker, deal id or
    secret. The subject is fixed, so notify._email_alert sends it once a UTC day; a login pause is not this."""
    from notify import alert_system_error
    alert_system_error("IG Listing Evidence", "IG data refusal", "IG refused a data call mid-run; the run stopped",
                       f"{stop[len(REFUSED_PREFIX):]}\nThe tickers not yet checked are queued again tomorrow night. "
                       "IG logins were not paused by this.", email=True)
    log.info("IG data refusal passed to the alert email (this log cannot show delivery)")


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
    counts, kinds, errors, code, refusal = {}, Counter(), 0, 0, None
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
            refusal = stop if stop.startswith(REFUSED_PREFIX) else None
            break
        if errors >= MAX_ERRORS_IN_A_ROW:
            log.error(f"Stopped: {errors} errors in a row (causes in last_error): {dict(kinds)}")
            code = 1
            break
    log.info(f"Recorded {sum(counts.values())} of {len(todo)} with {ig_shim.session.calls} IG GETs: {counts}; "
             f"proven within {PROOF_DAYS} days: {_proven_now()}; closes from {_closes_source()}")
    if refusal:
        _alert_refusal(refusal)
    return code


def public_log_only() -> None:
    """Emit this module's records and no other logger's: ig_shim and the libraries log epics, names and closes."""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    handler.addFilter(lambda record: record.name == log.name)
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.captureWarnings(True)          # warnings go to the "py.warnings" logger, which the filter drops


def _guarded(step, what: str) -> int:
    """step(), with a crash reported as its type and code lines only: an exception's message can hold row values."""
    try:
        return step()
    except Exception as e:
        log.error(f"{what} failed: {type(e).__name__} at:\n{''.join(traceback.format_tb(e.__traceback__))}")
        return 1


def run() -> int:
    """main(), then promote() on what it checked, whatever main answered; either failing fails the job."""
    public_log_only()
    started = _now()
    code = _guarded(main, "IG listing evidence")
    return _guarded(lambda: promote(started), "IG listing evidence promotion") or code


if __name__ == "__main__":
    raise SystemExit(run())
