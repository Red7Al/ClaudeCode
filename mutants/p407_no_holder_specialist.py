"""Mutants for P-407's no-resolved-holder emails (security 2026-12-29) and the market-order wording. Test specialist
2026-12-29. Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p407_no_holder_specialist.py"""
T = ["test_p407_no_holder_specialist.py", "test_p407_no_holder.py", "test_p407_limits_claim.py", "test_p407_stored_epic_only.py", "test_p407_specialist.py"]
I, R, N = "ig_shim.py", "run_session.py", "notify.py"


def m(id_, file, find, replace, tests=T):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("market_claims_limits", N, "    elif o.get(\"otype\") == \"MARKET\": ", "    elif False: "),
    m("every_cause_quoted", I, "    if cls not in (\"NO_EPIC\", \"ORDER_HOLD\", \"HOLD_UNREAD\"):", "    if False:"),
    m("no_cause_quoted", I, "    if cls not in (\"NO_EPIC\", \"ORDER_HOLD\", \"HOLD_UNREAD\"):", "    if True:"),
    m("hold_not_quoted", I, "(\"NO_EPIC\", \"ORDER_HOLD\", \"HOLD_UNREAD\"):", "(\"NO_EPIC\", \"HOLD_UNREAD\"):"),
    m("hold_unread_not_quoted", I, "(\"NO_EPIC\", \"ORDER_HOLD\", \"HOLD_UNREAD\"):", "(\"NO_EPIC\", \"ORDER_HOLD\"):"),
    m("pending_sentence_lost", I, "(_OLDER_PENDING if _OLDER_PENDING in reason else \"\")", "\"\""),
    m("whole_user_id", I, "{str(user_id or '')[:8] or 'none recorded'}", "{str(user_id or '') or 'none recorded'}"),
    m("no_id_blank", I, "{str(user_id or '')[:8] or 'none recorded'}", "{str(user_id or '')[:8]}"),
    m("nobody_told", I, "return {\"recipients\": list(EMAIL_RECIPIENTS), \"signal_summary\"", "return {\"recipients\": [], \"signal_summary\""),
    m("real_reason_emailed", N, "        said = email_reason or reason\n", "        said = reason\n"),
    m("unsent_alert_leaks", N, "claimed, _k,\n                                       about=(said,", "claimed, _k,\n                                       about=(reason,"),
    m("raised_alert_leaks", N, "                                   about=(said, corrective, recipients, order))\n        if occ", "                                   about=(reason, corrective, recipients, order))\n        if occ"),
    m("bridge_ignores_no_holder", I, "                    if to else _without_holder(said, profile.get(\"user_id\")))", "                    if True else _without_holder(said, profile.get(\"user_id\")))"),
    m("bridge_wrong_id", I, "else _without_holder(said, profile.get(\"user_id\")))", "else _without_holder(said, None))"),
    m("close_ignores_no_holder", R, "            if holder:\n                detail", "            if True:\n                detail"),
    m("close_whole_user_id", R, "ref = str(user_id or \"\")[:8] or", "ref = str(user_id or \"\") or"),
    m("close_subject_same_for_all", R, "                summary += f\"; account holder not resolved ({ref})\"\n", ""),
    m("close_holder_dropped", R, "summary, detail, recipients=holder)", "summary, detail)"),
]
