"""P-204 steps 1-5: the proof's price, listing, code and name rules, one synthetic case per clause. Names are made up
(Alphaco); the real-row cases are in test_identity_proof_fixture.py. The order-path rules must NOT change: the last block."""
import pytest

import ig_shim
from test_ig_listing_evidence import EPIC, PATH, _details, _job, _wire

OK_CLOSES = [100.0, 101.0, 99.0, 100.5, 100.0]


def _px(mid, spread=0.0):
    return {"bid": mid - spread, "offer": mid + spread}


# ---- 1. _price_match with a currency: the proof's price test ---------------------------------------------------------

def test_a_good_pound_series_proves_at_scale_one_and_returns_the_latest_close():
    assert ig_shim._price_match(_px(101.0), OK_CLOSES, currency="GBP,EUR") == (100.0, 1)


def test_a_non_pound_first_currency_is_scale_one_hundred():
    assert ig_shim._price_match(_px(10050.0), OK_CLOSES, currency="USD,GBP") == (100.0, 100)
    assert ig_shim._price_match(_px(10050.0), OK_CLOSES, currency="NOK,EUR,GBP") == (100.0, 100)


def test_the_scale_is_fixed_by_the_first_currency_not_tried_both_ways():
    got = ig_shim._price_match(_px(100.0), OK_CLOSES, currency="USD,GBP")           # x1 would match; x100 is the rule
    assert got[0] is None and "scale 100" in got[1]
    got = ig_shim._price_match(_px(10000.0), OK_CLOSES, currency="GBP")             # x100 would match; x1 is the rule
    assert got[0] is None and "scale 1" in got[1]


@pytest.mark.parametrize("closes,words", [
    ([100.0, 101.0, 99.0, 100.5], "4 stored closes, 5 needed"),
    ([], "0 stored closes"),
    (None, "0 stored closes"),
    ([100.0] * 5, "flat series"),
    ([100.0, 100.0, 100.0, 100.0, 150.1], "disagree"),
    ([2.0, 100.0, 100.0, 100.0, 100.0], "disagree"),
])
def test_a_series_that_is_short_flat_or_inconsistent_is_refused_with_its_cause(closes, words):
    got = ig_shim._price_match(_px(100.0), closes, currency="GBP")
    assert got[0] is None and words in got[1]


def test_the_spread_limit_is_inclusive():
    assert ig_shim._price_match(_px(150.0), [100.0, 100.0, 100.0, 100.0, 150.0], currency="GBP") == (150.0, 1)


def test_only_the_latest_close_counts_not_any_of_the_five():
    got = ig_shim._price_match(_px(100.0), [100.0, 110.0, 120.0, 130.0, 140.0], currency="GBP")   # matches the oldest
    assert got[0] is None and "latest close" in got[1]


@pytest.mark.parametrize("mid,ok", [(108.0, True), (108.1, False), (92.0, True), (91.9, False)])
def test_the_band_is_eight_percent_of_the_latest_close(mid, ok):
    assert (ig_shim._price_match(_px(mid), [100.2, 99.8, 100.1, 99.9, 100.0], currency="GBP")[0] is not None) == ok


def test_no_price_or_no_currency_is_refused_and_says_which():
    assert "no price" in ig_shim._price_match({"bid": None, "offer": None}, OK_CLOSES, currency="GBP")[1]
    assert "no currency" in ig_shim._price_match(_px(100.0), OK_CLOSES, currency="")[1]


def test_without_a_currency_the_order_path_test_is_unchanged():
    assert ig_shim._price_match(_px(5000.0), [51.0, 40.0]) == (51.0, 100)          # either scale, any of the closes
    assert ig_shim._price_match(_px(100.0), [100.0] * 2) == (100.0, 1)             # no minimum number of closes
    assert ig_shim._price_match(_px(100.0), [50.0]) is None                        # failure is None, not a pair
    assert ig_shim._price_matches(_px(100.0), 100.0) is True


