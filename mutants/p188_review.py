"""Independent review mutants for P-188 (test specialist, second run, 2026-12-18): the line choice and anchoring of
_broken_line and the unwrap of a teardown message. Run: python mutation_check.py mutants/p188_review.py"""
T = ["test_mutation_check.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MC = "mutation_check.py"
MUTANTS = [
    m("every_line_scanned", MC, "    for line in (lines[0], lines[-1]):", "    for line in lines:"),
    m("type_searched_anywhere", MC, "        if re.match(rf\"(?:{'|'.join(BROKEN_TYPES)}):\", line.strip()):",
      "        if re.search(rf\"(?:{'|'.join(BROKEN_TYPES)}):\", line.strip()):"),
    m("unwrap_setup_only", MC, "failed on (?:setup|teardown) with", "failed on (?:setup) with"),
]
# Equivalent, not listed (measured 2026-12-18 on Python 3.13): dropping `or s.is_namespace()` changes nothing because
# symtable marks a module-level def or class name is_assigned() as well; dropping `junit.unlink(missing_ok=True)`
# survives because pytest writes the JUnit report on every exit 1, so a stale report is never read.
