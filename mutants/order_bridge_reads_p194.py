"""Test-specialist mutants, 2026-12-18 (independent review of P-194, bee242c): the working_orders read of the Order Bridge's
duplicate guard answering badly -- a malformed row, a read that drops part-way, a failed close -- and the trigger guard's
own working_orders read. Each mutant lets a pass place on an account whose working_orders rows were not all read.
Run from the worktree:  python mutation_check.py mutants/order_bridge_reads_p194.py"""
T = ["test_order_bridge_positions_specialist3.py", "test_order_bridge_positions_fail_closed.py",
     "test_bridge_report_triggers.py", "test_bridge_report_triggers_qa.py", "test_order_bridge_identity_guard.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


_ROWS = "            from_table = {r[0] for r in (rows or [])}"
_CLOSE = ('            _note_source(sources, from_table, "working_orders row (PENDING/WATCHING)")\n'
          "            skip |= from_table\n        finally:\n            db.close()")

MUTANTS = [
    m("malformed_row_skipped", "hvf_web/order_bridge.py", _ROWS,
      "            from_table = {r[0] for r in (rows or []) if r}"),
    m("partial_read_kept", "hvf_web/order_bridge.py", _ROWS,
      "            from_table = set()\n            try:\n                for r in (rows or []):\n"
      "                    from_table.add(r[0])\n            except Exception:\n                pass"),
    m("close_error_swallowed", "hvf_web/order_bridge.py", _CLOSE,
      _CLOSE.replace("            db.close()", "            try:\n                db.close()\n"
                                                "            except Exception:\n                pass")),
    m("trigger_guard_fail_open", "hvf_web/order_bridge.py",
      '        raise IdentityUnresolved(f"working_orders trigger lookup failed ({e}); refusing to place this pass")',
      "        return set()"),
    m("table_error_not_named", "hvf_web/order_bridge.py",
      '        raise IdentityUnresolved(f"working_orders lookup failed ({e}); refusing to place this pass")',
      '        raise IdentityUnresolved("working_orders lookup failed; refusing to place this pass")'),
    m("table_read_after_ig", "hvf_web/order_bridge.py",
      "    try:\n        from db_pool import get_db\n        db = get_db()\n        try:\n            # SCOPED",
      "    try:\n        import ig_shim as _i\n        _i.get_working_orders()\n        from db_pool import get_db\n"
      "        db = get_db()\n        try:\n            # SCOPED"),
]
