"""get_epic(store=False) and run_ig_listing_evidence. IG, Yahoo and the database are all replaced: nothing real is read.
The IG market row is test_epic_listing's Prudential PLC row."""
from datetime import datetime, timezone

import pytest

import ig_shim

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)

PRU = {"epic": "KA.D.PRU.DAILY.IP", "instrumentName": "Prudential PLC", "expiry": "DFB", "instrumentType": "SHARES",
       "bid": 1180.0, "offer": 1181.0}
UTC = timezone.utc


@pytest.fixture(autouse=True)
def _not_the_website(monkeypatch):
    """Another module leaves HVF_WEB_TIER set; a test that means the website sets it itself."""
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


_REAL_ALERT_REFUSAL = None


@pytest.fixture(autouse=True)
def _no_refusal_email(monkeypatch):
    """A run that stops on an IG refusal would email through notify and read config_store: stub it. The tests of that
    email put the real function back (_REAL_ALERT_REFUSAL) or stub notify.alert_system_error."""
    global _REAL_ALERT_REFUSAL
    import run_ig_listing_evidence as job
    _REAL_ALERT_REFUSAL = _REAL_ALERT_REFUSAL or job._alert_refusal
    monkeypatch.setattr(job, "_alert_refusal", lambda stop: None)


class _Db:
    def __init__(self, cached=None):
        self.cached, self.sql = cached, []

    def run(self, sql, **kw):
        self.sql.append(" ".join(sql.split()).lower())
        if "from epic_lookup where" in self.sql[-1] and self.cached:
            return [(*self.cached, None)]
        if self.sql[-1].startswith("insert into epic_lookup"):
            return [(kw["v_ticker"],)]                 # cache_epic: one row written
        return []

    def close(self):
        pass

    def writes(self):
        return [s for s in self.sql if not s.startswith("select")]


class _Refusal(ig_shim.requests.HTTPError):
    def __init__(self, status, code):
        response = type("R", (), {"status_code": status, "json": lambda self: {"errorCode": code}})()
        super().__init__(f"{status} refused", response=response)


def _details(name="Prudential", kind="SHARES", bid=1180.0, offer=1181.0):
    """A /markets/{epic} answer: the keys ig_shim reads, plus instrument.type and .unit (IG's API names, not seen live)."""
    return {"instrument": {"name": name, "type": kind, "unit": "AMOUNT", "currencies": [{"code": "GBP"}]},
            "snapshot": {"bid": bid, "offer": offer, "marketStatus": "EDITS_ONLY"}}


def _wire(monkeypatch, answers, yahoo="Prudential plc", closes=(1150.0, 1160.0, 1170.0, 1175.0, 1180.0), cached=None):
    """answers: search term -> list of markets, or an exception to raise."""
    db, alerts, asked = _Db(cached), [], []

    def get(path, params=None, version=None):
        if params is None:                                  # /markets/{epic}
            asked.append(path)
            answer = answers.get(path, _details())
            if isinstance(answer, Exception):
                raise answer
            return answer
        term = params["searchTerm"]
        asked.append(term)
        answer = answers.get(term, [])
        if isinstance(answer, Exception):
            raise answer
        return {"markets": answer}

    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: yahoo)
    monkeypatch.setattr(ig_shim, "_last_close", lambda t: list(closes))
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: None)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: alerts.append(a))
    monkeypatch.setattr(ig_shim.session, "get", get)
    return db, alerts, asked


def test_store_false_finds_the_epic_and_writes_nothing(monkeypatch):
    db, alerts, _ = _wire(monkeypatch, {"PRU": [PRU]})
    assert ig_shim.get_epic("PRU.L", store=False) == PRU["epic"]
    assert not db.writes() and not alerts
    assert ig_shim.LAST_EPIC_TERMS.pop("PRU.L") == ["PRU"]
    assert ig_shim.LAST_EPIC_SEEN.pop("PRU.L") == [PRU]


def test_the_default_still_caches(monkeypatch):
    db, _, _ = _wire(monkeypatch, {"PRU": [PRU]})
    assert ig_shim.get_epic("PRU.L") == PRU["epic"]
    assert [s for s in db.writes() if s.startswith("insert into epic_lookup")]


def test_store_false_does_not_purge_or_alert_on_a_wrong_cached_row(monkeypatch):
    db, alerts, _ = _wire(monkeypatch, {}, cached=("KA.D.PRU.DAILY.IP", "4imprint Group PLC"))
    assert ig_shim.get_epic("PRU.L", store=False) is None
    assert not db.writes() and not alerts


@pytest.mark.parametrize("answers,yahoo,closes", [
    ({"PRU": [PRU]}, "Prudential Financial, Inc.", (1180.0,)),          # a US ticker: every result another market's
    ({"PRU.L": []}, "Prudential plc", (1180.0,)),
    ({"PRU": [{**PRU, "instrumentName": "Aviva PLC"}]}, "Prudential plc", (1180.0,)),     # no name match
    ({"PRU": [PRU]}, "Prudential plc", (50.0,)),                         # not at the close
])
def test_store_false_refusals_never_alert(monkeypatch, answers, yahoo, closes):
    db, alerts, _ = _wire(monkeypatch, answers, yahoo=yahoo, closes=closes)
    ticker = "PRU" if yahoo.endswith("Inc.") else "PRU.L"
    assert ig_shim.get_epic(ticker, store=False) is None
    assert not db.writes() and not alerts


