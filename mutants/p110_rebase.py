"""P-110 rebased onto main (2026-12-22): ux-sme's check-IG-first advice, and the merge points with P-118, P-151 and P-78.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p110_rebase.py"""
TE = ["test_p110_email_referents.py", "test_market_gate_paths.py"]


def m(id_, file, find, replace, tests=TE):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("not_placed_advice_no_ig_check", "notify.py",
      "To be sure of it, check IG working orders and \"\n     \"positions for this instrument first, and place it yourself only if it is not there.",
      "To be sure of it, place it yourself."),
    m("second_no_epic_entry", "notify.py", "    (\"IG_API_ERROR\", \"ig api error\",",
      "    (\"NO_EPIC\", \"no ig epic found\", \"x\"),\n    (\"IG_API_ERROR\", \"ig api error\","),
    m("no_market_log_names_the_instrument", "ig_shim.py",
      "log.warning(hide_in(f\"No IG market found for ticker: {ticker} (tried {sent})\", ticker, *sent))",
      "log.warning(f\"No IG market found for ticker: {ticker} (tried {sent})\")"),
    m("gate_target_dropped", "notify.py", "        no_limit = f\"not set (target {v('target')})\"", "        no_limit = \"not set\""),
    m("heading_no_ig_check", "notify.py", " -- first check IG working orders and positions for this instrument)\"", ")\"",
      ["test_p110_check_ig_first_specialist.py"]),
    m("wrong_instrument_advice_no_check", "notify.py", "Check IG working orders and \"\n     \"positions for this instrument first; then, to take the trade, find the market on IG by the company's name,",
      "To take the trade, find the market on IG by the company's name,",
      ["test_p110_email_referents.py::test_advice_offering_the_trade_says_to_check_ig_first_by_itself"]),
    m("unsent_live_lead_lost", "notify.py", "    \"ORDER_LIVE_AT_IG\": (\"IG already holds", "    \"ORDER_LIVE_AT_IG_X\": (\"IG already holds"),
    m("unsent_alert_no_details", "notify.py", "    if order:\n        try:\n            detail +=", "    if False:\n        try:\n            detail +="),
    m("unsent_alert_to_global_list", "notify.py", "reserved=True, recipients=recipients)", "reserved=True)"),
    m("unsent_timeout_called_unsent", "notify.py", "if cause.startswith(\"failed-ambiguous\") else", "if False else"),
    m("hold_unread_not_flagged", "ig_shim.py", "        e.hold_unread = True", "        e.hold_unread = False",
      ["test_p110_check_ig_first_specialist.py"]),
    m("no_epic_advice_names_our_tables", "ig_shim.py", "tag + _missing_epic_alert(_why, _NO_EPIC_ADVICE) + kept",
      "tag + _missing_epic_alert(_why, \"Check epic_lookup / config.EPIC_MAP\") + kept"),
]
