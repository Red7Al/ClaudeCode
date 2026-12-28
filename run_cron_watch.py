#!/usr/bin/env python
"""Tell somebody when a scheduled job fails, and tell them again when it recovers.

WHY THIS EXISTS. On 2026-09-21 the owner asked "the scheduled job for Morning Chain has failed - is this
managed without my input?" It was not. That job had failed on 15, 16, 17, 18 and 21 September and
nothing reached anyone. MEASURED the same day: only 5 of 61 workflows carry any failure or alert step,
and the Morning Chain is not one of them.

IT IS NOT A DETECTION PROBLEM. hvf_web/scheduled_jobs.py ALREADY pulls every registered job's run stats
from the GitHub Actions API to back the admin "Scheduled Jobs" tab -- last_status, last_time, failure
counts, the lot. What was missing is that nobody is TOLD. A page you have to visit is exactly the
"nobody reads a green cron page" failure this repository already records against the GH_PAT expiry that
went unnoticed for eight weeks. So this reuses that module rather than writing a second Actions client.

WHY ONE WATCHER RATHER THAN `if: failure()` IN EVERY WORKFLOW. Fifty-six workflows would each need the
step, every future workflow would need someone to remember it, and a workflow that never RAN AT ALL --
the failure mode that hid the expired PAT -- emits no failure event to hang a step on. One watcher over
the registry covers all three cases and cannot be forgotten on a new job.

RECOVERY IS REPORTED TOO (owner 2026-09-19, P-10: "if we have a failed cron job and the next one
succeeds, it would be good to get an email confirmation that we have moved from fail to success").
That needs memory, so the last seen status per job is kept in web_json_store under `cron_watch_state`.

DELIBERATELY NOISY ONLY ON CHANGE. It alerts when a job ENTERS failure and when it LEAVES failure, not
on every pass over a job that is still broken -- an alert that arrives every thirty minutes about a
known failure is one people filter, and then the next real one is filtered too.

AND THAT IS EXACTLY HOW IT WENT WRONG (fixed 2026-09-25, owner: "scheduled jobs are failing so often").
Two defects, both of them in the staleness check rather than in anything it watched:

  1. ONE FLAT THRESHOLD FOR EVERY SCHEDULE. Age was compared against 3 days regardless of how often the
     job is meant to run. MEASURED: 19 of the 38 registered jobs normally go 3 days or more between runs,
     so half the registry was eligible to be reported stale while perfectly healthy. Five weekly Sunday
     jobs were reported every Thursday through Saturday. The threshold now comes from the job's own cron
     interval -- see cron_spec.stale_after_days.
  2. THE STALE BRANCH IGNORED THE RULE THE PARAGRAPH ABOVE SETS OUT. `newly_failing` and `recovered` were
     change-gated; `stale` alerted on every pass. Combined with (1) and an hourly schedule, MEASURED over
     the 31 hours to 2026-09-25T19:20Z: 31 runs, 31 failures, 31 emails, every one of them about five
     healthy jobs. The real finding in the same report -- Trading State Audit genuinely failing -- was
     buried underneath, which is precisely the outcome this docstring warned about.
"""

import argparse
import hashlib
import logging
import os
import time

import cron_spec

log = logging.getLogger("cron_watch")

STATE_KEY = "cron_watch_state"
ENABLED_KEY = "cron_job_enabled"        # cron-job.org enabled titles + when read (see _enabled_titles)
ENABLED_MAX_AGE = 6 * 3600
# GitHub's conclusions that mean "this did not work". 'cancelled' is included deliberately: the
# Morning Chain's 2026-09-19 run was cancelled, and a cancelled scheduled job is a job that did not do
# its work, whatever the reason.
FAIL = {"failure", "cancelled", "timed_out", "startup_failure", "action_required"}
OK = {"success"}


def _age_days(iso: str):
    """Days since an ISO-8601 timestamp, or None when it cannot be read.

    None means "do not judge" rather than "fine": a timestamp we cannot parse must not be silently
    treated as fresh, but nor should it raise and take the whole watch down.
    """
    if not iso:
        return None
    try:
        import datetime as _dt
        t = _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=_dt.timezone.utc)
        return (_dt.datetime.now(_dt.timezone.utc) - t).total_seconds() / 86400.0
    except Exception:
        return None