# ---- 2. listing_ok ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("epic,status,why", [
    ("KA.D.ZZZ.DAILY.IP", "TRADEABLE", None), ("CS.D.ZZZ.CFD.IP", "EDITS_ONLY", None),
    ("IX.D.ZZZ.CASH.IP", "CLOSED", None), ("CC.D.ZZZ.TODAY.IP", None, None), ("CC.D.ZZZ.USS.IP", "TRADEABLE", None),
    ("KA.D.ZZZ.DEC.IP", "TRADEABLE", "expires"), ("AB.D.ZZZ.sep.IP", "TRADEABLE", "expires"),
    ("KA.D.ZZZ.Month3.IP", "TRADEABLE", "expires"), ("KA.D.ZZZ.20261231.IP", "TRADEABLE", "expires"),
    ("KA.D.ZZZ", "TRADEABLE", "no expiry part"), ("", "TRADEABLE", "no expiry part"), (None, None, "no expiry part"),
    ("KA.D.ZZZ..IP", "TRADEABLE", "no expiry part"),
    ("KA.D.ZZZ.DAILY.IP", "OFFLINE", "OFFLINE"),
])
def test_the_listing_rule(epic, status, why):
    got = ig_shim.listing_refusal(epic, status, "XAUUSD", "COMMODITIES")   # a ticker no family rule judges
    assert (got is None) if why is None else (got is not None and why in got)


@pytest.mark.parametrize("listing_ok,verdict", [(True, "PROVEN"), (False, "NOT_PROVEN"), (None, "NOT_PROVEN")])
def test_proven_needs_listing_ok_true(listing_ok, verdict):
    assert ig_shim.identity_verdict("PRU.L", EPIC, "Prudential", "Prudential plc", ig_type="SHARES",
                                    expected_type="SHARES", price_match=True, listing_ok=listing_ok) == verdict


def test_listing_alone_counts_as_evidence_and_no_evidence_is_still_ok():
    assert ig_shim.identity_verdict("PRU.L", EPIC, "Prudential", "Prudential plc", listing_ok=True) == "NOT_PROVEN"
    assert ig_shim.identity_verdict("PRU.L", EPIC, "Prudential", "Prudential plc") == "OK"


def test_check_pair_records_listing_ok_and_says_why_in_why(monkeypatch):
    details = _details()
    details["snapshot"]["marketStatus"] = "OFFLINE"
    _wire(monkeypatch, {PATH: details})
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert row["listing_ok"] is False and row["verdict"] == "person" and "; listing: the market is OFFLINE" in row["why"]
    expiring = "KA.D.PRU.DEC.IP"
    _wire(monkeypatch, {f"/markets/{expiring}": _details()})
    row, _ = _job().collect("PRU.L", expiring, "FTSE 100")
    assert row["listing_ok"] is False and "the code expires" in row["why"]
    _wire(monkeypatch, {})
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert row["listing_ok"] is True and row["verdict"] == "proven"


def test_check_pair_writes_the_price_cause_into_why(monkeypatch):
    _wire(monkeypatch, {}, closes=(1180.0, 1180.0, 1180.0, 1180.0, 1180.0))
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert row["price_ok"] is False and "flat series" in row["why"] and row["matched_close"] is None
    _wire(monkeypatch, {}, closes=(1180.0, 1175.0))
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert "2 stored closes, 5 needed" in row["why"]


def test_check_pair_stores_the_scale_the_rule_fixed(monkeypatch):
    details = _details(bid=118000.0, offer=118100.0)
    details["instrument"]["currencies"] = [{"code": "USD"}, {"code": "GBP"}]
    _wire(monkeypatch, {PATH: details})
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert (row["price_ok"], row["price_scale"], row["matched_close"]) == (True, 100, 1180.0)


# ---- 3. epic_body_match: the third answer ------------------------------------------------------------------------------

