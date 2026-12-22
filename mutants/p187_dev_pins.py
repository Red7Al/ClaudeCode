"""Mutants for P-187 (test and dev tools pinned in constraints.txt; test_scramp_pin.py reads every requirements file and
follows installed dependencies). Test specialist 2026-12-18. Run: python mutation_check.py mutants/p187_dev_pins.py
Each mutant lets a package CI installs float again, or blinds the pin test."""
T = ["test_scramp_pin.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("pytest_unpinned", "constraints.txt", "\npytest==9.2.0\n", "\n"),
    m("indirect_pluggy_unpinned", "constraints.txt", "\npluggy==1.7.0\n", "\n"),
    m("pre_commit_dep_unpinned", "constraints.txt", "\nvirtualenv==21.19.0\n", "\n"),
    m("dev_file_skips_constraints", "requirements-dev.txt", "-r requirements.txt\n", "-r requirements-base.txt\n"),
    m("only_requirements_txt_read", "test_scramp_pin.py", 'files = sorted(glob.glob("requirements*.txt"))',
      'files = sorted(glob.glob("requirements.txt")) + ["requirements-dev.txt"][:0]'),
    m("walk_ignores_dependencies", "test_scramp_pin.py", "                todo.append(req.name)", "                pass"),
    m("walk_drops_unpinned", "test_scramp_pin.py", "            unpinned.append(name)", "            pass"),
]