def test_a_removed_ticker_can_still_earn_clearance(monkeypatch):
    """The enforced removed-epic block does not stop the evidence job, which writes and alerts nothing here."""
    db, alerts, asked = _wire(monkeypatch, {"PRU": [PRU]})
    monkeypatch.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", True)
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: "removed as wrong")
    row, stop = _job().collect("PRU.L", None, "FTSE 100")
    assert (row["outcome"], row["verdict"], row["epic"], stop) == ("found", "proven", PRU["epic"], None)
    assert asked == ["PRU", f"/markets/{PRU['epic']}"] and not alerts and not db.writes()


def _job():
    import run_ig_listing_evidence
    return run_ig_listing_evidence


EPIC = PRU["epic"]
PATH = f"/markets/{EPIC}"
OTHER = {**PRU, "instrumentName": "Aviva PLC"}
RULES = ("price_ok", "market_ok", "type_ok", "name_ok", "listing_ok")


def test_a_stored_code_that_passes_all_four_rules_is_proven(monkeypatch):
    _, _, asked = _wire(monkeypatch, {})
    row, stop = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert stop is None and asked == [PATH]
    assert (row["outcome"], row["verdict"], row["epic"]) == ("listed", "proven", EPIC)
    assert (row["ig_name"], row["ig_type"], row["ig_currency"], row["ig_unit"], row["ig_status"]) == \
        ("Prudential", "SHARES", "GBP", "AMOUNT", "EDITS_ONLY")
    assert (row["bid"], row["offer"], row["closes"], row["matched_close"], row["price_scale"]) == \
        (1180.0, 1181.0, "[1150.0, 1160.0, 1170.0, 1175.0, 1180.0]", 1180.0, 1)
    assert (row["our_name"], row["our_name_source"]) == ("Prudential plc", "Yahoo longName/shortName")
    assert all(row[r] for r in RULES) and row["why"] is None


@pytest.mark.parametrize("details,yahoo,epic,failed", [
    (_details(bid=50.0, offer=51.0), "Prudential plc", EPIC, "price_ok"),
    (_details(bid=None, offer=None), "Prudential plc", EPIC, "price_ok"),
    (_details(kind="INDICES"), "Prudential plc", EPIC, "type_ok"),
    (_details(), "Prudential plc", "UA.D.PRUUS.DAILY.IP", "market_ok"),
    (_details(name="Aviva Bank PLC"), "Prudential plc", EPIC, "name_ok"),         # no word in common, though the code is its own
    (_details(), "", EPIC, "name_ok"),                                            # no name of our own
    (_details(name="PRU"), "PRU", EPIC, "name_ok"),                               # the symbol is not a name
])
def test_any_failed_rule_goes_to_a_person_and_says_which(monkeypatch, details, yahoo, epic, failed):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    _wire(monkeypatch, {f"/markets/{epic}": details}, yahoo=yahoo)
    row, _ = _job().collect("PRU.L", epic, "FTSE 100")
    assert row["verdict"] == "person"
    also = ["listing_ok"] if epic.startswith("UA.") else []     # P-417: a .L ticker on a US family cannot be proven
    assert [r for r in RULES if not row[r]] == [failed] + also
    assert row["why"].startswith("verdict ")
    assert {"price_ok": "; price:", "type_ok": "; type:", "market_ok": "; wrong market:",
            "name_ok": "; name:", "listing_ok": "; listing:"}[failed] in row["why"]


def test_a_404_on_a_stored_code_is_evidence_for_a_person(monkeypatch):
    _wire(monkeypatch, {PATH: _Refusal(404, "error.service.marketdata.position.details.null")})
    row, stop = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert (row["outcome"], row["verdict"], stop) == ("code_unknown", "person", None)
    assert "HTTP 404" in row["why"]


@pytest.mark.parametrize("answers,outcome,asked_for", [
    ({"PRU": [PRU]}, "found", ["PRU", PATH]),
    # the ticker search is empty: the company name is searched before anything is concluded
    ({"prudential": [PRU]}, "found", ["PRU", "prudential", PATH]),
    ({}, "not_found", ["PRU", "prudential"]),
    ({"prudential": [OTHER]}, "refused", ["PRU", "prudential"]),
    ({"PRU": [OTHER]}, "refused", ["PRU", "prudential"]),
    # every ticker result is another market's: the name is still searched
    ({"PRU": [{**PRU, "epic": "UA.D.PRUUS.DAILY.IP"}], "prudential": [PRU]}, "found", ["PRU", "prudential", PATH]),
])
def test_search_outcomes(monkeypatch, answers, outcome, asked_for):
    db, alerts, asked = _wire(monkeypatch, answers)
    row, stop = _job().collect("PRU.L", None, "FTSE 100")
    assert (row["outcome"], stop, asked) == (outcome, None, asked_for)
    assert row["terms"] == ", ".join(a for a in asked_for if a != PATH)
    assert row["epic"] == (EPIC if outcome == "found" else "")
    assert row["verdict"] == ("proven" if outcome == "found" else "person")
    if outcome == "refused":
        assert "Aviva PLC" in row["why"]
    assert not db.writes() and not alerts


