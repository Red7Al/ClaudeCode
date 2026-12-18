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
    assert "epic_lookup already has a row for this ticker" in why and PRU in why
    writes = [s for s in db.sql if not s.startswith("select")]
    assert len(writes) == 1 and "do nothing" in writes[0] and "do update" not in writes[0]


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


@pytest.mark.xfail(strict=True, reason="FINDING 2026-12-18 (lost order): the row that won the race holds the SAME epic "
                                       "the search just confirmed, and the order is still refused. Remove this mark "
                                       "when Step 3 reads the row back and uses an equal epic.")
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
EMAILED = {"failed rule", "identity verdict", "code is not the ticker's", "different epic", "shared epic",
           "same company", "newer evidence differs"}
COUNTED_ONLY = {"not scanned", "order hold", "removed row", "removed table unreadable", "mixed IG types",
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
    calls most of them 'not the ticker's'. So that refusal is no sign the code is wrong, and it is in the email list.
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
