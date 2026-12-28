"""Test-specialist 2026-12-24, fifth review of P-110 (tree 5f2341bd): mutants the earlier p110 files do not carry.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p110_review5.py"""
TE = ["test_order_emails_truthful.py", "test_missed_trade_classes_specialist.py", "test_p110_gbx_units_claim.py",
      "test_p110_review3.py", "test_p110_review4.py", "test_p110_review5.py", "test_p110_email_referents.py",
      "test_p110_check_ig_first_specialist.py", "test_p110_specialist_paths.py", "test_working_order_unconfirmed.py",
      "test_epic_order_hold.py"]


def m(id_, file, find, replace, tests=TE):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("price_check_sees_other_listings", "ig_shim.py", "markets = own_by_name   ", "markets = name_markets  "),
    m("ig_refusal_text_blank", "ig_shim.py", "[:160] or \"(IG sent no text)\"", "[:160]"),
    m("filled_position_record_unsaid", "ig_shim.py", "this run wrote no order record for it; NOT retried", "NOT retried"),
    m("lifespan_own_value_ignored", "ig_shim.py", "    if days is not None:\n        return days\n", ""),
    m("hold_reason_called_no_epic", "ig_shim.py", "        if _why.startswith(_HOLD):\n            return f\"{ticker}: calculated",
      "        if False:\n            return f\"{ticker}: calculated"),
    m("no_market_gate_says_limits_passed", "notify.py", "gate = reason_class in (\"MARKET_GATE\", \"NO_MARKET\")",
      "gate = reason_class in (\"MARKET_GATE\",)"),
    m("watching_hold_unlabelled", "notify.py",
      "    elif o.get(\"setup\") == \"WATCHING\":\n        what = f\"{ticker} {direction} is a WATCHING order that was due to be sent to IG\"\n",
      ""),
    m("ready_unlabelled", "notify.py", "    elif o.get(\"setup\") == \"READY\":", "    elif False:"),
    m("live_heading_lost", "notify.py",
      "    \"ORDER_LIVE_AT_IG\": \"ORDER DETAILS (IG already holds this order -- do NOT place it again)\",\n", ""),
    m("unknown_heading_lost", "notify.py",
      "    \"ORDER_UNKNOWN\": \"ORDER DETAILS (place it ONLY after checking IG does not already hold it)\",\n", ""),
    m("unknown_unsent_lead_lost", "notify.py", "    \"ORDER_UNKNOWN\": (\"It is not known whether IG holds this order. Open IG",
      "    \"ORDER_UNKNOWN_X\": (\"It is not known whether IG holds this order. Open IG"),
    m("system_alert_drops_recipients", "notify.py",
      "kind=\"system_alert\", reserved=reserved,\n                         **({\"recipients\": recipients} if recipients else {}))",
      "kind=\"system_alert\", reserved=reserved)"),
    m("filled_note_lost", "trade_email.py", "        elif trade.get(\"filled\"):", "        elif False:"),
    m("guess_in_band_called_in_line", "ig_shim.py", "\"ig_units\": bool(current) and scale == 1.0 and 0.5 <",
      "\"ig_units\": bool(current) and 0.5 <"),
]
