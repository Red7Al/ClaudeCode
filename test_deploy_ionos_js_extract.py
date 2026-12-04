"""deploy_ionos.sh's client-JS check must not need `unzip` (2026-12-04): a shell without it hid "command not found"
behind `2>/dev/null || true` and died "no client JavaScript found". Runs the CURRENT script's extraction lines under
plain bash where unzip is a function that fails 127 (as on this shell), against a temporary zip."""
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from test_deploy_ionos_backups import BASH, SCRIPT

pytestmark = pytest.mark.skipif(BASH is None, reason="no suitable GNU bash")


def _block():
    txt = SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"(  # Extracted with.*?\|\| die [^\n]*\n)|(  unzip -q -o \"\$ZIP\" 'hvf_web/\*\.js'[^\n]*\n)", txt, re.S)
    assert m, "extraction lines not found"
    return m.group(0)


def _run(tmp_path, zip_ok=True):
    z = tmp_path / "p.zip"
    if zip_ok:
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("hvf_web/app.js", "var a = 1;\n")
            f.writestr("hvf_web/x.txt", "no")
    else:
        z.write_bytes(b"not a zip")
    out = tmp_path / "js"
    out.mkdir()
    script = ('die() { echo "DIE: $*" >&2; exit 1; }\nPY="$1"; ZIP="$2"; JSTMP="$3"\n' + _block() +
              'ls "$JSTMP"/hvf_web\n')
    py = Path(sys.executable).as_posix()
    r = subprocess.run([BASH, "-c", script, "x", py, z.as_posix(), out.as_posix()], capture_output=True, text=True)
    return r


def test_extracts_js_without_unzip(tmp_path):
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert "app.js" in r.stdout and "x.txt" not in r.stdout


def test_bad_zip_names_cause_and_fails(tmp_path):
    r = _run(tmp_path, zip_ok=False)
    assert r.returncode != 0
    assert "DIE: could not extract client JavaScript" in r.stderr and "BadZipFile" in r.stderr
