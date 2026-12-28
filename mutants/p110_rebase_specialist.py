"""Test-specialist 2026-12-22, P-110 rebased: merge points and headings the other P-110 mutant files do not carry.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p110_rebase_specialist.py"""
T = ["test_p110_email_referents.py", "test_order_emails_truthful.py", "test_missed_trade_classes_specialist.py",
     "test_market_gate_paths.py", "test_missed_email_retry.py", "test_bridge_accounting.py", "test_epic_order_hold.py",
     "test_ig_promotion.py", "test_ig_promotion_specialist.py", "test_identity_sweep.py", "test_working_order_unconfirmed.py"]
F = "test_p110_check_ig_first_specialist.py"


def m(id_, file, find, replace, tests=T):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("no_epic_advice_no_ig_check", "notify.py", "\"why). This is not a stop distance or account size problem. Check IG working orders and positions for this \"\n     \"instrument first; then, to take",
      "\"why). This is not a stop distance or account size problem. \"\n     \"To take",
      ["test_p110_email_referents.py::test_advice_offering_the_trade_says_to_check_ig_first_by_itself"]),
    m("gate_says_limits_passed", "notify.py", "    lead = what if gate else f\"{what}. Result: {outcome}\"", "    lead = f\"{what} and passed your limits. Result: {outcome}\""),
    m("gate_after_trig_date", "notify.py", "    elif gate:\n", "    elif gate and not o.get(\"trig_date\"):\n",
      [F + "::test_a_gate_refusal_never_says_triggered_or_passed_even_with_a_trigger_date"]),
    m("hold_unread_heading_lost", "notify.py", "    \"HOLD_UNREAD\": \"ORDER DETAILS (do NOT place it until you know this ticker is not on hold)\",\n", ""),
    m("risk_cap_heading_lost", "notify.py", "    \"RISK_CAP\": \"ORDER DETAILS (not ordered on purpose -- placing it yourself would risk more than the cap)\",\n", ""),
    m("watching_offers_held_epic", "ig_shim.py", "order={\"ticker\": ticker, \"epic\": None, \"direction\": direction, \"otype\": otype,",
      "order={\"ticker\": ticker, \"epic\": epic, \"direction\": direction, \"otype\": otype,"),
    m("filled_flag_lost", "ig_shim.py", "\"filled\": st == \"LIVE_POSITION\"}", "\"filled\": False}"),
    m("email_kind_lost_no_retry", "notify.py", "recipients=recipients, kind=\"order_not_placed\"):", "recipients=recipients):", ["test_p154_specialist.py", "test_email_record.py", "test_email_record_specialist.py"]),
    m("levels_unrounded", "notify.py", "            x = round(x, 6) ", "            pass "),
    m("hold_unread_class_dropped", "notify.py", "(\"HOLD_UNREAD\", \"order hold could not be read\",", "(\"HOLD_UNREAD\", \"zzz never\","),
    m("sgo_pair_wrong_epic", "ig_shim.py", "\"SGO.PA\": \"EC.D.SGO.DAILY.IP\"", "\"SGO.PA\": \"UA.D.SGOUS.DAILY.IP\""),
]
