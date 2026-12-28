"""Test-specialist 2026-12-14, third review of P-110 (fa8188d): mutants the developer's files do not carry.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p110_review3.py"""
TE = ["test_order_emails_truthful.py", "test_epic_order_hold.py", "test_epic_why_surfaced.py", "test_bridge_accounting.py",
      "test_working_order_unconfirmed.py", "test_missed_trade_classes_specialist.py", "test_p110_specialist_paths.py",
      "test_p110_order_path_not_widened.py", "test_p110_review3.py"]


def m(id_, file, find, replace, tests=TE):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("unknown_says_not_placed", "notify.py", "        \"ORDER_UNKNOWN\": (\"Order state UNKNOWN\",", "        \"ORDER_UNKNOWN_X\": (\"Order state UNKNOWN\","),
    m("wrong_instrument_class_dropped", "notify.py", "    (\"WRONG_INSTRUMENT\", \"identity check: \",",
      "    (\"WRONG_INSTRUMENT\", \"identity check: zzz\","),
    m("order_hold_class_dropped", "notify.py", "    (\"ORDER_HOLD\", \"order hold: \",", "    (\"ORDER_HOLD\", \"order hold: zzz\","),
    m("wrong_instrument_heading_lost", "notify.py",
      '    "WRONG_INSTRUMENT": ("ORDER DETAILS (instrument not confirmed -- find it on IG by name, then check IG working orders "\n                         "and positions before placing anything)"),\n', ''),
    m("hold_heading_lost", "notify.py",
      "    \"ORDER_HOLD\": \"ORDER DETAILS (this ticker is on hold -- read the reason before placing anything)\",\n", ""),
    m("no_epic_reads_not_set", "notify.py", "v('epic', 'none confirmed for this ticker')", "v('epic')"),
    m("ig_units_ignores_ratio", "ig_shim.py", "scale == 1.0 and 0.5 < entry / current < 2}", "scale == 1.0}"),
    m("placed_order_units_false", "ig_shim.py",
      "order.update(_price_units(current, entry_level, (order.get(\"ig_scale\") or 1.0) * usd_to_ig * scale))",
      "order.update(ig_units=False)"),
    m("placed_order_let_run_dropped", "ig_shim.py", "\"let_run\": let_run, \"good_till\": body[\"goodTillDate\"],",
      "\"good_till\": body[\"goodTillDate\"],"),
    m("lifespan_fallback_zero", "ig_shim.py", "using 28\")\n        return 28", "using 28\")\n        return 0"),
    m("bridge_let_run_always", "ig_shim.py", "_let_run = bool(LIVE_LET_WINNERS_RUN_ENABLED and _lwr_cfg(profile.get(\"name\"))[0])",
      "_let_run = True"),
    m("other_says_report_trigger", "notify.py", "        what = f\"{ticker} {direction} (not a Scanner Report trigger) passed your limits\"",
      "        what = f\"{ticker} {direction} triggered and passed your limits\""),
    m("no_market_names_no_term", "ig_shim.py", "returned no market for {', '.join(map(repr, sent))}; this does not show ",
      'returned no market for any term; this does not show '),
    m("live_widened_again_bare_code", "ig_shim.py", "if not store and _is_suffixed(normalized) else normalized",
      "if _is_suffixed(normalized) else normalized", ["test_p110_order_path_not_widened.py"]),
    m("live_widened_again_name", "ig_shim.py", "name_still_to_try = not store and bool(y_name)", "name_still_to_try = bool(y_name)",
      ["test_p110_order_path_not_widened.py"]),
]