def _enabled_titles():
    """Titles of the jobs cron-job.org will actually FIRE, or None if that cannot be established.

    JUDGING A DISABLED JOB IS NOISE, AND NOISE IS HOW AN ALERT DIES. Measured 2026-09-21: 20 of the 43
    jobs on the account are disabled -- the session monitors among them, which CLAUDE.md records as
    deliberately off because WEB_BRIDGE is the only enabled execution source. A first pass without this
    filter reported 17 jobs "failing or stale", 15 of them off by design. An alert that cries wolf
    fifteen times gets filtered, and then the sixteenth one is filtered too.

    None means "could not tell", and the caller then judges everything rather than silently judging
    nothing -- failing towards a noisy alert beats failing towards no alert at all.
    """
    # AT MOST ONE cron-job.org READ PER 6 HOURS, shared by Cron Watch and Session Watchdog (2026-10-09).
    # cron-job.org allows 100 API requests a DAY (docs.cron-job.org/rest-api.html, "Limitations"). From
    # 2026-10-08 the watchdog called this on every run -- 132 runs a weekday -- so the quota was gone by
    # mid-afternoon; MEASURED 2026-10-09 15:05 a 429 made Cron Watch alert the 12 jobs that are off by
    # design. Which jobs are enabled changes only when someone changes it, so a 6-hour-old list is current.
    # A refused read falls back to the saved list however old: a stale list beats alerting disabled jobs.
    cached = {}
    try:
        import web_store
        cached = web_store.load_json_store(ENABLED_KEY) or {}
    except Exception as exc:
        log.warning("could not read the saved enabled list (%s)", exc)
    if cached.get("titles") and time.time() - float(cached.get("at") or 0) < ENABLED_MAX_AGE:
        return set(cached["titles"])
    try:
        import os
        import requests
        # CRONJOB_API_KEY is NOT in the environment: it lives in the encrypted Supabase secret store,
        # which db_pool decrypts into os.environ on import. Reading the variable without importing
        # db_pool first finds nothing and silently disables this filter -- which is exactly what
        # happened on the first run here, and is the same trap setup_cronjobs.py --status falls into.
        try:
            import db_pool            # noqa: F401  -- imported for its secret-store bootstrap
        except Exception as exc:
            log.warning("secret-store bootstrap unavailable (%s)", exc)
        key = os.environ.get("CRONJOB_API_KEY", "")
        if not key:
            log.warning("no CRONJOB_API_KEY; cannot tell enabled jobs from disabled ones")
            return None
        r = requests.get("https://api.cron-job.org/jobs",
                         headers={"Authorization": f"Bearer {key}"}, timeout=20)
        r.raise_for_status()
        titles = {j.get("title") for j in (r.json().get("jobs") or []) if j.get("enabled")}
    except Exception as exc:
        if cached.get("titles"):
            log.warning("could not read cron-job.org enabled state (%s); using the list saved at %s",
                        exc, time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(cached.get("at") or 0)))
            return set(cached["titles"])
        log.warning("could not read cron-job.org enabled state (%s); judging every job", exc)
        return None
    try:
        import web_store
        web_store.save_json_store(ENABLED_KEY, {"at": time.time(), "titles": sorted(titles)})
    except Exception as exc:
        log.warning("could not save the enabled list (%s)", exc)
    return titles


def _load_doc() -> dict:
    try:
        import web_store
        return web_store.load_json_store(STATE_KEY) or {}
    except Exception as exc:
        log.warning("could not read %s (%s); treating every job as newly seen", STATE_KEY, exc)
        return {}


def _state() -> dict:
    """Last seen status per job title. {} when unavailable -- a missing state must not stop the alert."""
    return _load_doc().get("statuses") or {}


def _stale_titles() -> set:
    """Titles that were already reported stale last run, so we do not report them again every hour."""
    return set(_load_doc().get("stale") or [])


