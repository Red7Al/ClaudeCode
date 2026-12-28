"""P-200 (security, 2026-12-18): a ${{ inputs.* }} expression inside a run: script is pasted into the shell text
before it runs, so whoever can dispatch the workflow runs any command with the job's secrets. Inputs must reach a
run: block through env: and be used as a quoted shell variable; lists are checked by
.github/scripts/check_input.sh first. No test here holds a real ticker or id."""
import glob
import os
import re
import shutil
import subprocess

import pytest
import yaml

HEX32 = "0123456789abcdef" * 2  # 32-hex refresh_id shape, built at runtime so secret scanners do not flag a literal

ROOT = os.path.dirname(os.path.abspath(__file__))
WORKFLOWS = sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml")))
INPUT_EXPR = re.compile(r"\$\{\{[^}]*\binputs\.", re.S)  # inputs.x and github.event.inputs.x
CHECK = ".github/scripts/check_input.sh"
# P-266 (c): INPUT_EXPR misses inputs['x'], github.event.inputs['x'], toJSON(inputs), client_payload.x and
# format('{0}', inputs.x). Look inside every ${{ ... }} expression for the word inputs or client_payload.
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.S)
INPUT_EXPR2 = re.compile(r"\binputs\b|\bclient_payload\b")

# The lines the repository had before the fix (trading-data-quality.yml, 2026-12-18): the red case.
OLD_DATA_QUALITY_RUN = """\
if [ -n "${{ inputs.verify_epics }}" ]; then
  python run_data_quality_audit.py --verify-epic ${{ inputs.verify_epics }}
elif [ -n "${{ inputs.lookup_epics }}" ]; then
  python run_data_quality_audit.py --lookup-epic ${{ inputs.lookup_epics }}
fi
"""


def injects(text):
    """True when any ${{ }} expression in `text` reads a dispatch input or a repository_dispatch payload."""
    return any(INPUT_EXPR2.search(e) for e in EXPRESSION.findall(str(text)))


def script_texts():
    """Every run: and every actions/github-script `with.script` of every workflow: text pasted into code that runs."""
    for f in WORKFLOWS:
        d = yaml.safe_load(open(f, encoding="utf-8"))
        for job, j in (d.get("jobs") or {}).items():
            for i, st in enumerate(j.get("steps") or []):
                for key, text in (("run", st.get("run")), ("with.script", (st.get("with") or {}).get("script"))):
                    if text:
                        yield os.path.basename(f), job, st.get("name") or f"step {i}", key, text


def injecting_lines(run_text):
    return [ln.strip() for ln in str(run_text).splitlines() if INPUT_EXPR.search(ln)]


def run_blocks():
    for f in WORKFLOWS:
        d = yaml.safe_load(open(f, encoding="utf-8"))
        for job, j in (d.get("jobs") or {}).items():
            for i, s in enumerate(j.get("steps") or []):
                if s.get("run"):
                    yield os.path.basename(f), job, s.get("name") or f"step {i}", s


def test_the_detector_flags_the_old_data_quality_lines():
    assert len(injecting_lines(OLD_DATA_QUALITY_RUN)) == 4


FORMS_THE_FIRST_REGEX_MISSES = [
    "echo ${{ inputs['x'] }}", "echo ${{ github.event.inputs['x'] }}", "echo ${{ toJSON(inputs) }}",
    "echo ${{ github.event.client_payload.x }}", "echo ${{ format('{0}', inputs.x) }}",
]


@pytest.mark.parametrize("sample", FORMS_THE_FIRST_REGEX_MISSES)
def test_the_second_detector_flags_the_forms_the_first_one_misses(sample):
    assert injects(sample) and not injecting_lines(sample)


def test_the_second_detector_flags_the_old_data_quality_lines_and_not_an_ordinary_expression():
    assert injects(OLD_DATA_QUALITY_RUN)
    assert not injects("echo ${{ github.event_name }} ${{ secrets.X }} inputs client_payload")


def test_no_run_or_script_of_any_workflow_reads_an_input_through_an_expression():
    bad = [(f, job, name, key) for f, job, name, key, text in script_texts() if injects(text)]
    assert not bad, f"an input or payload expression inside script text (pass it through env:): {bad}"


def test_no_run_block_of_any_workflow_interpolates_an_input():
    bad = [(f, job, name, injecting_lines(s["run"])) for f, job, name, s in run_blocks() if injecting_lines(s["run"])]
    assert not bad, f"inputs pasted into shell text (pass through env: and quote): {bad}"


