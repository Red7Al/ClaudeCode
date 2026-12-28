"""Test-specialist mutants, 2026-12-28: the P-27 row move. Run:  python mutation_check.py mutants/p27_specialist.py"""
F = "move_p27_epic_rows.py"
T = ["test_move_p27_epic_rows.py", "test_move_p27_specialist.py"]


def m(id_, find, replace):
    return {"id": id_, "file": F, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("fourth_ticker", 'TICKERS = ["BEZ.L", "SDR.L", "SNR.L"]', 'TICKERS = ["BEZ.L", "SDR.L", "SNR.L", "HWG.L"]'),
    m("no_bare_forms", 'FORMS = TICKERS + [t.split(".")[0] for t in TICKERS]', "FORMS = TICKERS"),
    m("pending_is_finished", '"DELETED")  ', '"DELETED", "PENDING")  '),
    m("watching_is_finished", '"DELETED")  ', '"DELETED", "WATCHING")  '),
    m("expired_blocks", '"EXPIRED", "DELETED"', '"DELETED"'),
    m("no_login_passes", "    if not ig:\n", "    if False:\n"),
    m("unread_login_passes", 'out.append(f"{login}: {res}")', "pass"),
    m("ig_held_ignored", "for t in FORMS if t in res]", "for t in FORMS if False]"),
    m("ig_blocks_ignored", "        if blocks:\n", "        if False:\n"),
    m("count_not_checked", "if got != sorted(TICKERS):", "if False:"),
    m("count_as_a_set", "if got != sorted(TICKERS):", "if set(got) != set(TICKERS):"),
    m("cached_not_checked", '    exactly("epic_lookup rows", cached)\n', ""),
    m("moved_ignored", "if moved is None or moved:", "if moved is None:"),
    m("moved_unread_passes", "if moved is None or moved:", "if moved:"),
    m("null_status_passes", "coalesce(status, '') not in", "status not in"),
    m("orders_by_ticker_only", "(ticker = any(:ts) or epic = any(:es)) ", "(ticker = any(:ts) or epic = any(:es) and false) "),
    m("positions_by_ticker_only", "from positions where ticker = any(:ts) or epic = any(:es)",
      "from positions where ticker = any(:ts) or epic = any(:es) and false"),
    m("unread_orders_pass", "if orders is None or positions is None:", "orders = orders or []\n    if positions is None:"),
    m("unread_positions_pass", "if orders is None or positions is None:", "positions = positions or []\n    if orders is None:"),
    m("live_ignored", "    if live:\n", "    if False:\n"),
    m("no_checks_in_move", "        check_database(db)\n        exactly(", "        exactly("),
    m("no_begin", '    db.run("begin")\n', ""),
    m("no_rollback", '            db.run("rollback")\n', "            pass\n"),
    m("no_commit", '        db.run("commit")\n', "        pass\n"),
    m("commit_for_rollback", 'db.run("rollback")', 'db.run("commit")'),
    m("hold_dropped", "last_seen, order_hold\"", "last_seen\""),
    m("cleared_at_birth", "removed_at, reason) \"", "removed_at, reason, cleared_at) \""),
    m("no_reason", "why=REASON", 'why=""'),
    m("insert_count_unchecked", 'exactly("inserted into epic_lookup_removed", db.run(', '(lambda w, r: r)("", db.run('),
    m("delete_count_unchecked", 'exactly("deleted from epic_lookup", db.run(', '(lambda w, r: r)("", db.run('),
    m("apply_is_default", "            if not apply:\n", "            if False:\n"),
    m("apply_ignored", "            if not apply:\n", "            if True:\n"),
    m("connection_leaked", "            db.close()\n", "            pass\n"),
    m("refusal_exits_0", "        return 2\n", "        return 0\n"),
    m("failure_exits_0", "        return 1\n    return 0", "        return 0\n    return 0"),
    m("step_not_named", '            step = "moving the rows"\n', ""),
    m("rollback_failure_hidden", "raise RuntimeError(f\"{ri.cause(e)}; the ROLLBACK", "raise RuntimeError(f\"{ri.cause(e)}; the"),
    m("dry_step_not_named", '                step = "checking the database"\n', ""),
]
