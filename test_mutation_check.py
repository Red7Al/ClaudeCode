"""mutation_check.py counts a mutant KILLED only when a test failed on something other than a broken mutant (P-188, test
specialist 2026-12-18). g2_release_keeps_claim and release_rereads named `sig`, a variable notify.py no longer had, and
counted as killed by a NameError. Every case here runs a real compile, a real symbol table or a real pytest."""
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import mutation_check as mc

ROOT = Path(__file__).resolve().parent

SRC = textwrap.dedent('''\
    import json
    LIMIT = 3


    def f(entry):
        sent = json.loads("[]")
        return [s for s in sent if s != entry][:LIMIT]
    ''')


def _m(find, replace, file="x.py"):
    return {"id": "t", "file": file, "find": find, "replace": replace, "tests": []}


# ---- mutant_faults: static, no pytest ----

def test_a_sound_mutant_has_no_fault():
    assert mc.mutant_faults(SRC, _m("s != entry", "s == entry")) == []


def test_a_mutant_naming_an_undefined_variable_is_broken():
    """The P-188 case: the replacement names `sig`, which the code no longer defines."""
    assert mc.mutant_faults(SRC, _m("s != entry", "s != sig")) == ["names sig, which nothing in x.py defines"]


def test_a_mutant_removing_a_definition_still_used_is_broken():
    assert mc.mutant_faults(SRC, _m("LIMIT = 3\n", "")) == ["names LIMIT, which nothing in x.py defines"]


def test_a_mutant_removing_an_import_still_used_is_broken():
    assert mc.mutant_faults(SRC, _m("import json\n", "")) == ["names json, which nothing in x.py defines"]


def test_a_mutant_that_does_not_compile_is_broken():
    assert SRC.count("    return ") == 1
    try:  # a SyntaxError escaping here would read as a broken mutant to mutation_check itself: fail by name instead
        faults = mc.mutant_faults(SRC, _m("    return ", "      return "))
    except SyntaxError as e:
        pytest.fail(f"mutant_faults raised {e!r} instead of reporting the mutant as broken")
    assert len(faults) == 1 and faults[0].startswith("does not compile: IndentationError"), faults


def test_a_name_the_original_already_leaves_unresolved_is_not_blamed_on_the_mutant():
    src = "def g():\n    return __file__, 1\n"
    assert mc.mutant_faults(src, _m("1", "2")) == []


def test_a_builtin_and_a_closure_variable_resolve():
    src = "def g(a):\n    def h():\n        return a\n    return h\n"
    assert mc.mutant_faults(src, _m("return a", "return len(str(a))")) == []


def test_a_non_python_target_is_not_parsed():
    assert mc.mutant_faults("pytest==9.2.0\n", _m("pytest==9.2.0\n", "sig(", file="constraints.txt")) == []


def test_the_two_p188_mutants_as_they_were_are_broken_against_this_notify():
    """Their pre-re-anchor text (6321f10) against the notify.py of this tree: both name `sig`."""
    text = (ROOT / "notify.py").read_text(encoding="utf-8")
    old = [_m('json.dumps({"sent": sent}), updated_by="notify")\n        if claimed',
              'json.dumps({"sent": [s for s in [] if s != sig]}), updated_by="notify")\n        if claimed', "notify.py")]
    if text.count(old[0]["find"]) != 1:
        pytest.skip("notify.py no longer has the anchor of release_rereads")
    assert mc.mutant_faults(text, old[0]) == ["names sig, which nothing in notify.py defines"]


# ---- verdict: a real pytest run and its real JUnit report ----

def _run(tmp_path, body):
    (tmp_path / "test_t.py").write_text(textwrap.dedent(body), encoding="utf-8")
    junit = tmp_path / "j.xml"
    rc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}",
                         "test_t.py"], cwd=tmp_path, capture_output=True, text=True).returncode
    return mc.verdict(rc, junit)


def test_an_assertion_failure_is_a_kill(tmp_path):
    assert _run(tmp_path, "def test_a():\n    assert 1 == 2\n") == "KILLED"


def test_did_not_raise_is_a_kill(tmp_path):
    assert _run(tmp_path, "import pytest\ndef test_a():\n    with pytest.raises(ValueError):\n        pass\n") == "KILLED"


def test_an_unexpected_exception_of_another_type_is_a_kill(tmp_path):
    assert _run(tmp_path, "def test_a():\n    {}['k']\n") == "KILLED"


@pytest.mark.parametrize("body,kind", [
    ("def test_a():\n    return sig\n", "NameError"),
    ("def test_a():\n    x = x + 1 if False else y\n", "NameError"),
    ("def test_a():\n    import no_such_module_p188\n", "ModuleNotFoundError"),
    ("def test_a():\n    from json import no_such_name_p188\n", "ImportError"),
    ("def test_a():\n    compile('def (', 'm', 'exec')\n", "SyntaxError"),
    ("def test_a():\n    def g():\n        v = v\n    g()\n", "UnboundLocalError"),
])
def test_a_broken_name_or_import_is_a_false_kill(tmp_path, body, kind):
    got = _run(tmp_path, body)
    assert got.startswith(f"FALSE KILL ({kind}"), got