def test_every_input_check_call_passes_a_quoted_env_variable():
    calls = []
    for f, job, name, s in run_blocks():
        for ln in s["run"].splitlines():
            if CHECK in ln:
                calls.append((f, ln.strip()))
    assert calls, "no workflow validates an input"
    bad = [c for c in calls if not re.search(rf'{re.escape(CHECK)} \w+ (listflag|list|markets|number|token|date) "\$IN_[A-Z_]+"$', c[1])]
    assert not bad, bad


# P-266 (a): the kind each input is checked with, pinned. A weaker kind (number -> list) is a visible change here.
EXPECTED_KIND = {
    ('trading-closing-window.yml', 'window'): 'number',
    ('trading-cron-watch.yml', 'stale_after_days'): 'number',
    ('trading-data-quality.yml', 'lookup_epics'): 'list',
    ('trading-data-quality.yml', 'verify_epics'): 'list',
    ('trading-fundamentals-precompute.yml', 'limit'): 'number',
    ('trading-instrument-dossier.yml', 'ticker'): 'list',
    ('trading-lwr-watchdog.yml', 'max_age'): 'number',
    ('trading-mcap-backfill.yml', 'tickers'): 'list',
    ('trading-price-audit.yml', 'backfill_days'): 'number',
    ('trading-price-audit.yml', 'tickers'): 'list',
    ('trading-price-refresh.yml', 'backfill_days'): 'number',
    ('trading-price-refresh.yml', 'tickers'): 'list',
    ('trading-quality-reports.yml', 'args'): 'listflag',
    ('trading-scanner-snapshot.yml', 'markets'): 'markets',
    ('trading-scanner-snapshot.yml', 'refresh_id'): 'token',
    ('trading-spotlight.yml', 'tickers'): 'list',
    ('trading-state-audit.yml', 'date'): 'date',
    ('trading-thread-precompute.yml', 'limit'): 'number',
    ('trading-winners-precompute.yml', 'years'): 'list',
    ('trading-x-publish.yml', 'delete_lead_ids'): 'list',
    ('trading-x-publish.yml', 'list_recent'): 'number',
    ('trading-x-publish.yml', 'ticker'): 'list',
    ('trading-x-publish.yml', 'top_per_market'): 'number',
}


def _parsed_kinds():
    found = {}
    for f, job, name, s in run_blocks():
        for ln in s["run"].splitlines():
            m = re.search(rf'{re.escape(CHECK)} (\w+) (\w+) "\$IN_[A-Z_]+"', ln)
            if m:
                found.setdefault((f, m.group(1)), set()).add(m.group(2))
    return found


def test_every_input_is_checked_with_exactly_the_kind_pinned_for_it():
    found = _parsed_kinds()
    assert {k: v for k, v in found.items() if len(v) > 1} == {}, "one field checked with two kinds"
    assert {k: next(iter(v)) for k, v in found.items()} == EXPECTED_KIND


def test_the_data_quality_lists_are_validated_and_come_from_env():
    steps = [s for f, j, n, s in run_blocks() if f == "trading-data-quality.yml" and "run_data_quality_audit" in s["run"]]
    assert len(steps) == 1
    step = steps[0]
    assert set(step["env"]) == {"IN_VERIFY_EPICS", "IN_LOOKUP_EPICS"}
    assert 'check_input.sh verify_epics list "$IN_VERIFY_EPICS"' in step["run"]
    assert 'check_input.sh lookup_epics list "$IN_LOOKUP_EPICS"' in step["run"]


def test_a_changed_workflow_carries_todays_date_in_its_name():
    for f in WORKFLOWS:
        text = open(f, encoding="utf-8").read()
        if CHECK in text:
            assert re.search(r"^name:.*2026-12-(19|21|22|28)", text.split("\n", 1)[0]), os.path.basename(f)


def _check(field, kind, value):
    """Run the helper the way a workflow does: the value in an env variable, expanded quoted (not as an argv
    entry: Windows mangles quotes and newlines in argv, which would hide the very characters under test)."""
    env = dict(os.environ, IN_VALUE=value)
    return subprocess.run([_bash(), "-c", f'bash {CHECK} {field} {kind} "$IN_VALUE"'], cwd=ROOT, env=env,
                          capture_output=True, text=True)


def _bash():
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("no bash")
    return bash


