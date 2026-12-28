"""promote() (P-151): a proven 'found' evidence row becomes an epic_lookup row only when every rule holds; and the two
things that feed it (the NO_EPIC class, the queue order). The database is SQLite in memory, so the job's own SQL runs;
IG is never asked. PRU.L is test_epic_listing's real Prudential PLC row. Every other row is CONSTRUCTED for the test
(CTY.L/CLIG, GOOGL/GOOG and SIEMENS.NS/SIE are the architect's cases, not rows read from IG)."""
import json
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

import ig_shim
import notify
import run_ig_listing_evidence as job

PRU = "KA.D.PRU.DAILY.IP"
NOW = datetime(2026, 12, 18, 1, 0, tzinfo=timezone.utc)
START = NOW - timedelta(minutes=5)


class _Sq:
    def __init__(self):
        self.con, self.wrote, self.fail = sqlite3.connect(":memory:"), [], None
        columns = ", ".join(job.FIELDS + ["attempted_at", "checked_at"])
        self.con.executescript(f"""
            create table epic_lookup (ticker text primary key, epic text, description text, market_type text,
                                      order_hold text);
            create table epic_lookup_removed (ticker text, epic text, reason text, removed_at text, cleared_at text,
                                              order_hold text);
            create table ig_listing_evidence ({columns}, primary key (ticker, epic));
            create table missed_trade_log (trade_date text, ticker text, reason_class text);
            create table instrument_mcap (ticker text, mcap real);""")

    def run(self, sql, **kw):
        if self.fail and self.fail[0] in sql:
            raise self.fail[1]
        sql = re.sub(r"= any\(:(\w+)\)", r"in (select value from json_each(:\1))", sql).replace("ctid", "rowid")
        args = {k: json.dumps(v) if isinstance(v, list) else v.isoformat() if isinstance(v, date) else v
                for k, v in kw.items()}
        rows = [list(r) for r in self.con.execute(sql, args).fetchall()]
        if not sql.lstrip().lower().startswith("select"):
            self.wrote.append(" ".join(sql.split()).lower())
        return rows

    def close(self):
        pass

    def stored(self):
        return self.con.execute("select ticker, epic, description, market_type from epic_lookup order by 1").fetchall()


@pytest.fixture
def world(monkeypatch):
    import run_hvf_report
    import web_store
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)     # another module leaves it set; equal names then count as copied
    db, emails = _Sq(), []
    universe = {"FTSE 100": ["PRU.L", "CTY.L"], "NASDAQ 100": ["GOOGL", "PYPL"], "NSE (India)": ["SIEMENS.NS"],
                "S&P 500": ["MMC", "MRSH", "FI", "FISV", "AAPL"]}
    monkeypatch.setattr(run_hvf_report, "UNIVERSE", universe)
    monkeypatch.setattr(job, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr("db_pool.get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", True)
    monkeypatch.setattr(job, "PROMOTE_WRITE", True)
    monkeypatch.setattr(job, "WRONG_ALERT_EMAIL", True)     # the email tests; the shipped default is off
    monkeypatch.setattr(job, "_now", lambda: NOW)
    monkeypatch.setattr(web_store, "read_json_store", lambda k: (True, {"PRU.L": "Financials"}))
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: emails.append((a, k)))
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: pytest.fail("promotion asked IG"))
    monkeypatch.setattr(ig_shim, "get_epic", lambda *a, **k: pytest.fail("promotion called get_epic"))
    db.universe, db.emails = universe, emails
    return db


def _found(db, monkeypatch, ticker="PRU.L", epic=PRU, ig_name="Prudential", our_name="Prudential plc", at=NOW, **over):
    """One evidence row, written by the job's own save()."""
    row = job._row(ticker, epic, "found", ig_name=ig_name, our_name=our_name, ig_type="SHARES", price_ok=True,
                   market_ok=True, type_ok=True, name_ok=True, listing_ok=True)
    row.update(verdict="proven")
    row.update(over)
    with monkeypatch.context() as m:
        m.setattr(job, "_now", lambda: at)
        job.save(row)
    db.wrote.clear()


