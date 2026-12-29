"""Test-specialist cases for P-417 (review of b9e58eb, 2026-12-29): the rules through the functions that call them --
get_epic on a stored row, the evidence job's check_pair, the nightly sweep, the stored-proof readers -- and the edges the
author's tests left open. Rows named VOW3, HEN3, PAH3, STO3 and 600276 are real (see test_p417_line_rules); others are
constructed."""
import pytest

import ig_shim
import run_data_quality_audit as dqa
import run_ig_listing_evidence as job
import web_store
from test_ig_listing_evidence import _Db, _details, _wire
from test_p417_line_rules import DE_RIGHT, DE_WRONG, SS, stored  # noqa: F401  (stored is a fixture)

PAH3 = DE_RIGHT[-1]


@pytest.fixture(autouse=True)
def _not_the_website(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


# ---- the order path: a stored row --------------------------------------------------------------------------------------
@pytest.mark.parametrize("yahoo_up", [True, False])
@pytest.mark.parametrize("row", DE_WRONG + SS[:1], ids=lambda r: r[0])
def test_get_epic_refuses_a_stored_wrong_line_and_keeps_the_row(monkeypatch, row, yahoo_up):
    ticker, epic, ig_name, ours = row
    db, _, asked = _wire(monkeypatch, {}, yahoo=ours if yahoo_up else "", cached=(epic, ig_name))
    assert ig_shim.get_epic(ticker) is None
    assert "another market's listing" in ig_shim.epic_missing_why(ticker)
    assert not db.writes() and not asked            # nothing rewritten, IG not asked


@pytest.mark.parametrize("yahoo_up", [True, False])
@pytest.mark.parametrize("row", DE_RIGHT, ids=lambda r: r[0])
def test_get_epic_still_serves_a_preference_tickers_own_stored_line(monkeypatch, row, yahoo_up):
    """PAH3.DE's code (PSHG_p) is not the ticker's: only IG's name shows the line, also when Yahoo does not answer."""
    ticker, epic, ig_name, ours = row
    _wire(monkeypatch, {}, yahoo=ours if yahoo_up else "", cached=(epic, ig_name))
    assert ig_shim.get_epic(ticker) == epic


# ---- the preference rule's edges ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("name,wrong", [("Alphaco AG - Pref", False), ("Alphaco AG Preferred", False),
                                        ("Alphaco AG VZ", False), ("Alphaco AG Vorzugsaktien", False),
                                        ("Alphaco AG PFD", False), ("Prefabco AG", True), ("Alphaco Vzx AG", True),
                                        ("Alphaco AG", True), ("", True), (None, True)])
def test_only_a_preference_word_shows_a_preference_line(name, wrong):
    assert ig_shim._wrong_market("ZZZ3.DE", "ED.D.OTHER.DAILY.IP", name, "Alphaco AG") is wrong


def test_a_near_miss_code_is_not_the_tickers_and_the_rule_is_germanys_only():
    for body in ("ZZZ3GYX", "XZZZ3", "ZZZ3LN", "ZZZ", ""):
        assert ig_shim._wrong_market("ZZZ3.DE", f"ED.D.{body}.DAILY.IP", "Alphaco AG", "Alphaco AG"), body
    assert not ig_shim._wrong_market("ZZZ3.PA", "EC.D.OTHER.DAILY.IP", "Alphaco SA", "Alphaco SA")
    assert not ig_shim._wrong_market("ZZZ4.DE", "ED.D.OTHER.DAILY.IP", "Alphaco AG", "Alphaco AG")


# The five unscanned epic_lookup rows (read 2026-12-29) newly refused: a ticker that is neither a plain US one nor suffixed.
@pytest.mark.parametrize("ticker,epic", [("MORPHO", "ED.D.MOR.DAILY.IP"), ("BUILDO", "AB.D.BIQAU.SEP.IP"),
                                         ("MELANI", "ED.D.ELNGR.DAILY.IP"), ("EUROFX", "EC.D.ERFFP.DAILY.IP"),
                                         ("PLASMA", "AC.D.635HK.DEC.IP")])
def test_a_ticker_with_no_exchange_takes_no_exchanges_family(ticker, epic):
    assert not ig_shim._is_plain_us(ticker) and not ig_shim._is_suffixed(ticker)
    assert ig_shim._wrong_market(ticker, epic)


# ---- depositary words ---------------------------------------------------------------------------------------------------
def test_a_depositary_name_is_not_wrong_when_our_name_says_so_too_and_a_bank_is_not_a_receipt():
    dr = "Alphaco Depositary Receipt"
    assert not ig_shim._wrong_market("ZZZ.NS", "PK.D.ZZZ.DAILY.IP", dr, "Alphaco Ltd GDR")
    assert not ig_shim._wrong_market("ZZZ.NS", "PK.D.ZZZ.DAILY.IP", "National Securities Depositary Ltd", "NSDL")