def _save_state(statuses: dict, stale: set = None) -> bool:
    try:
        import web_store
        return bool(web_store.save_json_store(
            STATE_KEY, {"built_at": time.time(), "statuses": statuses,
                        "stale": sorted(stale or ())}))
    except Exception as exc:
        log.error("could not save %s: %s", STATE_KEY, exc)
        return False


def _notify(subject: str, body: str, reserved: bool = False) -> bool:
    """Slack AND email, independently. Either channel failing must not suppress the other. True only when the email
    went: the caller then records the change as told, else it is tried again next run (P-160). reserved: may use the
    alert places kept back from ordinary alerts."""
    try:
        import notify
        notify.alert_system_error(session="Scheduled", component="cron-job.org / GitHub Actions",
                                  summary=subject, detail=body, email=False)   # emailed below
    except Exception as exc:
        log.error("Slack alert failed: %s", exc)
    try:
        import notify
        if notify._email_alert(subject, body, bucket="cron_watch_emails", kind="cron_watch", reserved=reserved):
            return True
        log.warning("the email alert did not go (the cause is logged above); it is tried again next run")
    except Exception as exc:
        log.error("email alert failed: %s: %s", type(exc).__name__, exc)
    return False


def _names(titles) -> str:
    return ", ".join(sorted(titles))


def _subject(text: str) -> str:
    """An email subject of at most 200 characters; a cut one keeps a fingerprint of the whole, so two different
    lists of jobs are never taken for the same alert."""
    if len(text) <= 200:
        return text
    return f"{text[:185]}... [{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}]"


def _keep(now: dict, previous: dict, title: str) -> None:
    """Put back the status last reported for a job, so this change is still new next run."""
    if title in previous:
        now[title] = previous[title]
    else:
        now.pop(title, None)