def _promote(caplog, start=START):
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=job.log.name):
        code = job.promote(start)
    return code, "\n".join(r.getMessage() for r in caplog.records if r.name == job.log.name)


def _lookup(db, ticker, epic, hold=None):
    db.con.execute("insert into epic_lookup values (?,?,?,?,?)", (ticker, epic, "x", "SHARES", hold))


def test_the_switch_ships_off():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_fresh_job", job.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh.PROMOTE_WRITE is False


def test_a_clean_row_is_written_once(world, monkeypatch, caplog):
    _found(world, monkeypatch)
    code, text = _promote(caplog)
    assert code == 0 and world.stored() == [("PRU.L", PRU, "Prudential", "SHARES")]
    assert "written: 1; refused by rule: {}" in text and not world.emails
    assert "without a market cap: 1; without a sector: 0" in text
    code, text = _promote(caplog)                                    # the next pass finds it stored and writes nothing
    assert "refused by rule: {'already stored': 1}" in text and len(world.stored()) == 1


def test_with_the_switch_off_nothing_is_written(world, monkeypatch, caplog):
    _found(world, monkeypatch)
    monkeypatch.setattr(job, "PROMOTE_WRITE", False)
    code, text = _promote(caplog)
    assert code == 0 and world.wrote == [] and world.stored() == []
    assert "Promotion (write switch off)" in text and "would be written: 1" in text


def _removed(db, monkeypatch):
    db.con.execute("insert into epic_lookup_removed values ('PRU.L','X','wrong','2026-12-01',null,null)")


def _removed_log_only(db, monkeypatch):
    _removed(db, monkeypatch)
    monkeypatch.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", False)


def _hold(db, monkeypatch):
    db.con.execute("insert into epic_lookup_removed values ('PRU.L','X','wrong','2026-12-01','2026-12-02','held')")
    db.con.execute("insert into epic_lookup_removed values ('PRU.L','X','wrong','2026-12-01',null,'held')")


def _evidence_of_another(db, monkeypatch):
    _found(db, monkeypatch, ticker="CTY.L", at=NOW - timedelta(days=30), verdict="person")


def _later_empty(db, monkeypatch):
    _found(db, monkeypatch, epic="", outcome="not_found", at=NOW + timedelta(seconds=1), verdict="person")


def _later_empty_then_error(db, monkeypatch):
    _later_empty(db, monkeypatch)
    _found(db, monkeypatch, epic="", outcome="error", at=NOW + timedelta(seconds=2), last_error="Timeout", verdict=None)


def _later_error(db, monkeypatch):
    _found(db, monkeypatch, outcome="error", at=NOW + timedelta(seconds=1), last_error="Timeout", verdict=None)


REFUSALS = {
    "not scanned": ("not scanned", lambda db, m: db.universe["FTSE 100"].remove("PRU.L")),
    "hold": ("order hold", _hold),
    "removed": ("removed row", _removed),
    "removed, block off": ("removed row", _removed_log_only),
    "price": ("failed rule", {"price_ok": False}),
    "market": ("failed rule", {"market_ok": False}),
    "type": ("failed rule", {"type_ok": False}),
    "name": ("failed rule", {"name_ok": False}),
    "listing": ("failed rule", {"listing_ok": False}),
    "listing, never recorded": ("failed rule", {"listing_ok": None}),
    "mixed types": ("mixed IG types", lambda db, m: db.universe.update({"Indices": ["PRU.L"]})),
    "verdict": ("identity verdict", {"ig_name": "Aviva PLC"}),
    "shared, stored": ("shared epic", lambda db, m: _lookup(db, "PRU", PRU)),
    "shared, pinned": ("shared epic", lambda db, m: m.setitem(ig_shim._EPIC_VERIFIED_OVERRIDES, "OTHER", PRU)),
    "shared, heuristic": ("shared epic", lambda db, m: m.setitem(ig_shim._EPIC_HEURISTIC_PINS, "OTHER", PRU)),
    "shared, confirmed": ("shared epic", lambda db, m: m.setitem(ig_shim._IDENTITY_CONFIRMED, "OTHER", PRU)),
    "shared, any evidence": ("shared epic", _evidence_of_another),
    "newer empty row": ("newer evidence differs", _later_empty),
    "error does not unblock": ("newer evidence differs", _later_empty_then_error),
    "later attempt failed": ("later attempt failed", _later_error),
}


