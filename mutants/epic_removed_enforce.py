"""Mutants for the enforced removed-row block (ig_shim Step 1c, owner 2026-12-01 "B - enforce the block") and the
8-name FTSE 250 removal (owner 2026-12-01 "A - yes"). Test specialist 2026-12-01.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/epic_removed_enforce.py"""
G = ["test_epic_removed_guard.py", "test_ig_listing_evidence.py", "test_identity_sweep.py"]
U = ["test_universe_markets.py", "test_scan_progress.py", "test_ftse250_removals_specialist.py"]


def m(id_, file, find, replace, tests):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("enforce_off", "ig_shim.py", "\nEPIC_REMOVED_ENFORCE = True\n", "\nEPIC_REMOVED_ENFORCE = False\n", G),
    m("evidence_not_exempt", "ig_shim.py", "_blocked = _removed_epic_refusal(ticker) if store else None",
      "_blocked = _removed_epic_refusal(ticker)", G),
    m("exempt_inverted", "ig_shim.py", "_blocked = _removed_epic_refusal(ticker) if store else None",
      "_blocked = _removed_epic_refusal(ticker) if not store else None", G),
    m("ordering_lookup_exempt", "ig_shim.py", "_blocked = _removed_epic_refusal(ticker) if store else None",
      "_blocked = None", G),
    m("read_error_fails_open", "ig_shim.py",
      'return f"{_REMOVED_UNREADABLE} ({kind}; the log has the full error)"', "return None", G),
    m("read_error_no_traceback", "ig_shim.py", 'so IG was not searched",\n                  exc_info=True)',
      'so IG was not searched")', G),
    m("read_error_leaks_text", "ig_shim.py", "could not be read ({kind}), so IG was not searched",
      "could not be read ({e}), so IG was not searched", G),
    m("refusal_not_alerted", "ig_shim.py", '        _epic_alert(ticker, f"{ticker}: {_blocked}")\n', "", G),
    m("aml_kept", "run_hvf_report.py", '"ASHM.L", "AIE.L", "ATYM.L"', '"ASHM.L", "AIE.L", "AML.L", "ATYM.L"', U),
    m("wrong_name_removed", "run_hvf_report.py", '"ASHM.L", "AIE.L", "ATYM.L"', '"ASHM.L", "AIE.L", "AML.L"', U),
]

# Security finding 2026-12-01: no working order is amended, replaced or deleted without an epic.
W = G + ["test_working_order_no_epic.py", "test_epic_why_surfaced.py", "test_epic_order_hold.py", "test_create_order.py",
         "test_ig_order_mutation_adds.py", "test_working_order_unconfirmed.py", "test_trailing_stop.py",
         "test_through_stop_guard.py", "test_risk_cap_qa.py", "test_reconcile_fills.py"]
MUTANTS += [
    m("existing_order_check_off", "ig_shim.py", "        epic = get_epic(ticker)\n        if not epic:\n            log.error(f\"{ticker}: pending order",
      "        epic = get_epic(ticker)\n        if False:\n            log.error(f\"{ticker}: pending order", W),
    m("existing_order_check_no_return", "ig_shim.py",
      "_refuse_working_order_no_epic(ticker, direction, \"amend or replace\", signal_summary)\n            return None\n",
      "_refuse_working_order_no_epic(ticker, direction, \"amend or replace\", signal_summary)\n", W),
    m("update_check_off", "ig_shim.py",
      "        if not epic:\n            _refuse_working_order_no_epic(ticker, direction, \"amend\")\n            return None\n", "", W),
    m("update_check_no_return", "ig_shim.py",
      "_refuse_working_order_no_epic(ticker, direction, \"amend\")\n            return None\n",
      "_refuse_working_order_no_epic(ticker, direction, \"amend\")\n", W),
    m("refusal_no_email", "ig_shim.py", "        alert_missed_trade(ticker, direction,\n                           (\"[working order] \"",
      "        (lambda *a: None)(ticker, direction,\n                           (\"[working order] \"", W),
    m("refusal_drops_cause", "ig_shim.py", "    _why = epic_missing_why(ticker)\n    log.error(f\"Cannot {action}",
      "    _why = \"\"\n    log.error(f\"Cannot {action}", W),
    m("place_path_no_email", "ig_shim.py",
      "        _refuse_working_order_no_epic(ticker, direction, \"place\", signal_summary)\n        return None",
      "        return None", W),
]
