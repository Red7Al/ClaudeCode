"""Test-specialist mutants, 2026-12-28: P-396 (the daily trade cap before every new IG order).
Run from the worktree:  python mutation_check.py mutants/p396_specialist.py"""
T = ["test_p396_specialist.py", "test_p396_daily_cap.py"]
IG, NO = "ig_shim.py", "notify.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


_MARKET = "    _why = _daily_cap_refusal(ticker, user_id)\n"
_WORK = "    if not flip_within_cap:\n        why = _daily_cap_refusal(ticker, user_id)\n"
_PROM = "sending it is a new order. Refused, it stays WATCHING.\n    why = _daily_cap_refusal(ticker, user_id)\n"
_FLIP = 'why = _daily_cap_refusal(ticker, user_id, replacing=existing["deal_id"])'
_MIN = "return min(int(saved) or MAX_TRADES_PER_INSTRUMENT_PER_DAY, MAX_TRADES_PER_INSTRUMENT_PER_DAY)"
_BAD = "if isinstance(saved, bool) or not isinstance(saved, (int, float)) or saved < 0 or not float(saved).is_integer():"
_WO = "((status = 'FILLED' and filled_at >= :since) or (status = 'PENDING' and placed_at >= :since))"
_POS = "as k from positions\n                     where ticker = :t and cast(user_id as text) = any(:ids)\n                       and not coalesce(paper_trade, false) and opened_at >= :since"
_LOG = _POS.replace("as k from positions", "from trade_log")
_UNREAD = 'return f"daily trade cap could not be checked: {cause} -- nothing sent to IG"'

