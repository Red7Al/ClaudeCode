"""P-204 independent review (test specialist, 2026-12-19): the edges the author's tests left open, and a ratchet that keeps
the proof-only switches (proof=, country=, currency=) off the order path. Names are made up (Alphaco); no real terms."""
import ast
import subprocess
from pathlib import Path

import pytest

import ig_shim

REPO = Path(__file__).parent
PRU = ("PRU.L", "KA.D.PRU.DAILY.IP", "Prudential", "Prudential plc")      # the existing listing-evidence test pair


def _px(mid):
    return {"bid": mid, "offer": mid}


# ---- the price proof's edges ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("closes,ok", [
    ([100.0, 101.0, 99.0, 120.2, 100.0], True),     # a 1.202 spread: genuine series reach 1.264 (measured 2026-12-18)
    ([100.0, 126.4, 110.0, 105.0, 100.0], True),     # the highest measured genuine spread
    ([100.0, 150.01, 120.0, 110.0, 100.0], False),   # just over 1.5
])
def test_the_spread_boundary_on_measured_values(closes, ok):
    got = ig_shim._price_match(_px(100.0), closes, currency="GBP")
    assert (got[0] is not None) == ok, got


def test_a_negative_close_is_refused_and_named():
    got = ig_shim._price_match(_px(100.0), [-100.0, 100.0, 101.0, 99.0, 100.0], currency="GBP")
    assert got[0] is None and "not above zero" in got[1]


def test_a_zero_or_missing_close_does_not_count_towards_the_five():
    for closes in ([100.0, 0.0, 101.0, 99.0, 100.0], [100.0, None, 101.0, 99.0, 100.0]):
        got = ig_shim._price_match(_px(100.0), closes, currency="GBP")
        assert got[0] is None and "4 stored closes, 5 needed" in got[1]


def test_a_single_close_not_in_a_list_is_one_close():
    got = ig_shim._price_match(_px(100.0), 100.0, currency="GBP")
    assert got[0] is None and "1 stored closes" in got[1]


@pytest.mark.parametrize("currency", [None, "   ", ""])
def test_a_blank_or_none_currency_in_the_proof_is_refused(currency):
    got = ig_shim._proof_price(_px(100.0), [100.0, 101.0, 99.0, 100.5, 100.0], currency)
    assert got[0] is None and "no currency" in got[1]


def test_a_pound_first_currency_with_spaces_is_still_scale_one():
    assert ig_shim._price_match(_px(100.0), [100.0, 101.0, 99.0, 100.5, 100.0], currency=" GBP , USD") == (100.0, 1)


def test_one_side_of_the_price_is_enough_and_is_the_mid():
    got = ig_shim._price_match({"bid": None, "offer": 100.0}, [100.0, 101.0, 99.0, 100.5, 100.0], currency="GBP")
    assert got == (100.0, 1)


# ---- PROVEN needs listing_ok to be exactly True ----------------------------------------------------------------------

@pytest.mark.parametrize("listing_ok", [1, "yes", [1]])
def test_a_truthy_listing_ok_that_is_not_true_is_not_proof(listing_ok):
    assert ig_shim.identity_verdict(*PRU, ig_type="SHARES", expected_type="SHARES", price_match=True,
                                    listing_ok=listing_ok) == "NOT_PROVEN"


# ---- the listing rule's unmeasured forms ------------------------------------------------------------------------------

@pytest.mark.parametrize("fourth", ["DEC26", "MAR2027", "Q1", "H27", "daily", "FUT"])
def test_a_dated_fourth_part_of_another_form_is_refused(fourth):
    got = ig_shim.listing_refusal(f"KA.D.ZZZ.{fourth}.IP", "TRADEABLE", "ZZZ.L", "SHARES")
    assert got is not None and (repr(fourth) in got or "expires" in got)


