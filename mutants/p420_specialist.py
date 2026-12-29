"""P-420 mutants from the test specialist (what mutants/p420_close_price.py left open).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p420_specialist.py"""
T = ["test_p420_specialist.py", "test_p420_close_price.py", "test_p407_stored_epic_only.py", "test_p407_no_holder.py"]
I, R, C = "ig_shim.py", "run_session.py", "run_commodity_monitor.py"


def m(id_, file, find, replace, tests=T):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("unrecorded_reads_as_failed_close", I, "        _set_close_outcome(deal_id, True, \"\", deal_ref)\n        return True",
      "        if cause:\n            return False\n        _set_close_outcome(deal_id, True, \"\", deal_ref)\n        return True"),
    m("breakeven_refused", I, "        # P&L: IG's own figure when we have it", "        if close_price == open_price:\n            return NO_CLOSE_PRICE\n        # P&L: IG's own figure when we have it"),
    m("refused_after_opening_the_database", I, "    if not close_price:\n        log.error", "    get_db()\n    if not close_price:\n        log.error"),
    m("no_price_not_the_cause", I, "        return NO_CLOSE_PRICE\n    db = get_db()", "        return None\n    db = get_db()"),
    m("session_snapshot_again", R, "        cause = _log_trade_close_to_db(deal_id, close_price, close_reason)",
      "        close_price = close_price or get_snapshot(row[8]).get(\"bid\", 0)\n        cause = _log_trade_close_to_db(deal_id, close_price, close_reason)"),
    m("session_open_price", R, "_log_trade_close_to_db(deal_id, close_price, close_reason)",
      "_log_trade_close_to_db(deal_id, close_price or open_price, close_reason)"),
    m("session_silent", R, "            close_not_recorded(session_name, deal_id", "            0 and close_not_recorded(session_name, deal_id"),
    m("commodity_announces_anyway", C, "row[7], cause)\n                continue\n", "row[7], cause)\n"),
    m("commodity_silent", C, "                close_not_recorded(\"COMMODITIES\"", "                0 and close_not_recorded(\"COMMODITIES\""),
    m("commodity_wrong_user", C, "row[7], cause)", "row[1], cause)"),
    m("monitor_log_names_it", I, "{hide(ticker)} closed at IG but NOT recorded", "{ticker} closed at IG but NOT recorded"),
    m("alert_failure_log_names_it", I, "{hide(ticker)}: the unrecorded-close alert FAILED", "{ticker}: the unrecorded-close alert FAILED"),
    m("alert_failure_silent", I, "        log.error(f\"{hide(ticker)}: the unrecorded-close alert FAILED ({type(e).__name__}) -- nothing was emailed\")", "        pass"),
]
