"""Test-specialist 2026-12-14 (P-110 re-review, P-124): the ORDER path's IG search is NOT widened. a616733 searched a
suffixed ticker by its bare code and then by company name, and the 12-13 review showed a Milan ticker cached and ordered
as another bank (BGN.MI, Banca Generali, resolved to Banca Ifis: one shared word, near the price). Option C (ig-integration,
data-quality, quant-dev) took that search out. These cases FAIL on a616733 and pass on 7d84a9a and on the fix.
IG, Yahoo and the database are replaced; nothing real is touched."""
import pytest

import ig_shim
from test_order_emails_truthful import AIR_IG, _search

pytestmark = pytest.mark.usefixtures('live_search', "empty_database")

BANCA_IFIS = {"epic": "IX.D.BIFIS.DAILY.IP", "instrumentName": "Banca Ifis SpA", "expiry": "DFB",
              "instrumentType": "SHARES", "bid": 10.1, "offer": 10.2}


@pytest.fixture(autouse=True)
def _a_job_not_the_website(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


def _cached(db):
    return [w for w in db.writes() if w.startswith("insert into epic_lookup")]


def test_another_bank_sharing_one_word_is_not_found_by_a_company_name_search(monkeypatch):
    asked, _, db = _search(monkeypatch, {"banca generali": [BANCA_IFIS], "BGN": [BANCA_IFIS]},
                           "Banca Generali S.p.A.", [9.9])
    assert ig_shim.get_epic("BGN.MI") is None
    assert asked == ["BGN.MI"], f"the order path searched beyond the ticker: {asked}"
    assert not _cached(db)
    assert "returned no market for 'BGN.MI'" in ig_shim.epic_missing_why("BGN.MI")


def test_a_suffixed_ticker_is_not_searched_by_its_bare_code(monkeypatch):
    asked, _, db = _search(monkeypatch, {"AIR": [AIR_IG], "airbus": [AIR_IG]}, "Airbus SE", [196.779999])
    assert ig_shim.get_epic("AIR.PA") is None
    assert asked == ["AIR.PA"], f"the order path searched beyond the ticker: {asked}"
    assert not _cached(db)


def test_the_evidence_search_still_goes_on_to_the_company_name(monkeypatch):
    """store=False (IG Listing Evidence) is exempt: it must still reach the name, or the evidence run loses its reach."""
    asked, _, db = _search(monkeypatch, {"airbus": [AIR_IG]}, "Airbus SE", [196.779999])
    ig_shim.get_epic("AIR.PA", store=False)
    assert "airbus" in [a.lower() for a in asked] and not _cached(db)
