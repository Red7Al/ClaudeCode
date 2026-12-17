"""Mutants for P-88 (Closing Window: paused login green, real failure red; every outcome logged). Test specialist
2026-12-17: 23 of 23 killed. Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p88_closing_window.py"""
T = ['test_closing_window_history.py', 'test_closing_window_status.py', 'test_reconcile_history.py', 'test_auto_close_failed_opens.py', 'test_no_silent_except.py']

MUTANTS = [
    {'id': 'R1 pause+second error green', 'file': 'reconcile_fills.py', 'find': 'len(result["errors"]) == 1 and', 'replace': 'len(result["errors"]) >= 1 and', 'tests': T},
    {'id': 'R2 subclass counted as pause', 'file': 'reconcile_fills.py', 'find': 'result["errors"][0].startswith("IGLoginBlocked: ")', 'replace': 'result["errors"][0].startswith("IG")', 'tests': T},
    {'id': 'R3 old exit code', 'file': 'reconcile_fills.py', 'find': 'return 1 if result["errors"] and not paused else 0', 'replace': 'return 1 if result["errors"] else 0', 'tests': T},
    {'id': 'R4 always 0', 'file': 'reconcile_fills.py', 'find': 'return 1 if result["errors"] and not paused else 0', 'replace': 'return 0', 'tests': T},
    {'id': 'R5 heartbeat-read log dropped', 'file': 'reconcile_fills.py', 'find': 'log.error("the reconcile heartbeat could not be read; nothing emailed or saved (cause logged above)")', 'replace': 'pass', 'tests': T},
    {'id': 'R6 PASS FAILED log dropped', 'file': 'reconcile_fills.py', 'find': 'log.error("PASS FAILED with', 'replace': 'log.debug("PASS FAILED with', 'tests': T},
    {'id': 'C1 subclass is pause', 'file': 'closing_bar_capture.py', 'find': 'if type(exc).__name__ == "IGLoginBlocked":', 'replace': 'if "IGLoginBlocked" in [c.__name__ for c in type(exc).__mro__]:', 'tests': T},
    {'id': 'C2 pause exits 1', 'file': 'closing_bar_capture.py', 'find': 'return 1 if summary.get("error") else 0', 'replace': 'return 1 if summary.get("error") or summary.get("paused") else 0', 'tests': T},
    {'id': 'C3 always 0', 'file': 'closing_bar_capture.py', 'find': 'return 1 if summary.get("error") else 0', 'replace': 'return 0', 'tests': T},
    {'id': 'C4 capture pass not recorded', 'file': 'closing_bar_capture.py', 'find': '_pass_failed(summary, "closing capture pass", exc, tickers)', 'replace': 'log.error("x %s", exc)', 'tests': T},
    {'id': 'C5 run pass not recorded', 'file': 'closing_bar_capture.py', 'find': '_pass_failed(summary, "closing capture run", exc, candidates)', 'replace': 'log.error("x %s", exc)', 'tests': T},
    {'id': 'C6 per-ticker failure fails run', 'file': 'closing_bar_capture.py', 'find': '                summary["skipped"] += 1\n                raised.append(', 'replace': '                summary["skipped"] += 1; summary["error"] = "t"\n                raised.append(', 'tests': T},
    {'id': 'C7 unnamed not counted', 'file': 'closing_bar_capture.py', 'find': '        elif opened == on_date:', 'replace': '        elif False:', 'tests': T},
    {'id': 'C8 close failure silent', 'file': 'closing_bar_capture.py', 'find': 'log.warning("closing capture: the database connection did not close cleanly: %s: %s",', 'replace': 'log.debug("x %s %s",', 'tests': T},
    {'id': 'C9 empty-bar log dropped', 'file': 'closing_bar_capture.py', 'find': 'log.warning("%s: the exchange data source returned no daily bar; not capturing", hide(ticker))', 'replace': 'pass', 'tests': T},
    {'id': 'C10 all raised stays green', 'file': 'closing_bar_capture.py', 'find': 'if not dry_run and raised and len(raised) == summary["attempted"]:', 'replace': 'if False:', 'tests': T},
    {'id': 'C11 any raised is red', 'file': 'closing_bar_capture.py', 'find': 'and len(raised) == summary["attempted"]:', 'replace': ':', 'tests': T},
    {'id': 'C12 dry run is red', 'file': 'closing_bar_capture.py', 'find': 'if not dry_run and raised', 'replace': 'if raised', 'tests': T},
    {'id': 'W1 conclusion not outcome', 'file': '.github/workflows/trading-closing-window.yml', 'find': '${{ steps.reconcile.outcome }}', 'replace': '${{ steps.reconcile.conclusion }}', 'tests': T},
    {'id': 'W2 capture conclusion', 'file': '.github/workflows/trading-closing-window.yml', 'find': '${{ steps.capture.outcome }}', 'replace': '${{ steps.capture.conclusion }}', 'tests': T},
    {'id': 'W3 always()', 'file': '.github/workflows/trading-closing-window.yml', 'find': 'if: ${{ !cancelled() }}', 'replace': 'if: ${{ success() }}', 'tests': T},
    {'id': 'W4 exit 0', 'file': '.github/workflows/trading-closing-window.yml', 'find': 'exit $failed', 'replace': 'exit 0', 'tests': T},
    {'id': 'W5 capture not checked', 'file': '.github/workflows/trading-closing-window.yml', 'find': 'if [ "$CAPTURE_OUTCOME" = "failure" ]', 'replace': 'if [ "$CAPTURE_OUTCOME" = "failed" ]', 'tests': T},
    {'id': 'W6 drop id', 'file': '.github/workflows/trading-closing-window.yml', 'find': '        id: capture\n', 'replace': '', 'tests': T},
    {'id': 'A1 unnamed wrong day', 'file': 'auto_close_failed_opens.py', 'find': '[:10] == on_date\n                continue', 'replace': '[:10] != on_date\n                continue', 'tests': T},
    {'id': 'A2 no DID NOT FINISH on pause', 'file': 'auto_close_failed_opens.py', 'find': 'if summary.get("paused") or summary.get("error"):', 'replace': 'if summary.get("error"):', 'tests': T},
]
