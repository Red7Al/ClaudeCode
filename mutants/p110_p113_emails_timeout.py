"""Mutants on P-113 (bars file socket timeout, db_pool timeout matching) and P-110 (truthful missed-order emails), the
parts mutants/get_epic_live_path.py does not cover (test-specialist 2026-12-13). Each makes the code wrong in a way a
reader would care about; a test must fail for each.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p110_p113_emails_timeout.py"""
TB = ["test_bars_file_timeout.py", "test_bars_file.py", "test_db_pool.py", "test_db_pool_p113_specialist.py"]
TE = ["test_order_emails_truthful.py", "test_epic_order_hold.py", "test_epic_why_surfaced.py", "test_bridge_accounting.py",
      "test_working_order_unconfirmed.py", "test_missed_trade_classes_specialist.py"]


def m(id_, file, find, replace, tests):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    # --- P-113 -------------------------------------------------------------------------------------------------------
    m("build_default_timeout", "bars_file.py", "    if own:\n        db = get_db(timeout=BARS_DB_TIMEOUT)\n    try:\n        started",
      "    if own:\n        db = get_db()\n    try:\n        started", TB),
    m("verify_default_timeout", "bars_file.py", "        db = get_db(timeout=BARS_DB_TIMEOUT)\n    try:\n        live",
      "        db = get_db()\n    try:\n        live", TB),
    m("timeout_back_to_15", "bars_file.py", "BARS_DB_TIMEOUT = 120", "BARS_DB_TIMEOUT = 15", TB),
    m("read_error_swallowed", "bars_file.py",
      "        raise RuntimeError(f\"price bars file: the {what}", "        return []\n        raise RuntimeError(f\"price bars file: the {what}", TB),
    m("read_error_no_cause", "bars_file.py", "{type(e).__name__}: {e}\") from e", "{type(e).__name__}: {e}\") from None", TB),
    m("batch_pool_ignores_timeout", "db_pool.py", "            if (conn._pool_timeout == timeout and _still_good(conn)",
      "            if (_still_good(conn)", TB),
    m("web_pool_ignores_timeout", "db_pool.py", "        if conn._pool_timeout == timeout and _still_good(conn):",
      "        if _still_good(conn):", TB),
    m("batch_mismatch_not_closed", "db_pool.py",
      "                conn.close()\n            except Exception:\n                pass\n        fresh = _connect(timeout, attempts)",
      "                pass\n            except Exception:\n                pass\n        fresh = _connect(timeout, attempts)", TB),
    m("web_mismatch_slot_leaked", "db_pool.py",
      "        _POOL_STATS[\"discarded\"] += 1\n        _web_close(conn)\n\n\ndef _web_get",
      "        _POOL_STATS[\"discarded\"] += 1\n        conn.close()\n\n\ndef _web_get", TB),
    # --- P-110 -------------------------------------------------------------------------------------------------------
    m("ready_called_triggered", "notify.py", '    elif o.get("trig_date"):\n        what =', '    elif o.get("setup"):\n        what =', TE),
    m("live_at_ig_says_not_placed", "notify.py", "\"ORDER_LIVE_AT_IG\": (\"Order IS at IG\"", "\"ORDER_LIVE_AT_IG_X\": (\"Order IS at IG\"", TE),
    m("heading_always_place_yourself", "notify.py",
      'text += f"\\n{format_order_details(order, _ORDER_HEADINGS.get(reason_class, ORDER_HEADING))}\\n"', 'text += f"\\n{format_order_details(order)}\\n"', TE),
    m("let_run_invented", "notify.py", "    if o.get(\"let_run\"):\n        no_limit", "    if True:\n        no_limit", TE),
    m("no_epic_class_dropped", "notify.py", "    (\"NO_EPIC\", \"no ig epic\",", "    (\"NO_EPIC_X\", \"no ig epic zzz\",", TE),
    m("step_failed_class_dropped", "notify.py", "    (\"STEP_FAILED\", \"because a step failed\",",
      "    (\"STEP_FAILED\", \"because a step failed zzz\",", TE),
    m("ig_api_error_before_funds", "notify.py", "    (\"IG_API_ERROR\", \"ig api error\",", "    (\"IG_API_ERROR\", \"ig api error zzz\",", TE),
    m("price_units_hidden", "notify.py", "    if o.get(\"ig_units\") is not None:", "    if False:", TE),
    m("bridge_limit_dropped", "ig_shim.py", "\"limit\": None if _let_run else target,", "\"limit\": None,", TE),
    m("bridge_no_good_till", "ig_shim.py", "\"good_till\": _good_till_str(_till),", "", TE),
    m("bridge_setup_dropped", "ig_shim.py", '**setup})\n        except Exception as e:\n            log.error(f"{hide(ticker)}: the skipped-order',
      '})\n        except Exception as e:\n            log.error(f"{hide(ticker)}: the skipped-order', TE),
    m("place_setup_not_passed", "ig_shim.py", "recipients=_profile_recipients(profile), setup=setup,", "recipients=_profile_recipients(profile),", TE),
    m("ig_units_always_true", "ig_shim.py", "        units = _price_units(current, entry, scale)", "        units = _price_units(current, entry, 1.0)", TE),
    m("guess_called_in_line", "ig_shim.py", "\"ig_units\": bool(current) and scale == 1.0 and", "\"ig_units\": bool(current) and", TE),
    m("scale_line_lost", "notify.py", "    if scale is not None and scale != 1:", "    if False:", TE),
    m("far_price_called_unread", "notify.py", "    if scale is not None:\n        return (\"the scanner's, not converted", "    if False:\n        return (\"the scanner's, not converted", TE),
    m("sizing_factor_not_passed", "ig_shim.py", "    setup.update(ig_units=sized.get(\"ig_units\", False), ig_scale=sized.get(\"ig_scale\"))", "    setup.update(ig_units=sized.get(\"ig_units\", False))", TE),
    m("placement_drops_sizing_factor", "ig_shim.py", "(order.get(\"ig_scale\") or 1.0) * usd_to_ig * scale", "usd_to_ig * scale", TE),
    m("placement_drops_own_factor", "ig_shim.py", "(order.get(\"ig_scale\") or 1.0) * usd_to_ig * scale", "(order.get(\"ig_scale\") or 1.0)", TE),
    m("watching_not_labelled", "ig_shim.py", '                                      "good_till": good_till, "setup": "WATCHING"}', '                                      "good_till": good_till}', TE),
    m("sig_has_no_trig_date", "hvf_web/server.py", "            \"trig_date\": pick.get(\"trig_date\")}", "            }", TE),
    m("placed_email_keeps_triggered", "trade_email.py", "    if not sig.get(\"trig_date\"):\n        primaries =", "    if False:\n        primaries =", TE),
    m("paper_note_lost", "trade_email.py", "if str(ref).startswith(\"PAPER-\"):", "if False:", TE),
    m("reconcile_heading_lost", "reconcile_fills.py",
      "                                          \"ORDER DETAILS (our record of this order -- do NOT place it again without \"\n                                          \"checking IG's history)\"))",
      "                                          ))", TE),
    m("sgo_pair_removed", "ig_shim.py", "    \"SGO.PA\": \"EC.D.SGO.DAILY.IP\",\n", "", TE),
]
