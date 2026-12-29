"""Mutants for P-407 (stored epics only at order time; the refused order emailed; an unpriced close not recorded).
Test specialist 2026-12-29. Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p407_specialist.py"""
T = ["test_p407_stored_epic_only.py", "test_p407_specialist.py"]
I, R, U = "ig_shim.py", "run_session.py", "intraday_signals.py"


def m(id_, file, find, replace, tests=T):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("switch_off", I, "\nEPIC_STORED_ONLY = True\n", "\nEPIC_STORED_ONLY = False\n"),
    m("evidence_search_blocked", I, "    if store and EPIC_STORED_ONLY:", "    if EPIC_STORED_ONLY:"),
    m("order_path_searches", I, "    if store and EPIC_STORED_ONLY:", "    if not store and EPIC_STORED_ONLY:"),
    m("cause_not_recorded", I, "{hide_in(why, ticker)}\")\n        return _no_epic(ticker, why)\n\n    # Step 1b",
      "{hide_in(why, ticker)}\")\n        return None\n\n    # Step 1b"),
    m("open_trade_not_the_holder", I, "_profile_recipients({\"user_id\": user_id}), user_id, size, stop_distance,",
      "None, user_id, size, stop_distance,"),
    m("open_trade_carries_on", I, "                                      limit_distance)\n        return None",
      "                                      limit_distance)"),
    m("market_stop_dropped", I, "\"stop\": points(stop_distance)", "\"stop\": None"),
    m("market_target_dropped", I, "\"limit\": points(limit_distance)", "\"limit\": None"),
    m("not_emailed", I, "alert_missed_trade(ticker, direction, reason, email=True, user_id=user_id, **send)",
      "alert_missed_trade(ticker, direction, reason, email=False, user_id=user_id, **send)"),
    m("holder_id_dropped", I, "alert_missed_trade(ticker, direction, reason, email=True, user_id=user_id, **send)",
      "alert_missed_trade(ticker, direction, reason, email=True, **send)"),
    m("owner_gets_the_order", I, "else _without_holder(reason, user_id))",
      'else {"recipients": None, "signal_summary": signal_summary, "order": order})'),
    m("place_not_the_holder", I, "_refuse_working_order_no_epic(ticker, direction, action, signal_summary, recipients,",
      "_refuse_working_order_no_epic(ticker, direction, action, signal_summary, None,"),
    m("setup_dropped", I, "**(setup or {})}", "}"),
    m("pending_sentence_dropped", I, "kept = \"\" if action == \"place\" else _OLDER_PENDING", "kept = \"\""),
    m("pending_sentence_always", I, "kept = \"\" if action == \"place\" else _OLDER_PENDING", "kept = _OLDER_PENDING"),
    m("bridge_pending_sentence_dropped", I, "said, to = _reason + _OLDER_PENDING,", "said, to = _reason,"),
    m("amend_recipients_not_passed", I, "user_id, paper_trade=paper_trade, recipients=recipients)",
      "user_id, paper_trade=paper_trade)"),
    m("amend_not_the_holder", I, "ticker, direction, \"amend\", recipients=recipients, user_id=user_id,",
      "ticker, direction, \"amend\", user_id=user_id,"),
    m("unsent_epic_says_nothing", I, "order[\"epic\"] = epic or order.get(\"epic\") or (", "order[\"epic\"] = epic or order.get(\"epic\"); (", T + ["test_p396_daily_cap.py", "test_p375_unread_holdings.py"]),
    m("let_run_ignored", I, "        _let_run = bool(let_run and LIVE_LET_WINNERS_RUN_ENABLED)   # as the placement path decides it\n        order = ",
      "        _let_run = bool(let_run)\n        order = "),
    m("open_error_unnamed", R, "            LAST_SIZE_ERROR[ticker] = f\"IG sizing raised {type(e).__name__}\"   # the email names a failure as one\n", ""),
    m("monitor_error_unnamed", R, "                                LAST_SIZE_ERROR[ticker] = f\"IG sizing raised {type(e).__name__}\"\n", ""),
    m("us_error_unnamed", U, "                                LAST_SIZE_ERROR[ticker] = f\"IG sizing raised {type(e).__name__}\"\n", ""),
    m("open_not_the_holder", R, "reason, signal_str, _profile_recipients(profile),", "reason, signal_str, None,"),
    m("monitor_not_the_holder", R, "_profile_recipients(profile), profile[\"user_id\"], None, stop_dist, limit_dist,",
      "None, profile[\"user_id\"], None, stop_dist, limit_dist,"),
    m("us_not_the_holder", U, "_profile_recipients(profile), profile[\"user_id\"],", "None, profile[\"user_id\"],"),
    m("open_epic_dropped", R, "profile[\"user_id\"], None, stop_dist, limit_dist, epic=epic)", "profile[\"user_id\"], None, stop_dist, limit_dist)"),
    m("monitor_epic_dropped", R, "limit_dist,\n                                    epic=epic_code)", "limit_dist)"),
    m("us_epic_dropped", U, "None, stop_dist, limit_dist, epic=epic)", "None, stop_dist, limit_dist)"),
    m("us_epic_undefined", U, "                            epic = None   # defined before the try so the size<=0 reason lookup is safe\n",
      "                            epic = \"X\"\n"),
    m("close_open_price_again", R, "        if not actual_close:\n            # trade_log", "        actual_close = actual_close or open_price\n        if not actual_close:\n            # trade_log"),
    m("close_recorded_anyway", R, "open_price, close_reason, user_id)\n            return\n", "open_price, close_reason, user_id)\n"),
    m("close_silent", R, "            _close_not_recorded(deal_id, ticker, direction, size, open_price, close_reason, user_id)\n            return", "            return"),
    m("close_not_the_holder", R, "_profile_recipients({\"user_id\": str(user_id or \"\")})", "None"),
    m("close_wrong_id", R, "_profile_recipients({\"user_id\": str(user_id or \"\")})", "_profile_recipients({\"user_id\": str(deal_id)})"),
    m("close_wrong_side", R, "actual_close = snap.get(\"bid\", 0) if direction == \"BUY\"", "actual_close = snap.get(\"offer\", 0) if direction == \"BUY\""),
    m("close_ticker_not_blocked", R, "        open_tickers.add(ticker)\n        # close_price is 0.0", "        # close_price is 0.0"),
]
