"""Test specialist's mutants for the P-204 review (2026-12-19): edges the author's mutants did not cover, and the ratchet
that keeps the proof switches off the order path. The equivalent mutant (_promotion_refusal passing listing_ok=True to the
verdict) is left out: the failed-rule check above it already refuses a false or null listing_ok.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/identity_proof_review.py"""
T = ["test_identity_proof_review.py", "test_identity_proof_rules.py", "test_identity_proof_fixture.py",
     "test_identity_sweep.py"]
IG, DQA = "ig_shim.py", "run_data_quality_audit.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # P-204 2026-12-19: the bare-stem rename and the listing allow-list.
    m("bare_stem_called_exact", IG, "return \"stem\" if code == own", "return \"exact\" if code == own"),
    m("allow_list_is_deny_list", IG, "    if parts[3] not in _NON_EXPIRING_CODES:", "    if _EXPIRING_CODE.fullmatch(parts[3]):"),
    m("allow_list_drops_uss", IG, "(\"DAILY\", \"CFD\", \"CASH\", \"TODAY\", \"USS\")", "(\"DAILY\", \"CFD\", \"CASH\", \"TODAY\")"),
    m("allow_list_unnamed_part", IG, "the code's fourth part {parts[3]!r} is not one of", "the code's fourth part is not one of"),
    m("truthy_listing_ok_proves", IG, "price_match and listing_ok is True else", "price_match and listing_ok else"),
    m("negative_close_accepted", IG, "if min(closes) <= 0 or max(closes) == min(closes):",
      "if max(closes) == min(closes):"),
    m("empty_names_match", IG, "any(a and a == b for a in iv for b in yv)", "any(a == b for a in iv for b in yv)"),
    m("spread_tighter", IG, "PROOF_MAX_SPREAD = 1.5 ", "PROOF_MAX_SPREAD = 1.2 "),
    m("second_currency_sets_scale", IG, "str(currency or \"\").split(\",\")[0].strip() == \"GBP\"",
      "\"GBP\" in str(currency or \"\")"),
    m("l_suffix_not_a_suffix", IG, "len(m.group(1)) > 1 or ticker.endswith((\".L\", \".T\"))",
      "len(m.group(1)) > 1 or ticker.endswith((\".T\",))"),
    m("offline_case_wrong", IG, "if market_status == \"OFFLINE\" else None", "if market_status == \"Offline\" else None"),
    m("cache_hit_takes_proof", IG, "named_alike = not y_name or instrument_names_match(ticker, cached_desc or \"\", y_name)",
      "named_alike = not y_name or instrument_names_match(ticker, cached_desc or \"\", y_name, proof=True)"),
    m("scoring_takes_country", IG, "        match = epic_body_match(ticker, epic_str)",
      "        match = epic_body_match(ticker, epic_str, country=True)"),
    m("sweep_passes_evidence", DQA, "else ig_shim.identity_verdict(t, e, d, y))",
      "else ig_shim.identity_verdict(t, e, d, y, listing_ok=True))"),
]