@pytest.mark.parametrize("case", REFUSALS)
def test_each_rule_refuses_and_names_itself(world, monkeypatch, caplog, case):
    rule, change = REFUSALS[case]
    _found(world, monkeypatch, **(change if isinstance(change, dict) else {}))
    if callable(change):
        change(world, monkeypatch)
        world.wrote.clear()
    before = world.stored()
    code, text = _promote(caplog)
    assert f"refused by rule: {{'{rule}': 1}}" in text, text
    assert world.stored() == before and world.wrote == [] and code == 0
    assert bool(world.emails) == (rule in job.WRONG_LOOKING)


@pytest.mark.parametrize("ticker,epic,ig_name,our_name", [
    ("CTY.L", "KA.D.CLIG.DAILY.IP", "City of London Investment Group PLC", "City of London Investment Trust plc"),
    ("GOOGL", "UB.D.GOOGUS.DAILY.IP", "Alphabet Inc", "Alphabet Inc."),
    ("SIEMENS.NS", "SD.D.SIE.DAILY.IP", "Siemens AG", "Siemens Limited"),
])
def test_a_proven_row_on_another_code_goes_to_a_person(world, monkeypatch, caplog, ticker, epic, ig_name, our_name):
    """CONSTRUCTED rows. The precondition matters: the name and market rules call each one PROVEN."""
    assert ig_shim.identity_verdict(ticker, epic, ig_name, our_name, ig_type="SHARES", expected_type="SHARES",
                                    price_match=True, listing_ok=True) == "PROVEN"
    _found(world, monkeypatch, ticker=ticker, epic=epic, ig_name=ig_name, our_name=our_name)
    _, text = _promote(caplog)
    assert "refused by rule: {\"code is not the ticker's\": 1}" in text and world.stored() == []
    assert world.emails == []       # counted and logged, not emailed (data-quality 2026-12-18)


@pytest.mark.parametrize("ticker,epic,match", [
    ("LAND.L", "KA.D.LAND.DAILY.IP", "exact"), ("AAPL", "UC.D.AAPLUS.DAILY.IP", "us"),
    ("0836.HK", "AC.D.836HK.DAILY.IP", "exact"), ("CTY.L", "KA.D.CLIG.DAILY.IP", None), ("PRU.L", "", None),
])
def test_the_one_definition_of_the_tickers_own_code(ticker, epic, match):
    assert ig_shim.epic_body_match(ticker, epic) == match


@pytest.mark.parametrize("stored,epic,rule", [
    (PRU, PRU, "already stored"), ("KA.D.OLD.DAILY.IP", PRU, "different epic")])
def test_an_existing_row_is_never_changed(world, monkeypatch, caplog, stored, epic, rule):
    _lookup(world, "PRU.L", stored)
    before = world.stored()
    _found(world, monkeypatch, epic=epic)
    _, text = _promote(caplog)
    assert f"refused by rule: {{'{rule}': 1}}" in text and world.stored() == before and world.wrote == []
    assert ig_shim.cache_epic("PRU.L", "KA.D.NEW.DAILY.IP", "n", "SHARES") is False and world.stored() == before


def test_a_pinned_ticker_is_not_given_another_epic(world, monkeypatch, caplog):
    _found(world, monkeypatch, ticker="PYPL", epic="UB.D.PYPLUS.DAILY.IP", ig_name="PayPal Holdings Inc",
           our_name="PayPal Holdings, Inc.")
    _, text = _promote(caplog)
    assert "refused by rule: {'different epic': 1}" in text and world.stored() == []


