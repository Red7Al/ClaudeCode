"""Test-specialist mutants, 2026-12-15: notify._email_alert after the G2 + P-86 merge (claim release, then
on_send_failure). Run from the tree under test: python mutation_check.py <this file>
Re-anchored 2026-12-18 on the P-160 notify.py: `sig` is now `entry`, the subject is masked in the log, and "already
emailed" leaves through withheld(). release_rereads named `sig` in its REPLACE, so on the new code it would have died
of a NameError, not of a test's assertion; it names `entry` now. cb_on_any_withheld is new (P-160's withheld())."""
T = ["test_email_claim_release.py", "test_email_alert_callback_specialist.py", "test_ig_login_allowance.py",
     "test_reconcile_history.py", "test_alerts_are_emailed.py", "test_system_alert_email.py",
     "test_market_gate_specialist.py"]

REL = ('        released = config_store.set_value(key, json.dumps({"sent": sent}), updated_by="notify")\n'
       '        if claimed and not released:\n'
       '            log.error(f"alert email was not sent and its claim could not be released -- it will NOT be tried again today: {log_mask.hide(subject)}")\n'
       '        else:\n'
       '            log.warning(f"alert email was not sent -- it will be tried again: {log_mask.hide(subject)}")\n')
CB = ('        if on_send_failure:\n'
      '            on_send_failure()\n')
DUP = '        return withheld("duplicate", "alert already emailed today, not repeated", log.info)'
WITHHELD_END = ('            level(f"{why}: {subject} (kind={kind} ref={ref})\\nalert body (not sent):\\n{log_mask.without_diagnostic(text)}")\n'
                '        return False\n')


def m(id_, find, replace):
    return {"id": id_, "file": "notify.py", "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("cb_before_release", REL + CB, CB + REL),
    m("cb_dropped", "    if not sent_ok:\n        _ALERTED_NO_DB.discard((key, entry))\n",
      "    if not sent_ok:\n        on_send_failure = None\n        _ALERTED_NO_DB.discard((key, entry))\n"),
    m("cb_only_when_released", CB, "        if on_send_failure and released:\n            on_send_failure()\n"),
    m("cb_also_on_success", "    return sent_ok\n\n\ndef alert_system_error",
      "    if sent_ok and on_send_failure:\n        on_send_failure()\n    return sent_ok\n\n\ndef alert_system_error"),
    m("cb_on_already_sent", DUP, "        if on_send_failure:\n            on_send_failure()\n" + DUP),
    # every withheld exit (no sender, live access refused, duplicate, capped): the callback is for a FAILED send only
    m("cb_on_any_withheld", WITHHELD_END,
      WITHHELD_END.replace("        return False\n",
                           "        if on_send_failure:\n            on_send_failure()\n        return False\n")),
    m("cb_twice", CB, CB + CB),
    m("release_dropped", REL,
      '        released = True\n        log.warning(f"alert email was not sent -- it will be tried again: {log_mask.hide(subject)}")\n'),
    m("discard_dropped", "        _ALERTED_NO_DB.discard((key, entry))\n", ""),
    m("release_rereads", 'json.dumps({"sent": sent}), updated_by="notify")\n        if claimed',
      'json.dumps({"sent": [s for s in (json.loads(config_store.get_value(key, "") or "{}").get("sent") or []) if s != entry]}), updated_by="notify")\n        if claimed'),
    m("returns_true_on_fail", "            on_send_failure()\n    return sent_ok", "            on_send_failure()\n    return True"),
]