def check(dry_run: bool = False, alert_ok: bool = False, stale_after_days: float = None) -> int:
    """Compare every registered job's last run against what we saw last time.

    Returns the number of jobs CURRENTLY failing, so the watcher's own run goes red while anything is
    broken. A watcher that reports a failure and then exits 0 is one more green tick hiding a problem.
    """
    from hvf_web import scheduled_jobs
    data = scheduled_jobs.get_jobs(force=True)          # force: a 30-minute cache would blunt this
    jobs = data.get("jobs") or []
    if not jobs:
        log.error("no jobs returned (%s); cannot judge anything", data.get("error") or "no error given")
        return 1

    enabled = _enabled_titles()
    previous, now = _state(), {}
    was_stale = _stale_titles()
    newly_failing, recovered, still_failing, stale = [], [], [], []
    newly_failing_titles, recovered_titles, newly_stale_titles = [], [], []
    stale_now, newly_stale = set(), []
    skipped = 0

    for j in jobs:
        title = j.get("raw_title") or j.get("title") or "?"
        # A disabled job is not expected to run or to succeed, so it is not news either way.
        if enabled is not None and title not in enabled:
            skipped += 1
            continue
        status = (j.get("last_status") or "-").lower()
        now[title] = status
        was = (previous.get(title) or "").lower()
        line = f"{title} — {status} at {j.get('last_time') or '?'} ({j.get('workflow') or '?'})"
        if status in FAIL:
            (newly_failing if was not in FAIL else still_failing).append(line)
            if was not in FAIL:
                newly_failing_titles.append(title)
        elif status in OK and was in FAIL:
            recovered.append(line)
            recovered_titles.append(title)
        # A JOB THAT STOPPED FIRING EMITS NO FAILURE AT ALL, and that is the failure mode that hid the
        # expired GH_PAT for EIGHT WEEKS -- the jobs did not fail, they simply never ran, and the page
        # stayed green. Found again 2026-09-21: Trading State Audit is scheduled Mon-Fri and cron-job.org
        # reported its last execution as 2026-09-18, having skipped Friday, while its last GitHub
        # conclusion sat there looking like ordinary news. Age is therefore checked SEPARATELY from
        # status: a stale success is not a success.
        #
        # THE THRESHOLD COMES FROM THE JOB'S OWN SCHEDULE, not from one flat number. A flat 3 days was
        # used until 2026-09-25, and MEASURED that day: 19 of the 38 registered jobs normally go 3 days
        # or more between runs, so half the registry could be called stale while perfectly healthy. Five
        # weekly Sunday jobs were, every Thursday to Saturday -- 31 consecutive red runs and 31 emails in
        # the 31 hours before this was fixed. A weekly job is stale at 3 days by construction.
        age_days = _age_days(j.get("last_time"))
        limit = (stale_after_days if stale_after_days is not None
                 else cron_spec.stale_after_days(j.get("cron") or ""))
        if age_days is not None and age_days > limit:
            stale_now.add(title)
            line = (f"{title} — last ran {age_days:.1f} days ago ({j.get('last_time')}), "
                    f"schedule '{j.get('cron') or '?'}' allows {limit:.1f}")
            stale.append(line)
            # Change-gated for the same reason `still_failing` is: the docstring above promises this
            # watcher is "deliberately noisy only on change", and the stale branch was the one place
            # that broke that promise, alerting on every pass over a known-stale job.
            if title not in was_stale:
                newly_stale.append(line)
                newly_stale_titles.append(title)

    log.info("%d jobs checked (%d skipped as disabled): %d newly failing, %d recovered, "
             "%d still failing, %d stale (%d newly)",
             len(jobs) - skipped, skipped, len(newly_failing), len(recovered),
             len(still_failing), len(stale), len(newly_stale))
    for line in newly_failing + recovered + still_failing + stale:
        log.info("  %s", line)

    if not dry_run:
        # FAILING and STOPPED RUNNING go in ONE email: with the database down a run gets one email only (P-160).
        subjects, bodies = [], []
        if newly_failing:
            subjects.append(f"FAILING: {_names(newly_failing_titles)}")
            bodies.append("These have just started failing:\n\n" + "\n".join(newly_failing)
                          + (f"\n\nStill failing from before:\n" + "\n".join(still_failing) if still_failing else ""))
        if newly_stale:
            subjects.append(f"STOPPED RUNNING: {_names(newly_stale_titles)}")
            bodies.append("These have not run recently enough for their own schedule. A job that stops firing "
                          "emits no failure at all, so nothing else notices — this is the shape that hid an "
                          "expired GH_PAT for eight weeks:\n\n" + "\n".join(newly_stale)
                          + (f"\n\nStill stale from before:\n" + "\n".join(
                              l for l in stale if l not in newly_stale) if len(stale) > len(newly_stale) else ""))
        # A change whose email did not go is left unrecorded, so the next run sees it again.
        if subjects and not _notify(_subject("⚠ Scheduled jobs " + "; ".join(subjects)), "\n\n".join(bodies),
                                    reserved=True):
            for title in newly_failing_titles:
                _keep(now, previous, title)
            stale_now -= set(newly_stale_titles)
        if recovered and not _notify(_subject(f"✅ Scheduled jobs RECOVERED: {_names(recovered_titles)}"),
                                     "Back to success after failing:\n\n" + "\n".join(recovered)):
            for title in recovered_titles:
                _keep(now, previous, title)
        if alert_ok and not (newly_failing or recovered or still_failing or stale):
            _notify("✅ All scheduled jobs healthy", f"{len(jobs)} jobs, none failing.")
        # Save AFTER alerting: if the alert raises, the next run must still see the transition rather
        # than having quietly recorded it as already reported.
        _save_state(now, stale_now)

    # RED ONLY WHEN THERE IS SOMETHING NEW TO SAY (owner 2026-09-27: "the hourly job at 5 or 6 mins past
    # the hour is still failing").
    #
    # This used to return newly_failing + still_failing + stale, so the run stayed red for as long as any
    # job was broken. MEASURED 2026-09-27: the two red jobs were Morning Chain (cancelled Sat 03:30) and
    # Trading State Audit (failed Fri 22:30). Morning Chain runs `30 3 * * 1-6` and the audit
    # `30 22 * * 1-5`, so NEITHER can run again until Monday -- the watcher was going to fail every hour
    # for roughly 48 hours with nothing new wrong and no possible recovery in between. That is the alert
    # people filter, and then the next real one is filtered too, which this module's own docstring warns
    # about and which its alerting is already change-gated to avoid. The exit code was the one thing still
    # state-based, and it contradicted the rest of the design.
    #
    # Standing failures have NOT gone quiet: each was alerted when it started, is logged every pass, and is
    # on the admin Scheduled Jobs tab. What changes is that a known problem no longer cries every hour.
    return len(newly_failing) + len(newly_stale)


