"""Mutants for P-178 run_query.py (public Actions log). Run: ./.venv/Scripts/python.exe mutation_check.py mutants/run_query_public_log.py"""
T = ["test_run_query_public_log.py"]
F = "run_query.py"
MUTANTS = [
    {"id": "never_hides", "file": F, "find": "    if in_actions() and rows:", "replace": "    if False and rows:", "tests": T},
    {"id": "always_hides", "file": F, "find": "    if in_actions() and rows:", "replace": "    if True and rows:", "tests": T},
    {"id": "positions_printed", "file": F, "find": "    if not _show_rows(rows):\n        pass\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, stop_loss, take_profit,",
     "replace": "    if False:\n        pass\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, stop_loss, take_profit,", "tests": T},
    {"id": "signal_summary_printed_when_opened", "file": F, "find": "    if not _show_rows(rows):\n        pass\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, stop_loss, paper,",
     "replace": "    if False:\n        pass\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, stop_loss, paper,", "tests": T},
    {"id": "closed_printed", "file": F, "find": "    if not _show_rows(rows):\n        pass\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, close_price, pnl",
     "replace": "    if False:\n        pass\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, close_price, pnl", "tests": T},
    {"id": "daily_pnl_printed", "file": F, "find": "    if not _show_rows(rows):\n        pass\n    elif rows:\n        for r in rows:\n            name, total_pnl",
     "replace": "    if False:\n        pass\n    elif rows:\n        for r in rows:\n            name, total_pnl", "tests": T},
    {"id": "signal_log_printed", "file": F, "find": "    if not _show_rows(rows):\n        pass\n    elif rows:\n        for r in rows:\n            (ticker, session, primaries",
     "replace": "    if False:\n        pass\n    elif rows:\n        for r in rows:\n            (ticker, session, primaries", "tests": T},
    {"id": "spotlight_printed", "file": F, "find": "    if spotlights and in_actions():", "replace": "    if False:", "tests": T},
    # Test specialist 2026-12-19: the spotlight stays on a hand run.
    {"id": "spotlight_hidden_on_hand_run", "file": F, "find": "    if spotlights and in_actions():", "replace": "    if spotlights:", "tests": T},
    {"id": "closed_row_formatted_in_actions", "file": F, "find": "    if not _show_rows(rows):\n        pass\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, close_price, pnl",
     "replace": "    if not _show_rows(rows):\n        [f\"{r[5]:.2f}\" for r in rows]\n    elif rows:\n        for r in rows:\n            ticker, direction, size, open_price, close_price, pnl", "tests": T},
    {"id": "no_reason_line", "file": F, "find": "        print(HIDDEN)\n        return False", "replace": "        return False", "tests": T},
]
