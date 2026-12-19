"""Mutants for the P-204 identity proof (stricter proof price, listing rule, country code, proof name rule).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/identity_proof.py"""
T = ["test_identity_proof_rules.py", "test_identity_proof_fixture.py", "test_ig_promotion.py",
     "test_ig_listing_evidence.py", "test_identity_sweep.py", "test_ig_promotion_specialist.py"]
IG, JOB, SCHEMA = "ig_shim.py", "run_ig_listing_evidence.py", "run_schema.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # --- 1. the proof's price test -----------------------------------------------------------------------------------
    m("proof_price_not_asked", IG, "    if currency is not None:\n        return _proof_price(", "    if False:\n        return _proof_price("),
    m("one_close_is_enough", IG, "PROOF_MIN_CLOSES = 5 ", "PROOF_MIN_CLOSES = 1 "),
    m("flat_series_accepted", IG, "if min(closes) <= 0 or max(closes) == min(closes):", "if min(closes) <= 0:"),
    m("spread_limit_exclusive", IG, "if max(closes) / min(closes) > PROOF_MAX_SPREAD:", "if max(closes) / min(closes) >= PROOF_MAX_SPREAD:"),
    m("spread_not_checked", IG, "if max(closes) / min(closes) > PROOF_MAX_SPREAD:", "if False:"),
    m("pound_scale_wrong", IG, "== \"GBP\" else 100", "== \"GBP\" else 1"),
    m("first_close_not_latest", IG, "mid / closes[-1] / scale", "mid / closes[0] / scale"),
    m("band_wider", IG, "PROOF_BAND = (0.92, 1.08)", "PROOF_BAND = (0.90, 1.10)"),
    m("no_price_accepted", IG, "    if not px:\n        return None, \"IG gives no price\"\n", ""),
    m("no_currency_accepted", IG, "    if not str(currency or \"\").strip():\n        return None, \"IG gives no currency, so the price scale is unknown\"\n", ""),
    m("cause_not_named", IG, "return None, f\"IG's mid {mid:g} is not within 8% of the latest close {closes[-1]:g} at scale {scale}\"",
      "return None, \"price\""),
    # --- 2. the listing rule ----------------------------------------------------------------------------------------
    m("expiring_code_accepted", IG, "if _EXPIRING_CODE.fullmatch(parts[3]):", "if False:"),
    m("numbered_expiry_accepted", IG, "|MONTH\\d*|\\d+)", "|MONTH\\d*)"),
    m("offline_accepted", IG, "return \"the market is OFFLINE\" if market_status == \"OFFLINE\" else None", "return None"),
    m("missing_expiry_part_accepted", IG, "if len(parts) < 4 or not parts[3]:", "if False:"),
    m("listing_not_needed_for_proven", IG, "price_match and listing_ok is True else", "price_match and listing_ok is not False else"),
    m("listing_alone_is_not_evidence", IG, " and price_match is None and listing_ok is None)", " and price_match is None)"),
    m("job_listing_always_ok", JOB, "price_match=price_cause is None, listing_ok=listing_cause is None)", "price_match=price_cause is None, listing_ok=True)"),
    m("job_listing_column_always_true", JOB, "\"listing_ok\": listing_cause is None}", "\"listing_ok\": True}"),
    m("job_price_cause_dropped", JOB, "f\"price: {price_cause} (bid", "f\"price: (bid"),
    m("job_scale_not_stored", JOB, "price_scale=scale,", "price_scale=None,"),
    m("job_currency_not_passed", JOB, "closes, currency=currency)", "closes)"),
    # promotion_listing_always_ok is an equivalent mutant: the failed-rule check above it already refuses a false or null
    # listing_ok, so the verdict's own listing_ok argument can never differ (kept as defence in depth).
    m("promotion_does_not_read_listing", JOB, "\"name_ok\", \"listing_ok\") if not row[c]]", "\"name_ok\") if not row[c]]"),
    m("migration_column_misnamed", SCHEMA, "ADD COLUMN IF NOT EXISTS listing_ok boolean", "ADD COLUMN IF NOT EXISTS listing_okay boolean"),
    # --- 3. the country code ----------------------------------------------------------------------------------------
    m("country_not_asked_for", IG, "if answer or not country or not suffix:", "if answer or not suffix:"),
    m("german_code_wrong", IG, "\".DE\": \"GY\", \".PA\"", "\".DE\": \"GX\", \".PA\""),
    m("bare_code_not_exact", IG, "return \"exact\" if code == own else \"country\"", "return \"country\" if code == own else \"country\""),
    m("country_prefix_only", IG, "code == own + _SUFFIX_COUNTRY[suffix]", "code.startswith(own)"),
    # --- 4. the proof name rule -------------------------------------------------------------------------------------
    m("sweep_takes_the_proof_rule", IG, "    if not name_confirmed(ticker, epic, ig_name, yahoo_name, proof=evidence):\n        return \"NAME_REVIEW\"",
      "    if not name_confirmed(ticker, epic, ig_name, yahoo_name, proof=True):\n        return \"NAME_REVIEW\""),
    m("proof_flag_ignored", IG, "    if not proof:\n        return instrument_names_match(ticker, ig_name, yahoo_name, strict=True)\n", ""),
    m("own_code_not_needed", IG, "    return bool(own_code) and instrument_names_match(ticker, ig_name, yahoo_name)", "    return instrument_names_match(ticker, ig_name, yahoo_name)"),
    m("lenient_name_not_needed", IG, "    return bool(own_code) and instrument_names_match(ticker, ig_name, yahoo_name)", "    return bool(own_code)"),
    m("any_suffix_own_code", IG, "(any(ticker.endswith(sfx) for sfx in _SUFFIX_COUNTRY) or _is_plain_us(ticker))", "True"),
    m("proof_strict_not_used", IG, "if instrument_names_match(ticker, ig_name, yahoo_name, strict=True, proof=True):", "if False:"),
    # --- 5. the proof normalisations --------------------------------------------------------------------------------
    m("proof_branch_off", IG, "    if strict and proof:\n", "    if False:\n"),
    m("abbreviation_unmapped", IG, "\"cos\": \"companies\"", "\"cos\": \"cos\""),
    m("trust_word_kept", IG, "\"investments\", \"fund\", \"reit\", \"tr\"})", "\"investments\", \"reit\", \"tr\"})"),
    m("initials_not_joined", IG, "        if single and run:", "        if False:"),
    m("legal_phrase_kept", IG, "        text = text.replace(phrase, \" \")", "        pass"),
    m("venue_disagreement_ignored", IG, "return agrees is not None and suffix not in agrees", "return False"),
    m("dash_venue_disagreement_ignored", IG, "wrong = wrong or _venue_disagrees(tail.group(1), suffix)", "wrong = wrong"),
    m("when_issued_dropped", IG, "\"24 hours\": None, \"reit\": None,", "\"24 hours\": None, \"reit\": None, \"wi\": None,"),
    m("venue_tag_kept", IG, "    name = _PROOF_PAREN.sub(lambda m: \" \" if m.group(0)[1:-1].strip().lower() in _PROOF_VENUES else m.group(0), name)",
      "    name = name"),
]