# ── New account requests (owner 2026-11-02: "when requests in for a new user - I would like an email alert -
# checking each day is fine"). Rides on this hourly job because it already emails and already remembers what it
# has told -- the same "tell once, on change" rule as the failure alerts. Its own state key, so the job-status
# document is never touched. A request is marked told ONLY after the email is accepted, so a failed send is
# retried next hour; a request approved or rejected drops out of the told list, so a later re-request alerts
# again. The requests themselves are web_users' pending list -- read through web_users, never re-derived.
REQUESTS_KEY = "account_request_alerts"


def check_account_requests(dry_run: bool = False) -> int:
    """Email the owner about pending account requests not yet reported. Returns how many were new."""
    import web_store
    from hvf_web import web_users
    pending = [r for r in web_users.list_requests() if r.get("name")]
    told = set((web_store.load_json_store(REQUESTS_KEY) or {}).get("told") or [])
    new = [r for r in pending if r["name"] not in told]
    still = {r["name"] for r in pending} & told        # forget approved/rejected names
    log.info("account requests: %d pending, %d new", len(pending), len(new))
    if new and not dry_run:
        lines = [f"- {r['name']} <{r.get('email', '')}> at {r.get('ts', '?')}"
                 + (f" -- note: {r['note']}" if r.get("note") else "") for r in new]
        body = ("New account request(s) on squeezescanner.cloud -- approve or reject in User Management:\n\n"
                + "\n".join(lines)
                + (f"\n\nAlso still waiting: {', '.join(sorted(still))}" if still else ""))
        # The request form is PUBLIC and unauthenticated, so everything in it is a stranger's text: escaped for the
        # HTML part (a note could otherwise carry a live link), and line breaks flattened out of the Subject (a
        # CR/LF there is refused by the mail library, which would fail every send and retry it forever). Test
        # specialist, 2026-11-02, both measured.
        import html as _html
        names = " ".join(", ".join(r["name"] for r in new).split())[:150]
        from trade_email import send_simple_email
        if not send_simple_email(subject=f"New account request: {names}", text=body,
                                 html="<pre>" + _html.escape(body) + "</pre>", kind="account_request"):
            log.error("account request email was not sent; will retry next run")
            return len(new)
        still |= {r["name"] for r in new}
    if not dry_run and still != told:
        web_store.save_json_store(REQUESTS_KEY, {"built_at": time.time(), "told": sorted(still)})
    return len(new)


# ── The IG reconciler's heartbeat (P-70, 2026-12-06). reconcile_fills runs inside the Closing Window job as a
# continue-on-error step, so a reconciler that fails every pass leaves that job GREEN and check() sees nothing. It is
# judged on its own record of the last pass that completed with no error.
RECONCILE_STATE_KEY = "reconcile_watch_state"
RECONCILE_QUIET_MINUTES = 60        # a pass every 10 minutes; this long without a good one is a fault


def _reconcile_slot(now):
    """The latest time at or before `now` the Closing Window was scheduled (*/10 5-20 UTC, Monday to Friday)."""
    import datetime as _dt
    t = now
    while t.weekday() >= 5 or t.hour < 5:
        t = (t - _dt.timedelta(days=1)).replace(hour=20, minute=50, second=0, microsecond=0)
    return t.replace(hour=20, minute=50, second=0, microsecond=0) if t.hour > 20 else t


