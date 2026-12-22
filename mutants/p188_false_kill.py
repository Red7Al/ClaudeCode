"""Mutants for P-188: mutation_check.py counts a mutant KILLED only when a test failed on something other than a broken
mutant, and test_mutants_not_stale.py fails a broken mutant without pytest. Test specialist 2026-12-18.
Run: python mutation_check.py mutants/p188_false_kill.py
Each mutant lets a NameError, ImportError or SyntaxError count as a kill again, or blinds the static check."""
T = ["test_mutation_check.py", "test_mutants_not_stale.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MC = "mutation_check.py"
MUTANTS = [
    m("any_failure_kills", MC, "    if len(broken) < len(messages):", "    if messages:"),
    m("nameerror_not_broken", MC, 'BROKEN_TYPES = ("NameError", ', 'BROKEN_TYPES = ('),
    m("importerror_not_broken", MC, '"UnboundLocalError", "ImportError", ', '"UnboundLocalError", '),
    m("syntax_last_line_ignored", MC, "    for line in (lines[0], lines[-1]):", "    for line in (lines[0],):"),
    m("empty_report_kills", MC,
      'return "ERROR (pytest exit 1 but its JUnit report lists no failure or error)"', 'return "KILLED"'),
    m("errors_not_read", MC, 'c.findall("failure") + c.findall("error")]', 'c.findall("failure")]'),
    m("error_wrapper_kept", MC, "    return m.group(1) if m else message", "    return message"),
    m("rc2_kills", MC, "    if rc != 1:\n", "    if rc not in (1, 2):\n"),
    m("no_original_diff", MC, ' - _unresolved(original, mutant["file"]))', ")"),
    m("function_globals_unchecked", MC, "(t is not top and sym.is_referenced() and sym.is_global())", "False"),
    m("builtins_flagged", MC, " and not hasattr(builtins, sym.get_name())", ""),
    m("compile_unchecked", MC, '        compile(mutated, mutant["file"], "exec")\n', "        pass\n"),
    m("text_targets_parsed", MC, '    if not mutant["file"].endswith(".py"):\n        return []\n', ""),
    m("main_skips_static", MC, "            if faults:\n", "            if False:\n"),
    m("stale_skips_static", "test_mutants_not_stale.py",
      "            faults += [f\"{m['id']}: broken mutant, {f}\" for f in mutant_faults(text, m)]", "            pass"),
]
