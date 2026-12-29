"""Test-specialist cases for P-151 (review of 6d2d1d2, 2026-12-18). What the author's tests left open:

- get_epic's own Step 3 (the LIVE order path) had no test of the lost insert: every fake database answered "one row
  written". The refusal, its reason, and a real failing insert are tested here.
- The email list (WRONG_LOOKING) was only compared with itself.
- epic_body_match had no near-miss (a code that only STARTS with the ticker's).

Rows are CONSTRUCTED unless said otherwise: no database or IG was read for this review. PRU.L / KA.D.PRU.DAILY.IP is
test_epic_listing's real row."""
import datetime as dt

import pytest

import ig_shim
import run_ig_listing_evidence as job
import test_ig_promotion as base
from test_ig_promotion import world  # noqa: F401  (the fixture)

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)

PRU = "KA.D.PRU.DAILY.IP"
PRU_PLC = {"epic": PRU, "instrumentName": "Prudential PLC", "expiry": "DFB", "instrumentType": "SHARES",
           "bid": 1180.0, "offer": 1181.0}


class _RaceDb:
    """epic_lookup is empty when get_epic reads it; the insert then answers `inserted` (pg8000: [] when ON CONFLICT DO
    NOTHING wrote nothing) or raises `fail`."""
    def __init__(self, inserted, fail=None):
        self.inserted, self.fail, self.sql = inserted, fail, []

    def run(self, sql, **kw):
        self.sql.append(" ".join(sql.split()).lower())
        if self.sql[-1].startswith("insert into epic_lookup"):
            if self.fail:
                raise self.fail
            return self.inserted
        if "from price_history" in sql:
            return [(dt.date.today(), 1180.0, 1180.0, 1180.0, 1180.0, 0)]
        return []

    def close(self):
        pass


def _wire(monkeypatch, db):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr("db_pool.get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_EPIC_VERIFIED_OVERRIDES", {})
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Prudential plc")
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim.session, "get", lambda path, params=None, version=None: {"markets": [PRU_PLC]})
    ig_shim.LAST_EPIC_WHY.pop("PRU.L", None)


@pytest.mark.parametrize("inserted", [[], None])
def test_get_epic_refuses_when_its_insert_wrote_nothing_and_says_why(monkeypatch, inserted):
    """The live path: a row appeared between the read and the insert. Nothing is overwritten, None is returned, and the
    missed-order reason names the cause and the search result (it is what the account holder's email quotes)."""
    db = _RaceDb(inserted)
    _wire(monkeypatch, db)
    assert ig_shim.get_epic("PRU.L") is None
    why = ig_shim.epic_missing_why("PRU.L")
    assert "wrote nothing and no epic_lookup row with an epic was found" in why and PRU in why
    writes = [s for s in db.sql if s.startswith("insert")]
    assert len(writes) == 1 and "where epic_lookup.epic = ''" in writes[0]


def test_get_epic_returns_the_epic_only_when_its_own_row_was_written(monkeypatch):
    db = _RaceDb([["PRU.L"]])
    _wire(monkeypatch, db)
    assert ig_shim.get_epic("PRU.L") == PRU


def test_a_failed_insert_raises_out_of_get_epic_with_its_cause(monkeypatch):
    """A real failing step: the insert itself raises. It is not read as 'the row exists' and not swallowed."""
    db = _RaceDb([], fail=TimeoutError("statement timeout"))
    _wire(monkeypatch, db)
    with pytest.raises(TimeoutError, match="statement timeout"):
        ig_shim.get_epic("PRU.L")


def test_the_evidence_search_never_reaches_the_insert(monkeypatch):
    db = _RaceDb([], fail=AssertionError("store=False wrote the cache"))
    _wire(monkeypatch, db)
    assert ig_shim.get_epic("PRU.L", store=False) == PRU