@pytest.mark.parametrize("ticker,term", [("SAP.DE", "SAP"), ("4503.T", "4503"), ("BRK.B", "BRK.B"), ("BT-A.L", "BT-A")])
def test_an_exchange_suffix_is_not_sent_to_ig(monkeypatch, ticker, term):
    _, _, asked = _wire(monkeypatch, {}, yahoo="Some Company")
    ig_shim.get_epic(ticker, store=False)
    assert asked[0] == term


def test_the_live_search_is_unchanged(monkeypatch):
    _, _, asked = _wire(monkeypatch, {}, yahoo="SAP SE")
    assert ig_shim.get_epic("SAP.DE") is None
    assert asked == ["SAP.DE"]


@pytest.mark.parametrize("answers", [
    {"PRU": ig_shim.requests.ConnectionError("connection reset")},
    {"PRU": [OTHER], "prudential": _Refusal(500, "error.x")},
    {"PRU": [PRU], PATH: _Refusal(500, "error.x")},
])
def test_a_failed_call_is_an_error_with_its_cause_and_no_verdict(monkeypatch, answers):
    _wire(monkeypatch, answers)
    row, stop = _job().collect("PRU.L", None, "FTSE 100")
    assert (row["outcome"], row["verdict"], stop) == ("error", None, None)
    assert "connection reset" in row["last_error"] or "HTTP 500 error.x" in row["last_error"]


