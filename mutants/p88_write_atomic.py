"""Mutants for scanner_snapshot_store._write_atomic's refused-replace retry (929f7f3). Test specialist 2026-12-17.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p88_write_atomic.py"""
T = ['test_scanner_snapshot_store.py']
F = 'scanner_snapshot_store.py'

MUTANTS = [
    {'id': 'S1 no retry', 'file': F, 'find': 'REPLACE_TRIES = 6', 'replace': 'REPLACE_TRIES = 1', 'tests': T},
    {'id': 'S2 more tries', 'file': F, 'find': 'REPLACE_TRIES = 6', 'replace': 'REPLACE_TRIES = 7', 'tests': T},
    {'id': 'S3 last refusal swallowed', 'file': F, 'find': 'if attempt == REPLACE_TRIES:\n                    raise',
     'replace': 'if attempt == REPLACE_TRIES:\n                    break', 'tests': T},
    {'id': 'S4 off by one', 'file': F, 'find': 'range(1, REPLACE_TRIES + 1)', 'replace': 'range(1, REPLACE_TRIES)',
     'tests': T},
    {'id': 'S5 no break', 'file': F, 'find': '                os.replace(tmp, path)\n                break',
     'replace': '                os.replace(tmp, path)', 'tests': T},
    {'id': 'S6 refusal not logged', 'file': F, 'find': 'log.warning("replacing %s was refused',
     'replace': 'log.debug("replacing %s was refused', 'tests': T},
    {'id': 'S7 any OSError retried', 'file': F, 'find': 'except PermissionError as exc:\n                if attempt',
     'replace': 'except OSError as exc:\n                if attempt', 'tests': T},
    {'id': 'S8 no back-off', 'file': F, 'find': 'time.sleep(0.05 * attempt)', 'replace': 'pass', 'tests': T},
    {'id': 'S9 temp file kept', 'file': F, 'find': 'tmp.unlink(missing_ok=True)', 'replace': 'pass', 'tests': T},
]
