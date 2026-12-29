"""P-423 mutants: run_winners_precompute.py --dry-run writes nothing. Test specialist 2026-12-29.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p423_specialist.py"""
R, T = "run_winners_precompute.py", ["test_winners_precompute.py", "test_winners_precompute_dry_run_e2e.py"]
S, C = "scanner_snapshot_store.py", "schema_once.py"


def _m(id, file, find, replace):
    return {"id": id, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    _m("volscore_stored_in_dry_run", R, "        if dry_run:\n            log.info(\"  volscore",
       "        if False:\n            log.info(\"  volscore"),
    _m("volscore_never_stored", R, "        if dry_run:\n            log.info(\"  volscore",
       "        if True:\n            log.info(\"  volscore"),
    _m("volscore_reads_its_own_store", R, "use_store=False)\n        if dry_run", "use_store=True)\n        if dry_run"),
    _m("windows_stored_in_dry_run", R, "        if dry_run:\n            log.info(\"  %d-year",
       "        if False:\n            log.info(\"  %d-year"),
    _m("performance_stored_in_dry_run", R, "    if dry_run:\n        log.info(\"  performance",
       "    if False:\n        log.info(\"  performance"),
    _m("performance_not_told", R, "build_performance(dataset, dry_run=dry_run)", "build_performance(dataset)"),
    _m("switches_never_on", R, "with _writes_off() if dry_run else", "with contextlib.nullcontext() if dry_run else"),
    _m("switches_on_in_a_real_run", R, "with _writes_off() if dry_run else contextlib.nullcontext():",
       "with _writes_off():"),
    _m("switches_inverted", R, "with _writes_off() if dry_run else", "with _writes_off() if not dry_run else"),
    _m("schema_switch_not_set", R, "schema_once.READ_ONLY = scanner_snapshot_store.READ_ONLY = True",
       "scanner_snapshot_store.READ_ONLY = True"),
    _m("snapshot_switch_not_set", R, "schema_once.READ_ONLY = scanner_snapshot_store.READ_ONLY = True",
       "schema_once.READ_ONLY = True"),
    _m("not_restored", R, "        schema_once.READ_ONLY, scanner_snapshot_store.READ_ONLY = before", "        pass"),
    _m("not_restored_on_error", R, "    try:\n        yield\n    finally:\n        schema_once",
       "    if True:\n        yield\n    if True:\n        schema_once"),
    _m("schema_restored_to_true", R, "        schema_once.READ_ONLY, scanner_snapshot_store.READ_ONLY = before",
       "        schema_once.READ_ONLY, scanner_snapshot_store.READ_ONLY = True, before[1]"),
    _m("snapshot_restored_to_true", R, "        schema_once.READ_ONLY, scanner_snapshot_store.READ_ONLY = before",
       "        schema_once.READ_ONLY, scanner_snapshot_store.READ_ONLY = before[0], True"),
    _m("build_drops_dry_run", R, "return _build(years_list, dry_run)", "return _build(years_list, False)"),
    _m("main_drops_dry_run", R, "build(windows, dry_run=a.dry_run)", "build(windows)"),
    _m("summary_line_says_stored", R, '"built (dry run, nothing written)" if a.dry_run else "stored"', '"stored"'),
    _m("ensure_ignores_switch", C, "    if READ_ONLY:\n", "    if False:\n"),
    _m("ensure_default_on", C, "READ_ONLY = False ", "READ_ONLY = True "),
    _m("ensure_checks_after_table", C, "    if READ_ONLY:\n", "    applied(db)\n    if READ_ONLY:\n"),
    _m("write_atomic_ignores_switch", S, "    if READ_ONLY:\n", "    if False:\n"),
    _m("write_atomic_default_on", S, "READ_ONLY = False ", "READ_ONLY = True "),
    _m("write_atomic_makes_folder_first", S, "    if READ_ONLY:\n        return\n    path.parent.mkdir(parents=True, exist_ok=True)\n",
       "    path.parent.joinpath('x').mkdir(parents=True, exist_ok=True)\n    if READ_ONLY:\n        return\n    path.parent.mkdir(parents=True, exist_ok=True)\n"),
]
