"""P-204 step 0: the seeded known-wrong rows and the re-measured classes, from tests_fixtures/identity_proof_rows.json.

Every company-specific string in that file is a random per-row token (no real ticker, name or epic): the file is written
by a generator that is NOT in the repository, which also checks that every function answered the same on the anonymised
row as on the real one. What the functions branch on is kept: the exchange suffix, the IG family and expiry parts of the
epic, venue and legal words, the currencies and market status, and price ratios. The row's "old" block is what the
origin/main code answered; "new" is what this change answers.

Classes: wrong_stored_code (never PROVEN), milan_on_german_code (WRONG since P-417: ED.D. belongs to .DE), index_price_mismatch (refused, with a
named price cause), recovered_by_name_rule (NAME_REVIEW -> PROVEN), proven_then_refused (PROVEN -> NOT_PROVEN, with a
named cause), proven_and_stays (PROVEN before and after).
"""
import json
from pathlib import Path

import pytest

import ig_shim

ROWS = json.loads((Path(__file__).parent / "tests_fixtures" / "identity_proof_rows.json").read_text(encoding="utf-8"))
ORDER_PATH = ("plain_us", "suffixed", "wrong_market", "wrong_market_no_names", "names_lenient", "names_strict", "body",
              "code_confirmed", "name_confirmed", "verdict_plain", "own_market", "price_legacy")
IDS = [r["id"] for r in ROWS]


def _closes(row):
    return row["closes"]


def _answers(row, monkeypatch):
    """The functions the order path uses, as the origin/main code answered them (the fixture's "old" block)."""
    t, e, ig, y = row["ticker"], row["epic"], row["ig_name"], row["our_name"] or ""
    if row["pin"]:
        monkeypatch.setitem(getattr(ig_shim, row["pin"]), t, e)
    m = {"bid": row["bid"], "offer": row["offer"]}
    return {
        "plain_us": ig_shim._is_plain_us(t), "suffixed": ig_shim._is_suffixed(t),
        "wrong_market": ig_shim._wrong_market(t, e, ig, y), "wrong_market_no_names": ig_shim._wrong_market(t, e),
        "names_lenient": ig_shim.instrument_names_match(t, ig or "", y),
        "names_strict": ig_shim.instrument_names_match(t, ig or "", y, strict=True),
        "body": ig_shim.epic_body_match(t, e), "code_confirmed": ig_shim.epic_code_confirmed(t, e),
        "name_confirmed": ig_shim.name_confirmed(t, e, ig, y), "verdict_plain": ig_shim.identity_verdict(t, e, ig, y),
        "own_market": len(ig_shim._own_market(t, [{"epic": e, "instrumentName": ig}], y, alert=False)),
        "price_legacy": ig_shim._price_matches(m, _closes(row)),
    }


def _proof(row, monkeypatch):
    """The evidence job's verdict for the row, built exactly as run_ig_listing_evidence.check_pair builds it."""
    t, e, ig, y = row["ticker"], row["epic"], row["ig_name"], row["our_name"] or ""
    if row["pin"]:
        monkeypatch.setitem(getattr(ig_shim, row["pin"]), t, e)
    got, detail = ig_shim._price_match({"bid": row["bid"], "offer": row["offer"]}, _closes(row),
                                       currency=row["ig_currency"] or "")
    listing = ig_shim.listing_refusal(e, row["ig_status"], t, row["expected_type"])
    verdict = ig_shim.identity_verdict(t, e, ig, y, ig_type=row["ig_type"], expected_type=row["expected_type"],
                                       price_match=got is not None, listing_ok=listing is None)
    return verdict, (detail if got is None else None), listing


@pytest.fixture(autouse=True)
def _not_the_website(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


def test_the_fixture_holds_every_class_and_no_real_name_shape():
    assert {r["cls"] for r in ROWS} == {"wrong_stored_code", "milan_on_german_code", "index_price_mismatch",
                                        "recovered_by_name_rule", "proven_then_refused", "proven_and_stays"}
    assert len(IDS) == len(set(IDS)) and all(1 <= sum(r["cls"] == c for r in ROWS) <= 3 for c in {r["cls"] for r in ROWS})


@pytest.mark.parametrize("row", ROWS, ids=IDS)
def test_the_order_path_answers_exactly_as_the_old_code_did(row, monkeypatch):
    """Order-path functions must stay behaviourally IDENTICAL: the answers recorded from origin/main. One change
    is deliberate (P-417): a .MI ticker on the German family ED.D. is now another market's listing."""
    got = _answers(row, monkeypatch)
    changed = row["new"] if row["cls"] == "milan_on_german_code" else {}
    assert got == {k: changed.get(k, row["old"][k]) for k in ORDER_PATH}


@pytest.mark.parametrize("row", ROWS, ids=IDS)
def test_the_proof_answers_as_recorded(row, monkeypatch):
    verdict, price_cause, listing = _proof(row, monkeypatch)
    assert verdict == row["new"]["verdict_evidence"] and listing == row["new"]["listing"]
    assert (price_cause is None) == row["new"]["price_proof"]


def _of(cls):
    return [pytest.param(r, id=r["id"]) for r in ROWS if r["cls"] == cls]


@pytest.mark.parametrize("row", _of("wrong_stored_code"))
def test_a_wrong_stored_code_is_never_proven(row, monkeypatch):
    assert _proof(row, monkeypatch)[0] != "PROVEN"
    assert row["old"]["verdict_evidence_legacy"] != "PROVEN"


@pytest.mark.parametrize("row", _of("milan_on_german_code"))
def test_a_milan_listing_on_a_german_code_is_wrong(row, monkeypatch):
    assert _proof(row, monkeypatch)[0] == "WRONG" and row["old"]["verdict_evidence_legacy"] == "NAME_REVIEW"
    assert not ig_shim.instrument_names_match(row["ticker"], row["ig_name"], row["our_name"], strict=True, proof=True)


@pytest.mark.parametrize("row", _of("index_price_mismatch"))
def test_an_index_off_its_close_is_refused_and_the_cause_is_named(row, monkeypatch):
    verdict, price_cause, _ = _proof(row, monkeypatch)
    assert verdict != "PROVEN" and "latest close" in price_cause and "not within 8%" in price_cause


@pytest.mark.parametrize("row", _of("recovered_by_name_rule"))
def test_a_row_the_old_name_rule_refused_is_now_proven(row, monkeypatch):
    assert row["old"]["verdict_evidence_legacy"] == "NAME_REVIEW"
    assert _proof(row, monkeypatch)[0] == "PROVEN"


@pytest.mark.parametrize("row", _of("proven_then_refused"))
def test_a_row_the_old_code_proved_is_now_refused_with_a_named_cause(row, monkeypatch):
    assert row["old"]["verdict_evidence_legacy"] == "PROVEN"
    verdict, price_cause, listing = _proof(row, monkeypatch)
    assert verdict == "NOT_PROVEN" and (price_cause or listing)
    assert any(words in (price_cause or listing) for words in ("flat series", "stored closes", "expires", "OFFLINE"))


@pytest.mark.parametrize("row", _of("proven_and_stays"))
def test_a_good_row_stays_proven(row, monkeypatch):
    assert row["old"]["verdict_evidence_legacy"] == "PROVEN" and _proof(row, monkeypatch)[0] == "PROVEN"