def test_a_lost_race_to_the_same_epic_is_not_a_lost_order(monkeypatch):
    class _SameEpic(_RaceDb):
        def run(self, sql, **kw):
            rows = super().run(sql, **kw)
            if self.sql[-1].startswith("select epic, description, order_hold from epic_lookup") \
                    and any(s.startswith("insert into epic_lookup") for s in self.sql):
                return [(PRU, "Prudential PLC", None)]      # what the other process cached
            return rows
    db = _SameEpic([])
    _wire(monkeypatch, db)
    assert ig_shim.get_epic("PRU.L") == PRU


# --- the email list ------------------------------------------------------------------------------------------------
EMAILED = {"failed rule", "identity verdict", "different epic", "shared epic", "same company", "newer evidence differs"}
COUNTED_ONLY = {"code is not the ticker's", "not scanned", "order hold", "removed row", "removed table unreadable", "mixed IG types",
                "already stored", "later attempt failed", "row not written"}


def test_the_emailed_rules_are_these_and_no_others():
    """Written out, not read back from the module: test_each_rule_refuses compares the set with itself."""
    assert job.WRONG_LOOKING == EMAILED and not (EMAILED & COUNTED_ONLY)


@pytest.mark.parametrize("case", sorted(base.REFUSALS))
def test_each_refusal_is_emailed_or_only_counted_as_listed(world, monkeypatch, caplog, case):  # noqa: F811
    rule, change = base.REFUSALS[case]
    base._found(world, monkeypatch, **(change if isinstance(change, dict) else {}))
    if callable(change):
        change(world, monkeypatch)
    base._promote(caplog)
    assert rule in EMAILED | COUNTED_ONLY
    assert bool(world.emails) == (rule in EMAILED), rule


# --- the ticker's own code -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("ticker,epic", [
    ("F", "UA.D.FORD.DAILY.IP"),            # a code that only starts with the ticker's
    ("F", "UA.D.FUSA.DAILY.IP"),
    ("AAPL", "UC.D.AAPLUSUS.DAILY.IP"),     # US twice
    ("LAND.L", "KA.D.LANDUS.DAILY.IP"),     # only the body is judged here; _wrong_market judges the family
    ("0836.HK", "AC.D.0836HK.DAILY.IP"),
    ("PRU.L", "KA.D"), ("PRU.L", None),
])
def test_a_near_miss_code_is_not_the_tickers_own(ticker, epic):
    want = "us" if (ticker, epic) == ("LAND.L", "KA.D.LANDUS.DAILY.IP") else None
    assert ig_shim.epic_body_match(ticker, epic) == want


@pytest.mark.parametrize("ticker,epic", [("BRK.B", "UA.D.BRKB.DAILY.IP"), ("BT-A.L", "KA.D.BTA.DAILY.IP"),
                                         ("BA..L", "KA.D.BA.DAILY.IP")])
def test_a_share_class_or_dotted_london_code_is_its_own(ticker, epic):
    assert ig_shim.epic_body_match(ticker, epic) == "exact"


def test_the_body_rule_on_the_hand_verified_pairs_in_the_code():
    """MEASURED 2026-12-18 on ig_shim's own hand-verified share pairs (real, read from IG by a person): the body rule
    calls most of them 'not the ticker's'. So that refusal is no sign the code is wrong: it is counted, not emailed.
    The count only documents the rate; the bound fails if someone reads the rule as a wrong-instrument detector."""
    pairs = {(t, e) for table in (ig_shim._EPIC_VERIFIED_OVERRIDES, ig_shim._IDENTITY_CONFIRMED)
             for t, e in table.items() if e.startswith(ig_shim._SHARE_FAMILIES)}
    not_own = [p for p in pairs if not ig_shim.epic_body_match(*p)]
    assert len(pairs) >= 10 and len(not_own) >= len(pairs) // 3, (len(not_own), len(pairs))


# --- the backfill report -------------------------------------------------------------------------------------------
def test_a_null_market_cap_counts_as_missing(world, monkeypatch, caplog):  # noqa: F811
    world.con.execute("insert into instrument_mcap values ('PRU.L', null)")
    base._found(world, monkeypatch)
    _, text = base._promote(caplog)
    assert "without a market cap: 1; without a sector: 0" in text


