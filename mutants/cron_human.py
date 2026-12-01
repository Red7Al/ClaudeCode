"""Mutants for the Cron Watch fix in hvf_web/scheduled_jobs._cron_human (test specialist 2026-12-01).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/cron_human.py"""
T = ["test_scheduled_jobs.py", "test_scheduled_jobs_specialist.py"]
F = "hvf_web/scheduled_jobs.py"


def m(id_, find, replace):
    return {"id": id_, "file": F, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("open_range_end_parsed", "if not a.isdigit() or (dash and not b.isdigit()):", "if not a.isdigit():"),
    m("open_range_start_parsed", "if not a.isdigit() or (dash and not b.isdigit()):", "if dash and not b.isdigit():"),
    m("unreadable_item_dropped", "return w if None in labels else \" & \".join(labels)",
      "return \" & \".join(x for x in labels if x)"),
    m("range_end_lost", "return f\"{lbl(a)}-{lbl(b)}\" if dash else lbl(a)", "return lbl(a)"),
    m("wrong_joiner", "return w if None in labels else \" & \".join(labels)", "return w if None in labels else \",\".join(labels)"),
    m("list_split_wrong", "labels = [part(p) for p in w.split(\",\")]", "labels = [part(w)]"),
]
