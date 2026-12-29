"""Mutants for P-417 (the line proven or ordered must be the ticker's own). Test specialist 2026-12-29.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p417_specialist.py"""
T = ["test_p417_line_rules.py", "test_p417_specialist.py"]
I, J = "ig_shim.py", "run_ig_listing_evidence.py"


def m(id_, file, find, replace, tests=T):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    # --- a family belongs to one exchange (order path and proof)
    m("owner_rule_off", I, "    if owner and not ticker.endswith(owner):", "    if False:"),
    m("owner_rule_uk_only", I, "    if owner and not ticker.endswith(owner):",
      "    if owner == \".L\" and not ticker.endswith(owner):"),
    m("owner_rule_suffixed_only", I, "    if owner and not ticker.endswith(owner):",
      "    if owner and _is_suffixed(ticker) and not ticker.endswith(owner):"),
    m("lisbon_dropped", I, "\".LS\": (\"PO.D.\",), ", ""),
    m("oslo_dropped", I, ", \".OL\": (\"EL.D.\",)}", "}"),
    m("only_the_first_family_owned", I, "for s, families in _SUFFIX_FAMILY.items() for f in families}\n# A German",
      "for s, families in _SUFFIX_FAMILY.items() for f in families[:1]}\n# A German"),
    # --- German preference shares
    m("preference_rule_off", I, "    if ticker.endswith(\"3.DE\"):", "    if False:"),
    m("preference_rule_every_german", I, "    if ticker.endswith(\"3.DE\"):", "    if ticker.endswith(\".DE\"):"),
    m("preference_rule_every_exchange", I, "    if ticker.endswith(\"3.DE\"):",
      "    if ticker.split(\".\")[0].endswith(\"3\"):"),
    m("ord_ignored", I, "        if \"(ord)\" in name or not (", "        if not ("),
    m("gy_code_ignored", I, "body in (stem, stem + \"GY\")", "body == stem"),
    m("bare_code_ignored", I, "body in (stem, stem + \"GY\")", "body == stem + \"GY\""),
    m("code_is_a_prefix", I, "body in (stem, stem + \"GY\")", "body.startswith(stem)"),
    m("code_is_the_ordinary", I, "(ig_name or \"\").lower(), ticker[:-3]", "(ig_name or \"\").lower(), ticker[:-4]"),
    m("preference_name_ignored", I, " or _PREFERENCE_NAME.search(name)):", "):"),
    m("preference_name_enough_code_ignored", I, "body in (stem, stem + \"GY\") or _PREF", "False or _PREF"),
    m("preference_no_word_boundary", I, "r\"\\b(pfd|pref|preferred|vz|vorzug\\w*)\\b\"",
      "r\"(pfd|pref|preferred|vz|vorzug\\w*)\""),
    m("vz_dropped", I, "|preferred|vz|vorzug", "|preferred|vorzug"),
    m("vorzug_dropped", I, "|vz|vorzug\\w*)", "|vz)"),
    m("pfd_dropped", I, "(pfd|pref|", "(pref|"),
    m("pref_dropped", I, "(pfd|pref|", "(pfd|"),
    m("preferred_dropped", I, "|preferred|vz", "|vz"),
    # --- depositary words
    m("receipt_dropped", I, "(receipt|interest|share)s?", "(interest|share)s?"),
    m("interest_dropped", I, "(receipt|interest|share)s?", "(receipt|share)s?"),
    m("depositary_share_dropped", I, "(receipt|interest|share)s?", "(receipt|interest)s?"),
    m("plural_dropped", I, "(receipt|interest|share)s?", "(receipt|interest|share)"),
    m("any_depositary", I, "\\bdepositary (receipt|interest|share)s?\\b", "\\bdepositary\\b"),
    # --- the proof's allow-list
    m("family_proof_off", I, "    if family:\n        return family\n", ""),
    m("family_after_status", I, "    if family:\n        return family\n",
      "    if family and market_status != \"OFFLINE\":\n        return family\n"),
    m("index_any_code", I, "return None if epic.startswith(\"IX.D.\") else", "return None if True else"),
    m("index_not_first", I, "    if expected_type == \"INDICES\":", "    if expected_type == \"INDICES\" and not _is_suffixed(ticker):"),
    m("unknown_suffix_proven", I, "        if suffix not in _SUFFIX_FAMILY:\n            return f\"no IG",
      "        if suffix not in _SUFFIX_FAMILY:\n            return None\n            return f\"no IG"),
    m("known_suffix_any_code", I, "        if not epic.startswith(_SUFFIX_FAMILY[suffix]):", "        if False:"),
    m("us_any_code", I, "    elif _is_plain_us(ticker) and not epic.startswith(_US_FAMILIES):\n        return \"not",
      "    elif False:\n        return \"not"),
    m("everything_judged_us", I, "    elif _is_plain_us(ticker) and not epic.startswith(_US_FAMILIES):\n        return \"not",
      "    elif not epic.startswith(_US_FAMILIES):\n        return \"not"),
    # --- the evidence job and its stored rows
    m("job_type_not_passed", J, "snapshot.get(\"marketStatus\"), ticker, expected)",
      "snapshot.get(\"marketStatus\"), ticker, ig_type)", T + ["test_ig_listing_evidence.py"]),
    m("stored_market_not_asked", J, "            if not ig_shim._wrong_market(t, e, ig_name or \"\", our_name or \"\")\n",
      "            if True\n"),
    m("stored_names_not_used", J, "_wrong_market(t, e, ig_name or \"\", our_name or \"\")", "_wrong_market(t, e)"),
    m("stored_our_name_not_used", J, "ig_name or \"\", our_name or \"\")\n            and", "ig_name or \"\", \"\")\n            and"),
    m("stored_family_not_asked", J, "            and not ig_shim.proof_family_refusal(t, e, ig_type)]", "            ]"),
    m("stored_type_assumed", J, "proof_family_refusal(t, e, ig_type)", "proof_family_refusal(t, e, \"SHARES\")"),
    m("first_row_only", J, "PROVEN_ANY_SQL}\", t=ticker)\n", "PROVEN_ANY_SQL}\", t=ticker)[:0]\n"),
    m("proven_epic_is_the_ticker", J, "return rows[0][1] if rows", "return rows[0][0] if rows"),
]