def test_a_stored_market_cap_is_not_reported_missing(world, monkeypatch, caplog):  # noqa: F811
    world.con.execute("insert into instrument_mcap values ('PRU.L', 1.0)")
    base._found(world, monkeypatch)
    _, text = base._promote(caplog)
    assert "without a market cap: 0; without a sector: 0" in text


def test_the_refusal_count_is_logged_even_when_the_run_then_crashes(world, monkeypatch, caplog):  # noqa: F811
    """A real failing step after the rows were judged: the market-cap read raises. The counts are still in the log."""
    base._found(world, monkeypatch, ig_name="Aviva PLC")
    base._found(world, monkeypatch, ticker="AAPL", epic="UC.D.AAPLUS.DAILY.IP", ig_name="Apple Inc", our_name="Apple Inc.")
    world.fail = ("from instrument_mcap", TimeoutError("host db.example"))
    caplog.clear()
    with caplog.at_level("INFO", logger=job.log.name), pytest.raises(TimeoutError):
        job.promote(base.START)
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == job.log.name)
    assert "written: 1; refused by rule: {'identity verdict': 1}" in text
    assert len(world.emails) == 1 and "not read" in world.emails[0][0][3]


def test_a_holder_of_the_same_epic_under_the_bare_london_key_is_not_the_ticker_itself(world, monkeypatch, caplog):  # noqa: F811
    """PRU (New York) pinned to PRU.L's code is another ticker, though it equals PRU.L without its suffix... and the
    code treats the bare key as the ticker's own pin: stored_epic reads it first. Either way nothing is written twice."""
    monkeypatch.setitem(ig_shim._EPIC_VERIFIED_OVERRIDES, "PRU", PRU)
    base._found(world, monkeypatch)
    _, text = base._promote(caplog)
    assert "refused by rule: {'already stored': 1}" in text and world.stored() == []


# --- Step 3 lost the insert: the architect's branches (2026-12-18). Each one a real failing step, not a mock of the answer.
OTHER = "KA.D.OTHER.DAILY.IP"


class _Row(_RaceDb):
    """The insert wrote nothing; the read-back (`select epic, description, order_hold from epic_lookup`) answers `row`
    or raises `read_fail`."""
    def __init__(self, row=None, read_fail=None):
        super().__init__([])
        self.row, self.read_fail = row, read_fail

    def run(self, sql, **kw):
        out = super().run(sql, **kw)
        if self.sql[-1].startswith("select epic, description, order_hold from epic_lookup") \
                and any(s.startswith("insert into epic_lookup") for s in self.sql):
            if self.read_fail:
                raise self.read_fail
            return [self.row] if self.row else []
        return out


def _lost(monkeypatch, db):
    alerts = []
    _wire(monkeypatch, db)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: alerts.append(a))
    return alerts


def test_a_lost_insert_whose_readback_fails_names_the_error_type_and_is_refused(monkeypatch, caplog):
    alerts = _lost(monkeypatch, _Row(read_fail=TimeoutError("host db.example")))
    assert ig_shim.get_epic("PRU.L") is None
    why = ig_shim.epic_missing_why("PRU.L")
    assert "could not be read back" in why and "TimeoutError" in why and "db.example" not in why
    assert "db.example" not in caplog.text and "TimeoutError" in caplog.text and alerts == []


@pytest.mark.parametrize("db", [lambda: _Row(read_fail=TimeoutError("boom")), lambda: _Row(),
                                lambda: _Row(row=(PRU, "x", None)), lambda: _Row(row=(OTHER, "x", None))],
                         ids=["readback-fails", "no-row", "equal-epic", "different-epic"])
def test_a_lost_insert_logs_no_ticker_or_epic_in_an_actions_run(monkeypatch, caplog, db):
    """Security 2026-12-18: the run log is public. The refusal text still names them (account holder's email)."""
    import logging
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _lost(monkeypatch, db())
    with caplog.at_level(logging.INFO, logger=ig_shim.log.name):
        ig_shim.get_epic("PRU.L")
    lost = [r.getMessage() for r in caplog.records if r.funcName == "_lost_insert"]
    assert lost, caplog.text
    for line in lost:
        assert "PRU" not in line and "KA.D" not in line, line


