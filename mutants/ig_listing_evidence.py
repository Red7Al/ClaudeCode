"""Mutants for the IG listing evidence job (run_ig_listing_evidence, get_epic(store=False), the evidence half of
identity_verdict, IGSession pacing). Run: ./.venv/Scripts/python.exe mutation_check.py mutants/ig_listing_evidence.py"""
T = ["test_ig_listing_evidence.py"]
IG, JOB = "ig_shim.py", "run_ig_listing_evidence.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # --- the search -------------------------------------------------------------------------------------------------
    m("suffix_sent_to_ig", IG, "if not store and _is_suffixed(normalized) else normalized",
      "if False else normalized"),
    m("no_name_search_when_empty", IG, "name_still_to_try = not store and bool(y_name)", "name_still_to_try = False"),
    m("name_search_error_swallowed", IG, "raise      # a failed search is not \"no match\"", "pass       #"),
    m("evidence_search_caches", IG, "    if not store:\n        return epic\n", ""),
    # --- the verdict ------------------------------------------------------------------------------------------------
    m("price_ignored", IG, "expected_type and price_match else", "expected_type else"),
    m("type_ignored", IG, "if ig_type and ig_type == expected_type and", "if"),
    m("proven_without_evidence", IG, "    if not evidence:\n        return \"OK\"\n", ""),
    m("heuristic_share_family_waived", IG, "and not epic.startswith(_SHARE_FAMILIES)):", "):"),
    m("pin_name_not_waived_without_a_name", IG,
      "if unusable and not (evidence and name_confirmed(ticker, epic, ig_name, yahoo_name)):", "if unusable:"),
    m("equal_names_unusable_everywhere", IG, "(os.environ.get(\"HVF_WEB_TIER\") == \"1\" and ig == yahoo)",
      "ig == yahoo"),
    m("missing_name_usable", IG, "return not ig or not yahoo or (os.environ", "return (os.environ"),
    m("hold_ignored", JOB, "proven = verdict == \"PROVEN\" and not hold", "proven = verdict == \"PROVEN\""),
    m("refusal_exits_green", JOB, "            code = 1\n            break\n        if errors >=",
      "            code = 0\n            break\n        if errors >="),
    m("pause_exits_green", JOB, "- nothing checked\")\n        return 1\n    todo", "- nothing checked\")\n        return 0\n    todo"),
    m("login_detail_logged", JOB, "{note.split(' (')[0]} - nothing checked", "{note} - nothing checked"),
    m("warnings_not_captured", JOB, "    logging.captureWarnings(True)", "    pass"),
    m("free_text_category", JOB, "kinds[row.get(\"category\") or \"uncategorised\"] += 1",
      "kinds[(row[\"last_error\"] or \"\").split(\":\")[0]] += 1"),
    m("evidence_cron_created_enabled", "setup_cronjobs.py", "\"enabled\":       title not in CREATE_DISABLED,",
      "\"enabled\":       True,"),
    m("type_keyed_wrong", JOB, "\"FX\": \"CURRENCIES\", \"Crypto\": \"CURRENCIES\"", "\"FX\": \"CURRENCIES\""),
    # --- the run ----------------------------------------------------------------------------------------------------
    m("window_opens_at_23", JOB, "RUN_FROM = (0, 30)", "RUN_FROM = (0, 0)"),
    m("window_never_closes", JOB, "NO_NEW_TICKER_FROM = (3, 14)", "NO_NEW_TICKER_FROM = (23, 59)"),
    m("no_error_stop", JOB, "if errors >= MAX_ERRORS_IN_A_ROW:", "if False:"),
    m("errors_never_reset", JOB, "errors = errors + 1 if row[\"outcome\"] == \"error\" else 0",
      "errors = errors + 1 if row[\"outcome\"] == \"error\" else errors"),
    m("403_does_not_stop", JOB, "status in (403, 429)", "status in (429,)"),
    m("error_overwrites_evidence", JOB, "changed = [\"attempted_at\", \"last_error\"] if error else",
      "changed = [c for c in columns if c not in (\"ticker\", \"epic\")] if error else"),
    m("attempted_first", JOB, "key=lambda i: (attempted(i) is not None, attempted(i) or never)",
      "key=lambda i: (attempted(i) is None, attempted(i) or never)"),
    m("asia_not_last", JOB, "if m not in MARKET_ORDER + ASIA_LAST] + ASIA_LAST", "if m not in MARKET_ORDER]"),
    m("not_paced", IG, "if due > 0:\n            _wait(due)", "if due > 0:\n            pass"),
    m("job_not_paced", JOB, "    ig_shim.session.min_interval = SECONDS_PER_CALL\n", ""),
    # --- the public log ---------------------------------------------------------------------------------------------
    m("other_loggers_in_the_public_log", JOB, "handler.addFilter(lambda record: record.name == log.name)",
      "handler.addFilter(lambda record: True)"),
    m("crash_message_logged", JOB, "failed: {type(e).__name__} at:", "failed: {type(e).__name__}: {e} at:"),
    m("full_cause_logged", JOB, "log.error(f\"A ticker was not completed: {_kind(e)}",
      "log.error(f\"A ticker was not completed: {ticker} {cause}"),
    # --- test specialist additions 2026-12-01 (test_ig_listing_evidence_adds.py) -------------------------------------
    *[{**x, "tests": T + ["test_ig_listing_evidence_adds.py"]} for x in [
        m("search_close_error_is_a_refusal", JOB, "if \"could not be read\" in why or ig_shim._WHY_UNREACHABLE in why:",
          "if ig_shim._WHY_UNREACHABLE in why:"),
        m("search_yahoo_unreachable_is_a_refusal", JOB,
          "if \"could not be read\" in why or ig_shim._WHY_UNREACHABLE in why:", "if \"could not be read\" in why:"),
        m("empty_ig_answer_is_evidence", JOB, "    if not instrument:\n        raise ValueError", "    if False:\n        raise ValueError"),
        m("login_does_not_start_the_pacing", IG, "        self.last_call           = time.monotonic()\n", ""),
        m("held_rows_proven_on_type_and_price", IG,
          "    if not name_confirmed(ticker, epic, ig_name, yahoo_name):\n        return \"NAME_REVIEW\"\n",
          "    if not name_confirmed(ticker, epic, ig_name, yahoo_name) and not evidence:\n        return \"NAME_REVIEW\"\n"),
        m("listing_rule_skipped_with_evidence", IG,
          "    if _wrong_market(ticker, epic, ig_name, yahoo_name):\n        return \"WRONG\"\n    evidence",
          "    if _wrong_market(ticker, epic, ig_name, yahoo_name) and price_match is None:\n        return \"WRONG\"\n    evidence"),
    ]],
]
