"""Mutants for test_p110_specialist_paths.py (test-specialist 2026-12-13, second review).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p110_specialist_paths.py"""
T = ["test_p110_specialist_paths.py"]
MUTANTS = [
    {"id": "missed_alert_failure_silent", "file": "ig_shim.py",
     "find": '            log.error(f"{hide(ticker)}: the skipped-order alert FAILED ({type(e).__name__}) -- the account holder "\n                      f"was not emailed that this order was not placed; the reason is in LAST_ORDER_SKIP")',
     "replace": '            pass', "tests": T},
    {"id": "good_till_ignores_profile", "file": "ig_shim.py",
     "find": "_wo_lifespan_days(profile.get(\"wo_lifespan_days\"))", "replace": "_wo_lifespan_days(None)", "tests": T},
]