@pytest.mark.parametrize("db", [lambda: _Row(read_fail=TimeoutError("boom")), lambda: _Row(),
                                lambda: _Row(row=(PRU, "x", None)), lambda: _Row(row=(OTHER, "x", None))],
                         ids=["readback-fails", "no-row", "equal-epic", "different-epic"])
def test_a_lost_insert_line_through_the_installed_actions_formatter_shows_no_ticker_or_epic(monkeypatch, caplog, db):
    """Test specialist 2026-12-18 (b2d3d2c): what a handler WRITES, not only getMessage -- the real log_mask formatter
    installed as in an Actions job (db_pool's install_if_actions skips under pytest, so install() is called here and
    Formatter.format restored by monkeypatch). Each line still says what happened."""
    import logging
    import log_mask
    monkeypatch.setattr(logging.Formatter, "format", logging.Formatter.format)
    log_mask.install()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _lost(monkeypatch, db())
    with caplog.at_level(logging.INFO, logger=ig_shim.log.name):
        ig_shim.get_epic("PRU.L")
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s %(funcName)s %(message)s")
    lines = [fmt.format(r) for r in caplog.records if r.funcName == "_lost_insert"]
    assert len(lines) == 1, caplog.text
    assert "PRU" not in lines[0] and "KA.D" not in lines[0] and "get_epic <instrument>: " in lines[0], lines[0]
    assert any(w in lines[0] for w in ("read back", "wrote nothing", "same epic", "two answers")), lines[0]


def test_a_lost_insert_to_a_row_on_hold_is_refused_with_the_hold(monkeypatch):
    _lost(monkeypatch, _Row(row=(PRU, "x", "wrong company")))
    assert ig_shim.get_epic("PRU.L") is None
    assert ig_shim.epic_missing_why("PRU.L") == f"{ig_shim._HOLD}wrong company"


def test_a_lost_insert_to_a_different_epic_is_refused_kept_and_alerted(monkeypatch):
    db = _Row(row=(OTHER, "x", None))
    alerts = _lost(monkeypatch, db)
    assert ig_shim.get_epic("PRU.L") is None
    why = ig_shim.epic_missing_why("PRU.L")
    assert why == (f"{ig_shim._IDENTITY}epic_lookup holds {OTHER} for this ticker but this search proved {PRU}; "
                   "two answers for one ticker are not ordered on")
    assert len(alerts) == 1 and alerts[0][0] == "PRU.L"
    assert not [s for s in db.sql if s.startswith(("delete", "update"))]      # the row is kept


def test_a_lost_insert_to_an_equal_epic_is_used_and_logged(monkeypatch, caplog):
    import logging
    _lost(monkeypatch, _Row(row=(PRU, "Prudential PLC", None)))
    with caplog.at_level(logging.INFO, logger=ig_shim.log.name):
        assert ig_shim.get_epic("PRU.L") == PRU
    assert "another process cached the same epic" in caplog.text


def test_the_insert_fills_a_row_with_an_empty_epic_and_keeps_its_description(world):  # noqa: F811
    world.con.execute("insert into epic_lookup values ('PRU.L', '', 'Kept name', '', null)")
    assert ig_shim.cache_epic("PRU.L", PRU, "IG name", "SHARES") is True
    assert world.stored() == [("PRU.L", PRU, "Kept name", "SHARES")]


def test_the_insert_never_changes_a_row_that_has_an_epic(world):  # noqa: F811
    world.con.execute("insert into epic_lookup values ('PRU.L', ?, 'Kept', 'SHARES', null)", (OTHER,))
    assert ig_shim.cache_epic("PRU.L", PRU, "IG name", "SHARES") is False
    assert world.stored() == [("PRU.L", OTHER, "Kept", "SHARES")]


# --- the code-form rule is waived only for a confirmed pair --------------------------------------------------------
REAL_PAIRS = [("EWG.L", "KA.D.WPSLN.DAILY.IP"), ("NBIS", "UD.D.YNDX.DAILY.IP"), ("MGM", "SE.D.MGG.DAILY.IP")]