def check_reconcile(dry_run: bool = False, now=None) -> int:
    """1 when the reconciler has newly stopped completing, else 0. Told once, and again when it recovers."""
    import datetime as _dt
    import reconcile_fills
    import web_store
    now = now or _dt.datetime.now(_dt.timezone.utc)
    slot = _reconcile_slot(now - _dt.timedelta(minutes=RECONCILE_QUIET_MINUTES))
    if slot < reconcile_fills._utc(reconcile_fills.LIVE_FROM) + _dt.timedelta(hours=5):
        return 0                                    # no pass was due yet
    readable, beat = web_store.read_json_store(reconcile_fills.HEARTBEAT_KEY)
    if not readable:                                # says nothing about the reconciler: remember nothing
        log.error("IG reconciler: heartbeat unreadable")
        if dry_run:
            return 0
        _notify("⚠ IG reconciliation could not be checked",
                "Its heartbeat could not be read from the database (the Cron Watch run log has the error), so "
                "whether passes are completing is unknown.", reserved=True)
        return 1
    beat = beat or {}
    last_ok = beat.get("last_ok")
    stale = not last_ok or (
        _dt.datetime.fromisoformat(last_ok) < slot - _dt.timedelta(minutes=30))
    told = bool((web_store.load_json_store(RECONCILE_STATE_KEY) or {}).get("told"))
    log.info("IG reconciler: last good pass %s%s", last_ok or "none", " -- STALE" if stale else "")
    if dry_run or stale == told:
        return 0
    if stale:
        cause = "; ".join(beat.get("errors") or []) or "no error was recorded: the passes are not running"
        went = _notify("⚠ IG reconciliation has STOPPED",
                f"No pass has completed since {last_ok or 'it was installed'} (one was due {slot:%Y-%m-%d %H:%M} "
                f"UTC). Fills and closes are not being recorded and mismatches are not being reported.\n"
                f"Last attempt: {beat.get('at') or 'none'}\nCause: {cause}\n"
                f"Job: Closing Window (trading-closing-window.yml), step reconcile_fills.py --apply",
                reserved=True)
    else:
        went = _notify("✅ IG reconciliation RECOVERED", f"A pass completed at {last_ok}.")
    if went:                                        # not told: tried again next run
        web_store.save_json_store(RECONCILE_STATE_KEY, {"built_at": time.time(), "told": stale})
    return 1 if stale else 0


# ── Database size (P-371, 2026-12-28). The free tier allows "500 MB" and nothing told anyone how near it was. Every
# database counts: Supabase's page sums them all. Read once a UTC day. Told on first reaching each level; a level is told again only after
# the size has fallen 1 point of the limit below it.
DB_SIZE_CHECK = "db_size"
DB_SIZE_LEVELS = (95, 98, 100)      # per cent of config.DB_SIZE_LIMIT_BYTES


def _database_sizes() -> list:
    """[(database, bytes)], largest first. Raises when the read fails or returns nothing: never a zero size."""
    from db_pool import get_db
    db = get_db()
    try:
        rows = db.run("select datname, pg_database_size(datname) from pg_database order by 2 desc, 1") or []
    finally:
        db.close()
    if not rows:
        raise RuntimeError("pg_database returned no rows")
    return [(str(name), int(size)) for name, size in rows]