def test_an_unreadable_close_or_yahoo_is_an_error_not_a_verdict(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    _wire(monkeypatch, {})
    monkeypatch.setattr(ig_shim, "_last_close", lambda t: (_ for _ in ()).throw(OSError("bars file")))
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert row["outcome"] == "error" and "OSError: bars file" in row["why"]
    _wire(monkeypatch, {}, yahoo="")
    monkeypatch.setitem(ig_shim._YNAME_WHY, "PRU.L", ig_shim._WHY_UNREACHABLE)
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert row["outcome"] == "error" and "Yahoo was unreachable" in row["why"]


@pytest.mark.parametrize("refusal", [_Refusal(403, "error.public-api.exceeded-api-key-allowance"), _Refusal(403, None),
                                     _Refusal(429, None),
                                     _Refusal(400, "error.public-api.exceeded-account-allowance")])
def test_a_refusal_stops_and_names_its_cause(monkeypatch, refusal):
    _wire(monkeypatch, {PATH: refusal})
    row, stop = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert f"HTTP {refusal.response.status_code}" in stop and row["outcome"] == "error"
    assert f"HTTP {refusal.response.status_code}" in row["last_error"] and "/markets" not in stop


def test_a_403_in_the_name_search_also_stops(monkeypatch):
    _, _, asked = _wire(monkeypatch, {"prudential": _Refusal(403, "x")})
    _, stop = _job().collect("PRU.L", None, "FTSE 100")
    assert "403" in stop and asked == ["PRU", "prudential"]


def test_a_login_pause_stops_and_records_nothing(monkeypatch):
    block = {"since": "2026-12-01 00:40 UTC", "reason": "error.security.invalid-details", "last_try": 1, "status": 401}
    _wire(monkeypatch, {PATH: ig_shim.IGLoginBlocked(block)})
    row, stop = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert row is None and "IG logins paused" in stop


def _paced(job):
    assert ig_shim.session.min_interval == job.SECONDS_PER_CALL == 6


def _run(monkeypatch, results, block=None, note=None, clock=None):
    """results: ticker -> (outcome, stop)."""
    job = _job()
    saved, logins = [], []
    monkeypatch.setattr(ig_shim, "session", ig_shim.IGSession(api_key="k", username="u", password="p", account_id="A"))
    monkeypatch.setattr(ig_shim, "_read_block", lambda a: block)
    monkeypatch.setattr(ig_shim, "login_for_job", lambda n: logins.append(n) or note)
    monkeypatch.setattr(job, "pending", lambda: [(t, None, "FX") for t in results])
    monkeypatch.setattr(job, "collect", lambda t, e, m: _paced(job) or (
        job._row(t, "", results[t][0], why="cause " + t), results[t][1]))
    monkeypatch.setattr(job, "save", lambda r: saved.append(r["ticker"]))
    monkeypatch.setattr(job, "_proven_now", lambda: 0)
    times = iter(clock or [])
    monkeypatch.setattr(job, "_now", lambda: next(times, datetime(2026, 12, 1, 1, 0, tzinfo=UTC)))
    return job.main(), saved, logins


@pytest.mark.parametrize("hour,minute,runs", [(23, 0, False), (0, 29, False), (0, 30, True), (3, 13, True),
                                              (3, 14, False), (12, 0, False)])
def test_it_only_starts_in_the_night_window(monkeypatch, hour, minute, runs):
    at = datetime(2026, 12, 1, hour, minute, tzinfo=UTC)
    code, saved, logins = _run(monkeypatch, {"A": ("listed", None)}, clock=[at, at])
    assert (code, bool(logins), saved) == ((0, True, ["A"]) if runs else (1, False, []))


def test_it_stops_when_the_window_closes(monkeypatch):
    at = lambda h, m: datetime(2026, 12, 1, h, m, tzinfo=UTC)
    _, saved, _ = _run(monkeypatch, {"A": ("listed", None), "B": ("listed", None)},
                       clock=[at(0, 45), at(3, 13), at(3, 14)])
    assert saved == ["A"]


def test_five_errors_in_a_row_stop_the_run_and_fail_it(monkeypatch, caplog):
    code, saved, _ = _run(monkeypatch, {t: ("error", None) for t in "ABCDEFG"})
    assert code == 1 and saved == list("ABCDE") and "5 errors in a row" in caplog.text


def test_a_success_resets_the_error_count(monkeypatch):
    code, saved, _ = _run(monkeypatch, {t: ("listed" if t == "E" else "error", None) for t in "ABCDEFGHI"})
    assert code == 0 and len(saved) == 9


@pytest.mark.parametrize("first", ["listed", "error"])
def test_any_refusal_ends_the_run_and_fails_it(monkeypatch, first):
    results = {"A": (first, None), "B": ("error", "IG refused: HTTP 403"), "C": ("listed", None)}
    got, saved, _ = _run(monkeypatch, results)
    assert (got, saved) == (1, ["A", "B"])


def test_a_pause_means_no_login_and_a_failed_login_fails(monkeypatch):
    code, saved, logins = _run(monkeypatch, {"A": ("listed", None)}, block={"since": "x", "reason": "y", "last_try": 1})
    assert code == 1 and not logins and not saved
    code, saved, _ = _run(monkeypatch, {"A": ("listed", None)}, note="IG LOGIN REFUSED (HTTP 401)")
    assert code == 1 and not saved


def test_gets_are_six_seconds_apart_and_counted(monkeypatch):
    clock, waits = [100.0], []
    monkeypatch.setattr(ig_shim.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ig_shim, "_wait", lambda s: (waits.append(s), clock.__setitem__(0, clock[0] + s)))
    response = type("R", (), {"status_code": 200, "raise_for_status": lambda self: None, "json": lambda self: {}})()
    monkeypatch.setattr(ig_shim.requests, "get", lambda *a, **k: response)
    session = ig_shim.IGSession(api_key="k", username="u", password="p", account_id="A")
    monkeypatch.setattr(session, "ensure_authenticated", lambda: None)
    session.get("/markets")
    session.get("/markets")
    assert waits == [] and session.calls == 2                      # every other caller is not paced
    session.min_interval = _job().SECONDS_PER_CALL
    session.get("/markets")
    clock[0] += 2
    session.get("/markets")
    assert waits == [6, 4] and session.calls == 4


def test_never_attempted_first_in_asia_last_order_then_oldest(monkeypatch):
    job = _job()
    import run_hvf_report
    monkeypatch.setattr(run_hvf_report, "UNIVERSE", {
        "NSE (India)": ["TCS.NS"], "Hong Kong": ["0005.HK"], "ASX": ["AX.AX"], "A new market": ["NEWM"],
        "FX": ["GBPUSD", "F1.L"], "FTSE 250": ["M.L"], "NASDAQ 100": ["NQ", "OLD"], "FTSE 100": ["F1.L", "F2.L"]})
    at = lambda d: datetime(2026, 11, d, tzinfo=UTC)
    evidence = [("F1.L", "E1", at(25), "listed", None), ("OLD", "", at(1), "found", None),
                ("F2.L", "OLDCODE", at(2), "listed", None)]
    monkeypatch.setattr(job, "_db_run", lambda sql, **k: [("F1.L", "E1"), ("F2.L", "NEWCODE")]
                        if "epic_lookup" in sql else [] if "missed_trade_log" in sql else evidence)
    got = job.pending()
    # F2.L's code changed, so that pair was never attempted; F1.L is a FTSE 100 and an FX row: counted once
    assert [t for t, _, _ in got] == ["F2.L", "NQ", "M.L", "GBPUSD", "NEWM", "AX.AX", "0005.HK", "TCS.NS",
                                      "OLD", "F1.L"]
    assert ("F2.L", "NEWCODE", "FTSE 100") in got


def _queue(monkeypatch, evidence, now=datetime(2026, 12, 20, 1, 0, tzinfo=UTC), lately=()):
    """pending() over a one-market universe of tickers N1.. with the given evidence rows
    (ticker, epic, days ago, outcome, last_error); returns the queued tickers."""
    from datetime import timedelta
    job = _job()
    import run_hvf_report
    monkeypatch.setattr(run_hvf_report, "UNIVERSE", {"FTSE 100": ["N1", "N2", "N3", "N4", "N5", "N6", "N7"]})
    rows = [(t, e, now - timedelta(days=d, hours=1), o, err) for t, e, d, o, err in evidence]
    monkeypatch.setattr(job, "_db_run", lambda sql, **k: [] if "epic_lookup" in sql else rows)
    monkeypatch.setattr(job, "_refused_lately", lambda: set(lately))
    monkeypatch.setattr(job, "_now", lambda: now)
    return [t for t, _, _ in job.pending()]


def test_a_not_found_or_refused_ticker_waits_30_days_then_is_rechecked_oldest_first(monkeypatch):
    evidence = [("N1", "", 29, "not_found", None), ("N2", "", 31, "refused", None), ("N3", "", 5, "refused", None),
                ("N4", "", 40, "not_found", None)]
    # N1 (29 days) and N3 (5 days) back off; N2 and N4 are due again, N4 first (older); never attempted N5-N7 before both
    assert _queue(monkeypatch, evidence) == ["N5", "N6", "N7", "N4", "N2"]


def test_errored_listed_and_found_rows_are_never_backed_off(monkeypatch):
    evidence = [("N1", "", 3, "not_found", "ReadTimeout: x"),     # its last attempt did not complete: retry tonight
                ("N2", "E2", 3, "listed", None), ("N3", "E3", 3, "found", None), ("N4", "", 3, "error", "boom")]
    got = _queue(monkeypatch, evidence)
    assert {"N1", "N2", "N3", "N4"} <= set(got)


def test_a_ticker_an_order_was_lately_refused_for_skips_the_back_off(monkeypatch):
    got = _queue(monkeypatch, [("N1", "", 2, "not_found", None)], lately=["N1"])
    assert got[0] == "N1"


def _refused_main(monkeypatch, capsys, stop):
    sent = []
    import notify
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: sent.append((a, k)))
    monkeypatch.setattr(_job(), "_alert_refusal", _REAL_ALERT_REFUSAL)
    code, text = _main_with(monkeypatch, capsys, collect=lambda t, e, m: (
        _job()._row(t, "", "error", why="x", last_error="x"), stop))
    return code, text, sent


