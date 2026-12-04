"""Mutants for migrate_markets_on.py (P-21 step 1, owner 2026-12-02). Test specialist 2026-12-04.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/markets_on_migration.py
Known equivalent (not listed, cannot be killed by any input): the `after != before or set(on) & set(off)` guard in plan()
-- on is built as `before`, so after == before and on & off == {} always; deleting `json.loads(json.dumps(users))` in
migrate() -- `users` is not used again after the write; `is not True` -> `is False` and `in (None, 0)` -> `== 0` in
read_state() -- read_state() calls web_store.read_json_store_versioned directly (not web_users._load), which returns
available as True or False and an int revision whenever it returns True (read 2026-12-04)."""
T = ["test_migrate_markets_on.py"]
F = "migrate_markets_on.py"


def m(id_, find, replace):
    return {"id": id_, "file": F, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("is_user_any_dict", 'return isinstance(entry, dict) and "pwd_hash" in entry', "return isinstance(entry, dict)"),
    m("settings_none_not_defaulted", "        if settings is None:\n            settings = {}\n", ""),
    m("settings_type_unchecked", "        if not isinstance(settings, dict):\n            raise", "        if False:\n            raise"),
    m("off_type_unchecked", "        if not isinstance(off, list):\n            raise", "        if False:\n            raise"),
    m("off_none_not_defaulted", "        if off is None:\n            off = []\n", ""),
    m("unknown_inverted", "unknown = [m for m in off if m not in market_order]", "unknown = [m for m in off if m in market_order]"),
    m("skip_never", 'if "markets_on" in settings:', 'if False:'),
    m("skip_null_not_emptied", 'list(settings["markets_on"] or [])', 'list(settings["markets_on"])'),
    m("on_ignores_off", "on, action = list(before), \"MIGRATE\"", "on, action = list(market_order), \"MIGRATE\""),
    m("fp_no_revision", 'text = f"{revision}|" +', 'text = "|" +'),
    m("fp_no_lists", "f\"{r['user']}={','.join(r['on'])}\"", "f\"{r['user']}\""),
    m("fp_unsorted", 'for r in sorted(rows, key=lambda r: r["user"]))', "for r in rows)"),
    m("render_same_always_yes", 'same = "yes" if r["before"] == r["after"] else "NO"', 'same = "yes"'),
    m("render_confirm_always", '" if mig else\n', '" if True else\n'),
    m("remote_disabled_unchecked", "    if not web_users._remote_state_enabled():\n        raise",
      "    if False:\n        raise"),
    m("non_dict_payload_accepted", "if not isinstance(users, dict):", "if False:"),
    m("revision_zero_accepted", "or revision <= 0:", "or revision < 0:"),
    m("revision_none_accepted", "if not isinstance(revision, int) or isinstance", "if False and isinstance"),
    m("available_unchecked", "if available is not True:", "if False:"),
    m("cache_not_seeded", "web_users._STATE_CACHE.update(at=time.monotonic()", "dict(at=time.monotonic()"),
    m("markets_on_not_list_accepted", 'if settings["markets_on"] is not None and not isinstance(', "if False and not isinstance("),
    m("diff_settings_whole", 'if key == "settings" and isinstance', 'if False and isinstance'),
    m("diff_added_user_crashes", "if name not in actual or name not in expected:", "if name not in actual:"),
    m("diff_non_dict_ignored", "            if json.dumps(e, sort_keys=True) != json.dumps(a, sort_keys=True):\n"
                               "                out.append(name)\n", ""),
    m("diff_key_compare_off", "            elif json.dumps(e.get(key), sort_keys=True) != json.dumps(a.get(key), sort_keys=True):",
      "            elif False:"),
    m("migrate_all_rows", '        if r["action"] == "MIGRATE":\n            out[r["user"]].setdefault',
      '        if True:\n            out[r["user"]].setdefault'),
    m("migrate_settings_null_crash", '            if out[r["user"]]["settings"] is None:\n                out[r["user"]]["settings"] = {}\n', ""),
    m("live_access_skipped", '        db_pool.live_access("markets_on migration write")', "        pass"),
    m("confirm_unchecked", "if a.confirm != fp:", "if False:"),
    m("nothing_to_migrate_still_saves", 'if not any(r["action"] == "MIGRATE" for r in rows):', "if False:"),
    m("save_error_exit_0", "the store is unchanged at revision {revision}\")\n                return 1",
      "the store is unchanged at revision {revision}\")\n                return 0"),
    m("readback_fail_exit_0", "No rollback was attempted.\")\n                return 2\n            if problems",
      "No rollback was attempted.\")\n                return 0\n            if problems"),
    m("readback_skipped", "problems = readback(new_doc)", "problems = []"),
    m("readback_differs_exit_0", '+ ". No rollback was attempted.")\n                return 2',
      '+ ". No rollback was attempted.")\n                return 0'),
    m("no_lock", "        with web_users._LOCK:\n", "        if True:\n"),
    m("refused_exit_0", '        print(f"REFUSED: {e}")\n        return 1', '        print(f"REFUSED: {e}")\n        return 0'),
]