def _db_size_text(sizes: list, limit: int, last: dict) -> str:
    """The email body. `last` is the stored record, or None when it could not be read."""
    total = sum(size for _name, size in sizes)
    lines = [f"- {name}: {size:,} bytes" for name, size in sizes]
    lines.append(f"Total: {total:,} bytes, {100 * total / limit:.2f}% of the {limit:,} byte limit")
    lines.append("")
    lines.append('Headroom (the plan says "500 MB" without saying which unit):')
    for reading, bound in (("500 MB = 500,000,000 bytes", limit),
                           ("500 MiB = 524,288,000 bytes", limit // 1_000_000 * 1_048_576)):
        left = bound - total
        lines.append(f"- {reading}: {left:,} bytes left" if left >= 0 else f"- {reading}: OVER by {-left:,} bytes")
    lines.append("")
    if last is None:
        lines.append("Change since last email: unknown, the record of it could not be read.")
    elif last.get("emailed_total") is None:
        lines.append("Change since last email: no earlier size email is recorded.")
    else:
        lines.append(f"Change since last email ({last.get('emailed_at')}): {total - int(last['emailed_total']):+,} bytes")
    lines.append("")
    lines.append("Deleting rows frees no space (docs/OPS_RUNBOOK.md, Database size).")
    return "\n".join(lines)


def check_db_size(dry_run: bool = False) -> int:
    """One reading a UTC day; a failed reading or an unsent email is tried again the next hour.
    1 when the size could not be checked, or an email that was due did not go; else 0."""
    import config
    import web_store
    readable, last = web_store.read_json_store(web_store.CHECK_KEY.format(DB_SIZE_CHECK))
    last = dict(last or {}) if readable else None
    read_today = str((last or {}).get("at", "")).startswith(time.strftime("%Y-%m-%d", time.gmtime()))
    if read_today and not last.get("unsent") and not dry_run:
        log.info("database size: already read today (%s): %s bytes", last["at"], last.get("total"))
        return 0
    try:
        sizes = _database_sizes()
    except Exception as exc:
        cause = f"{type(exc).__name__}: {exc}"
        log.error("database size could not be read: %s", cause)
        if not dry_run:
            _notify("⚠ Database size could not be checked",
                    "The size could not be read, so how near the database is to its limit is UNKNOWN.\n"
                    f"Cause: {cause}", reserved=True)
        return 1
    limit = config.DB_SIZE_LIMIT_BYTES
    total = sum(size for _name, size in sizes)
    told = set((last or {}).get("told") or [])
    kept = {level for level in told if total * 100 > limit * (level - 1)}          # the rest are re-armed
    due = {level for level in DB_SIZE_LEVELS if total * 100 >= limit * level} - kept
    text = _db_size_text(sizes, limit, last)
    log.info("database size: %s bytes, %.2f%% of the limit%s", f"{total:,}", 100 * total / limit,
             f"; alert due at {max(due)}%" if due else "")
    if dry_run:
        log.info("dry run, nothing sent or saved:\n%s", text)
        return 0 if readable else 1
    went = bool(due) and _notify(f"⚠ Database size has reached {max(due)}% of its limit", text, reserved=True)
    if not readable:        # which levels were told is unknown: never overwrite the record with a guess
        log.error("database size: the record of what was already emailed could not be read (cause above)")
        if due:
            return 0 if went else 1
        _notify("⚠ Database size check is incomplete",
                "The record of what was already emailed could not be read from the database (the Cron Watch run log "
                f"has the cause).\n\n{text}", reserved=True)
        return 1
    record = {**last, "total": total, "told": sorted(kept | due if went else kept),
              "unsent": bool(due) and not went}
    if went:
        record.update(emailed_total=total, emailed_at=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()))
    if not web_store.record_check(DB_SIZE_CHECK, record):
        log.error("database size: the result was not recorded (cause above); the next run judges from the old record")
    return 1 if due and not went else 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="report only; send nothing, save nothing")
    ap.add_argument("--alert-ok", action="store_true", help="also notify when everything is healthy")
    ap.add_argument("--stale-after-days", type=float, default=None,
                    help="override the per-schedule staleness threshold with one flat value for every "
                         "job (default: derive it from each job's own cron interval)")
    a = ap.parse_args()
    failing = check(dry_run=a.dry_run, alert_ok=a.alert_ok, stale_after_days=a.stale_after_days)
    try:
        check_account_requests(dry_run=a.dry_run)
    except Exception as exc:          # never let the request alert cost the failure alerts
        log.error("account request check failed: %s", exc)
    reconciler = 0
    try:
        reconciler = check_reconcile(dry_run=a.dry_run)
    except Exception as exc:
        log.error("IG reconciliation heartbeat check failed: %s", exc)
        _notify("⚠ IG reconciliation could not be checked", f"{type(exc).__name__}: {exc}", reserved=True)
        reconciler = 1
    size = 0
    try:
        size = check_db_size(dry_run=a.dry_run)
    except Exception as exc:
        log.error("database size check failed: %s: %s", type(exc).__name__, exc)
        if not a.dry_run:
            _notify("⚠ Database size could not be checked", f"{type(exc).__name__}: {exc}", reserved=True)
        size = 1
    if failing:
        log.error("%d job(s) NEWLY failing or stale", failing)
    if reconciler:
        log.error("IG reconciliation (not a scheduled job): newly stopped, or could not be checked")
    if size:
        log.error("database size (not a scheduled job): could not be checked, or its email did not go")
    return 1 if failing or reconciler or size else 0


if __name__ == "__main__":
    raise SystemExit(main())