def test_an_ig_data_refusal_sends_one_email_naming_status_and_code_only(monkeypatch, capsys):
    code, text, sent = _refused_main(monkeypatch, capsys, "IG refused: HTTPError HTTP 403 error.public-api.exceeded-api-key-allowance")
    assert code == 1 and len(sent) == 1
    (session, component, summary, detail), kwargs = sent[0]
    assert kwargs["email"] is True and "HTTP 403 error.public-api.exceeded-api-key-allowance" in detail
    assert not set("ABCDE") & set((summary + detail).split()), "no ticker in the email"
    assert "HTTP 403" not in text.split("Stopped")[0]


def test_a_login_pause_stop_sends_no_refusal_email(monkeypatch, capsys):
    code, _, sent = _refused_main(monkeypatch, capsys, "IG logins paused since 2026-12-19 00:40 UTC")
    assert code == 1 and sent == []


def test_the_refusal_email_is_throttled_to_once_a_utc_day(monkeypatch):
    """The real alert path: the same subject twice is sent once (notify._email_alert's day count)."""
    import json
    import notify
    import trade_email
    import config_store
    store, mails = {}, []
    monkeypatch.setenv("RESEND_API_KEY", "k")
    monkeypatch.setattr(trade_email, "email_allowed", lambda s: True)
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: "ref")
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **k: mails.append(k) or True)
    monkeypatch.setattr(config_store, "get_value", lambda key, default="": store.get(key, default))
    monkeypatch.setattr(config_store, "set_value", lambda key, v, updated_by="": store.__setitem__(key, v) or True)
    monkeypatch.setattr(notify, "slack_enabled", lambda *a, **k: False)
    for _ in range(2):
        _REAL_ALERT_REFUSAL("IG refused: HTTPError HTTP 429 ")
    assert len(mails) == 1 and "HTTP 429" in mails[0]["text"]


def test_a_stored_code_is_the_pin_then_the_row():
    assert ig_shim.stored_epic("PYPL", {"PYPL": "X"}) == "UC.D.PYPLVUS.DAILY.IP"
    assert ig_shim.stored_epic("GBPUSD", {}) == "CS.D.GBPUSD.CFD.IP"
    assert ig_shim.stored_epic("PRU.L", {"PRU.L": EPIC}) == EPIC
    assert ig_shim.stored_epic("PRU.L", {}) is None


@pytest.mark.parametrize("outcome", ["error", "listed"])
def test_an_error_never_overwrites_evidence(monkeypatch, outcome):
    job, calls = _job(), []
    monkeypatch.setattr(job, "_db_run", lambda sql, **k: calls.append((sql, k)))
    job.save(job._row("A", EPIC, outcome))
    sql, values = calls[0]
    updated = [c.split(" = ")[0] for c in sql.split("do update set ")[1].split(", ")]
    assert "on conflict (ticker, epic)" in sql
    if outcome == "error":
        assert updated == ["attempted_at", "last_error"] and values["checked_at"] is None
    else:
        assert {"verdict", "outcome", "checked_at", "why", "last_error"} <= set(updated) and values["checked_at"]


def test_the_columns_written_exist_and_the_job_is_scheduled():
    import ast
    import run_schema
    migrations = dict(run_schema.MIGRATIONS)
    sql = migrations["ig_listing_evidence: create"] + migrations["ig_listing_evidence: add listing_ok"]
    assert all(f"{c} " in sql for c in _job().FIELDS + ["attempted_at", "checked_at"])
    assert "ig_listing_evidence: row level security" in dict(run_schema.MIGRATIONS)
    tree = ast.parse(open("setup_cronjobs.py", encoding="utf-8").read())
    jobs = next(ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "JOBS")
    assert ("IG Listing Evidence", "45 0 * * 0,2-6", "trading-ig-listing-evidence.yml") in jobs