@pytest.mark.parametrize("ticker,twin", [("MMC", "MRSH"), ("MRSH", "MMC"), ("FI", "FISV"), ("FISV", "FI")])
@pytest.mark.parametrize("how", ["stored", "proven", "proven, listing never recorded", "proven, listing failed"])
def test_one_company_under_two_symbols_gets_one_epic(world, monkeypatch, caplog, ticker, twin, how):
    """A twin's proof without listing_ok true (a legacy row, or the listing rule failed) still refuses: the same-company
    check reads PROVEN_ANY_SQL, so the stricter PROVEN_SQL never weakens a refusal (test specialist, 2026-12-19)."""
    if how == "stored":
        _lookup(world, twin, "UB.D.TWIN.DAILY.IP")
    else:
        listing = {"proven": True, "proven, listing never recorded": None, "proven, listing failed": False}[how]
        _found(world, monkeypatch, ticker=twin, epic="UB.D.TWIN.DAILY.IP", at=START - timedelta(days=1),
               listing_ok=listing)
    _found(world, monkeypatch, ticker=ticker, epic=f"UB.D.{ticker}US.DAILY.IP", ig_name="Same Co",
           our_name="Same Co")
    _, text = _promote(caplog)
    assert "refused by rule: {'same company': 1}" in text, text
    assert not [r for r in world.stored() if r[0] == ticker]


@pytest.mark.parametrize("over", [{"verdict": "person"}, {"outcome": "listed"}, {"outcome": "error"}, {"epic": ""}])
def test_only_proven_found_rows_with_an_epic_are_considered(world, monkeypatch, caplog, over):
    _found(world, monkeypatch, **over)
    if over.get("outcome") == "error":
        world.con.execute("update ig_listing_evidence set checked_at = ?", (NOW.isoformat(),))
    _, text = _promote(caplog)
    assert " 0 proven 'found' rows" in text and world.stored() == []


@pytest.mark.parametrize("age,considered", [(timedelta(days=8), 1), (timedelta(days=8, seconds=1), 0)])
def test_a_proof_lasts_eight_days(world, monkeypatch, caplog, age, considered):
    _found(world, monkeypatch, at=NOW - age)
    _, text = _promote(caplog, start=NOW - timedelta(days=30))
    assert f" {considered} proven 'found' rows" in text and len(world.stored()) == considered


def test_only_rows_checked_in_this_run_are_promoted(world, monkeypatch, caplog):
    _found(world, monkeypatch, at=START - timedelta(seconds=1))
    _, text = _promote(caplog)
    assert " 0 proven 'found' rows" in text and world.stored() == []


def test_a_row_that_appears_first_is_reported(world, monkeypatch, caplog):
    _found(world, monkeypatch)
    monkeypatch.setattr(ig_shim, "cache_epic", lambda *a: False)
    _, text = _promote(caplog)
    assert "written: 0; refused by rule: {'row not written': 1}" in text


@pytest.mark.parametrize("enforce", [True, False])
def test_an_unreadable_removed_table_refuses_and_fails_the_job(world, monkeypatch, caplog, enforce):
    _found(world, monkeypatch)
    monkeypatch.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", enforce)
    world.fail = ("select removed_at", TimeoutError("host db.example"))
    code, text = _promote(caplog)
    assert code == 1 and world.stored() == [] and "TimeoutError" in text and "db.example" not in text
    assert "refused by rule: {'removed table unreadable': 1}" in text


def test_with_the_removed_block_off_no_clean_row_is_written(world, monkeypatch, caplog):
    _found(world, monkeypatch)
    monkeypatch.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", False)
    _, text = _promote(caplog)
    assert world.stored() == [] and "EPIC_REMOVED_ENFORCE) is off" in text


def test_one_email_a_run_and_nothing_about_an_instrument_in_the_public_log(world, monkeypatch, caplog):
    _found(world, monkeypatch, ig_name="Aviva PLC")
    _found(world, monkeypatch, ticker="CTY.L", epic="KA.D.CLIG.DAILY.IP", ig_name="City of London", our_name="City of London",
           name_ok=False)
    _found(world, monkeypatch, ticker="AAPL", epic="UC.D.AAPLUS.DAILY.IP", ig_name="Apple Inc", our_name="Apple Inc.")
    _, text = _promote(caplog)
    assert len(world.emails) == 1
    (session, component, summary, detail), kwargs = world.emails[0]
    assert kwargs == {"email": True} and summary.startswith("2 proven epic(s)")
    assert "PRU.L" in detail and "CTY.L" in detail and "no market cap: AAPL" in detail and "no sector: AAPL" in detail
    for secret in ("PRU", "CTY", "CLIG", "AAPL", "KA.D", "Aviva"):
        assert secret not in text


