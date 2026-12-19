"""2026-12-18 21:30: Scripts\\python.exe vanished from three venvs in one second and every suite run failed with a generic
error. clean_suite.require_interpreter (called by clean_suite, precheck_tests and mutation_check) names the cause."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import clean_suite
import mutation_check
import precheck_tests


def _gone(tmp_path) -> Path:
    """A venv-shaped directory whose python.exe has been removed: a real missing file, not a mock of the check."""
    d = tmp_path / "venv" / "Scripts"
    d.mkdir(parents=True)
    exe = d / "python.exe"
    shutil.copy(sys.executable, exe)
    exe.unlink()
    return exe


def test_missing_launcher_names_the_path_and_the_rebuild(tmp_path):
    exe = _gone(tmp_path)
    with pytest.raises(SystemExit) as e:
        clean_suite.require_interpreter(exe)
    assert str(e.value) == f"venv launcher missing: {exe}; rebuild with tools/make_test_venv.ps1"


def test_launcher_that_cannot_run_is_named_not_reported_as_missing(tmp_path):
    bad = tmp_path / "python.exe"
    bad.write_text("not an executable")
    with pytest.raises(SystemExit) as e:
        clean_suite.require_interpreter(bad)
    assert str(e.value).startswith(f"venv launcher does not run: {bad} (")
    assert str(e.value).endswith("rebuild with tools/make_test_venv.ps1")


def test_launcher_that_exits_nonzero_is_named_with_its_exit_code(tmp_path):
    if sys.platform == "win32":
        bad = tmp_path / "python.cmd"
        bad.write_text("@echo broken launcher 1>&2\r\n@exit /b 3\r\n")
    else:
        bad = tmp_path / "python"
        bad.write_text("#!/bin/sh\necho broken launcher >&2\nexit 3\n")
        bad.chmod(0o755)
    with pytest.raises(SystemExit) as e:
        clean_suite.require_interpreter(bad)
    assert f"venv launcher does not run: {bad} (exit 3: broken launcher)" in str(e.value)


def test_working_interpreter_passes_and_is_returned():
    assert clean_suite.require_interpreter() == sys.executable


@pytest.mark.parametrize("entry", [lambda: clean_suite.main([]), lambda: precheck_tests.main(),
                                   lambda: mutation_check.main(["no_such_mutants_file.py"])])
def test_every_suite_tool_checks_before_doing_anything(monkeypatch, tmp_path, entry):
    exe = _gone(tmp_path)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ran a command before the interpreter check"))
    with pytest.raises(SystemExit) as e:
        entry()
    assert str(e.value) == f"venv launcher missing: {exe}; rebuild with tools/make_test_venv.ps1"
