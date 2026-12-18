"""P-175 mutants (2026-12-18, developer): the IG list reads and the bridge's unnamed-epic flag. Each lets a 404, a body with
no list, an unnamed held epic or a result-less working_orders read pass as "nothing held".
Run from the worktree:  python mutation_check.py mutants/ig_read_unproven_p175.py"""
T = ["test_p175_ig_reads.py", "test_order_bridge_positions_specialist3.py", "test_order_bridge.py",
     "test_epic_names_scoped.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("404_read_as_none", "ig_shim.py",
      "        if isinstance(e, IGLoginBlocked) or resp is None or resp.status_code != 404:\n            raise\n",
      "        if isinstance(e, IGLoginBlocked) or resp is None or resp.status_code != 404:\n            raise\n"
      "        return []\n"),
    m("non_list_accepted", "ig_shim.py", "    if not isinstance(found, list):\n", "    if found is None and False:\n"),
    m("every_unnamed_counted_named", "hvf_web/order_bridge.py",
      "    unnamed = [x for x in items if not (epic_of(x) and str(epic_of(x)) in epic2tk)]",
      "    unnamed = []"),
    m("unnamed_threshold_le", "hvf_web/order_bridge.py", "    if not unnamed:\n        return\n",
      "    if len(unnamed) < 0:\n        return\n"),
    m("none_rows_accepted", "hvf_web/order_bridge.py", "            if rows is None:   # P-175 (D)", "            if False:   # P-175 (D)"),
]
