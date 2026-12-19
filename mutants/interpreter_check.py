"""Mutants for the suite-start interpreter check. Run: ./.venv/Scripts/python.exe mutation_check.py mutants/interpreter_check.py"""
T = ["test_interpreter_check.py"]
MUTANTS = [
    {"id": "missing_launcher_not_checked", "file": "clean_suite.py", "find": "    if not Path(path).is_file():",
     "replace": "    if False:", "tests": T},
    {"id": "message_loses_rebuild_hint", "file": "clean_suite.py",
     "find": 'rebuild = "rebuild with tools/make_test_venv.ps1"', "replace": 'rebuild = "rebuild"', "tests": T},
    {"id": "nonzero_exit_ignored", "file": "clean_suite.py", "find": "    if done.returncode:\n        raise SystemExit(f\"venv launcher does not run",
     "replace": "    if False:\n        raise SystemExit(f\"venv launcher does not run", "tests": T},
    {"id": "precheck_skips_check", "file": "precheck_tests.py", "find": "    clean_suite.require_interpreter()\n",
     "replace": "", "tests": T},
    {"id": "mutation_check_skips_check", "file": "mutation_check.py", "find": "    clean_suite.require_interpreter()\n",
     "replace": "", "tests": T},
    {"id": "clean_suite_main_skips_check", "file": "clean_suite.py", "find": "def main(args) -> int:\n    require_interpreter()\n",
     "replace": "def main(args) -> int:\n", "tests": T},
]