@pytest.mark.parametrize("ticker,epic", REAL_PAIRS)
def test_the_real_confirmed_pairs_pass_the_code_form_rule(ticker, epic):
    """ig_shim._IDENTITY_CONFIRMED's own rows (read from IG by a person)."""
    assert not ig_shim.epic_body_match(ticker, epic) and ig_shim.epic_code_confirmed(ticker, epic)


@pytest.mark.parametrize("ticker,epic", [("EWG.L", "KA.D.OTHER.DAILY.IP"), ("NBIS", "UD.D.NBISX.DAILY.IP"),
                                         ("CTY.L", "KA.D.CLIG.DAILY.IP"), ("PRU.L", "")])
def test_an_unconfirmed_pair_with_another_code_is_not_confirmed(ticker, epic):
    assert not ig_shim.epic_code_confirmed(ticker, epic)


def test_a_heuristic_pin_confirms_the_code(monkeypatch):
    monkeypatch.setitem(ig_shim._EPIC_HEURISTIC_PINS, "ZZZ", "KA.D.OTHERNAME.DAILY.IP")
    assert ig_shim.epic_code_confirmed("ZZZ", "KA.D.OTHERNAME.DAILY.IP")


@pytest.mark.parametrize("ticker,epic", REAL_PAIRS)
def test_a_confirmed_pair_is_not_refused_for_its_code(world, monkeypatch, caplog, ticker, epic):  # noqa: F811
    """The pair is real; the evidence row (names, proof) is CONSTRUCTED, so the identity verdict is stood in as PROVEN."""
    monkeypatch.setitem(world.universe, "FTSE 100", world.universe["FTSE 100"] + [ticker])
    monkeypatch.setattr(ig_shim, "identity_verdict", lambda *a, **k: "PROVEN")
    base._found(world, monkeypatch, ticker=ticker, epic=epic)
    _, text = base._promote(caplog)
    assert "code is not the ticker's" not in text


