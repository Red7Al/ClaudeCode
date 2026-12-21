"""P-200 independent review (test-specialist, 2026-12-19): run every workflow step that takes a dispatch input
through env: under bash -e, the way the runner's default shell does, with a stub `python` that records its argv.

Holds three things the static checks in test_workflow_input_injection.py do not:
  - each step builds the same command line it built before P-200 for real input values (the
    ${IN_X:+--flag "$IN_X"} and $( [ "$IN_X" = "true" ] && echo --flag ) forms included);
  - a hostile value in any input never runs a command and never writes a line into $GITHUB_ENV;
  - every free-text input is checked by .github/scripts/check_input.sh in its job, before it is used.
No test here holds a real ticker, id or secret."""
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
CHECK = ".github/scripts/check_input.sh"
REC, ARG = "\x1e", "\x1f"

# A boolean switch compared only with "true" -- a hostile value just reads as false, so it needs no check.
def _bool_test(var):
    return re.compile(rf'"\${var}"\s*=\s*"true"')
# A free-text input used without check_input.sh, and why that is safe: it is only ever expanded double-quoted.
UNCHECKED_ALLOWED = {("trading-setup-cronjobs.yml", "IN_TITLES")}


def _input_steps():
    out = []
    for f in WORKFLOWS:
        d = yaml.safe_load(open(f, encoding="utf-8"))
        for job, j in (d.get("jobs") or {}).items():
            for i, s in enumerate(j.get("steps") or []):
                ins = [k for k in (s.get("env") or {}) if k.startswith("IN_")]
                if ins and s.get("run"):
                    out.append((os.path.basename(f), job, i, s, ins))
    return out


STEPS = _input_steps()


def _bash():
    b = shutil.which("bash")
    if not b:
        pytest.skip("no bash")
    return b