@pytest.mark.parametrize("kind,value", [
    ("list", "AAA BBB.L ^GSPC GC=F BRK-B,CCC"), ("list", "X&Y.Z"), ("list", "CL=F GC=F SI=F HG=F M&M.NS"), ("list", "^SSMI BRK.B 9147.T PDI.AX BRK-B"), ("listflag", "--daily"), ("listflag", "AAA --daily"), ("listflag", ""), ("markets", "S&P 500,NSE (India),FTSE 100"),
    ("token", HEX32), ("list", ""), ("number", "30"), ("number", "2.5"), ("number", ""),
    ("token", "run_1-2.x"), ("date", "2026-12-19"), ("date", ""),
])
def test_check_input_accepts_safe_values(kind, value):
    r = _check("field", kind, value)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("kind,value", [
    ("list", "AAA; touch pwned"), ("list", "$(id)"), ("list", "A`id`"), ("list", 'A" ; id #'), ("list", "A\nB"),
    ("list", "A|B"), ("list", "A(B)"), ("markets", "--build"), ("markets", "-x"), ("token", "--build"), ("token", "-1"), ("list", "AAPL --x"), ("list", "-x"), ("list", "A -b"), ("list", "--daily"), ("listflag", "AAPL --x"), ("listflag", "-x"), ("listflag", "--daily -x"), ("listflag", "--daily=1"), ("listflag", "-daily"), ("listflag", "--dailyx"), ("markets", "A;B"), ("markets", "$(id)"), ("markets", "A|B"), ("list", "A'B"), ("number", "1; id"), ("number", "-1"), ("token", "a b"),
    ("date", "2026-12-19; id"),
])
def test_check_input_rejects_unsafe_values_without_echoing_them(kind, value):
    r = _check("the_field", kind, value)
    assert r.returncode == 1
    assert "the_field" in r.stderr and kind in r.stderr
    assert value.strip() not in (r.stdout + r.stderr)


def test_every_real_market_and_ticker_name_passes_its_check():
    """The real universe, not an invented list: a character set that rejects a real name blocks a real dispatch."""
    from run_hvf_report import UNIVERSE
    names = {t for v in UNIVERSE.values() for t in v}
    assert len(UNIVERSE) > 10 and len(names) > 1000
    assert _check("markets", "markets", ",".join(UNIVERSE)).returncode == 0
    assert _check("tickers", "list", " ".join(sorted(map(str, names)))).returncode == 0


def test_check_input_refuses_an_unknown_kind():
    r = subprocess.run([_bash(), os.path.join(ROOT, CHECK), "f", "nope", "x"], capture_output=True, text=True)
    assert r.returncode == 2 and "unknown kind" in r.stderr


def _run_data_quality_step(tmp_path, verify, lookup):
    """Run the workflow's real run: text under bash with a stub `python` that records its arguments."""
    step = [s for f, j, n, s in run_blocks() if f == "trading-data-quality.yml" and "run_data_quality_audit" in s["run"]][0]
    (tmp_path / "bin").mkdir()
    stub = tmp_path / "bin" / "python"
    stub.write_text('#!/usr/bin/env bash\necho "$@" >> "$STUB_OUT"\n')
    stub.chmod(0o755)
    env = {"PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}", "STUB_OUT": str(tmp_path / "out.txt"),
           "IN_VERIFY_EPICS": verify, "IN_LOOKUP_EPICS": lookup}
    for k in ("HOME", "SYSTEMROOT", "TEMP", "TMP"):
        if k in os.environ:
            env[k] = os.environ[k]
    return subprocess.run([_bash(), "-e", "-c", step["run"]], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


def test_data_quality_step_passes_a_ticker_list_through(tmp_path):
    r = _run_data_quality_step(tmp_path, "AAA BBB.L", "")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "out.txt").read_text().split() == ["run_data_quality_audit.py", "--verify-epic", "AAA", "BBB.L"]


def test_data_quality_step_refuses_a_command_in_either_list(tmp_path):
    marker = tmp_path / "pwned"
    for sub, (verify, lookup) in (("v", ("AAA; touch " + marker.as_posix(), "")), ("l", ("", "$(touch " + marker.as_posix() + ")"))):
        d = tmp_path / sub
        d.mkdir()
        r = _run_data_quality_step(d, verify, lookup)
        assert r.returncode == 1, r.stderr
        assert "rejected" in r.stderr and ("verify_epics" if verify else "lookup_epics") in r.stderr, r.stderr
        assert not marker.exists()
        assert not (d / "out.txt").exists()