def test_an_unconfirmed_pair_with_another_code_is_still_refused_and_counted(world, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(ig_shim, "identity_verdict", lambda *a, **k: "PROVEN")
    base._found(world, monkeypatch, ticker="CTY.L", epic="KA.D.CLIG.DAILY.IP")
    _, text = base._promote(caplog)
    assert "refused by rule: {\"code is not the ticker's\": 1}" in text and world.stored() == [] and world.emails == []


def test_the_wrong_looking_email_ships_off_and_the_refusal_is_still_logged(world, monkeypatch, caplog):  # noqa: F811
    import importlib.util
    spec = importlib.util.spec_from_file_location("_fresh_job2", job.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh.WRONG_ALERT_EMAIL is False
    monkeypatch.setattr(job, "WRONG_ALERT_EMAIL", False)
    base._found(world, monkeypatch, name_ok=False)
    _, text = base._promote(caplog)
    assert world.emails == [] and "refused by rule: {'failed rule': 1}" in text and "no email was sent" in text


# --- second review of cb34463 (test-specialist 2026-12-18) -------------------------------------------------------------
def test_the_live_search_prefers_a_confirmed_pair_over_an_equal_other_code(monkeypatch):
    """get_epic's scoring (LIVE path): NBIS / UD.D.YNDX.DAILY.IP is ig_shim._IDENTITY_CONFIRMED's own row, not a pin, so
    it is reached by a search. The other candidate is CONSTRUCTED to tie on everything but the confirmed pair. Listed
    FIRST, so without the confirmed-pair score max() would take it."""
    other = {"epic": "UD.D.NBISX.DAILY.IP", "instrumentName": "Nebius Group NV", "expiry": "DFB",
             "instrumentType": "SHARES", "bid": 1180.0, "offer": 1181.0}
    confirmed = {**other, "epic": "UD.D.YNDX.DAILY.IP", "instrumentName": "Nebius Group NV (24 Hours)"}
    db = _RaceDb([["NBIS"]])
    _wire(monkeypatch, db)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Nebius Group N.V.")
    monkeypatch.setattr(ig_shim.session, "get", lambda path, params=None, version=None: {"markets": [other, confirmed]})
    assert ig_shim.get_epic("NBIS") == "UD.D.YNDX.DAILY.IP"


def test_promotion_uses_the_run_start_taken_before_main_ran(monkeypatch):
    """Rows main() checks are stamped after the start; a start taken after main would leave every one of them out."""
    t0 = dt.datetime(2026, 12, 18, 0, 30, tzinfo=dt.timezone.utc)
    t1 = dt.datetime(2026, 12, 18, 3, 14, tzinfo=dt.timezone.utc)
    clock, seen = {"now": t0}, []

    def main():                         # the run takes time: the clock is at t1 when it returns
        clock["now"] = t1
        return 0
    monkeypatch.setattr(job, "public_log_only", lambda: None)
    monkeypatch.setattr(job, "_now", lambda: clock["now"])
    monkeypatch.setattr(job, "main", main)
    monkeypatch.setattr(job, "promote", lambda start: seen.append(start) or 0)
    assert job.run() == 0 and seen == [t0]


def test_the_whole_run_with_promotion_writing_prints_no_instrument(world, monkeypatch, capsys):  # noqa: F811
    """End to end through run() and the REAL public-log filter, with the write switch and the email ON, so ig_shim's own
    loggers fire (Epic cached, the removed-row refusal, the shared-epic warning). The Actions log is public: no ticker,
    epic or name may reach stdout/stderr. Rows CONSTRUCTED; the removed row is _removed's."""
    import logging
    base._found(world, monkeypatch)                                                       # written: ig_shim logs it
    base._found(world, monkeypatch, ticker="AAPL", epic="UC.D.AAPLUS.DAILY.IP", ig_name="Aviva PLC",
                our_name="Apple Inc.")                                                    # wrong-looking: emailed
    base._found(world, monkeypatch, ticker="GOOGL", epic="UB.D.GOOGLUS.DAILY.IP", ig_name="Alphabet Inc",
                our_name="Alphabet Inc.")
    base._lookup(world, "PYPL", "UB.D.GOOGLUS.DAILY.IP")                                  # shared epic
    world.con.execute("insert into epic_lookup_removed values ('CTY.L','KA.D.CTYX.DAILY.IP','wrong','2026-12-01',null,null)")
    base._found(world, monkeypatch, ticker="CTY.L", epic="KA.D.CTY.DAILY.IP", ig_name="City of London",
                our_name="City of London")                                                # removed row: ig_shim logs it
    monkeypatch.setattr(job, "main", lambda: 0)
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    try:
        code = job.run()
        out = capsys.readouterr()
    finally:
        logging.captureWarnings(False)
        root.handlers[:], root.level = saved, level
    said = out.out + out.err
    assert code == 0 and "Promotion (writing)" in said and "written: 1" in said, said
    assert ("PRU.L", PRU, "Prudential", "SHARES") in world.stored() and len(world.emails) == 1
    for secret in ("PRU", "AAPL", "GOOG", "PYPL", "CTY", "KA.D", "UC.D", "UB.D", "Aviva", "Alphabet", "Prudential",
                   "City of London"):
        assert secret not in said, secret


# MEASURED 2026-12-18: TCAP.L and CAP.PA are in run_hvf_report.UNIVERSE. Their epics here are CONSTRUCTED (the code form
# IG uses for a London and a Paris share; not read from IG). The lost-insert reasons quote the epic, and notify's CAP
# needle "cap" (and SPREAD_VS_STOP's "still") match inside it. P-110 puts NO_EPIC above those needles, so the class holds.
@pytest.mark.parametrize("epic", ["KA.D.TCAP.DAILY.IP", "ED.D.CAPFR.DAILY.IP"])
def test_a_lost_insert_reason_quoting_an_epic_keeps_the_no_epic_class(epic):
    import notify
    why = f"the insert of the search result {epic} wrote nothing and no epic_lookup row with an epic was found, so it was not used"
    reason = ig_shim._missing_epic_alert(why, "Check epic_lookup / config.EPIC_MAP")
    assert notify._classify_missed_trade(f"[working order] {reason}")[0] == "NO_EPIC"
