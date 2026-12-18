"""Mutants for P-180 _stored_doc (hvf_web/server.py): database unreadable with no file and no held copy must raise.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/stored_doc_outage.py"""
T = ["test_thread_real_outage_specialist.py", "test_thread_precompute.py"]
MUTANTS = [
    {"id": "as_is_return_none", "file": "hvf_web/server.py",
     "find": '            raise RuntimeError(f"{store_key}: database unreadable ({ex}) and no IONOS file or held copy")\n',
     "replace": "            return None\n", "tests": T},
]
