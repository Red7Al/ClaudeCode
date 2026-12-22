"""Test-specialist mutants for P-151 (review of 6d2d1d2, 2026-12-18): get_epic's Step 3 on the live path, the email
list, the body rule and the backfill report. Run: ./.venv/Scripts/python.exe mutation_check.py mutants/ig_promotion_specialist.py"""
T = ["test_ig_promotion_specialist.py", "test_ig_promotion.py"]
IG, JOB = "ig_shim.py", "run_ig_listing_evidence.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # --- get_epic Step 3: the live order path --------------------------------------------------------------------------
    m("lost_insert_still_ordered", IG, "    if not cache_epic(ticker, epic, description, market_type):\n",
      "    if not cache_epic(ticker, epic, description, market_type) and False:\n"),
    m("lost_insert_reason_dropped", IG, "        log.error(f\"get_epic {hide(ticker)}: {hide_in(why, ticker, epic)}\")\n        return _no_epic(ticker, why)\n",
      "        log.error(f\"get_epic {hide(ticker)}: {hide_in(why, ticker, epic)}\")\n        return None\n"),
    m("lost_insert_log_unmasked", IG, "log.error(f\"get_epic {hide(ticker)}: {hide_in(why, ticker, epic)}\")\n        return _no_epic",
      "log.error(f\"get_epic {ticker}: {why}\")\n        return _no_epic"),
    # Test specialist third review (b2d3d2c): one unmask mutant per remaining _lost_insert log line, not only no-row.
    m("lost_insert_readback_log_unmasked", IG, "log.error(f\"get_epic {hide(ticker)}: the insert wrote nothing and",
      "log.error(f\"get_epic {ticker}: the insert wrote nothing and"),
    m("lost_insert_same_epic_log_unmasked", IG, "cached the same epic {hide(epic)} during", "cached the same epic {epic} during"),
    m("lost_insert_other_epic_left_in_log", IG, "{hide_in(why, ticker, epic, rows[0][0])}", "{hide_in(why, ticker, epic)}"),
    m("lost_insert_reason_without_the_epic", IG, "insert of the search result {epic} wrote nothing", "insert wrote nothing"),
    m("none_rows_read_as_written", IG, "    if len(rows or []) != 1:\n        return False\n",
      "    if rows is not None and len(rows) != 1:\n        return False\n"),
    m("insert_error_read_as_row_exists", IG,
      "            v_ticker=ticker, v_epic=epic, v_desc=description, v_mtype=market_type   # key = ORIGINAL ticker (.L kept)\n        )\n    finally:",
      "            v_ticker=ticker, v_epic=epic, v_desc=description, v_mtype=market_type   # key = ORIGINAL ticker (.L kept)\n        )\n    except Exception:\n        return False\n    finally:"),
    m("fill_clause_dropped", IG, "               where epic_lookup.epic = '' returning ticker", "               returning ticker"),
    m("fill_clause_always_true", IG, "where epic_lookup.epic = '' returning", "where true returning"),
    m("different_epic_used_unchecked", IG, "    if rows[0][0] == epic:\n", "    if True:\n"),
    m("readback_error_returns_the_epic", IG, "        return _no_epic(ticker, f\"the insert wrote nothing and epic_lookup could not be read back",
      "        return epic\n        return _no_epic(ticker, f\"the insert wrote nothing and epic_lookup could not be read back"),
    m("hold_ignored_on_readback", IG, "    if hold:\n        return _no_epic(ticker, hold)\n    if not rows:", "    if not rows:"),
    m("no_row_used_as_equal", IG, "    if not rows:\n        why = (f\"the insert of", "    if False:\n        why = (f\"the insert of"),
    m("different_epic_not_alerted", IG, "    _epic_alert(ticker, f\"two IG epics for {ticker}\", why)\n", ""),
    m("confirmed_is_body_only", IG, "    return bool(epic_body_match(ticker, epic) or _is_verified_epic(ticker, epic)\n                or _EPIC_HEURISTIC_PINS.get(ticker) == epic)",
      "    return bool(epic_body_match(ticker, epic))"),
    m("confirmed_ignores_heuristic_pin", IG, "\n                or _EPIC_HEURISTIC_PINS.get(ticker) == epic)", ")"),
    m("confirmed_ignores_hand_pairs", IG, "or _is_verified_epic(ticker, epic)\n                or _EPIC_HEURISTIC", "\n                or _EPIC_HEURISTIC"),
    m("promotion_uses_bare_body_rule", JOB, "ig_shim.epic_code_confirmed(ticker, epic)", "ig_shim.epic_body_match(ticker, epic)"),
    m("code_form_emailed_again", JOB, "WRONG_LOOKING = {\"failed rule\",", "WRONG_LOOKING = {CODE_FORM, \"failed rule\","),
    m("wrong_email_on", JOB, "WRONG_ALERT_EMAIL = False ", "WRONG_ALERT_EMAIL = True "),
    # --- the ticker's own code -----------------------------------------------------------------------------------------
    m("body_prefix_is_own_code", IG, "answer = \"exact\" if mid == body else", "answer = \"exact\" if mid.startswith(body) else"),
    m("us_anywhere_is_own_code", IG, "\"us\" if mid == body + \"US\" else None", "\"us\" if mid.startswith(body) and mid.endswith(\"US\") else None"),
    m("short_epic_crashes", IG, "    mid = parts[2] if len(parts) > 2 else \"\"\n    answer = \"exact\"", "    mid = parts[2]\n    answer = \"exact\""),
    # --- the email list ------------------------------------------------------------------------------------------------
    *[m(f"not_emailed_{rule.replace(' ', '_').replace(chr(39), '')}", JOB, f"\"{rule}\"" + tail, keep)
      for rule, tail, keep in [("failed rule", ", \"identity verdict\"", "\"identity verdict\""),
                               ("shared epic", ", \"same company\"", "\"same company\""),
                               ("same company", ",\n                 ", ""),
                               ("newer evidence differs", "}", "}")]],
    m("later_failure_emailed", JOB, "\"newer evidence differs\"}", "\"newer evidence differs\", \"later attempt failed\"}"),
    # --- the backfill report -------------------------------------------------------------------------------------------
    m("null_mcap_counts_as_present", JOB, "where ticker = :t and mcap is not null", "where ticker = :t"),
    # P-188 (2026-12-18): `if True:` in place of `finally:` left a try with no handler, a SyntaxError that counted as a
    # kill; `else:` keeps the file compiling and still drops the log line when the run crashes.
    m("counts_lost_on_a_crash", JOB, "    finally:\n        log.info(f\"Promotion (",
      "    except BaseException:\n        raise\n    else:\n        log.info(f\"Promotion ("),
    m("backfills_claimed_none_when_not_read", JOB, "'not read' if tickers is None else", "'none' if tickers is None else"),
    # --- second review, cb34463 (2026-12-18) ---------------------------------------------------------------------------
    {**m("score_confirmed_boost_dropped", IG, "        elif epic_code_confirmed(ticker, epic_str):\n            s += 4",
         "        elif False:\n            s += 4"), "tests": T + ["test_epic_listing.py", "test_epic_identity_checks.py"]},
    m("fill_description_overwritten", IG, "description = coalesce(nullif(epic_lookup.description, ''), excluded.description)",
      "description = excluded.description"),
    m("fill_market_type_kept_empty", IG, "market_type = coalesce(nullif(epic_lookup.market_type, ''), excluded.market_type)",
      "market_type = epic_lookup.market_type"),
    {**m("removed_read_error_refuses_live_in_log_only", IG, "enforce = EPIC_REMOVED_ENFORCE if enforce is None else enforce",
         "enforce = True if enforce is None else enforce"), "tests": T + ["test_epic_removed_guard.py"]},
    m("refused_window_strict", JOB, "where trade_date >= :since ", "where trade_date > :since "),
    m("sector_unreadable_job_green", JOB,
      "missing sectors are not reported\")\n            code = 1", "missing sectors are not reported\")\n            code = 0"),
    m("run_start_taken_after_main", JOB, "    started = _now()\n    code = _guarded(main, \"IG listing evidence\")\n",
      "    code = _guarded(main, \"IG listing evidence\")\n    started = _now()\n"),
    m("public_filter_dropped", JOB, "    handler.addFilter(lambda record: record.name == log.name)\n", ""),
]
