"""Test-specialist mutants, 2026-12-28: P-375 (place_working_order refuses when our positions or working_orders rows
cannot be read). Run from the worktree:  python mutation_check.py mutants/p375_specialist.py"""
T = ["test_p375_unread_holdings.py", "test_p375_specialist.py", "test_p368_identities_specialist.py",
     "test_p368_specialist.py", "test_p368_refusal_email_specialist.py"]
IG, NO = "ig_shim.py", "notify.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


_P = '        return _refuse_unchecked("our record of open positions", e)'
_W = '        return _refuse_unchecked("our record of pending orders", e)'
_B = '        return _refuse_unchecked("the login/profile bindings", e)'
_U = '    ("HOLDINGS_UNREAD", "cannot be checked whether this account already holds", _UNCHECKED_ACTION),\n'
_BU = '    ("BINDINGS_UNREAD", "login/profile bindings could not be read", _UNCHECKED_ACTION),\n'

MUTANTS = [
    m("positions_fail_open", IG, _P, "        held = None"),
    m("pending_fail_open", IG, _W, "        existing = None"),
    m("bindings_fail_open", IG, _B, "        ids = [user_id]"),
    m("positions_alert_but_go_on", IG, _P, '        _refuse_unchecked("our record of open positions", e); held = None'),
    m("pending_alert_but_go_on", IG, _W, '        _refuse_unchecked("our record of pending orders", e); existing = None'),
    m("positions_silent_refusal", IG, _P, "        return None"),
    m("pending_silent_refusal", IG, _W, "        return None"),
    m("positions_named_as_pending", IG, _P, _P.replace("open positions", "pending orders")),
    m("pending_named_as_positions", IG, _W, _W.replace("pending orders", "open positions")),
    m("held_ignored", IG, "    if held:\n", "    if False:\n"),
    m("no_deal_id_read_as_none_held", IG, 'return rows[0][0] or "no deal id recorded"', "return rows[0][0]"),
    m("first_identity_only", IG, "        for uid in user_ids:\n            # cast:", "        for uid in user_ids[:1]:\n            # cast:"),
    m("positions_conn_leaked", IG, "                return rows[0][0] or \"no deal id recorded\"\n        return None\n    finally:\n        db.close()",
      "                return rows[0][0] or \"no deal id recorded\"\n        return None\n    finally:\n        pass"),
    m("pending_conn_leaked", IG, "            t=ticker, ids=user_ids\n        )\n    finally:\n        db.close()",
      "            t=ticker, ids=user_ids\n        )\n    finally:\n        pass"),
    m("watching_not_a_duplicate", IG, "status in ('PENDING','WATCHING')\n               order  by placed_at",
      "status in ('PENDING')\n               order  by placed_at"),
    m("reason_not_kept", IG, '        LAST_ORDER_SKIP[ticker] = f"{why} -- nothing sent to IG"\n', ""),
    m("cause_type_dropped", IG, 'why = (f"{what} could not be read ({type(e).__name__}), so', 'why = (f"{what} could not be read, so'),
    m("log_leaks_ticker", IG, 'log.error(f"{hide(ticker)}: order refused, {what}', 'log.error(f"{ticker}: order refused, {what}'),
    m("log_leaks_ticker_in_error", IG, 'f"({type(e).__name__}): {hide_in(e, ticker)}")\n        to, summary',
      'f"({type(e).__name__}): {e}")\n        to, summary'),
    m("details_to_owner_when_no_holder", IG, 'to, summary, order = list(EMAIL_RECIPIENTS), "", None', "to = list(EMAIL_RECIPIENTS)"),
    m("no_holder_nobody_told", IG, "            if not to:   # no known holder", "            if False:   # no known holder"),
    m("holder_replaced", IG, 'why}", summary, recipients=to,', 'why}", summary, recipients=None,'),
    m("manual_order_emailed", IG, 'recipients=to,\n                               email=(session_name != "WEB_MANUAL")',
      "recipients=to,\n                               email=True"),
    m("bridge_not_emailed", IG, 'recipients=to,\n                               email=(session_name != "WEB_MANUAL")',
      "recipients=to,\n                               email=False"),
    m("alert_failure_silent", IG, 'log.error(f"{hide(ticker)}: the refused-order alert FAILED ({type(e).__name__}) -- nothing was emailed")', "pass"),
    m("class_dropped", NO, _U, ""),
    m("class_last", NO, _BU + _U, _U + _BU),
    m("heading_dropped", NO, '    "HOLDINGS_UNREAD": "ORDER DETAILS (place it ONLY after checking IG does not already hold it)",\n', ""),
    m("action_says_place_it", NO, "Check IG working orders and \"\n    \"positions for this instrument first; place it by hand from the details below only if it is not there.",
      "Place it \"\n    \"by hand from the details below."),
]
