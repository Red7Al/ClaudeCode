"""Test-specialist mutants, 2026-12-15: notify._email_alert after the G2 + P-86 merge (claim release, then
on_send_failure). Run from the tree under test: python mutation_check.py <this file>"""
T = ["test_email_claim_release.py", "test_email_alert_callback_specialist.py", "test_ig_login_allowance.py",
     "test_reconcile_history.py", "test_alerts_are_emailed.py", "test_system_alert_email.py",
     "test_market_gate_specialist.py"]

REL = ('        released = config_store.set_value(key, json.dumps({"sent": sent}), updated_by="notify")\n'
       '        if claimed and not released:\n'
       '            log.error(f"alert email was not sent and its claim could not be released -- it will NOT be tried again today: {subject}")\n'
       '        else:\n'
       '            log.warning(f"alert email was not sent -- it will be tried again: {subject}")\n')
CB = ('        if on_send_failure:\n'
      '            on_send_failure()\n')


def m(id_, find, replace):
    return {"id": id_, "file": "notify.py", "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("cb_before_release", REL + CB, CB + REL),
    m("cb_dropped", "    if not sent_ok:\n        _ALERTED_NO_DB.discard((key, sig))\n",
      "    if not sent_ok:\n        on_send_failure = None\n        _ALERTED_NO_DB.discard((key, sig))\n"),
    m("cb_only_when_released", CB, "        if on_send_failure and released:\n            on_send_failure()\n"),
    m("cb_also_on_success", "    return sent_ok\n\n\ndef alert_system_error",
      "    if sent_ok and on_send_failure:\n        on_send_failure()\n    return sent_ok\n\n\ndef alert_system_error"),
    m("cb_on_already_sent", '        log.info(f"alert already emailed today, not repeated: {subject}")\n        return False',
      '        log.info(f"alert already emailed today, not repeated: {subject}")\n        if on_send_failure:\n            on_send_failure()\n        return False'),
    m("cb_twice", CB, CB + CB),
    m("release_dropped", REL, '        released = True\n        log.warning(f"alert email was not sent -- it will be tried again: {subject}")\n'),
    m("discard_dropped", "        _ALERTED_NO_DB.discard((key, sig))\n", ""),
    m("release_rereads", 'json.dumps({"sent": sent}), updated_by="notify")\n        if claimed',
      'json.dumps({"sent": [s for s in (json.loads(config_store.get_value(key, "") or "{}").get("sent") or []) if s != sig]}), updated_by="notify")\n        if claimed'),
    m("returns_true_on_fail", "            on_send_failure()\n    return sent_ok", "            on_send_failure()\n    return True"),
]