@pytest.mark.parametrize("ticker,epic,answer", [
    ("ZZZ.DE", "ED.D.ZZZGY.DAILY.IP", "country"), ("ZZZ.L", "KA.D.ZZZLN.DAILY.IP", "country"),
    ("ZZZ.PA", "EC.D.ZZZFP.DAILY.IP", "country"), ("ZZZ.AS", "EG.D.ZZZNA.DAILY.IP", "country"),
    ("ZZZ.BR", "EA.D.ZZZBB.DAILY.IP", "country"),
    ("ZZZ.DE", "ED.D.ZZZ.DAILY.IP", "stem"), ("ZZ-Z.L", "KA.D.ZZZLN.DAILY.IP", "country"),
    ("ZZZ.DE", "ED.D.ZZZLN.DAILY.IP", None),        # another suffix's country code
    ("ZZZ.DE", "ED.D.ZZYGY.DAILY.IP", None), ("ZZZ.DE", "ED.D.ZZZZGY.DAILY.IP", None),
    ("ZZZ.HK", "AC.D.ZZZGY.DAILY.IP", None),        # no country code listed for .HK
    ("ZZZ", "UA.D.ZZZUS.DAILY.IP", "us"), ("ZZZ.DE", "ED.D.GY.DAILY.IP", None), ("ZZZ.DE", "", None),
])
def test_epic_body_match_country(ticker, epic, answer):
    assert ig_shim.epic_body_match(ticker, epic, country=True) == answer


def test_the_default_answers_are_unchanged_so_the_order_path_scores_as_before():
    assert ig_shim.epic_body_match("ZZZ.DE", "ED.D.ZZZGY.DAILY.IP") is None
    assert ig_shim.epic_body_match("ZZZ.DE", "ED.D.ZZZ.DAILY.IP") is None
    assert ig_shim.epic_body_match("ZZZ.L", "KA.D.ZZZ.DAILY.IP") == "exact"
    assert not ig_shim.epic_code_confirmed("ZZZ.DE", "ED.D.ZZZGY.DAILY.IP")


# ---- 5. instrument_names_match(proof=True): the five normalisations ----------------------------------------------------

@pytest.mark.parametrize("ticker,ig,ours,why", [
    ("ZZZ.L", "Alphaco Cos PLC", "Alphaco Companies plc", "S1 abbreviation"),
    ("ZZZ.L", "Alphaco Investment Trust", "Alphaco Trust", "S2 trust word"),
    ("ZZZ", "Alphaco Fund", "Alphaco", "S2 trust word"),
    ("ZZZ.L", "A B Alphaco PLC", "AB Alphaco plc", "S3 initials"),
    ("ZZZ.DE", "Alphaco Public Limited Company", "Alphaco", "S4 legal phrase"),
    ("ZZZ.DE", "Alphaco Aktiengesellschaft", "Alphaco", "S4 legal phrase"),
    ("ZZZ.DE", "Alphaco (Xetra)", "Alphaco", "S5 venue that agrees"),
    ("ZZZ.L", "Alphaco - LSE", "Alphaco", "S5 trailing venue that agrees"),
    ("ZZZ", "Alphaco Inc (NASDAQ)", "Alphaco Inc", "S5 plain US"),
    ("ZZZ.L", "Alphaco (WI)", "Alphaco (WI)", "when-issued on both sides"),
])
def test_the_proof_normalisations_match_what_strict_does_not(ticker, ig, ours, why):
    assert ig_shim.instrument_names_match(ticker, ig, ours, strict=True, proof=True), why
    assert not ig_shim.instrument_names_match(ticker, ig, ours, strict=True) or why.startswith(("S5 plain", "when")), why


@pytest.mark.parametrize("ticker,ig,ours,why", [
    ("ZZZ.MI", "Alphaco (Xetra)", "Alphaco", "a venue tag that disagrees with the suffix"),
    ("ZZZ.L", "Alphaco (GER)", "Alphaco", "another venue tag"),
    ("ZZZ", "Alphaco - LSE", "Alphaco", "a UK venue on a US ticker"),
    ("ZZZ.L", "Alphaco (WI)", "Alphaco", "when-issued on one side stays"),
    ("ZZZ.L", "Alphaco Bank", "Alphaco Insurance", "one shared word is not the same name"),
    ("ZZZ.L", "Alphaco Class A", "Alphaco Class B", "a share class"),
    ("ZZZ.L", "", "Alphaco", "no name"),
])
def test_the_proof_normalisations_do_not_loosen_what_they_must_not(ticker, ig, ours, why):
    assert not ig_shim.instrument_names_match(ticker, ig, ours, strict=True, proof=True), why


