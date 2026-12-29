"""Mutants for P-420 (a close is recorded only at IG's own price, and an unrecorded one is said).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p420_close_price.py"""
T = ["test_p420_close_price.py", "test_p407_stored_epic_only.py", "test_p407_no_holder.py"]
I, R, C = "ig_shim.py", "run_session.py", "run_commodity_monitor.py"


def m(id_, file, find, replace, tests=T):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("zero_recorded", I, "    if not close_price:\n        log.error", "    if close_price is None:\n        log.error"),
    m("confirm_defaults_a_level", I, 'close_price  = confirm.get("level")  ', 'close_price  = confirm.get("level", 1)'),
    m("close_trade_silent", I, "        if cause:\n            log.error(f\"Position", "        if False:\n            log.error(f\"Position"),
    m("monitor_ignores_cause", R, "close_reason, user_id, cause)\n            return\n", "close_reason, user_id, cause)\n"),
    m("commodity_open_price", C, "_log_trade_close_to_db(deal_id, close_price, close_reason)",
      "_log_trade_close_to_db(deal_id, close_price or open_price, close_reason)"),
    m("commodity_ignores_cause", C, "            if cause:\n                close_not_recorded", "            if False:\n                close_not_recorded"),
    m("failure_called_no_price", I, "no_price = cause == NO_CLOSE_PRICE", "no_price = True"),
    m("global_list_gets_whole_cause", I, "({cause.split(':')[0]})", "({cause})"),
]