def test_a_name_search_of_only_other_markets_does_not_alert(monkeypatch):
    us = {**PRU, "epic": "UA.D.PRUUS.DAILY.IP"}
    db, alerts, asked = _wire(monkeypatch, {"PRU": [{**PRU, "instrumentName": "Aviva PLC"}], "prudential": [us]})
    assert ig_shim.get_epic("PRU.L", store=False) is None
    assert asked == ["PRU", "prudential"] and not alerts and not db.writes()


# ---- rulings of 2026-11-30 after the identity check landed --------------------------------------------------------------

@pytest.mark.parametrize("ticker,epic,ig,ours,kind,expected,price,verdict", [
    ("PRU.L", "KA.D.PRU.DAILY.IP", "Prudential", "Prudential plc", "SHARES", "SHARES", True, "PROVEN"),
    ("PRU.L", "KA.D.PRU.DAILY.IP", "Prudential", "Prudential plc", "SHARES", "SHARES", False, "NOT_PROVEN"),
    ("PRU.L", "KA.D.PRU.DAILY.IP", "Prudential", "Prudential plc", "INDICES", "SHARES", True, "NOT_PROVEN"),
    ("PRU.L", "KA.D.PRU.DAILY.IP", "Prudential", "Prudential plc", None, None, True, "NOT_PROVEN"),
    ("PRU.L", "KA.D.PRU.DAILY.IP", "Aviva PLC", "Prudential plc", "SHARES", "SHARES", True, "NAME_REVIEW"),
    # a pin waives the name rule only: price and type still decide, and a listing rule still refuses
    ("OIL", "CC.D.CL.USS.IP", "Oil - US Crude", "", "COMMODITIES", "COMMODITIES", True, "PROVEN"),
    ("OIL", "CC.D.CL.USS.IP", "Oil - US Crude", "", "COMMODITIES", "COMMODITIES", False, "NOT_PROVEN"),
    ("PYPL", "KA.D.PYPL.DAILY.IP", "PayPal", "PayPal Holdings, Inc.", "SHARES", "SHARES", True, "WRONG"),
    # a heuristic pin outside the share families
    ("^FTSE", "IX.D.FTSE.CASH.IP", "FTSE 100", "FTSE 100 Index", "INDICES", "INDICES", True, "PROVEN"),
    ("GBPUSD", "CS.D.GBPUSD.CFD.IP", "GBP/USD", "", "CURRENCIES", "CURRENCIES", True, "PROVEN"),
    ("GBPUSD", "CS.D.GBPUSD.CFD.IP", "GBP/USD", "", "SHARES", "CURRENCIES", True, "NOT_PROVEN"),
    # not a pin: no name of our own is never proven
    ("PRU.L", "KA.D.PRU.DAILY.IP", "Prudential", "", "SHARES", "SHARES", True, "UNVERIFIED"),
])
def test_the_one_verdict(ticker, epic, ig, ours, kind, expected, price, verdict):
    assert ig_shim.identity_verdict(ticker, epic, ig, ours, ig_type=kind, expected_type=expected,
                                    price_match=price, listing_ok=True) == verdict


def test_without_the_evidence_nothing_is_proven():
    assert ig_shim.identity_verdict("PRU.L", EPIC, "Prudential", "Prudential plc") == "OK"


@pytest.mark.parametrize("market,kind", [("FX", "CURRENCIES"), ("Crypto", "CURRENCIES"), ("Indices", "INDICES"),
                                         ("Commodities", "COMMODITIES"), ("Government Bonds", "SHARES"),
                                         ("FTSE 100", "SHARES")])
def test_the_expected_type_is_keyed_on_our_market(monkeypatch, market, kind):
    ticker, epic = ("^FTSE", "IX.D.FTSE.CASH.IP") if kind == "INDICES" else ("PRU.L", EPIC)  # an index takes IX.D.
    _wire(monkeypatch, {f"/markets/{epic}": _details(kind=kind)})
    row, _ = _job().collect(ticker, epic, market)
    assert row["type_ok"] and row["verdict"] == "proven"


@pytest.mark.parametrize("answers,epic", [
    ({}, EPIC),
    ({PATH: ig_shim.requests.ConnectionError(f"Max retries exceeded with url: /markets/{EPIC}")}, EPIC),
    ({PATH: _Refusal(403, "error.public-api.exceeded-account-allowance")}, EPIC),
    ({"PRU": [OTHER]}, None),
])
def test_the_public_log_carries_no_ticker_epic_price_or_name(monkeypatch, capsys, answers, epic):
    import logging
    job = _job()
    root = logging.getLogger()
    saved_handlers, level = root.handlers[:], root.level
    _wire(monkeypatch, answers)
    monkeypatch.setattr(ig_shim, "session", ig_shim.session)
    monkeypatch.setattr(ig_shim, "_read_block", lambda a: None)
    monkeypatch.setattr(ig_shim, "login_for_job", lambda n: None)
    monkeypatch.setattr(job, "pending", lambda: [("PRU.L", epic, "FTSE 100")])
    monkeypatch.setattr(job, "save", lambda r: None)
    monkeypatch.setattr(job, "_proven_now", lambda: 0)
    monkeypatch.setattr(job, "promote", lambda start: 0)          # test_ig_promotion.py
    monkeypatch.setattr(job, "_now", lambda: datetime(2026, 12, 1, 1, 0, tzinfo=UTC))
    try:
        job.run()
        logging.getLogger("ig_shim").error("get_epic PRU.L: KA.D.PRU.DAILY.IP Prudential 1180.0")
        out = capsys.readouterr()
    finally:
        root.handlers[:], root.level = saved_handlers, level
    text = out.out + out.err
    assert "Recorded" in text or "Stopped" in text
    for secret in ("PRU", "KA.D", "Prudential", "Aviva", "1180"):
        assert secret not in text, text


