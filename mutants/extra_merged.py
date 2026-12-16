"""Test-specialist extra mutants, 2026-12-15: G2 (_email_alert claim release), alert_missed_trade occurrences>1,
and the fail-OPEN branches of the gate. Run from a worktree: python mutation_check.py <this file>"""
T = ["test_market_gate_fail_closed.py", "test_bridge_disabled_market.py", "test_market_gate_paths.py",
     "test_market_gate_specialist.py", "test_email_claim_release.py", "test_reconcile_history.py",
     "test_alerts_are_emailed.py", "test_system_alert_email.py", "test_risk_cap_qa.py", "test_bridge_accounting.py",
     "test_bridge_report_triggers_qa.py", "test_create_order.py", "test_epic_alert_gate_specialist.py",
     "test_epic_order_hold.py", "test_epic_why_surfaced.py", "test_identity_sweep.py", "test_ig_order_mutation_adds.py",
     "test_live_access.py", "test_slack_is_off.py", "test_through_stop_guard.py", "test_trading_limits.py",
     "test_working_order_no_epic.py", "test_working_order_unconfirmed.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # --- G2: the release of a claim after a failed send
    m("g2_no_release", "notify.py",
      "    if not sent_ok:\n        _ALERTED_NO_DB.discard((key, sig))",
      "    if False:\n        _ALERTED_NO_DB.discard((key, sig))"),
    m("g2_no_discard", "notify.py",
      "        _ALERTED_NO_DB.discard((key, sig))\n",
      "        pass\n"),
    m("g2_release_wipes", "notify.py",
      'released = config_store.set_value(key, json.dumps({"sent": sent}), updated_by="notify")',
      'released = config_store.set_value(key, json.dumps({"sent": []}), updated_by="notify")'),
    m("g2_release_keeps_claim", "notify.py",
      'released = config_store.set_value(key, json.dumps({"sent": sent}), updated_by="notify")',
      'released = config_store.set_value(key, json.dumps({"sent": sent + [sig]}), updated_by="notify")'),
    m("g2_stuck_log_ignores_claimed", "notify.py",
      "        if claimed and not released:",
      "        if not released:"),
    m("g2_stuck_log_never", "notify.py",
      "        if claimed and not released:",
      "        if False:"),
    m("g2_returns_true", "notify.py",
      "            log.warning(f\"alert email was not sent -- it will be tried again: {subject}\")\n        if on_send_failure:\n            on_send_failure()\n    return sent_ok",
      "            log.warning(f\"alert email was not sent -- it will be tried again: {subject}\")\n        if on_send_failure:\n            on_send_failure()\n    return True"),
    # --- alert_missed_trade occurrences > 1
    m("occ_drop_capped", "notify.py",
      'if occurrences > 1 and not (capped and (email or reason_class == "RISK_CAP")):',
      'if occurrences > 1 and not (email or reason_class == "RISK_CAP"):'),
    m("occ_never_dedupe", "notify.py",
      'if occurrences > 1 and not (capped and (email or reason_class == "RISK_CAP")):',
      'if False:'),
    m("occ_second_return_removed", "notify.py",
      "    if occurrences > 1:\n        log.info(f\"Missed trade {ticker} {direction} {reason_class} — occurrence #{occurrences} today, \"\n                 f\"no second alert (the capped email sends once, or retries a failed send)\")\n        return\n",
      ""),
    # --- fail-OPEN branches must stay open
    m("filters_fail_closed", "config_store.py",
      '        log.warning(f"trade filters read failed (allowing): {e}")\n    return True, ""',
      '        log.warning(f"trade filters read failed (allowing): {e}")\n        return False, "filters unreadable"\n    return True, ""'),
    m("nonstrict_raises", "config_store.py",
      '        log.warning(f"config read failed for {key} (default \'{default}\'): {e}")\n        return default\n\n',
      '        raise\n\n'),
    m("market_none_reads_list", "config_store.py",
      "    if market:\n        # Admin market kill-switch first",
      "    if True:\n        # Admin market kill-switch first"),
    m("refuse_mail_on_prefix_only_market", "ig_shim.py",
      'failed_closed = why.startswith("market gate failed closed")',
      'failed_closed = "market" in why'),
]