@pytest.mark.parametrize("body", [
    # a multi-line assertion message: its middle line reads "NameError: ..." (only the first and last lines are read)
    "def test_a():\n    assert False, 'count wrong\\nNameError: name x'\n",
    # an assertion on a logged cause: "NameError:" appears inside the first line, not at its start
    "def test_a():\n    log = 'ERROR boom NameError: name sig is not defined'\n    assert log == ''\n",
])
def test_an_assertion_that_quotes_a_name_error_is_a_kill(tmp_path, body):
    """Independent review (2026-12-18): a real assertion failure whose text mentions a NameError -- a test checking that
    a failure path names its cause -- is a kill, not a false kill."""
    assert _run(tmp_path, body) == "KILLED"


def test_one_real_failure_among_broken_ones_is_a_kill(tmp_path):
    assert _run(tmp_path, "def test_a():\n    return sig\ndef test_b():\n    assert 0\n") == "KILLED"


def test_a_fixture_error_from_the_code_is_a_kill(tmp_path):
    got = _run(tmp_path, "import pytest\n@pytest.fixture\ndef f():\n    raise RuntimeError('x')\n"
                         "def test_a(f):\n    pass\n")
    assert got == "KILLED", got


def test_a_teardown_guard_failure_is_a_kill(tmp_path):
    """table_fail_open (order_bridge_positions_fail_closed.py) is caught only so: conftest's guard fails the test in
    teardown because it reached IG."""
    got = _run(tmp_path, "import pytest\n@pytest.fixture(autouse=True)\ndef guard():\n    yield\n"
                         "    pytest.fail('this test reached the outside world 1 time(s)')\n"
                         "def test_a():\n    pass\n")
    assert got == "KILLED", got


def test_a_name_error_in_a_fixture_or_teardown_is_a_false_kill(tmp_path):
    got = _run(tmp_path, "import pytest\n@pytest.fixture\ndef f():\n    yield\n    return sig\n"
                         "def test_a(f):\n    pass\n")
    assert got == "FALSE KILL (NameError: name 'sig' is not defined)", got


def test_exit_1_with_an_empty_report_is_an_error(tmp_path):
    junit = tmp_path / "j.xml"
    junit.write_text('<testsuites><testsuite name="p"><testcase classname="t" name="a"/></testsuite></testsuites>',
                     encoding="utf-8")
    got = mc.verdict(1, junit)
    assert got == "ERROR (pytest exit 1 but its JUnit report lists no failure or error)", got


def test_a_pass_survives(tmp_path):
    assert _run(tmp_path, "def test_a():\n    pass\n") == "SURVIVED"


def test_a_collection_error_is_an_error(tmp_path):
    assert _run(tmp_path, "import no_such_module_p188\ndef test_a():\n    pass\n") == "ERROR (pytest exit 2)"


def test_an_unreadable_report_is_an_error_naming_why(tmp_path):
    got = mc.verdict(1, tmp_path / "missing.xml")
    assert got.startswith("ERROR (pytest exit 1, JUnit report unreadable: FileNotFoundError"), got


# ---- main(): end to end, in the clean tree it builds from this checkout ----

def test_main_reports_a_broken_mutant_and_does_not_count_it(tmp_path, capsys):
    mutants = tmp_path / "m.py"
    mutants.write_text(
        "MUTANTS = [{'id': 'names_sig', 'file': 'mutation_check.py', 'find': 'return \"SURVIVED\"',"
        " 'replace': 'return sig', 'tests': ['test_mutation_check.py::test_a_pass_survives']}]\n", encoding="utf-8")
    assert mc.main([str(mutants)]) == 1
    out = capsys.readouterr().out
    assert "BROKEN" in out and "names sig, which nothing in mutation_check.py defines" in out, out
    assert "0 of 1 killed" in out, out


def test_the_stale_check_fails_a_broken_mutant(tmp_path):
    """test_mutants_not_stale.py runs mutant_faults on every mutant, without pytest; here on a mutants file whose one
    mutant names `sig`."""
    import test_mutants_not_stale as stale
    path = tmp_path / "broken.py"
    path.write_text("MUTANTS = [{'id': 'b', 'file': 'mutation_check.py', 'find': 'return \"SURVIVED\"', "
                    "'replace': 'return sig', 'tests': ['test_mutation_check.py']}]\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="b: broken mutant, names sig, which nothing in mutation_check.py defines"):
        stale.test_every_mutant_points_at_code_and_tests_that_exist(path)
