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
    m("lost_insert_reason_dropped", IG, "        log.error(f\"get_epic {ticker}: {why}\")\n        return _no_epic(ticker, why)\n",
      "        log.error(f\"get_epic {ticker}: {why}\")\n        return None\n"),
    m("lost_insert_reason_without_the_epic", IG, "so the search result {epic} was not used", "so the search result was not used"),
    m("none_rows_read_as_written", IG, "    if len(rows or []) != 1:\n        return False\n",
      "    if rows is not None and len(rows) != 1:\n        return False\n"),
    m("insert_error_read_as_row_exists", IG,
      "               on conflict (ticker) do nothing returning ticker\"\"\",\n            v_ticker=ticker, v_epic=epic, v_desc=description, v_mtype=market_type   # key = ORIGINAL ticker (.L kept)\n        )\n    finally:",
      "               on conflict (ticker) do nothing returning ticker\"\"\",\n            v_ticker=ticker, v_epic=epic, v_desc=description, v_mtype=market_type   # key = ORIGINAL ticker (.L kept)\n        )\n    except Exception:\n        return False\n    finally:"),
    # --- the ticker's own code -----------------------------------------------------------------------------------------
    m("body_prefix_is_own_code", IG, "return \"exact\" if mid == body else", "return \"exact\" if mid.startswith(body) else"),
    m("us_anywhere_is_own_code", IG, "\"us\" if mid == body + \"US\" else None", "\"us\" if mid.startswith(body) and mid.endswith(\"US\") else None"),
    m("short_epic_crashes", IG, "    mid = parts[2] if len(parts) > 2 else \"\"\n    return \"exact\"", "    mid = parts[2]\n    return \"exact\""),
    # --- the email list ------------------------------------------------------------------------------------------------
    *[m(f"not_emailed_{rule.replace(' ', '_').replace(chr(39), '')}", JOB, f"\"{rule}\"" + tail, keep)
      for rule, tail, keep in [("failed rule", ", \"identity verdict\"", "\"identity verdict\""),
                               ("shared epic", ",\n", "\n"),
                               ("same company", ", \"newer evidence differs\"}", "\"newer evidence differs\"}"),
                               ("newer evidence differs", "}", "}")]],
    m("later_failure_emailed", JOB, "\"newer evidence differs\"}", "\"newer evidence differs\", \"later attempt failed\"}"),
    # --- the backfill report -------------------------------------------------------------------------------------------
    m("null_mcap_counts_as_present", JOB, "where ticker = :t and mcap is not null", "where ticker = :t"),
    m("counts_lost_on_a_crash", JOB, "    finally:\n        log.info(f\"Promotion (", "    if True:\n        log.info(f\"Promotion ("),
    m("backfills_claimed_none_when_not_read", JOB, "'not read' if tickers is None else", "'none' if tickers is None else"),
]
