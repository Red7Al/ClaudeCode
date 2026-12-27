"""The live checks deploy_ionos.sh makes on the web root, run under a local bash with curl replaced.

The shell is read from the current deploy_ionos.sh, so these cannot drift from what deploys. Nothing here
talks to a network: `curl` is a shell function that answers with the status the case names.
"""
import subprocess

import pytest

from test_deploy_ionos_backups import BASH, SCRIPT

pytestmark = pytest.mark.skipif(BASH is None, reason="no suitable GNU bash (Git Bash on Windows, /bin/bash on POSIX)")


def _script():
    return SCRIPT.read_text(encoding="utf-8")


def _run(body, status, curl_exit=0):
    stub = f"SITE=https://site.invalid\nfail=0\ncurl() {{ printf '%s' '{status}'; return {curl_exit}; }}\n"
    r = subprocess.run([BASH, "-s"], input="set -euo pipefail\n" + stub + body + '\necho "fail=$fail"\n',
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _refusal_check():
    text = _script()
    assert "\ncheck_private_refused() {" in text, "deploy_ionos.sh does not check that a private file is refused"
    start = text.index("\ncheck_private_refused() {")
    end = text.index("\ncheck_private_refused\n", start) + len("\ncheck_private_refused\n")
    return text[start:end]


def test_a_refused_private_file_passes():
    out = _run(_refusal_check(), "403")
    assert "fail=0" in out and "refused (403)" in out, out


@pytest.mark.parametrize("status", ["200", "404", "500", "301"])
def test_any_other_answer_fails_the_deploy_and_names_it(status):
    out = _run(_refusal_check(), status)
    assert "fail=1" in out and f"answered http {status}, expected 403" in out and ".htaccess" in out, out


@pytest.mark.parametrize("marker", ["requirements%2Etxt", "api/%252e"])
def test_each_form_is_asked_for_and_either_one_alone_fails_the_deploy(marker):
    body = _refusal_check()
    stub = ("curl() { case \"${@: -1}\" in *'" + marker + "'*) printf 200 ;; *) printf 403 ;; esac; }\n")
    out = _run(stub + body, "403")          # this curl replaces the default one
    assert "fail=1" in out and out.count("NOT REFUSED") == 1 and out.count("refused (403)") == 1, out


def test_no_answer_fails_the_deploy_as_not_checked():
    out = _run(_refusal_check(), "000", curl_exit=28)
    assert "fail=1" in out and "NOT CHECKED" in out and "no HTTP answer" in out, out


def test_the_check_runs_before_the_verification_verdict():
    text = _script()
    assert text.index("\ncheck_private_refused\n") < text.index('[ "$fail" = "0" ] || die')


def test_a_refused_api_is_blamed_on_the_access_rules_not_the_adapter():
    text = _script()
    start = text.index("code=$(curl -s -o /tmp/ionos_status.txt")
    block = text[start:text.index("\nfi\n", start) + len("\nfi\n")].replace("/tmp/ionos_status.txt", "/dev/null")
    out = _run(block, "403")
    assert "fail=1" in out and ".htaccess is refusing the API" in out and "755" not in out, out