MUTANTS = [
    m("market_not_checked", IG, _MARKET, "    _why = None\n"),
    m("working_not_checked", IG, _WORK, "    if not flip_within_cap:\n        why = None\n"),
    m("promotion_not_checked", IG, _PROM, _PROM.replace("_daily_cap_refusal(ticker, user_id)", "None")),
    m("flip_not_checked", IG, _FLIP, "why = None"),
    m("flip_counts_the_old_order", IG, _FLIP, "why = _daily_cap_refusal(ticker, user_id)"),
    m("failed_delete_ignored", IG, "flip_within_cap = delete_working_order(", "flip_within_cap = True; delete_working_order("),
    m("flip_asked_twice_on_success", IG, "flip_within_cap = delete_working_order(", "delete_working_order("),
    m("promotion_keeps_old_day", IG, "updated_at = now(), placed_at = now()", "updated_at = now()"),
    m("off_by_one", IG, "    if n >= cap:\n", "    if n > cap:\n"),
    m("ceiling_dropped", IG, _MIN, "return int(saved) or MAX_TRADES_PER_INSTRUMENT_PER_DAY"),
    m("zero_is_zero", IG, _MIN, "return min(int(saved), MAX_TRADES_PER_INSTRUMENT_PER_DAY)"),
    m("saved_ignored", IG, _MIN, "return MAX_TRADES_PER_INSTRUMENT_PER_DAY"),
    m("bool_is_a_cap", IG, _BAD, _BAD.replace("isinstance(saved, bool) or ", "")),
    m("negative_is_a_cap", IG, _BAD, _BAD.replace("saved < 0 or ", "")),
    m("fraction_is_a_cap", IG, _BAD, _BAD.replace(" or not float(saved).is_integer()", "")),
    m("settings_outage_is_unset", IG, "if not available or not isinstance(users, dict):", "if not available:\n        users = {}\n    if False:"),
    m("no_users_document_is_unset", IG, "if not available or not isinstance(users, dict):", "users = users if users is not None else {}\n    if not available:"),
    m("unread_fails_open", IG, _UNREAD, "return None"),
    m("unread_cause_dropped", IG, _UNREAD, 'return "daily trade cap could not be checked -- nothing sent to IG"'),
    m("own_id_only", IG, "        n = _trades_today(ticker, ids, replacing)", "        n = _trades_today(ticker, [user_id], replacing)"),
    m("lax_bindings", IG, "        ids = _account_scope.identities_for_order(user_id)\n        what = \"the saved",
      "        ids = _account_scope.identities(user_id)\n        what = \"the saved"),
    m("partial_closes_counted", IG, "select count(distinct d.k) from (", "select count(d.k) from ("),
    m("working_order_own_id_first", IG, "coalesce(fill_deal_id, deal_id, 'w:'", "coalesce(deal_id, fill_deal_id, 'w:'"),
    m("no_id_position_dropped", IG, "coalesce(deal_id, 'p:' || cast(id as text)) as k", "deal_id as k"),
    m("no_id_trade_dropped", IG, "coalesce(deal_id, 't:' || cast(id as text))", "deal_id"),
    m("no_id_kinds_merged", IG, "'p:' ||", "'t:' ||"),
    m("positions_any_day", IG, _POS, _POS.replace(" and opened_at >= :since", "")),
    m("positions_paper", IG, _POS, _POS.replace("not coalesce(paper_trade, false) and ", "")),
    m("positions_any_account", IG, _POS, _POS.replace(" and cast(user_id as text) = any(:ids)", "")),
    m("trades_any_day", IG, _LOG, _LOG.replace(" and opened_at >= :since", "")),
    m("trades_paper", IG, _LOG, _LOG.replace("not coalesce(paper_trade, false) and ", "")),
    m("trades_any_ticker", IG, _LOG, _LOG.replace("ticker = :t and ", "")),
    m("orders_filled_any_day", IG, _WO, _WO.replace("status = 'FILLED' and filled_at >= :since", "status = 'FILLED'")),
    m("orders_filled_by_placed_day", IG, _WO, _WO.replace("filled_at", "placed_at")),
    m("orders_pending_any_day", IG, _WO, _WO.replace("status = 'PENDING' and placed_at >= :since", "status = 'PENDING'")),
    m("orders_pending_ignored", IG, _WO, "(status = 'FILLED' and filled_at >= :since)"),
    m("orders_watching_counted", IG, _WO, _WO.replace("status = 'PENDING'", "status in ('PENDING','WATCHING')")),
    m("orders_paper", IG, "where ticker = :t and user_id = any(:ids) and not coalesce(paper_trade, false)\n                       and ((status",
      "where ticker = :t and user_id = any(:ids)\n                       and ((status"),
    m("day_not_midnight", IG, "since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)",
      "since = datetime.now(timezone.utc) - timedelta(days=2)"),
    m("refusal_not_emailed", IG, "or NO_MARKET_NEEDLE in why or daily_cap) and email:", "or NO_MARKET_NEEDLE in why) and email:"),
    m("cap_in_public_log", IG, '("" if in_actions() else f" -- {why}")', 'f" -- {why}"'),
    m("paper_flip_capped", IG, "            if not paper_trade:\n                why = _daily_cap", "            if True:\n                why = _daily_cap"),
    m("flip_not_said", IG, "why += f\"; the pending {existing['direction']} order was left in place, not replaced\"", "pass"),
    m("class_unread_is_reached", NO, '("TRADE_CAP_UNREAD", "daily trade cap could not be checked",', '("TRADE_CAP", "daily trade cap could not be checked",'),
    m("reached_class_dropped", NO, '"max trades per instrument / day reached",', '"never matches this",'),
    m("reached_heading_dropped", NO, '    "TRADE_CAP": "ORDER DETAILS (not ordered on purpose -- placing it yourself would go beyond your daily cap)",\n', ""),
    m("unread_heading_dropped", NO, '    "TRADE_CAP_UNREAD": "ORDER DETAILS (place it ONLY after checking IG does not already hold it)",\n', ""),
    m("no_record_is_5", IG, '        raise _BadCapSetting("no stored settings record for this account")', "        return MAX_TRADES_PER_INSTRUMENT_PER_DAY"),
    m("damaged_record_is_5", IG, "if isinstance(users.get(name), dict)]", "if name in users]"),
    m("empty_record_refused", IG, "if isinstance(users.get(name), dict)]", "if users.get(name)]"),
    m("queued_note_dropped", IG, " || 'queued ' || coalesce(cast(placed_at as text), 'unknown')", ""),
    m("old_note_lost", IG, "notes = coalesce(notes || ' | ', '') || 'queued '", "notes = 'queued '"),
    m("queued_unknown_nulls_notes", IG, "coalesce(cast(placed_at as text), 'unknown')", "cast(placed_at as text)"),
    m("value_in_log", IG, "detail = e.log_safe if isinstance(e, _BadCapSetting)", "detail = str(e) if isinstance(e, _BadCapSetting)"),
    m("damaged_block_is_5", IG, "            if not isinstance(block, dict):\n                raise _BadCapSetting",
      "            block = block or {}\n            if not isinstance(block, dict):\n                raise _BadCapSetting"),
]