# ---- the proof ----------------------------------------------------------------------------------------------------------
def test_an_index_is_judged_as_an_index_whatever_its_ticker_looks_like():
    """000001.SS is the scanned Shanghai index: its suffix must not make it unprovable, nor any suffix family prove it."""
    assert ig_shim.proof_family_refusal("000001.SS", "IX.D.SHANGHAI.CASH.IP", "INDICES") is None
    assert "IX.D." in ig_shim.proof_family_refusal("ZZZ.L", "KA.D.ZZZ.DAILY.IP", "INDICES")
    assert "IX.D." in ig_shim.proof_family_refusal("^FTSE", None, "INDICES")


def test_oil_and_eth_are_not_judged_as_us_shares_by_the_proof():
    assert ig_shim.proof_family_refusal("OIL", "CC.D.CL.USS.IP", "COMMODITIES") is None


def test_the_family_cause_comes_first_and_the_later_rules_still_apply():
    assert ".NS" in ig_shim.listing_refusal("SA.D.ZZZ.DEC.IP", "OFFLINE", "ZZZ.NS", "SHARES")
    assert ig_shim.listing_refusal("KA.D.ZZZ.DAILY.IP", "OFFLINE", "ZZZ.L", "SHARES") == "the market is OFFLINE"


def test_the_evidence_job_records_the_family_cause_and_does_not_prove(monkeypatch):
    """Every other rule passes (same name, price, type; no known family owns PK.D.): only the suffix stops the proof."""
    epic = "PK.D.ZZZ.DAILY.IP"
    _wire(monkeypatch, {f"/markets/{epic}": _details(name="Prudential plc")})
    row, stop = job.collect("ZZZ.NS", epic, "NSE (India)")
    assert stop is None and row["verdict"] == "person" and row["listing_ok"] is False
    assert all(row[r] for r in ("price_ok", "market_ok", "type_ok", "name_ok"))
    assert "listing: no IG family is known for .NS" in row["why"]


# ---- the stored proofs --------------------------------------------------------------------------------------------------
def _add(con, ticker, epic, ig_name, ours, ig_type="SHARES"):
    con.execute("insert into ig_listing_evidence values (?,?,'proven',1,?,?,?,?)",
                (ticker, epic, job._now().isoformat(), ig_name, ours, ig_type))


def test_a_refused_proof_does_not_hide_the_tickers_good_one(stored):
    """Two stored proofs for VOW3.DE; the ordinary line sorts first and is refused, the preference line stands."""
    _add(stored, "VOW3.DE", "ED.D.VOW3.DAILY.IP", "Volkswagen AG - Pfd", "Volkswagen AG")
    assert job._proven_epic("VOW3.DE") == "ED.D.VOW3.DAILY.IP"
    assert job._proven_now() == 2


def test_stored_proofs_with_no_name_are_judged_not_crashed(stored):
    _add(stored, "ZZZ.L", "KA.D.ZZZ.DAILY.IP", None, None)
    _add(stored, "^ZZZ", "IX.D.ZZZ.CASH.IP", None, None, "INDICES")
    _add(stored, "^YYY", "CS.D.YYY.CASH.IP", None, None, "INDICES")
    assert job._proven_now() == 3                   # STO3.DE, ZZZ.L, ^ZZZ
    assert job._proven_epic("^YYY") is None


def test_a_depositary_proof_is_judged_with_our_stored_name(stored):
    _add(stored, "AAA.L", "KA.D.AAA.DAILY.IP", "Alphaco Depositary Interest", "Alphaco plc")
    _add(stored, "BBB.L", "KA.D.BBB.DAILY.IP", "Alphaco Depositary Interest", "Alphaco Depositary Interest")
    assert job._proven_epic("AAA.L") is None and job._proven_epic("BBB.L") == "KA.D.BBB.DAILY.IP"


def test_an_unreadable_evidence_table_raises_its_cause(monkeypatch):
    """A real failing step: the read fails. It is never 'nothing proven' (a count of 0, or no twin found)."""
    def down(sql, **kw):
        raise TimeoutError("statement timeout")
    monkeypatch.setattr(job, "_db_run", down)
    for ask in (job._proven_now, lambda: job._proven_epic("VOW3.DE")):
        with pytest.raises(TimeoutError, match="statement timeout"):
            ask()


# ---- the nightly sweep --------------------------------------------------------------------------------------------------
def test_the_sweep_catches_the_two_held_german_rows(monkeypatch):
    """Both rows carry an order_hold since 2026-12-29. On the old rules each came out OK, which fails the whole sweep
    ('canary ... came out OK')."""
    class Rows(_Db):
        def run(self, sql, **kw):
            return [(t, e, d, "2026-12-29: held") for t, e, d, _ in DE_WRONG]
    ours = {t: y for t, _, _, y in DE_WRONG}
    monkeypatch.setattr("db_pool.get_db", lambda: Rows())
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: ours[t])
    monkeypatch.setattr(web_store, "read_json_store", lambda k: (True, {"unverified": 0}))
    monkeypatch.setattr(web_store, "save_json_store", lambda k, v: True)
    found = dqa._identity_sweep_all_cached()
    assert [f["ticker"] for f in found] == ["VOW3.DE", "HEN3.DE"]