def test_a_crash_is_reported_without_its_message(monkeypatch, capsys):
    import logging
    job = _job()
    root = logging.getLogger()
    saved_handlers, level = root.handlers[:], root.level

    values = ("PRU.L", EPIC)                          # runtime values: the log may show code lines, never these

    def boom():
        raise RuntimeError(f"Failing row contains {values}")
    monkeypatch.setattr(job, "main", boom)
    monkeypatch.setattr(job, "promote", lambda start: 0)
    try:
        assert job.run() == 1
        out = capsys.readouterr()
    finally:
        root.handlers[:], root.level = saved_handlers, level
    assert "RuntimeError" in out.err and "boom" in out.err
    assert "failed: RuntimeError at:" in out.err and "KA.D" not in out.err


@pytest.mark.parametrize("web,verdict,without_evidence", [(None, "PROVEN", "OK"), ("1", "UNVERIFIED", "UNVERIFIED")])
def test_equal_names_are_possibly_copied_only_on_the_website(monkeypatch, web, verdict, without_evidence):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    if web:
        monkeypatch.setenv("HVF_WEB_TIER", web)
    row = ("PRU.L", EPIC, "Prudential PLC", "Prudential plc")
    assert ig_shim.identity_verdict(*row, ig_type="SHARES", expected_type="SHARES", price_match=True,
                                    listing_ok=True) == verdict
    assert ig_shim.identity_verdict(*row) == without_evidence


@pytest.mark.parametrize("ours", ["", None, "XAUUSD"])
@pytest.mark.parametrize("web", [None, "1"])
def test_a_commodity_with_no_yahoo_name_and_no_pin_is_never_proven(monkeypatch, ours, web):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    if web:
        monkeypatch.setenv("HVF_WEB_TIER", web)
    assert "XAUUSD" not in ig_shim._EPIC_VERIFIED_OVERRIDES and "XAUUSD" not in ig_shim._EPIC_HEURISTIC_PINS
    assert ig_shim.identity_verdict("XAUUSD", "CS.D.USCGC.TODAY.IP", "Spot Gold", ours, ig_type="COMMODITIES",
                                    expected_type="COMMODITIES", price_match=True) == "UNVERIFIED"



def test_a_heuristic_pin_on_a_share_family_keeps_the_name_rule(monkeypatch):
    monkeypatch.setitem(ig_shim._EPIC_HEURISTIC_PINS, "XYZ", "SA.D.XYZ.DAILY.IP")
    assert not ig_shim.name_confirmed("XYZ", "SA.D.XYZ.DAILY.IP", "Another Company", "XYZ Corp")


# ---- test, security and reliability conditions, 2026-12-01 ------------------------------------------------------------

@pytest.mark.parametrize("hold_row", [("KA.D.PRU.DAILY.IP", "Prudential PLC", "checked by hand"),
                                      (None, None, "wrong-company match 2026-11-30")], ids=["cached", "removed"])
def test_a_held_ticker_is_never_proven_even_when_every_rule_passes(monkeypatch, hold_row):
    db, _, _ = _wire(monkeypatch, {})
    monkeypatch.setattr(db, "run", lambda sql, **k: [hold_row])
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert row["verdict"] == "person" and all(row[r] for r in RULES)
    assert row["why"].startswith(f"order hold: {hold_row[2]}; verdict PROVEN")


def _main_with(monkeypatch, capsys, **wired):
    """Run job.run() (the public log) with the given stubs; return the exit code and everything printed."""
    import logging
    job = _job()
    root = logging.getLogger()
    saved_handlers, level = root.handlers[:], root.level
    monkeypatch.setattr(ig_shim, "session", ig_shim.IGSession(api_key="k", username="u", password="p", account_id="A"))
    monkeypatch.setattr(ig_shim, "_read_block", lambda a: None)
    monkeypatch.setattr(ig_shim, "login_for_job", lambda n: wired.get("note"))
    monkeypatch.setattr(job, "pending", lambda: [(t, None, "FX") for t in "ABCDE"])
    monkeypatch.setattr(job, "collect", wired.get("collect", job.collect))
    monkeypatch.setattr(job, "save", lambda r: None)
    monkeypatch.setattr(job, "_proven_now", lambda: 0)
    monkeypatch.setattr(job, "promote", lambda start: 0)          # test_ig_promotion.py
    monkeypatch.setattr(job, "_now", lambda: datetime(2026, 12, 1, 1, 0, tzinfo=UTC))
    try:
        code = job.run()
        if wired.get("warn"):
            import warnings
            warnings.warn("Prudential KA.D.PRU.DAILY.IP")
        out = capsys.readouterr()
    finally:
        logging.captureWarnings(False)
        root.handlers[:], root.level = saved_handlers, level
    return code, out.out + out.err


def test_a_login_failure_logs_the_class_of_failure_only(monkeypatch, capsys):
    code, text = _main_with(monkeypatch, capsys, note="IG LOGIN ERROR (KeyError: 'secret-detail')")
    assert code == 1 and "IG LOGIN ERROR - nothing checked" in text and "secret-detail" not in text


