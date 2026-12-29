"""P-410: the Scanner Report email never goes out on a snapshot older than the morning's build.

Timestamps are copied from Morning Chain run 52441517261 (2026-12-29): the email job printed
"snapshot 2026-12-28T19:15:42.184752+00:00 2082 records" at 05:24, and the report job of the same run had
built 2026-12-29T05:21:15.283555+00:00.
"""
import datetime as dt
from pathlib import Path

import pytest
import yaml

import notify
import run_scanner_report_email as rse
import scanner_snapshot_store
import trade_email
import web_store
from hvf_web import server, web_users as wu

ROOT = Path(__file__).resolve().parent
EVENING = "2026-12-28T19:15:42.184752+00:00"
MORNING = "2026-12-29T05:21:15.283555+00:00"
AT_SEND = dt.datetime(2026, 12, 29, 5, 24, 8, tzinfo=dt.timezone.utc)


def _snap(generated):
    return {"generated_utc": generated, "records": [{"ticker": "X"}]}


@pytest.fixture
def run(monkeypatch):
    """main() at 05:24 on 29 December; returns what was emailed, alerted and logged to Batch Activity."""
    class _Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return AT_SEND
    out = {"sent": [], "alerts": [], "batch": []}
    monkeypatch.setattr(dt, "datetime", _Clock)
    monkeypatch.delenv("SCANNER_EMAIL_ONLY", raising=False)
    monkeypatch.delenv("SCANNER_SEED_CAUSE", raising=False)
    monkeypatch.setattr(wu, "list_users", lambda: [{"name": "A", "email": "a@example.com", "enabled": True}])
    monkeypatch.setattr(wu, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(rse, "screen_rows", lambda name: ([], False))
    monkeypatch.setattr(rse, "_load_sent", lambda name: None)
    monkeypatch.setattr(rse, "_save_sent", lambda *a, **k: True)
    monkeypatch.setattr(trade_email, "send_simple_email",
                        lambda *a, **k: out["sent"].append(k.get("recipients")) or True)
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: out["alerts"].append(a))
    monkeypatch.setattr(web_store, "append_batch", lambda source, text, **k: out["batch"].append(text))

    def go(snap, latest=MORNING):
        monkeypatch.setattr(server, "_load_snapshot", lambda: snap)
        if isinstance(latest, Exception):
            def meta():
                raise latest
        else:
            def meta():
                return {"generated_utc": latest} if latest else None
        monkeypatch.setattr(scanner_snapshot_store, "current_metadata", meta)
        return rse.main()
    out["go"] = go
    return out


def test_the_previous_evenings_snapshot_is_not_emailed_and_both_times_are_named(run):
    assert run["go"](_snap(EVENING)) == 1
    assert run["sent"] == []
    (alert,) = run["alerts"]
    assert EVENING in alert[3] and MORNING in alert[3]
    assert EVENING in run["batch"][0]


@pytest.mark.parametrize("latest", [MORNING, None, EVENING])
def test_this_mornings_snapshot_is_emailed(run, latest):
    """EVENING as the latest published: Storage refused the morning upload and the host has the only copy."""
    assert run["go"](_snap(MORNING), latest) == 0
    assert run["sent"] == [["a@example.com"]] and run["alerts"] == []


def test_yesterdays_snapshot_is_refused_even_when_nothing_newer_was_published(run):
    assert run["go"](_snap(EVENING), EVENING) == 1
    assert run["sent"] == [] and EVENING in run["alerts"][0][3] and "2026-12-29" in run["alerts"][0][3]


def test_a_snapshot_from_earlier_today_but_before_the_latest_build_is_refused(run):
    early = "2026-12-29T01:00:00+00:00"
    assert run["go"](_snap(early)) == 1
    assert run["sent"] == [] and early in run["alerts"][0][3] and MORNING in run["alerts"][0][3]


@pytest.mark.parametrize("snap,words", [
    ({"generated_utc": None, "records": []}, "missing, empty or unreadable"),
    ({"generated_utc": None, "records": [{"ticker": "X"}]}, "no readable build time"),
])
def test_no_usable_snapshot_is_alerted_and_fails_the_job(run, snap, words):
    assert run["go"](snap) == 1
    assert run["sent"] == [] and words in run["alerts"][0][3]


def test_an_unreadable_publication_record_is_named_and_nothing_is_sent(run):
    assert run["go"](_snap(MORNING), RuntimeError("pool full")) == 1
    assert run["sent"] == [] and "RuntimeError: pool full" in run["alerts"][0][3]


def test_the_alert_carries_the_fetch_steps_cause(run, monkeypatch):
    cause = "SSH to IONOS failed after 3 attempts (connection timed out): snapshot.json was not fetched"
    monkeypatch.setenv("SCANNER_SEED_CAUSE", cause)
    assert run["go"]({"generated_utc": None, "records": []}) == 1
    assert cause in run["alerts"][0][3]


def _workflow(name):
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def test_every_report_run_installs_its_snapshot_on_ionos_not_only_a_refused_upload():
    steps = _workflow("trading-hvf-report.yml")["jobs"]["run"]["steps"]
    names = [s.get("name") for s in steps]
    install = steps[names.index("Install this run's snapshot on IONOS")]
    assert install["if"] == "hashFiles('hvf_web/snapshot.json') != ''"
    assert install.get("continue-on-error") is True, "Supabase has it: a host failure must not stop the orders job"
    assert names.index("Run HVF daily report") < names.index("Install this run's snapshot on IONOS")


def test_the_email_job_sends_even_after_a_failed_fetch_so_the_cause_is_emailed():
    steps = _workflow("trading-scanner-report-email.yml")["jobs"]["email"]["steps"]
    seed = next(s for s in steps if s.get("id") == "seed")
    send = next(s for s in steps if s.get("name") == "Send the Scanner Report")
    assert seed["run"] == "bash .github/scripts/fetch_ionos_evening.sh snapshot.json hvf_web"
    assert seed["env"]["IONOS_SRC_DIR"].endswith("/hvf_web") and seed["continue-on-error"] is True
    assert send["env"]["SCANNER_SEED_CAUSE"] == "${{ steps.seed.outputs.fetch_cause }}"
    assert not send.get("continue-on-error")
