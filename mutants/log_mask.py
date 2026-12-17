"""Mutants for P-78, the public-log mask (log_mask.py, its db_pool install, the reconciler and ig_shim log lines).
Test specialist 2026-12-08. Run: ./.venv/Scripts/python.exe mutation_check.py mutants/log_mask.py
Each mutant lets something private into a public Actions log (or masks an ordinary line); a test must turn red."""
T = ["test_log_mask.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m('email_not_masked', 'log_mask.py', 'EMAIL.sub("<email>", text)', 'text'),
    m('deal_id_branch_dropped', 'log_mask.py', '\\bDIA[A-Z0-9]{9,}\\b|', ''),
    m('watch_branch_dropped', 'log_mask.py', '|\\bWATCH-[\\w.^=-]+', ''),
    m('before_state_dropped', 'log_mask.py', '    text = BEFORE_STATE.sub("<instrument>", text)\n', ''),
    m('trade_line_block_off', 'log_mask.py', 'if TRADE_LINE.search(text):', 'if False:'),
    m('trade_line_block_always_on', 'log_mask.py', 'if TRADE_LINE.search(text):', 'if True:'),
    m('at_start_dropped', 'log_mask.py', '        text = AT_START.sub(r"\\1<instrument>", text)\n', ''),
    m('before_side_dropped', 'log_mask.py', '        text = BEFORE_SIDE.sub("<instrument>", text)\n', ''),
    m('after_side_dropped', 'log_mask.py', '        text = AFTER_SIDE.sub(r"\\1<instrument>", text)\n', ''),
    m('numbers_dropped', 'log_mask.py', '        text = NUMBER.sub("#", text)\n', ''),
    m('stamp_lost', 'log_mask.py', 'return (stamp or "") + text', 'return text'),
    m('pound_trigger_dropped', 'log_mask.py', '|£", re.I)', '", re.I)'),
    m('deal_trigger_dropped', 'log_mask.py', 'r"<deal>|', 'r"'),
    m('trigger_dropped', 'log_mask.py', '|@ ?\\d|', '|'),
    # re-anchored 2026-12-17 (STALE since 8abbdb1 split the pattern over two lines)
    m('keyword_without_number_triggers', 'log_mask.py', 'pnl)\\b\\s*[=:]?\\s*-?\\d"', 'pnl)\\b"'),
    m('size_x_dropped_from_after_side', 'log_mask.py', '(?:\\d+(?:\\.\\d+)?\\s+x\\s+)?', ''),
    m('stop_limit_dropped_from_after_side', 'log_mask.py', '(?:(?:STOP|LIMIT)\\s+)?', ''),
    # re-anchored 2026-12-17 (STALE since 05d4821 moved the check into _in_actions)
    m('actions_check_inverted', 'log_mask.py', '.strip().lower() == "true"', '.strip().lower() == "false"'),
    m('pytest_exemption_dropped', 'log_mask.py', ' and "pytest" not in sys.modules', ''),
    m('install_no_op', 'log_mask.py', '        return mask(unmasked(self, record))', '        return unmasked(self, record)'),
    m('double_install_guard_dropped', 'log_mask.py', '        return\n    unmasked', '        pass\n    unmasked'),
    m('only_first_line_masked', 'log_mask.py', 'for line in text.split("\\n")', 'for line in [text]'),
    m('db_pool_installs_always', 'db_pool.py', 'log_mask.install_if_actions()', 'log_mask.install()'),
    m('db_pool_installs_never', 'db_pool.py', 'log_mask.install_if_actions()', 'pass'),
    m('plan_line_leaks_ticker', 'reconcile_fills.py', 'log.info("  plan: order %s -> %s", row["id"], status)', 'log.info("  plan: %s order %s -> %s", row["ticker"], row["id"], status)'),
    m('apply_line_leaks_ticker', 'reconcile_fills.py', 'log.info("  order %s -> %s", row["id"], status)', 'log.info("  %s (order %s) -> %s", row["ticker"], row["id"], status)'),
    m('mismatch_detail_logged', 'reconcile_fills.py', '        if kinds:', '        log.warning("  mismatch %s", plan["mismatches"])\n        if kinds:'),
]