def _run(tmp_path, step, values):
    """Run the step's real run: text. Unset inputs are '' (what the runner passes for an empty input)."""
    run = step["run"].replace("${{ github.event_name }}", "workflow_dispatch")
    assert "${{" not in run, "an expression is left in the run text"
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    stub = bindir / "python"
    stub.write_text('#!/usr/bin/env bash\n{ for a in "$@"; do printf \'%s\\037\' "$a"; done; printf \'\\036\'; } '
                    '>> "$STUB_OUT"\n', newline="\n")
    stub.chmod(0o755)
    out, genv = tmp_path / "argv.txt", tmp_path / "github_env"
    genv.write_text("")
    env = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "STUB_OUT": str(out), "GITHUB_ENV": str(genv)}
    for k in ("HOME", "SYSTEMROOT", "TEMP", "TMP"):
        if k in os.environ:
            env[k] = os.environ[k]
    for k in step["env"]:
        if k.startswith("IN_"):
            env[k] = values.get(k, "")
    r = subprocess.run([_bash(), "-e", "-c", run], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    calls = []
    if out.exists():
        calls = [c.split(ARG)[:-1] for c in out.read_text(encoding="utf-8").split(REC)[:-1]]
    return r, calls, genv.read_text(encoding="utf-8")


def _step(fname, needle):
    found = [s for f, j, i, s, ins in STEPS if f == fname and needle in s["run"]]
    assert len(found) == 1, (fname, needle, len(found))
    return found[0]


# (workflow, a string in the step's run text, inputs, the python argv it must build) -- the command lines the
# pre-P-200 expressions produced for the same inputs.
CASES = [
    ("trading-closing-window.yml", "closing_bar_capture", {}, ["closing_bar_capture.py"]),
    ("trading-closing-window.yml", "closing_bar_capture", {"IN_ALL": "false"}, ["closing_bar_capture.py"]),
    ("trading-closing-window.yml", "closing_bar_capture", {"IN_WINDOW": "30", "IN_ALL": "true"},
     ["closing_bar_capture.py", "--window", "30", "--all"]),
    ("trading-closing-window.yml", "closing_bar_capture", {"IN_ALL": "true"}, ["closing_bar_capture.py", "--all"]),
    ("trading-cron-watch.yml", "run_cron_watch", {"IN_DRY_RUN": "false", "IN_ALERT_OK": "false"},
     ["run_cron_watch.py"]),
    ("trading-cron-watch.yml", "run_cron_watch", {"IN_DRY_RUN": "true", "IN_ALERT_OK": "true",
                                                  "IN_STALE_AFTER_DAYS": "2.5"},
     ["run_cron_watch.py", "--dry-run", "--alert-ok", "--stale-after-days", "2.5"]),
    ("trading-data-quality.yml", "run_data_quality_audit", {}, ["run_data_quality_audit.py"]),
    ("trading-data-quality.yml", "run_data_quality_audit", {"IN_LOOKUP_EPICS": "AAA BBB.L"},
     ["run_data_quality_audit.py", "--lookup-epic", "AAA", "BBB.L"]),
    ("trading-data-quality.yml", "run_data_quality_audit", {"IN_VERIFY_EPICS": "AAA", "IN_LOOKUP_EPICS": "BBB"},
     ["run_data_quality_audit.py", "--verify-epic", "AAA"]),
    ("trading-fundamentals-precompute.yml", "run_fundamentals_precompute", {"IN_LIMIT": "5", "IN_DRY_RUN": "true"},
     ["run_fundamentals_precompute.py", "--limit", "5", "--dry-run"]),
    ("trading-instrument-dossier.yml", "instrument_dossier.py", {"IN_TICKER": "AAA.L BBB"},
     ["instrument_dossier.py", "AAA.L", "BBB"]),
    ("trading-lwr-watchdog.yml", "run_lwr_watchdog", {"IN_MAX_AGE": "5", "IN_DRY_RUN": "true"},
     ["run_lwr_watchdog.py", "--max-age", "5", "--dry-run"]),
    ("trading-mcap-backfill.yml", "mcap_backfill", {}, ["mcap_backfill.py"]),
    ("trading-mcap-backfill.yml", "mcap_backfill", {"IN_TICKERS": "AAA,BBB CCC"},
     ["mcap_backfill.py", "--tickers", "AAA,BBB CCC"]),
    ("trading-price-audit.yml", "price_audit", {}, ["price_audit.py"]),
    ("trading-price-audit.yml", "price_audit", {"IN_TICKERS": "AAA,BBB", "IN_BACKFILL_DAYS": "1100"},
     ["price_audit.py", "--backfill", "1100", "--tickers", "AAA,BBB"]),
    ("trading-price-refresh.yml", "price_audit", {"IN_TICKERS": "AAA BBB"},
     ["price_audit.py", "--tickers", "AAA", "BBB"]),
    ("trading-quality-reports.yml", "quality_report.py", {"IN_ARGS": "--daily"}, ["quality_report.py", "--daily"]),
    ("trading-scanner-snapshot.yml", "publish_scanner_snapshot", {"IN_MARKETS": "", "IN_REFRESH_ID": "123"},
     ["publish_scanner_snapshot.py", "--build", "--markets", "", "--source", "github-actions", "--refresh-id", "123"]),
    ("trading-scanner-snapshot.yml", "publish_scanner_snapshot",
     {"IN_MARKETS": "S&P 500,NSE (India)", "IN_REFRESH_ID": HEX32},
     ["publish_scanner_snapshot.py", "--build", "--markets", "S&P 500,NSE (India)", "--source", "github-actions",
      "--refresh-id", HEX32]),
    ("trading-sector-backfill.yml", "sector_cache", {"IN_FORCE": "true"}, ["sector_cache.py", "--force"]),
    ("trading-sector-backfill.yml", "sector_cache", {"IN_FORCE": "false"}, ["sector_cache.py"]),
    ("trading-setup-cronjobs.yml", "--repair", {"IN_TITLES": "Data Quality Audit,HVF Orders"},
     ["setup_cronjobs.py", "--repair", "Data Quality Audit,HVF Orders"]),
    ("trading-state-audit.yml", "audit_trading_state", {}, ["audit_trading_state.py"]),
    ("trading-state-audit.yml", "audit_trading_state", {"IN_DATE": "2026-12-19"},
     ["audit_trading_state.py", "--date", "2026-12-19"]),
    ("trading-thread-precompute.yml", "run_thread_precompute", {"IN_LIMIT": "", "IN_DRY_RUN": "false"},
     ["run_thread_precompute.py"]),
    ("trading-winners-precompute.yml", "run_winners_precompute", {"IN_YEARS": "1,3"},
     ["run_winners_precompute.py", "--years", "1,3"]),
    ("trading-working-orders-report.yml", "working_orders_report", {"IN_DRY": "false"}, ["working_orders_report.py"]),
    ("trading-working-orders-report.yml", "working_orders_report", {"IN_DRY": "true"},
     ["working_orders_report.py", "--dry"]),
    ("trading-x-publish.yml", "publish_one_to_x", {"IN_LIST_RECENT": "20", "IN_DRY": "true"},
     ["publish_one_to_x.py", "--list-recent=20"]),
    ("trading-x-publish.yml", "publish_one_to_x", {"IN_LIST_RECENT": "0", "IN_DELETE_LEAD_IDS": "11,22"},
     ["publish_one_to_x.py", "--delete-leads=11,22"]),
    ("trading-x-publish.yml", "publish_one_to_x", {"IN_LIST_RECENT": "0", "IN_TOP_PER_MARKET": "2",
                                                   "IN_DRY": "true", "IN_FORCE": "true"},
     ["publish_one_to_x.py", "--top-per-market=2", "--dry"]),
    ("trading-x-publish.yml", "publish_one_to_x",
     {"IN_LIST_RECENT": "0", "IN_TOP_PER_MARKET": "0", "IN_TICKER": "AAA", "IN_DRY": "true", "IN_FORCE": "true",
      "IN_NO_REGISTER": "true", "IN_SLACK_ONLY": "true"},
     ["publish_one_to_x.py", "AAA", "--dry", "--force", "--no-register", "--slack-only"]),
]


@pytest.mark.parametrize("fname,needle,values,argv", CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_each_step_builds_the_command_line_it_built_before(tmp_path, fname, needle, values, argv):
    r, calls, genv = _run(tmp_path, _step(fname, needle), values)
    assert r.returncode == 0, r.stderr
    assert calls == [argv]


def test_every_changed_input_step_has_a_command_line_case():
    covered = {c[0] for c in CASES} | {"trading-spotlight.yml"}
    assert {f for f, j, i, s, ins in STEPS} <= covered


def test_spotlight_writes_the_checked_ticker_into_github_env(tmp_path):
    r, calls, genv = _run(tmp_path, _step("trading-spotlight.yml", "SPOTLIGHT_TICKER"), {"IN_TICKERS": "AAA,BBB"})
    assert r.returncode == 0, r.stderr
    assert genv == "SPOTLIGHT_TICKER=AAA,BBB\n"


PAYLOADS = ["A;touch {m}", "$(touch {m})", "A\nBASH_ENV={m}"]   # the backtick, pipe and quote cases are in
# test_workflow_input_injection.py's check_input.sh tests; three here keep this file under half a minute.


@pytest.mark.parametrize("payload", PAYLOADS)
@pytest.mark.parametrize("fname,job,idx,var", [(f, j, i, v) for f, j, i, s, ins in STEPS for v in ins],
                         ids=lambda x: str(x))
def test_a_hostile_input_never_runs_and_never_reaches_github_env(tmp_path, fname, job, idx, var, payload):
    step = [s for f, j, i, s, ins in STEPS if (f, j, i) == (fname, job, idx)][0]
    marker = (tmp_path / "pwned").as_posix()
    value = payload.format(m=marker)
    r, calls, genv = _run(tmp_path, step, {var: value})
    assert not os.path.exists(marker), "the input ran as a command"
    assert "BASH_ENV" not in genv and "touch" not in genv, genv
    checked = f'{CHECK} ' in step["run"] and f'"${var}"' in "".join(
        ln for ln in step["run"].splitlines() if CHECK in ln)
    if checked:
        assert r.returncode == 1 and not calls, (r.returncode, calls)
        assert "rejected" in r.stderr and value.strip() not in r.stderr


def test_every_free_text_input_is_checked_in_its_job_before_it_is_used():
    """A free-text input either goes through check_input.sh in an earlier or the same step of its job, or is
    allow-listed with the reason it is safe. Boolean switches compared only with "true" need no check."""
    bad = []
    for f in WORKFLOWS:
        d = yaml.safe_load(open(f, encoding="utf-8"))
        name = os.path.basename(f)
        for job, j in (d.get("jobs") or {}).items():
            checked = set()
            for s in j.get("steps") or []:
                run = s.get("run") or ""
                for ln in run.splitlines():
                    m = re.search(rf'{re.escape(CHECK)} \w+ \w+ "\$(IN_[A-Z_]+)"', ln)
                    if m:
                        checked.add(m.group(1))
                for var in [k for k in (s.get("env") or {}) if k.startswith("IN_")]:
                    uses = [ln for ln in run.splitlines() if f"${var}" in ln or "${" + var in ln]
                    free = [ln for ln in uses if CHECK not in ln and var in _bool_test(var).sub("", ln)]
                    if free and var not in checked and (name, var) not in UNCHECKED_ALLOWED:
                        bad.append((name, job, var, free))
    assert not bad, bad


def test_the_allowed_unchecked_inputs_are_only_used_double_quoted():
    for name, var in UNCHECKED_ALLOWED:
        d = yaml.safe_load(open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8"))
        runs = [s["run"] for j in d["jobs"].values() for s in j.get("steps") or []
                if var in (s.get("env") or {}) and s.get("run")]
        assert runs, (name, var)
        for run in runs:
            for m in re.finditer(rf"\$\{{?{var}\b", run):
                before = run[:m.start()]
                assert before.count('"') % 2 == 1, (name, var, run)


@pytest.mark.parametrize("kind", ["list", "markets", "token", "number", "date"])
@pytest.mark.parametrize("bad", ["A$B", 'A"B', "A\\B", "A*B", "A?B", "A[B]", "A{B}", "A~B", "A<B", "A>B", "A#B", "A!B",
                                 "A\rB", "A\tB", "A\nB", "A'B", "A`B", "A;B", "A|B"])
def test_check_input_refuses_every_shell_metacharacter_in_every_kind(kind, bad):
    """Each character the shell treats specially, put into an otherwise valid value of the kind (P-266 (b): number and
    date were only ever given letters, which they refuse anyway, so a `;` they allowed went unnoticed)."""
    from test_workflow_input_injection import _check
    ch = bad[1]
    base = {"number": "1", "date": "2026-12-19"}.get(kind, "a")
    value = ch + base[1:] if kind in ("number", "date") else base + ch + base
    assert _check("the_field", kind, base).returncode == 0, (kind, base)       # the base alone is valid
    r = _check("the_field", kind, value)
    assert r.returncode == 1, (kind, repr(value), r.returncode, r.stderr)


def _list_inputs():
    """Every (workflow, job, step index, input variable) whose check is the `list` or `listflag` kind: the inputs
    that are expanded unquoted into a command line."""
    out = []
    for f, j, i, s, ins in STEPS:
        for ln in s["run"].splitlines():
            m = re.search(rf'{re.escape(CHECK)} \w+ (list|listflag|markets|token) "\$(IN_[A-Z_]+)"', ln)
            if m:
                out.append((f, j, i, m.group(2), m.group(1)))
    return out


LIST_INPUTS = _list_inputs()


def test_the_unquoted_list_inputs_are_the_ones_this_file_expects():
    """Names the workflows the option-injection test below covers, so a new list input is a visible change."""
    assert sorted({f for f, j, i, v, k in LIST_INPUTS}) == [
        "trading-data-quality.yml", "trading-instrument-dossier.yml", "trading-mcap-backfill.yml",
        "trading-price-audit.yml", "trading-price-refresh.yml", "trading-quality-reports.yml", "trading-scanner-snapshot.yml",
        "trading-spotlight.yml", "trading-winners-precompute.yml", "trading-x-publish.yml"]


@pytest.mark.parametrize("payload", ["AAPL --x", "-x", "AAPL -x", "--x", "--build"])
@pytest.mark.parametrize("fname,job,idx,var,kind", LIST_INPUTS, ids=lambda x: str(x))
def test_a_list_input_cannot_add_an_option_to_the_command(tmp_path, fname, job, idx, var, kind, payload):
    """S1 (security, 2026-12-21): a word that begins with - would word-split into an extra argument of a job that
    holds IG and database secrets. The real step text must reject it before any command runs."""
    if kind in ("markets", "token") and not payload.startswith("-"):
        pytest.skip("markets and token are one quoted argument: only a leading - can make it an option")
    step = [s for f, j, i, s, ins in STEPS if (f, j, i) == (fname, job, idx)][0]
    r, calls, genv = _run(tmp_path, step, {var: payload})
    assert r.returncode == 1 and not calls, (r.returncode, calls)
    assert "rejected" in r.stderr and payload not in r.stderr


def _env_inputs_by_step():
    """(file, job, step name, env key, run text) for every workflow-level, job and step env value that reads an input or
    payload. "Reads" is the INPUT_EXPR2 test of test_workflow_input_injection.py (the word inputs or client_payload inside
    a ${{ }} expression), so inputs['x'], toJSON(inputs) and github.event.inputs[...] count too. A workflow-level or job
    variable is in every run of its scope: the run text is all of them."""
    from test_workflow_input_injection import injects
    out = []
    for f in WORKFLOWS:
        d = yaml.safe_load(open(f, encoding="utf-8"))
        name = os.path.basename(f)
        all_runs = "\n".join(str(s.get("run") or "") for j in (d.get("jobs") or {}).values() for s in j.get("steps") or [])
        for k, v in (d.get("env") or {}).items():
            if injects(v):
                out.append((name, "(workflow env)", "(all steps)", k, all_runs))
        for job, j in (d.get("jobs") or {}).items():
            jruns = "\n".join(str(s.get("run") or "") for s in j.get("steps") or [])
            for k, v in (j.get("env") or {}).items():
                if injects(v):
                    out.append((name, job, "(job env)", k, jruns))
            for i, s in enumerate(j.get("steps") or []):
                for k, v in (s.get("env") or {}).items():
                    if injects(v):
                        out.append((name, job, s.get("name") or f"step {i}", k, str(s.get("run") or "")))
    return out


def _unprefixed_uses(rows):
    return [(f, job, name, k) for f, job, name, k, run in rows
            if not k.startswith("IN_") and re.search(rf"\$\{{?{re.escape(k)}\b", run)]


def test_an_env_variable_that_reads_an_input_is_named_IN_or_never_used_in_the_run_text():
    """P-266 (d): only IN_ variables are run through the check and hostile-value tests above. A differently named
    variable holding an input would be used unchecked, so it must not appear in the step's script at all."""
    rows = _env_inputs_by_step()
    assert len(rows) > 20
    assert not _unprefixed_uses(rows)


@pytest.mark.parametrize("run", ['echo "$EXTRA"', 'echo "${EXTRA}"', "echo $EXTRA", "x=${EXTRA}y"])
def test_the_unprefixed_scan_flags_each_form_of_use_alone(run):
    assert _unprefixed_uses([("f", "j", "s", "EXTRA", run)]) == [("f", "j", "s", "EXTRA")]


@pytest.mark.parametrize("key,run", [("IN_X", 'echo "$IN_X"'), ("EXTRA", "echo hi"), ("EXTRA", 'echo "$EXTRAS"'),
                                     ("IN_X", 'echo "${IN_X}"')])
def test_the_unprefixed_scan_passes_a_prefixed_or_unused_variable(key, run):
    assert _unprefixed_uses([("f", "j", "s", key, run)]) == []