def test_the_allow_list_is_exactly_the_measured_forms():
    """An unmeasured form (DFB, SPOT, ...) added to the allow-list would be proven without a measurement: adding one needs
    the measurement and this line changed with it (test specialist, 2026-12-19: the add-DFB mutant survived otherwise)."""
    assert sorted(ig_shim._NON_EXPIRING_CODES) == ["CASH", "CFD", "DAILY", "TODAY", "USS"]


# ---- the proof name rule's edges ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("ig,ours", [("PLC", "Limited"), ("Public Limited Company", "Aktiengesellschaft"),
                                     ("(LSE)", "plc"), ("Investment Trust", "Fund")])
def test_two_names_that_reduce_to_nothing_do_not_match(ig, ours):
    assert not ig_shim.instrument_names_match("ZZZ.L", ig, ours, strict=True, proof=True)


def test_a_disagreeing_venue_tag_refuses_the_strict_route():
    assert not ig_shim.instrument_names_match("ZZZ.L", "Alphaco (GER)", "Alphaco", strict=True, proof=True)


@pytest.mark.xfail(strict=True, reason="test-specialist finding 2026-12-19: S5 says a venue tag that disagrees with the "
                   "suffix refuses the pair, but name_confirmed(proof=True)'s own-code route uses the lenient match, which "
                   "ignores the tag. Measured on the 581 rows: 4 rows carry a disagreeing tag, 1 passes the name rule this "
                   "way, and _wrong_market makes that one WRONG, so no real row is proven by it today.")
def test_a_disagreeing_venue_tag_refuses_even_when_the_code_is_the_tickers_own():
    assert not ig_shim.name_confirmed("ZZZ.L", "KA.D.ZZZLN.DAILY.IP", "Alphaco (GER)", "Alphaco", proof=True)


# ---- ratchet: only the evidence job and the proof's own helpers pass the proof switches ---------------------------------

_PROOF_KW = {"name_confirmed": {"proof"}, "instrument_names_match": {"proof"}, "epic_body_match": {"country"},
             "_price_match": {"currency"}, "identity_verdict": {"ig_type", "expected_type", "price_match", "listing_ok"}}
_ALLOWED = {("ig_shim.py", "name_confirmed"), ("ig_shim.py", "identity_verdict"), ("ig_shim.py", "_price_match"),
            ("run_ig_listing_evidence.py", "check_pair"), ("run_ig_listing_evidence.py", "_promotion_refusal")}


def _proof_switch_calls():
    """(file, enclosing function, callee) for every call in tracked non-test code that passes a proof switch or the
    evidence arguments that turn identity_verdict into the proof (and its name rule into proof=True)."""
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    out = []
    for name in files.split():
        if Path(name).name.startswith(("test_", "conftest")) or name.startswith(("mutants/", "tests_fixtures/")):
            continue
        tree = ast.parse((REPO / name).read_text(encoding="utf-8"), filename=name)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(fn):
                if not isinstance(call, ast.Call):
                    continue
                callee = getattr(call.func, "attr", getattr(call.func, "id", None))
                kw = _PROOF_KW.get(callee)
                if kw and any(k.arg in kw for k in call.keywords):
                    out.append((Path(name).name, fn.name, callee))
    return out


def test_the_order_path_never_passes_a_proof_switch():
    calls = _proof_switch_calls()
    assert calls, "the scan found no proof-switch call at all: the scan is broken"
    assert {(f, fn) for f, fn, _ in calls} <= _ALLOWED, sorted(set(calls))


def test_the_sweep_verdict_never_asks_the_proof_rule(monkeypatch):
    seen = []
    real = ig_shim.name_confirmed
    monkeypatch.setattr(ig_shim, "name_confirmed", lambda *a, **k: seen.append(k.get("proof")) or real(*a, **k))
    ig_shim.identity_verdict("ZZZ", "UA.D.ZZZUS.DAILY.IP", "Alphaco Bank", "Alphaco Insurance")
    assert seen and not any(seen)
    seen.clear()
    ig_shim.identity_verdict("ZZZ", "UA.D.ZZZUS.DAILY.IP", "Alphaco Bank", "Alphaco Insurance", listing_ok=False)
    assert seen and all(seen)
