"""Owner 2026-10-23 ("yes"): the weekly backup no longer dumps price_history's rows -- most of every dump's egress,
and the table already has a verified full copy on IONOS (the price bars file). Its definition is still dumped and
checked, so a restore recreates the table.

P-132 (run 49179169722, 2026-12-13): the check piped pg_restore into `grep -q`, which exits at its first match while
pg_restore is still writing; under pipefail the step failed and the upload never ran. The tests below run the step's
own script with plain bash against a stub pg_restore and a stub ssh."""
import os
import shutil
import subprocess

import pytest
import yaml


def _dump_steps():
    wf = yaml.safe_load(open(".github/workflows/supabase-backup.yml", encoding="utf-8"))
    return [str(s.get("run", "")) for job in wf["jobs"].values() for s in job["steps"]]


def test_price_history_rows_are_not_dumped():
    dump = next(r for r in _dump_steps() if "pg_dump \\" in r)
    assert "--exclude-table-data=public.price_history" in dump
    assert "--exclude-table " not in dump and "-T " not in dump      # the definition stays


def test_the_check_requires_the_price_history_definition():
    check = next(r for r in _dump_steps() if "pg_restore --list" in r)
    assert '" TABLE public price_history "' in check


PG_RESTORE = "/usr/lib/postgresql/17/bin/pg_restore"
DEFINITION = "215; 1259 16385 TABLE public price_history postgres"
DATA = "4000; 0 16390 TABLE DATA public working_orders postgres"


def _bash():
    for cand in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash")):
        if cand and os.path.isfile(cand) and "system32" not in cand.lower():
            return cand
    return None


def _stub(path, body):
    path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8", newline="\n")
    path.chmod(0o755)


def _check_and_install(tmp_path, listing, restore_exit=0):
    """Run the workflow step as Actions would (bash -e). `listing` is what the stub `pg_restore --list` prints."""
    bash = _bash()
    if not bash:
        pytest.skip("no bash")
    fake = tmp_path / "bin"
    fake.mkdir()
    (tmp_path / "listing.txt").write_text("\n".join(listing) + "\n", encoding="utf-8", newline="\n")
    _stub(fake / "pg_restore", f'cat "$LISTING" || exit 1\nexit {restore_exit}\n')
    _stub(fake / "ssh", 'cat >/dev/null\necho "${@: -1}" >> "$SSH_LOG"\n')
    script = next(r for r in _dump_steps() if "pg_restore --list" in r)
    assert PG_RESTORE in script
    # The PATH is set inside the script: Git Bash puts its own /usr/bin first, so the real ssh would win over the stub.
    script = 'export PATH="$PWD/bin:$PATH"\n' + script.replace(PG_RESTORE, "pg_restore")
    (tmp_path / "step.sh").write_text(script, encoding="utf-8", newline="\n")
    (tmp_path / "supabase-X.dump").write_bytes(b"dump")
    env = dict(os.environ, stamp="X", RUNNER_TEMP=".", IONOS_SSH_KEY="k", IONOS_PORT="22", IONOS_USER="u",
               IONOS_HOST="stub.invalid", LISTING="listing.txt", SSH_LOG="ssh.log")
    run = subprocess.run([bash, "-e", "step.sh"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    log = tmp_path / "ssh.log"
    return run, (log.read_text(encoding="utf-8") if log.exists() else "")


def test_a_long_listing_with_an_early_match_is_installed(tmp_path):
    # Far more than a pipe holds after the match, so a reader that stops early breaks the writer.
    listing = ["; Archive created", DEFINITION, DATA] + [f"{i}; 0 0 ACL public t{i} postgres" for i in range(20000)]
    run, ssh = _check_and_install(tmp_path, listing)
    assert run.returncode == 0, run.stderr
    assert "20002 entries, 1 tables with data" in run.stdout
    assert "mv -f /home/www/data/backups/supabase-X.dump.new" in ssh


@pytest.mark.parametrize("listing, cause", [
    (["; Archive created", DEFINITION], "dump holds no table data"),
    (["; Archive created", DATA], "dump lacks the price_history table definition"),
])
def test_a_bad_dump_is_refused_with_its_cause_and_not_uploaded(tmp_path, listing, cause):
    run, ssh = _check_and_install(tmp_path, listing)
    assert run.returncode != 0
    assert cause in run.stderr
    assert ssh == ""


def test_an_unreadable_dump_is_refused_with_its_cause_and_not_uploaded(tmp_path):
    run, ssh = _check_and_install(tmp_path, ["; Archive created", DEFINITION, DATA], restore_exit=1)
    assert run.returncode != 0
    assert "pg_restore --list could not read supabase-X.dump" in run.stderr
    assert ssh == ""