def test_proof_is_ignored_unless_strict_and_the_default_is_the_order_path_rule():
    assert ig_shim.instrument_names_match("ZZZ.L", "Alphaco Cos", "Alphaco Companies", proof=True) is True   # lenient: a word
    assert not ig_shim.instrument_names_match("ZZZ.L", "Alphaco Cos PLC", "Alphaco Companies plc", strict=True)


# ---- 4. name_confirmed: the proof's name rule --------------------------------------------------------------------------

@pytest.mark.parametrize("ticker,epic,ig,ours,proven", [
    ("ZZZ.DE", "ED.D.ZZZGY.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", True),        # own code + one shared word
    ("ZZZ.L", "KA.D.ZZZLN.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", True),
    ("ZZZ", "UA.D.ZZZUS.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", True),           # a plain US share
    ("ZZZ.DE", "ED.D.OTHGY.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", False),       # not its own code
    ("ZZZ", "UA.D.OTHUS.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", False),
    ("ZZZ.MI", "ED.D.ZZZGY.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", False),       # no country code for .MI
    ("ZZZ.MI", "ED.D.ZZZMI.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", False),       # its code, but a suffix with no rule
    ("ZZZ.NS", "SD.D.ZZZNS.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", False),
    ("ZZZ.DE", "ED.D.ZZZGY.DAILY.IP", "Betaco Bank", "Alphaco Insurance", False),        # own code, no word in common
    ("ZZZ.DE", "ED.D.ZZZGY.DAILY.IP", "", "Alphaco Insurance", False),                   # a name missing
    ("ZZZ.DE", "ED.D.OTHGY.DAILY.IP", "Alphaco Cos AG", "Alphaco Companies AG", True),   # S1, whatever the code
    ("ZZZ.MI", "ED.D.ZZZGY.DAILY.IP", "Alphaco (Xetra)", "Alphaco", False),              # S5 disagrees
])
def test_the_proof_name_rule(ticker, epic, ig, ours, proven):
    assert ig_shim.name_confirmed(ticker, epic, ig, ours, proof=True) is proven


def test_without_proof_the_name_rule_is_the_old_one():
    assert not ig_shim.name_confirmed("ZZZ.DE", "ED.D.ZZZGY.DAILY.IP", "Alphaco Bank", "Alphaco Insurance")
    assert not ig_shim.name_confirmed("ZZZ.DE", "ED.D.OTHGY.DAILY.IP", "Alphaco Cos AG", "Alphaco Companies AG")
    assert ig_shim.identity_verdict("ZZZ", "UA.D.ZZZUS.DAILY.IP", "Alphaco Bank", "Alphaco Insurance") == "NAME_REVIEW"


def test_evidence_uses_the_proof_name_rule_and_the_sweep_does_not():
    row = ("ZZZ", "UA.D.ZZZUS.DAILY.IP", "Alphaco Bank", "Alphaco Insurance")
    assert ig_shim.identity_verdict(*row) == "NAME_REVIEW"
    assert ig_shim.identity_verdict(*row, ig_type="SHARES", expected_type="SHARES", price_match=True,
                                    listing_ok=True) == "PROVEN"


def test_a_pin_still_waives_the_name_rule(monkeypatch):
    monkeypatch.setitem(ig_shim._EPIC_VERIFIED_OVERRIDES, "ZZZ", "UA.D.OTHUS.DAILY.IP")
    assert ig_shim.name_confirmed("ZZZ", "UA.D.OTHUS.DAILY.IP", "Betaco", "Alphaco", proof=True)