def test_an_unreadable_sector_cache_fails_the_job(world, monkeypatch, caplog):
    import web_store
    monkeypatch.setattr(web_store, "read_json_store", lambda k: (False, None))
    _found(world, monkeypatch)
    code, text = _promote(caplog)
    assert code == 1 and "sector cache could not be read" in text and "without a sector: unknown" in text


@pytest.mark.parametrize("fail_on", ["outcome = 'found'", "insert into epic_lookup"])
def test_a_database_error_fails_the_run_and_names_its_type(world, monkeypatch, capsys, fail_on):
    _found(world, monkeypatch)
    world.fail = (fail_on, ConnectionResetError("user secret@host"))
    monkeypatch.setattr(job, "main", lambda: 0)
    monkeypatch.setattr(job, "_now", lambda: NOW)
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    try:
        code = job.run()
        out = capsys.readouterr()
    finally:
        logging.captureWarnings(False)
        root.handlers[:], root.level = saved, level
    said = out.out + out.err
    assert code == 1 and "promotion failed: ConnectionResetError" in said and "secret@host" not in said


@pytest.mark.parametrize("main_answer,promoted,want", [(0, 0, 0), (1, 0, 1), (0, 1, 1), (None, 0, 1)])
def test_run_promotes_after_main_whatever_main_answered(monkeypatch, main_answer, promoted, want):
    seen = []

    def main():
        if main_answer is None:
            raise ValueError("x")
        return main_answer
    monkeypatch.setattr(job, "public_log_only", lambda: None)
    monkeypatch.setattr(job, "_now", lambda: NOW)
    monkeypatch.setattr(job, "main", main)
    monkeypatch.setattr(job, "promote", lambda start: seen.append(start) or promoted)
    assert job.run() == want and seen == [NOW]


@pytest.mark.parametrize("why,cls", [
    ("IG's market search returned no market for any search term tried", "NO_EPIC"),
    ("identity check: IG returned markets but none matches the company name Yahoo gives", "WRONG_INSTRUMENT"),
    ("order hold: 2026-12-01: wrong company", "ORDER_HOLD"),
])
def test_the_alert_class_of_get_epics_refusals(why, cls):
    """The reason is built by the live builder, ig_shim._missing_epic_alert."""
    reason = ig_shim._missing_epic_alert(why, "Check epic_lookup / config.EPIC_MAP")
    got, advice = notify._classify_missed_trade(f"[working order] {reason}")
    assert got == cls and advice
    assert cls not in notify._SILENT_MISSED_TRADE_CLASSES


def test_lately_refused_tickers_are_checked_first(world, monkeypatch):
    world.universe.clear()
    world.universe.update({"FTSE 100": ["A.L", "B.L", "C.L", "D.L", "E.L"]})
    day = lambda n: (NOW.date() - timedelta(days=n)).isoformat()
    world.con.executemany("insert into missed_trade_log values (?,?,?)", [
        (day(1), "C.L", "NO_EPIC"), (day(2), "E.L", "WRONG_INSTRUMENT"), (day(3), "B.L", "NO_EPIC"),
        (day(0), "D.L", "SIZE_ZERO")])
    _found(world, monkeypatch, ticker="E.L", epic="KA.D.E.DAILY.IP")          # attempted, so after C.L
    assert [t for t, _, _ in job.pending()] == ["C.L", "E.L", "A.L", "B.L", "D.L"]


def test_an_unreadable_missed_trade_log_keeps_the_normal_order(world, caplog):
    world.universe.clear()
    world.universe.update({"FTSE 100": ["A.L", "B.L"]})
    world.fail = ("missed_trade_log", TimeoutError("host"))
    with caplog.at_level(logging.WARNING, logger=job.log.name):
        assert [t for t, _, _ in job.pending()] == ["A.L", "B.L"]
    assert "missed_trade_log could not be read (TimeoutError); normal queue order" in caplog.text