def test_search_errors_are_counted_under_a_fixed_category(monkeypatch, capsys):
    _wire(monkeypatch, {})
    monkeypatch.setattr(ig_shim, "get_epic", lambda t, store=True: None)
    monkeypatch.setattr(ig_shim, "epic_missing_why", lambda t: "KA.D.PRU Prudential could not be read: free text")
    code, text = _main_with(monkeypatch, capsys)
    assert code == 1 and "{'search not completed': 5}" in text and "Prudential" not in text


def test_a_python_warning_does_not_reach_the_public_log(monkeypatch, capsys):
    """pytest records warnings itself, so a stand-in for Python's default printer shows what a real run would print."""
    import sys
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        warnings.showwarning = lambda message, *a, **k: print(message, file=sys.stderr)
        _, text = _main_with(monkeypatch, capsys, collect=lambda t, e, m: (None, None), warn=True)
    assert "Recorded" in text and "KA.D" not in text


@pytest.mark.parametrize("mode,current,says", [("on", True, "closes from the price bars file"),
                                               ("on", False, "closes from the database (price bars mode on"),
                                               ("off", None, "closes from the database (price bars mode off")])
def test_the_log_says_where_the_closes_came_from(monkeypatch, capsys, mode, current, says):
    import price_bars
    monkeypatch.setattr(price_bars, "mode", lambda: mode)
    monkeypatch.setitem(price_bars._STATE, "current", current)
    _, text = _main_with(monkeypatch, capsys, collect=lambda t, e, m: (None, None))
    assert says in text


def test_the_workflow_builds_and_fetches_the_bars_file_with_read_only_permissions():
    import yaml
    with open(".github/workflows/trading-ig-listing-evidence.yml", encoding="utf-8") as fh:
        flow = yaml.safe_load(fh)
    assert flow["permissions"] == {"contents": "read"}
    bars, run = flow["jobs"]["bars_file"], flow["jobs"]["run"]
    assert bars == {"uses": "./.github/workflows/trading-bars-file.yml", "secrets": "inherit"}
    assert run["needs"] == "bars_file" and "!cancelled()" in run["if"]
    runs = [s.get("run") for s in run["steps"]]
    fetch = runs.index("bash .github/scripts/fetch_price_bars.sh on")
    assert fetch < runs.index("python run_ig_listing_evidence.py") and run["steps"][fetch]["continue-on-error"]
    assert {"IONOS_HOST", "IONOS_USER", "IONOS_PORT"} <= set(flow["env"])


def test_the_workflow_time_limit_is_longer_than_the_run_window():
    """P-100: at 150 minutes the runner would cancel a run that the script had not yet stopped."""
    import yaml
    job = _job()
    with open(".github/workflows/trading-ig-listing-evidence.yml", encoding="utf-8") as fh:
        limit = yaml.safe_load(fh)["jobs"]["run"]["timeout-minutes"]
    minutes = lambda at: at[0] * 60 + at[1]
    window = minutes(job.NO_NEW_TICKER_FROM) - minutes(job.RUN_FROM)
    assert limit >= window + 15, f"time limit {limit} min, window {window} min plus 15 for setup"


def test_the_runbook_creates_the_evidence_cron_job_before_repairing_it():
    """P-101: `repair` skips a job that is not on cron-job.org, so step 4 must create it first."""
    with open("docs/OPS_RUNBOOK.md", encoding="utf-8") as fh:
        section = fh.read().split("## IG listing evidence", 1)[1].split("\n## ", 1)[0]
    step = section.split("\n4. ", 1)[1].split("\n5. ", 1)[0]
    assert -1 < step.find("`create-missing`") < step.find("`repair`")
    assert "REPAIRED + ENABLED" in step


def test_repair_skips_an_evidence_job_that_is_not_on_cron_job_org(monkeypatch, capsys):
    """The fact the runbook step rests on: a skip is printed, nothing is written and the exit code is 0."""
    monkeypatch.setenv("CRONJOB_API_KEY", "placeholder")
    import setup_cronjobs
    monkeypatch.setattr(setup_cronjobs, "get_existing_jobs", lambda: {})
    monkeypatch.setattr(setup_cronjobs.requests, "patch", lambda *a, **k: pytest.fail("repair wrote a job"))
    assert setup_cronjobs.repair_jobs(["IG Listing Evidence"]) == 0
    assert "SKIP (not on cron-job.org - use --create-missing): IG Listing Evidence" in capsys.readouterr().out


@pytest.mark.parametrize("title,enabled", [("IG Listing Evidence", False), ("Order Bridge", True)])
def test_the_evidence_cron_job_is_created_switched_off(monkeypatch, title, enabled):
    monkeypatch.setenv("CRONJOB_API_KEY", "placeholder")
    import importlib
    import setup_cronjobs
    setup = importlib.reload(setup_cronjobs)
    sent = []
    answer = type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: {"jobId": 1}})()
    monkeypatch.setattr(setup.requests, "put", lambda url, **k: sent.append(k["json"]["job"]) or answer)
    setup.create_job(title, "45 0 * * 0,2-6", "x.yml")
    assert sent[0]["enabled"] is enabled
