"""Test-specialist mutants, 2026-12-29: P-371 (database size alert in Cron Watch).
Run from the worktree:  python mutation_check.py mutants/p371_specialist.py"""
T = ["test_db_size_alert.py", "test_db_size_specialist.py"]
CW = "run_cron_watch.py"


def m(id_, find, replace, file=CW):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("limit_binary", "DB_SIZE_LIMIT_BYTES = 500_000_000", "DB_SIZE_LIMIT_BYTES = 524_288_000", "config.py"),
    m("levels_drop_98", "DB_SIZE_LEVELS = (95, 98, 100)", "DB_SIZE_LEVELS = (95, 100)"),
    m("one_database_only", "    return [(str(name), int(size)) for name, size in rows]",
      "    return [(str(name), int(size)) for name, size in rows[:1]]"),
    m("no_rows_accepted", '        raise RuntimeError("pg_database returned no rows")', "        return []"),
    m("connection_left_open", "    try:\n        rows = db.run(\"select datname, pg_database_size(datname) from pg_database "
      "order by 2 desc, 1\") or []\n    finally:\n        db.close()",
      "    rows = db.run(\"select datname, pg_database_size(datname) from pg_database order by 2 desc, 1\") or []"),
    m("closed_only_on_success", "    finally:\n        db.close()\n    if not rows:",
      "    except ZeroDivisionError:\n        pass\n    db.close()\n    if not rows:"),
    m("read_every_hour", 'if read_today and not last.get("unsent") and not dry_run:', "if False:"),
    m("unsent_waits_a_day", 'if read_today and not last.get("unsent") and not dry_run:', "if read_today and not dry_run:"),
    m("dry_run_skips_reading", 'and not last.get("unsent") and not dry_run:', 'and not last.get("unsent"):'),
    m("failed_read_is_green", '                    f"Cause: {cause}", reserved=True)\n        return 1',
      '                    f"Cause: {cause}", reserved=True)\n        return 0'),
    m("failed_read_no_cause_in_email", 'f"Cause: {cause}", reserved=True)', '"", reserved=True)'),
    m("failed_read_no_cause_in_log", 'log.error("database size could not be read: %s", cause)',
      'log.error("database size could not be read")'),
    m("failed_read_dry_run_emails", '        if not dry_run:\n            _notify("⚠ Database size could not be checked",\n'
      '                    "The size', '        if True:\n            _notify("⚠ Database size could not be checked",\n'
      '                    "The size'),
    m("rearm_edge", "if total * 100 > limit * (level - 1)}", "if total * 100 >= limit * (level - 1)}"),
    m("rearm_two_points", "limit * (level - 1)}", "limit * (level - 2)}"),
    m("never_rearmed", "if total * 100 > limit * (level - 1)}", "if True}"),
    m("due_edge", "if total * 100 >= limit * level} - kept", "if total * 100 > limit * level} - kept"),
    m("told_ignored", "limit * level} - kept", "limit * level}"),
    m("lowest_level_named", 'has reached {max(due)}%', 'has reached {min(due)}%'),
    m("alert_not_reserved", "of its limit\", text, reserved=True)", "of its limit\", text)"),
    m("dry_run_unreadable_green", "        return 0 if readable else 1", "        return 0"),
    m("dry_run_goes_on", "        return 0 if readable else 1", "        pass"),
    m("unreadable_overwrites", "    if not readable:        #", "    if False:        #"),
    m("unreadable_due_unsent_green", "            return 0 if went else 1", "            return 0"),
    m("unreadable_nothing_due_silent", "        if due:\n            return 0", "        if True:\n            return 0"),
    m("told_though_unsent", "sorted(kept | due if went else kept)", "sorted(kept | due)"),
    m("told_not_added", "sorted(kept | due if went else kept)", "sorted(kept)"),
    m("unsent_lost", '"unsent": bool(due) and not went}', '"unsent": False}'),
    m("unsent_sticks", '"unsent": bool(due) and not went}', '"unsent": not went}'),
    m("earlier_record_dropped", 'record = {**last, "total"', 'record = {"total"'),
    m("emailed_total_every_reading", "    if went:\n        record.update(emailed", "    if True:\n        record.update(emailed"),
    m("unsaved_record_silent", "    if not web_store.record_check(DB_SIZE_CHECK, record):",
      "    if web_store.record_check(DB_SIZE_CHECK, record) is None:"),
    m("unsent_run_green", "    return 1 if due and not went else 0", "    return 0"),
    m("over_as_left", "if left >= 0 else", "if True else"),
    m("mib_reading_wrong", "limit // 1_000_000 * 1_048_576", "limit // 1_000_000 * 1_024_000"),
    m("change_sign", "{total - int(last['emailed_total']):+,}", "{int(last['emailed_total']) - total:+,}"),
    m("main_never_calls", "        size = check_db_size(dry_run=a.dry_run)", "        size = 0"),
    m("main_drops_dry_run", "        size = check_db_size(dry_run=a.dry_run)", "        size = check_db_size()"),
    m("main_ignores_size", "return 1 if failing or reconciler or size else 0", "return 1 if failing or reconciler else 0"),
    m("main_crash_green", "        size = 1\n", "        size = 0\n"),
    m("main_crash_dry_run_emails", '        if not a.dry_run:\n            _notify("⚠ Database size', '        if True:\n            _notify("⚠ Database size'),
    m("record_unstamped", '{**result, "at": at}', "{**result}", "web_store.py"),
    m("record_always_true", 'return save_json_store(CHECK_KEY.format(name), {**result, "at": at})',
      'save_json_store(CHECK_KEY.format(name), {**result, "at": at}); return True', "web_store.py"),
]
