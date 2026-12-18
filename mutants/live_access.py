"""Mutants for the P-24 safeguard 1 live-access gate (db_pool.live_access and its call sites). Test specialist 2026-12-05.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/live_access.py
Each mutant opens one hole in the gate (or changes what an order PUT sends); a test must turn red.
Re-anchored 2026-12-18 on the P-160 trade_email.py/notify.py (each refused exit now records the email first); the
two *_record_only mutants are new: the refusal is recorded but the send goes ahead."""
T = ["test_live_access.py", "test_order_put_transport.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


_GATE_LINE = '    live_access("database read", write=False)     # a refusal is not an outage: it must not start the back-off below\n'
_TRY = "    try:\n"
_GATE_THEN_TRY = (_GATE_LINE + "    web_tier = not _is_batch_job()\n"
                  "    if web_tier and time.monotonic() < _down_until:\n"
                  "        raise DatabaseUnavailable(f\"Supabase unreachable; not retrying for \"\n"
                  "                                  f\"{_down_until - time.monotonic():.0f}s more\")\n"
                  + _TRY)

MUTANTS = [
    # db_pool
    m("connect_gate_deleted", "db_pool.py", '    live_access("database read", write=False)     # a refusal', "    pass  # "),
    m("connect_gate_moved_into_try", "db_pool.py", _GATE_THEN_TRY,
      _GATE_THEN_TRY.replace(_GATE_LINE, "").replace(_TRY, _TRY + "    " + _GATE_LINE)),
    m("read_mode_allows_writes", "db_pool.py", 'if mode == "1" or (mode == "read" and not write):',
      'if mode == "1" or mode == "read":'),
    m("any_value_allows_reads", "db_pool.py", 'if mode == "1" or (mode == "read" and not write):',
      'if mode == "1" or (mode and not write):'),
    m("bad_value_not_named", "db_pool.py", "    if mode:\n        raise", "    if False:\n        raise"),
    m("web_tier_any_value", "db_pool.py", 'os.environ.get("HVF_WEB_TIER") == "1":\n        return',
      'os.environ.get("HVF_WEB_TIER"):\n        return'),
    m("session_not_read_only", "db_pool.py", '        live_access("database write")\n        return conn',
      "        return conn"),
    # ig_shim
    m("login_needs_write", "ig_shim.py", '_db_pool.live_access("IG login", write=False)', '_db_pool.live_access("IG login")'),
    m("post_gate_deleted", "ig_shim.py",
      '        _db_pool.live_access("IG order write")\n        self.ensure_authenticated()\n        resp = requests.post(',
      "        self.ensure_authenticated()\n        resp = requests.post("),
    m("delete_gate_deleted", "ig_shim.py",
      '        _db_pool.live_access("IG order write")\n        self.ensure_authenticated()\n        h = self._headers(version)',
      "        self.ensure_authenticated()\n        h = self._headers(version)"),
    m("put_gate_deleted", "ig_shim.py",
      '        _db_pool.live_access("IG order write")\n        self.ensure_authenticated()\n        return requests.put(',
      "        self.ensure_authenticated()\n        return requests.put("),
    m("put_gate_is_read", "ig_shim.py",
      '        _db_pool.live_access("IG order write")\n        self.ensure_authenticated()\n        return requests.put(',
      '        _db_pool.live_access("IG order write", write=False)\n        self.ensure_authenticated()\n        return requests.put('),
    m("put_no_login", "ig_shim.py", "        self.ensure_authenticated()\n        return requests.put(", "        return requests.put("),
    m("put_ignores_version", "ig_shim.py", "headers=self._headers(version), json=body, timeout=15)",
      'headers=self._headers("1"), json=body, timeout=15)'),
    m("update_stop_v1", "ig_shim.py", 'resp = session.put(f"/positions/otc/{deal_id}", body, version="2")   # authenticates',
      'resp = session.put(f"/positions/otc/{deal_id}", body)   # authenticates'),
    m("trailing_wrong_path", "ig_shim.py",
      '        resp = session.put(f"/positions/otc/{deal_id}", body, version="2")\n        resp.raise_for_status()\n        log.info(f"Trailing',
      '        resp = session.put(f"/workingorders/otc/{deal_id}", body, version="2")\n        resp.raise_for_status()\n        log.info(f"Trailing'),
    m("amend_v1", "ig_shim.py", 'resp = session.put(f"/workingorders/otc/{deal_id}", body, version="2")',
      'resp = session.put(f"/workingorders/otc/{deal_id}", body)'),
    m("amend_status_unchecked", "ig_shim.py",
      '        resp = session.put(f"/workingorders/otc/{deal_id}", body, version="2")\n        resp.raise_for_status()\n',
      '        resp = session.put(f"/workingorders/otc/{deal_id}", body, version="2")\n'),
    # Storage, secrets, alert email
    m("storage_gate_deleted", "scanner_snapshot_store.py",
      '    db_pool.live_access(f"Supabase Storage {method}", write=method.upper() != "GET")\n', ""),
    m("storage_all_reads", "scanner_snapshot_store.py", 'write=method.upper() != "GET")', "write=False)"),
    m("storage_case_sensitive", "scanner_snapshot_store.py", 'write=method.upper() != "GET")', 'write=method != "GET")'),
    m("secrets_switch_copied", "app_secrets.py", "            if is_process_switch(k):", "            if False:"),
    m("email_gate_deleted", "trade_email.py", '        db_pool.live_access("email", write=True)', "        pass  # "),
    m("email_gate_is_read", "trade_email.py", 'db_pool.live_access("email", write=True)', 'db_pool.live_access("email", write=False)'),
    m("email_allowed_lets_the_refusal_escape", "trade_email.py", "    except db_pool.LiveAccessRefused as refused:\n        import log_mask\n        log.warning(f\"email not sent", "    except ZeroDivisionError as refused:\n        import log_mask\n        log.warning(f\"email not sent"),
    m("simple_email_ungated", "trade_email.py",
      "        if not email_allowed(subject):\n            return done(\"refused\", \"db_pool.live_access refused email\")\n", ""),
    m("simple_email_refusal_record_only", "trade_email.py",
      "            return done(\"refused\", \"db_pool.live_access refused email\")\n",
      "            done(\"refused\", \"db_pool.live_access refused email\")\n"),
    m("trade_email_ungated", "trade_email.py",
      "        if not email_allowed(subject):      # first thing after the subject exists: no charts are built for a refused send\n            record_email(\"trade\", subject, rcpts, \"refused\", \"db_pool.live_access refused email\")\n            return False\n", ""),
    m("alert_email_ungated", "notify.py", "    if not trade_email.email_allowed(subject):      # before the count is read: that read is a database connection\n        return withheld(\"refused\", \"alert not emailed -- live access refused\")\n", ""),
    m("alert_refusal_record_only", "notify.py", "        return withheld(\"refused\", \"alert not emailed -- live access refused\")\n",
      "        withheld(\"refused\", \"alert not emailed -- live access refused\")\n"),
    m("gmail_pwd_change_ungated", "hvf_web/web_users.py",
      "        if not trade_email.email_allowed(subject):      # P-24: the same gate as every other email\n            return\n", ""),
    m("gmail_reset_code_ungated", "hvf_web/web_users.py",
      "        if not trade_email.email_allowed(subject):      # P-24: the same gate as every other email\n            return False\n", ""),
    # .env may not set a process-mode switch
    m("dotenv_check_deleted", "db_pool.py", "    if in_dotenv:\n", "    if False:\n"),
    m("dotenv_check_after_allow", "db_pool.py", "if is_process_switch(k)]\n",
      "if is_process_switch(k) and not _is_batch_job() and os.environ.get('HVF_WEB_TIER') != '1' and os.environ.get('HVF_LIVE') != '1']\n"),
    m("dotenv_only_hvf_live", "db_pool.py", "if is_process_switch(k)]\n", "if k == 'HVF_LIVE']\n"),
    # re-review 2026-12-05: any letter case, whole names, an unreadable .env refused naming why
    m("switch_check_case_sensitive", "app_secrets.py", "return name.strip().upper() in NEVER_FROM_STORE", "return name in NEVER_FROM_STORE"),
    m("switch_check_no_strip", "app_secrets.py", "return name.strip().upper() in NEVER_FROM_STORE", "return name.upper() in NEVER_FROM_STORE"),
    m("unreadable_dotenv_escapes", "db_pool.py", "    except (OSError, UnicodeDecodeError) as e:\n        raise LiveAccessRefused(",
      "    except ZeroDivisionError as e:\n        raise LiveAccessRefused("),
    m("unreadable_dotenv_cause_dropped", "db_pool.py", "({type(e).__name__}: {e}), so it cannot be", "(unknown), so it cannot be"),
    m("unreadable_dotenv_cause_unchained", "db_pool.py", '"shown to set no process-mode switch; fix or remove the file.") from e', '"shown to set no process-mode switch; fix or remove the file.") from None'),
    # test-specialist re-review mutants (scratchpad mutants_ts.py): the gate reads db_pool's own .env, and sits before the count read
    m("ts_dotenv_usecwd", "db_pool.py", "path = dotenv.find_dotenv()", "path = dotenv.find_dotenv(usecwd=True)"),
    m("ts_alert_gate_after_count", "notify.py",
      "    if not trade_email.email_allowed(subject):      # before the count is read: that read is a database connection\n        return withheld(\"refused\", \"alert not emailed -- live access refused\")\n    import hashlib\n    import json\n    import config_store\n",
      "    import hashlib\n    import json\n    import config_store\n    _x = config_store.get_value('k', '')\n    if not trade_email.email_allowed(subject):      # before the count is read: that read is a database connection\n        return withheld(\"refused\", \"alert not emailed -- live access refused\")\n"),
]
