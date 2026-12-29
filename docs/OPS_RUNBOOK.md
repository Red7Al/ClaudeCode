# Ops runbook

_How to operate this system, and the traps that have actually bitten. Every command here was run on
2026-08-23; every number was measured rather than estimated._

Companion docs: `IONOS_DEPLOYMENT.md` (deployment detail), `docs/METHOD.md` (the method),
`docs/STATUS.md` (current state). Start at `CLAUDE.md`.

---

## Live access (who may log in to IG or write to the database)

`db_pool.live_access(what, write=True)` decides. **A process with nothing set reaches nothing (owner-approved
2026-12-05, P-24 safeguard 1):** no database connection is opened, no IG login is sent, no Supabase Storage call is made
and no email is sent.

| Where | Setting | Allowed |
|---|---|---|
| GitHub Actions (every workflow: scans, Order Bridge, schema, backfills, `trading-query.yml`) | `GITHUB_ACTIONS=true`, set by the runner | everything |
| The website on IONOS | `HVF_WEB_TIER=1`, set by `cgi-bin/app.py` | everything |
| A deliberate operator write or order run from a shell | `HVF_LIVE=1`, for that one command | everything |
| A deliberate read-only run from a shell | `HVF_LIVE=read`, for that one command | database reads (the session is set read-only), the IG login (`/session`), Supabase Storage GET |
| A developer or agent shell with nothing set | none | nothing: `LiveAccessRefused` before anything is sent |

Under `HVF_LIVE=read` every IG order write (`IGSession.post`, `delete`, `put`), every Storage write and every email
(`send_simple_email`, `send_trade_email` and the website's Gmail fallback, all through `trade_email.email_allowed`)
is refused, and a database write fails with Postgres's "cannot execute ... in a read-only transaction". Any other
`HVF_LIVE` value (`true`, `yes`, `0`) is refused and the message names the value. `app_secrets.load_secrets_into_env`
never copies `GITHUB_ACTIONS`, `HVF_WEB_TIER`, `HVF_LIVE` or `HVF_LIVE_STATE_TESTS` from the store into the environment
(each skipped key is logged by name).

Prefix the command, for that run only. **Never put `HVF_LIVE` in `.env`** and never export it in a shell profile. This is enforced: `live_access` first reads
`.env` (`dotenv.find_dotenv()`, on every call) and refuses, naming the key, if it sets any of `GITHUB_ACTIONS`, `HVF_WEB_TIER`,
`HVF_LIVE` or `HVF_LIVE_STATE_TESTS` (`app_secrets.NEVER_FROM_STORE`). The match ignores letter case (on Windows `hvf_live=1` sets `HVF_LIVE`; `app_secrets.is_process_switch`), and a `.env` that cannot be
read (not UTF-8, no permission) is refused, naming the cause: it cannot be shown to set no switch. The file read is the one in
`db_pool.py`'s folder, which is the one every `load_dotenv(override=True)` loads (`test_live_access` ratchet: no `load_dotenv` takes a path).
The check costs about 11 ms a call with a 60-line `.env` (the real one has about 20 lines; test-specialist measurement 2026-12-05).
Before releasing, read the IONOS `.env` over ssh
(read-only grep for those four names, any case): if it sets `HVF_WEB_TIER` the refusal would stop every website database read.
UNVERIFIED until the operator reports.

```bash
HVF_LIVE=1 ./.venv/Scripts/python.exe run_schema.py          # writes or orders
HVF_LIVE=read ./.venv/Scripts/python.exe get_epic_old_new.py # reads only
```

By hand `HVF_LIVE=1` is needed for anything that writes or places orders, and `HVF_LIVE=read` (or 1) for anything that only reads the database, logs in to IG or reads Storage: `run_schema.py`, `run_price_history_prune.py`,
`migrate_runtime_state_to_supabase.py --apply`, `migrate_secrets_to_supabase.py`, `mcap_backfill.py`,
`price_audit.py`, `run_data_quality_audit.py` (and `--lookup-epic` / `--verify-epic`), the `scripts/repair_*.py`
repairs, any report or job run locally, and a local web server (`hvf_web/run.bat`) that saves settings or places orders.
Some reads run schema DDL first
(`instrument_metrics.ensure_schema` outside the website), so they fail the same way and need `HVF_LIVE=1`.
`./deploy_ionos.sh` needs nothing (it opens no database or IG session). `verify_live_report.py` needs `HVF_LIVE=read`
(it reads the live payload; a tab that logs in to IG shows the refusal) -- UNPROVEN until the test-specialist runs it once
with nothing set and once with `read`. SQL typed into the Supabase editor (the order-hold blocks
below) does not pass through this gate.

`live_state` tests are skipped unless `HVF_LIVE_STATE_TESTS=1`; even then they reach nothing unless `HVF_LIVE=read` or
`HVF_LIVE=1` is also set.

---

## 1. Is everything healthy right now?

Four checks, all unauthenticated, ~30 seconds:

```bash
curl -s https://www.squeezescanner.cloud/api/build     # which build the API worker is RUNNING
curl -s https://www.squeezescanner.cloud/api/status    # snapshot freshness + scan progress
curl -s -o /dev/null -w '%{time_total}\n' https://www.squeezescanner.cloud/api/winners
gh run list -L 10                                      # recent scheduled jobs
```

| Check | Healthy | Not healthy |
|---|---|---|
| `/api/build` | `fingerprint` matches the last deploy | stale worker — see §2 |
| `/api/status` | `generated_utc` within ~24h | scan failing — see §4 |
| `/api/winners` | under ~3s | precompute missing — see §5 |

---

## 2. Deploying — and the trap that wastes an afternoon

```bash
ASSUME_YES=1 ./deploy_ionos.sh
```

**Static files always update; the Python API often does not** -- IONOS keeps the Flask module resident
and nothing can restart it. Why, and how `/api/build` proves which build is running: `IONOS_DEPLOYMENT.md`
§ The resident API worker. A fingerprint mismatch is a warning: wait for the recycle and re-check.

Two files under `data/` are deliberately overwritten by a deploy — `version_history.json` and
`build_id.json`, both generated by the build. The script aborts if the archive would touch any other
protected path.

---

## 3. When a scheduled job fails

The registry is `setup_cronjobs.py::JOBS` (cron-job.org → GitHub Actions `workflow_dispatch`).
**GitHub-native `schedule:` is banned** — never add one.

```bash
gh run list --workflow=<file>.yml -L 5
gh run view <id> --log | tail -50
gh workflow run <file>.yml --ref main          # re-run by hand
```

A green run is not proof the user-visible output is correct. Check where it actually lands.

Closing Window: a failed reconcile or closing-capture step lets the later steps run, then fails the run (P-88,
2026-12-17). A paused IG login does not fail the run: reconciliation then does not advance `last_ok`, so Cron Watch
emails that it has stopped, naming the pause. A refused runner (IG's block page), a heartbeat that cannot be read or
saved, any other reconcile error, a capture pass that fails as a whole, or one (not a dry run) in which every
instrument attempted raised an error does fail it; some instruments failing, a missing bar or too little history do
not. The run log ends each step with what happened (`PASS PAUSED` / `PASS FAILED` / `PASS COMPLETE`,
with the cause and counts), so read the log of a green run before assuming the pass ran.

### IG logins paused (`app_config` key `ig_login_pause:<account>`)

A refused login pauses every job's IG logins, with one email; the first accepted test login lifts it, with a second
email. The exception is IG's block page (see "IG's block page" below), which by itself stops only the runner it
refused. The wait before the next test login follows IG's latest refusal. For HTTP 403
`error.public-api.exceeded-api-key-allowance` (IG's API-key request limit) it depends on how many such refusals there
have been in a row (`count` in the pause record; a record without one is 1): 5, 10, 20, 30, 30, 30 minutes after
refusals 1 to 6, then 115. A `count` that is not a whole number of 1 or more is taken as 1 and the value is logged.
For any other refusal it is 115 minutes. An accepted login, or any other refusal, starts the
count again. A change of refusal during a pause is logged, not emailed, with one exception below.

A pause made only of request-limit refusals sends its start email and its lift email at most once per UTC day each
(recorded in `app_config` key `alert_emails:<day>`); the rest are in the job log as `IG login pause email not sent: ... --
cause of the pause: ...`. The start email is never withheld by the daily alert limit (section 8); the lift email can be.
Two emails about such a pause are not limited per day:

- its first different refusal (for example a password refusal): one email naming the new cause and the next test login;
  later changes in the same pause are not emailed;
- its 7th refusal in a row (the move to 115 minutes, more than 2 hours refused): one "still paused" email, and that
  pause's lift email is then sent whatever has been sent that day.

A pause email that fails to send is in the job log as an error, `IG login pause email FAILED to send: ... -- cause of
the pause: ...`, with the sender's own failure above it; that email is not tried again.

A pause with any other refusal in it sends its lift email without the daily limit. How long IG's limit lasts is unproven
(P-86).

#### An aborted Order Bridge pass (P-288; owner 2026-11-14 and 2026-12-15)

When a pass stops before ordering (IG logins paused, IG or the database unreadable, the snapshot or report unreadable, no
trading profile, or any other error before the order loop), nothing is placed, the run exits 1 and the account holder is
emailed (`order_bridge._abort`):

- The public log has one line, `bridge: ABORTED before placing any order - <guard> guard: <cause class> (<error type>[,
  SQLSTATE <code>])`; guard is candidates, report, order history, working orders, positions, trading profile or duplicate.
  No error words and no ticker.
- The email lists the order details of each Scanner Report trigger (P-144 "A"); READY setups are only counted. Check IG's
  working orders and positions before placing any of them.
- The error's own words, masked (`log_mask.diagnostic`) and cut to 200 characters, are in the body only (P-145 "B"), and
  left out when the holder's address cannot be confirmed (the email then goes to the general list).
- One email a day per subject: the cause class plus a hash of the trigger and direction set, so a changed set is emailed
  again. Own bucket `bridge_abort_emails`, at most 3 a day (P-143 "C"), reserved, inside the daily total of 10 (section 8).
- Not sent: the log has an error with the count of triggers unordered. A withheld email is in `email_log` with its body; a
  send that FAILS records no body, so that order list is only rebuilt by a later pass.
- Not covered: a run that fails in the workflow before the pass starts still only posts to Slack (and is listed by Cron
  Watch), for example the dependency install, or a fetched snapshot refused as corrupt or older than 36 hours. A failed
  fetch is covered (next paragraph).

**The snapshot could not be fetched (P-348).** `.github/scripts/fetch_ionos_evening.sh` (also used by Thread
Precompute) tries a read that SSH could not make (ssh exit 255) 3 times, 15 s apart, 20 s connect timeout; nothing else
is retried and no order step is. Its exits, each with a fixed cause (never ssh's own words, host, user or path):

| Exit | Meaning |
|---|---|
| 2 | file name refused |
| 3 | the file is not on IONOS: run Scanner Snapshot Publish |
| 4 | SSH failed 3 times (network unreachable, timed out, refused, name, host key, login, closed, or not recognised) |
| 5 | the file could not be read on IONOS |
| 6 | what arrived is not valid JSON |

In the Order Bridge a failed snapshot fetch then runs its own step (`python -m hvf_web.order_bridge --fetch-failed`;
mail and database secrets only, the four `IG_*` names set to a literal placeholder): the account holder is emailed the
cause and that the candidates are unknown, so there is no order list. The subject carries the pass time, so each lost
pass is emailed, within the `bridge_abort_emails` cap of 3 a day. With the database down it still sends (general list if
the holder's address cannot be read).

#### IG's block page (P-127, owner 2026-12-14; `app_config` key `ig_login_pause:<account>:deny`)

Applies only to HTTP 403 with no errorCode and an HTML page titled exactly `Custom Deny Page for IG Sites`. Any other
refusal, including another title, a 401 or a 403 with an errorCode, pauses every job as above. Why IG refuses some
runners is unproven.

- **The refused runner** (run id, attempt and job in Actions; the host name elsewhere) sends no other login for 115
  minutes, for any account. Its later steps are told through `IG_RUNNER_DENIED` (written to `GITHUB_ENV`).
- **Its run fails**: a process that was refused, or blocked because its runner was, exits 1 even if its code carried
  on, and `auto_close_failed_opens.py` reports it as an error. Exception: `price_audit.py` (the Morning Chain's report
  jobs need that step), which carries on without the IG cross-check and notes `IG LOGIN REFUSED` or
  `IG REFUSED THIS RUNNER` in its audit row.
- **Other jobs carry on.** One email a day at most for single refusals (`alert_emails:<day>`), naming the job that did
  no IG work; later ones that day are in the job log as `IG login pause email not sent: ...`.
- **Every job pauses** for 115 minutes, with the usual start email saying why, when a second runner is refused with no
  accepted login in between (within 150 minutes), or on the third block page within 150 minutes, accepted logins or
  not. It also pauses if the block-page record cannot be read or written; the email names the cause.
- **A block page during a pause** never lifts or shortens it and keeps its reason: only the next test login moves (in
  a request-limit pause it also counts as one more refusal in a row).
- A refused run's own work is lost and not retried: an Order Bridge pass waits for the next one, and a same-day volume
  judgement can be missed if it was that exchange's last closing window. Two jobs refused at the same instant can be
  counted as one, so the pause of every job can come one refusal late.

---

## 4. Scanner snapshot / scan

A full scan is ~2 hours (yfinance rate limits, not code). `/api/status` reports `progress` while running.

```bash
gh workflow run trading-scanner-snapshot.yml --ref main
```

Supabase **Storage** has been returning 402 (a separate quota from the database). During the outage the
workflow seeds and publishes via IONOS instead. Publishing also re-warms the winners payloads (§5).

**The cause is now named by Supabase itself, not inferred (measured 2026-09-20).** An unauthenticated
request to Storage returns the reason in the body, so this needs no key and no dashboard login:

```bash
curl -s https://<project>.supabase.co/storage/v1/bucket/scanner-artifacts
# {"message":"Service for this project is restricted due to the following violations:
#   exceed_egress_quota. The project owner must upgrade their plan or remove spend caps
#   to restore service."}
```

Three things follow, and they are why "wait for it to clear" is not a plan:

- **It is a latched restriction, not a rolling meter.** It has held since 2026-08-16 and did not reset
  at the 1 September month boundary. It will not self-clear; it needs the account owner to upgrade the
  plan or lift spend caps.
- **It is Storage-only.** `/rest/v1/` and `/auth/v1/` answer a normal 401 for a missing key, and the
  Postgres session pooler is unaffected — which is why every database query in this repo still works.
  Do not read a working DB query as evidence that Storage is back.
- **No code change lifts it.** The gzip fix (§`_compress`, 10.6x, 2026-08-17) landed one day after the
  latch and cannot undo it. It should keep the restriction from recurring once service is restored —
  at the observed read rate that is roughly 1% of the 5 GB monthly allowance — but that is an
  *expectation*, not a measurement, and it stays unproven until Storage answers 200 again.

Note the publish never even attempts the upload: `publish_snapshot` calls `ensure_private_bucket()`
first, and a 402 is not "bucket missing", so it raises at that check. That is why the edge logs show
bucket and object GETs but zero POSTs — the log shape is a symptom of the precondition, not a second
fault to chase.

### What the outage actually costs you, learned the hard way on 2026-08-31

The outage itself was recorded here from the start. Three consequences were not, and they are the ones
that bit — the live site silently lost two weeks of data and 352 instruments.

1. **A green run does NOT mean Supabase was published.** The publish step carries
   `continue-on-error: true`, which rewrites its *conclusion* to `success`; only `outcome` holds the
   truth, and the gate fails only when *both* routes fail. Fourteen consecutive runs from 2026-08-16
   showed every step green while no row was written to `scanner_snapshot_versions`. The workflow now
   states which route carried each run, as a warning on the run summary. **To check the real state, ask
   the database, not the run:**

   ```bash
   ./.venv/Scripts/python.exe -c "from dotenv import load_dotenv; load_dotenv('.env');      import scanner_snapshot_store as s; print(s.current_metadata())"
   ```

   If `generated_utc` is older than today's scan, Supabase is behind and the IONOS copy is the only one.

2. **During the outage the newest snapshot exists in ONE place — the web host.** Supabase is not a
   restore point. The other copy is the evening snapshot each publish run keeps on IONOS outside the web
   root, `/home/www/data/evening/snapshot.json` (until 2026-10-21 the `scanner-snapshot` GitHub artifact,
   which is what the 30 August snapshot was recovered from; never again -- the repository is public).

3. **The web tier is remote-FIRST.** `scanner_snapshot_store.load_snapshot` used to overwrite the local
   file with whatever Supabase called current, with no recency check — so a worker restart replaced the
   good local snapshot with the two-week-old remote and served it. It now refuses a remote snapshot
   provably older than the local one, restores the local file (the pull has already overwritten it by
   then), drops the sidecar digest and logs at ERROR. Confirmed working in production on 2026-08-31.

**Symptom to recognise:** `/api/status` count drops (1,773 → 1,421) and the logged-out Performance tab
goes from ~2s to ~36s. The slowness is a *consequence*: precomputed winners payloads are keyed to the
live snapshot's `generated_utc`, so a snapshot that moves backwards invalidates every stored copy. The
cache is not broken — its key moved. Restore the snapshot and the speed returns on its own.

**To restore a snapshot to the host** (validate on the host before the move, and mind the permissions —
`umask 077` leaves it `-rw-------` where it must be `-rw-r--r--`):

```bash
ssh "$IONOS_USER@$IONOS_HOST" "umask 077; cp /home/www/data/evening/snapshot.json '$IONOS_DIR/hvf_web/.snapshot.tmp'"
ssh "$IONOS_USER@$IONOS_HOST" "set -eu; cd '$IONOS_DIR/hvf_web';   python3 -c \"import json;d=json.load(open('.snapshot.tmp'));print(d['generated_utc'],d['count'])\";   mv -f .snapshot.tmp snapshot.json; rm -f snapshot.json.supabase.json; chmod 644 snapshot.json"
```

---

## 5. Best Settings is slow

Building one winners window costs ~33s and the page requests two. They are precomputed:

```bash
gh workflow run trading-winners-precompute.yml --ref main
```

A stored payload is used **only** when the snapshot generation time recorded beside it matches the live
one and it is under a day old — so any new snapshot correctly invalidates it. That is why the warm-up also
runs at the end of the snapshot publish. A missed precompute makes the page slow, never wrong.

Measured 2026-08-23: 34.9s / 16.9s cold → **1.5s / 2.1s** served from the store.

---

## 6. Backfills — the "built but nothing runs it" class

Both existed for weeks before anything invoked them. Symptoms are blank columns, not errors.

**New instruments have no 52-week range / no history.** The daily refresh audits only a 30-day lookback,
so a new ticker can never accumulate a year. Run the one-off deep backfill, in batches of ~115 to stay
inside the 30-minute job timeout:

```bash
gh workflow run trading-price-refresh.yml --ref main -f backfill_days=1100 -f tickers="AAA,BBB,..."
```

_2026-08-23: 345 tickers, 257,968 bars, ~9 minutes total, coverage 14.2% → 100%._

**New instruments have no sector.** Now scheduled weekly (06:00 Sunday), but runnable on demand:

```bash
gh workflow run trading-sector-backfill.yml --ref main
```

_2026-08-23: 438 resolved, coverage 28.4% → 99.5%. FX, gilts, commodities, indices and investment trusts
legitimately have no GICS sector._

**New instruments have no market cap -- and then no order.** The weekly Market Cap Backfill (Sun 05:00 UTC) and sector
backfill (Sun 06:00) only cover the universe as it was that morning. With a min or max instrument value set, a ticker
with no `instrument_mcap` row is refused by the bridge ("instrument value is unavailable"), and the Best Settings
market-cap bands leave it out. So adding instruments is not finished until, the same day, you have run:

```bash
gh workflow run trading-mcap-backfill.yml --ref main -f tickers="AAA,BBB,..."
gh workflow run trading-sector-backfill.yml --ref main
```

_2026-11-08 (P-02, 98 tickers): `instrument_mcap` 1,864 -> 1,962 rows, `sector_cache` 2,097 keys, 98 of 98 non-blank.
The independent test review found the gap; the author had not run either._

**Neither takes effect on the site until a new snapshot is built** — sector is baked in at build time and
the 52-week map is cached against the snapshot timestamp.

---

## Order holds (`epic_lookup.order_hold`)

A non-null `order_hold` stops `get_epic` returning that ticker's epic: no new order, and no IG price read by anything
that asks `get_epic`. It also stops a WATCHING row being promoted to an IG order (`_promote_watching_order`, which
places from the row's stored epic): the row stays WATCHING and the account holder is emailed. Promotion also asks the
market gate first: a fail-closed or no-market refusal is emailed, a switched-off market is only logged (P-142). It is keyed on the ticker (3407.T shares 2502.T's epic and stays tradable). A pinned or
heuristic ticker returns before the hold is read, and amending an already-pending order is not blocked by it.

Order matters: run `trading-run-schema.yml` (adds the column) **before** deploying code that reads it -- without the
column every epic lookup raises and no order is placed.

The 2026-11-30 holds, set once by hand (never scheduled). One block, so anything but 8 rows rolls it all back:

```sql
DO $$
DECLARE n integer;
BEGIN
    UPDATE epic_lookup
       SET order_hold = '2026-11-30: stored IG epic not confirmed as this instrument; blocked until corrected'
     WHERE ticker IN ('2502.T', 'ABDN.L', 'FI', 'FLEX', 'M&M.NS', 'MEGP.L', 'STM', 'XRP');
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n <> 8 THEN
        RAISE EXCEPTION 'order_hold: expected 8 rows, matched %; rolled back', n;
    END IF;
END $$;
```

Release one ticker once its epic is corrected:

```sql
UPDATE epic_lookup SET order_hold = NULL WHERE ticker = '2502.T';
```

### Moving the held rows to `epic_lookup_removed` (quarantine)

A held row that is moved keeps its hold: `get_epic` and the WATCHING promotion also read uncleared
`epic_lookup_removed.order_hold`. Before it: run `trading-run-schema.yml` (adds that column; without it every epic lookup
raises), then deploy, and check that none of the eight is on a live order or position. After the move the screens and
jobs that read `epic_lookup` directly no longer name these tickers. By hand, once; one block, so anything but 8
inserted and 8 deleted rolls it all back:

```sql
DO $$
DECLARE
    t text[] := ARRAY['2502.T', 'ABDN.L', 'FI', 'FLEX', 'M&M.NS', 'MEGP.L', 'STM', 'XRP'];
    i integer;
    d integer;
BEGIN
    INSERT INTO epic_lookup_removed (ticker, epic, description, currency, market_type, last_seen, removed_at, reason, order_hold)
    SELECT ticker, epic, description, currency, market_type, last_seen, now(),
           '2026-11-30 quarantine: stored IG epic not confirmed as this instrument', order_hold
      FROM epic_lookup WHERE ticker = ANY(t) AND order_hold IS NOT NULL;
    GET DIAGNOSTICS i = ROW_COUNT;
    DELETE FROM epic_lookup WHERE ticker = ANY(t) AND order_hold IS NOT NULL;
    GET DIAGNOSTICS d = ROW_COUNT;
    IF i <> 8 OR d <> 8 THEN
        RAISE EXCEPTION 'quarantine: expected 8 inserted and 8 deleted, got % and %; rolled back', i, d;
    END IF;
END $$;
```

A moved ticker is released from the hold only by clearing its removed row. It is ordered again only once it also has a
stored or pinned epic: the order path does not search IG (below). Setting `order_hold` to NULL alone does not release
it: the removed-row block below still refuses it.

```sql
UPDATE epic_lookup_removed SET cleared_at = now(), cleared_note = 'why' WHERE ticker = '2502.T' AND cleared_at IS NULL;
```

### P-27 row move (BEZ.L, SDR.L, SNR.L; owner-approved 2026-12-04; run once)

`move_p27_epic_rows.py` moves those three `epic_lookup` rows to `epic_lookup_removed` (`cleared_at` null), in one
transaction. It refuses on an unread IG login, a login with a bound profile that IG was not asked about, any IG or database working order that is not finished, any position, or a
row count other than three. Run the dry run first; exit 0 is clear or moved, 2 refused, 1 a step failed.

```bash
HVF_LIVE=read ./.venv/Scripts/python.exe move_p27_epic_rows.py          # dry run, writes nothing
HVF_LIVE=1    ./.venv/Scripts/python.exe move_p27_epic_rows.py --apply
```

### Stored epics only at order time (`ig_shim.EPIC_STORED_ONLY`, P-407; P-96 D2 = A)

A ticker with no pinned epic and no `epic_lookup` row with an epic is not searched on IG by `get_epic` and gets no
epic: no order, and the reason reads `no IG epic is stored for this ticker, so IG was not searched at order time; it
needs a proven mapping first`. This applies to every `get_epic` caller (order sizing and placement, amends, the price
and data-quality audits, the X-pick feed), not only orders. A refused order is emailed to the account holder with the
order details; a pending order already recorded is left unchanged. The evidence search, `get_epic(store=False)`, still
searches. While `run_ig_listing_evidence.PROMOTE_WRITE` is off nothing writes a new `epic_lookup` row: a refused ticker
stays refused until instrument-master adds its proven row, and every instrument added to the universe needs that row.
A pinned heuristic epic that IG rejects is refused the same way. This is not proven-only ordering: a stored epic is used
whether or not the evidence job has proven it.

A market order the session monitors could not size is emailed to the account holder with the true cause and the order.
A closed position's price is IG's own: from the close confirmation (`close_trade`) or IG's history (the session and
commodity monitors). No market snapshot and no open price is put in its place; a true breakeven is recorded. With no
price, or a zero, nothing is written to `trade_log` (`close_price` and `pnl` cannot be empty) and the `positions` row is
kept and blocks new orders on that ticker. A monitor emails the account holder, then and when the database write fails
(`ig_shim.close_not_recorded`); `close_trade` itself only logs it. Reconcile Fills (Closing Window) normally records the
close from IG's history on its next weekday run. If the position is still listed after that, it needs a person.

When no address can be resolved for the account holder, these refused-order and unrecorded-close emails go to the global
list without deal references, sizes or prices; they give the first 8 characters of our user id and say to check the
holder's IG account. A no-epic or order-hold cause is quoted; any other cause is named by its class only.

### The removed-row block (`ig_shim.EPIC_REMOVED_ENFORCE`, enforced -- owner 2026-12-01)

A ticker with an uncleared `epic_lookup_removed` row (`cleared_at` null) and no cached or pinned epic is not searched on
IG and gets no epic: the reason names the removed epic, date and removal reason, and is emailed only when the ticker has
a live order or position. If the table cannot be read the ticker is refused too; the reason names the error type and the
run log's traceback holds the error. instrument-master releases a ticker with the statement above.

Not covered: a ticker that has an `epic_lookup` row again, a pinned or heuristic ticker, and a WATCHING row's promotion
(it places from its stored epic and checks only the order hold). The evidence search, `get_epic(store=False)`, is exempt,
so a refused ticker is still checked by the IG listing evidence job (an order hold still stops that search).

### Releasing a false refusal (a right epic judged wrong)

The name rules can refuse a right epic. Release it in code, never by editing the rules around one ticker. A confirmed
pair waives the NAME rules only: a refusal for the family, share type, Tokyo code or a depositary receipt is not released
this way (correct the stored row instead).

1. data-quality supplies the evidence: the stored `epic_lookup` row (ticker, epic, IG description), the company name,
   and why they are the same instrument.
2. Add the `ticker: epic` pair to `ig_shim._IDENTITY_CONFIRMED`, with that evidence in the comment, and a real-row test
   (`test_identity_sweep.py`). It applies to that exact pair only: the cache read, the IG search filter, the sweep and
   the price audit all waive the name rules for it.
3. If the row is already held, also set its `order_hold` to null (above) in the same change; a held row that is judged
   OK fails the sweep as a canary.

### Nightly identity sweep (Data Quality Audit)

Run log line: `Identity sweep: checked N of M: WRONG a, NAME_REVIEW b, UNVERIFIED c, OK d; could not check (Yahoo
unreachable) e; canaries x/y` (canaries are the held rows in both tables; x = those checked and not judged OK). A
"could not check" row is one whose Yahoo name lookup did not happen (unreachable or rate limited) and that the epic
code rules alone do not condemn: never a finding. The run still saves and emails its findings, then **fails** when
a canary is OK, N + e < M, UNVERIFIED plus could-not-check rose above the previous run (`web_json_store` key `identity_sweep`; usually Yahoo
unreachable), a hold could not be written, or those counts could not be read or saved.

Automatic holds: `ig_shim.IDENTITY_AUTO_HOLD`, **off** until the test specialist and the owner have seen the list it
would hold. Off, the log says `WOULD set order_hold`. Nothing deletes an `epic_lookup` row either way. A right epic that
is flagged: "Releasing a false refusal" above.

### Nightly price check (Data Quality Audit, Yahoo against IG)

A ticker whose IG price read is refused or unanswered is **could not check** (P-300): it gets no `data_quality_log`
row, so a later run picks it up first, and it is counted in "N could not be checked". The sweeps still run and the
findings are still saved, then the run **fails** with `price check FAILED: N of M tickers not checked, IG price read
failed (cause)`; the cause is IG's HTTP status and `errorCode` (`...exceeded-account-historical-data-allowance` = the
weekly price allowance is spent), or the error type when IG did not answer. `NO_IG_DATA` now means only that IG
answered with no candles. A GitHub run log does not name the tickers; the first 10 are in the admin Batch Activity row.

---

## IG listing evidence (`ig_listing_evidence`)

`run_ig_listing_evidence.py` (cron-job.org "IG Listing Evidence", `45 0 * * 0,2-6`) records what IG says about every
scanned ticker, one row per (ticker, epic): the code in use (pin, heuristic pin or `epic_lookup` row) read from IG
(`listed`, or `code_unknown` on a 404), or with no code a search (`found` is then read the same way; `not_found`;
`refused`, with what IG returned in `why`). Read-only on IG; writes `ig_listing_evidence` (and, only with the
promotion write switch on, new `epic_lookup` rows: below).

`verdict` is `proven` only when `ig_shim.identity_verdict` answers PROVEN (P-204, 2026-12-18): `_wrong_market` passes;
the name rule `name_confirmed(proof=True)` passes (the strict name match against Yahoo's name after the proof
normalisations -- abbreviations, trust words, run-together initials, whole legal phrases, and an IG venue tag that agrees
with the ticker's suffix -- or the code is the ticker's own, with IG's country code for its suffix (`_SUFFIX_COUNTRY`) or a
plain US share's, and the names pass the lenient match; a missing or symbol-only name is UNVERIFIED; equal strings count
as possibly copied only on the website, whose name is the scan's stored one); IG's instrument type is
the one expected for our market (`IG_TYPES`: FX, Crypto, Indices, Commodities; all others SHARES); IG's mid is within
8% of the LATEST of at least 5 stored closes that are not a flat series and whose highest is at most 1.5x the lowest, at
the scale IG's first currency fixes (GBP: 1, otherwise 100; `ig_shim._proof_price`; the cause of a refusal is in `why`;
`matched_close`, `price_scale`); and `listing_ok`: the code is shown not to expire (its fourth part is one of DAILY, CFD, CASH, TODAY, USS, the forms measured; any other
part is refused and named, so dated .AX contracts such as SEP and DEC are not proof)
and IG's market status is not OFFLINE (`ig_shim.listing_refusal`; a row checked before the column existed has none, and
none is not proof). Before the expiry and status rules `listing_refusal` also asks whether the code family can prove the
ticker (`proof_family_refusal`, P-417, fails closed): an index takes `IX.D.`; a suffixed ticker takes its suffix's
families (`_SUFFIX_FAMILY`), and a suffix with none (.SS, .SZ, .NS, .BO, .MI, .IR) is never proven; a plain US ticker
takes a US share family. The order path (`get_epic`) uses none of the `listing_ok` rules; `_wrong_market` applies to both
(P-417: a family is one exchange's and refused for any other ticker; a .DE ticker ending 3 is a preference share and an
IG name saying (Ord) is refused, else the code must be the ticker's, with or without GY, or the name say preference; a
"depositary receipt/interest/share" name is refused for a suffixed ticker). A pin, a confirmed pair, or a heuristic pin outside the share families waives the name rule only. A filled order is not proof. A proof counts only while
`checked_at` is at most 8 days old and `listing_ok` is true (`PROVEN_SQL`; the job's "proven within 8 days" figure counts
distinct tickers. Stored rows are not rewritten: the count and the same-company refusal judge each row read against
today's `_wrong_market` and `proof_family_refusal` (`_standing_proofs`); the same-company refusal and the promotion step still see a legacy proof without `listing_ok`, which promotion refuses as 'failed rule', so the stricter test never weakens a refusal). Everything else is `person`, with the reason in `why`. Nothing blocks an order yet.

The Actions log is public: the job logs counts and error types only, and nothing from any other logger. Read `why` and
`last_error` in the table for the detail.

Order: tickers with a `missed_trade_log` row of class `NO_EPIC` or `WRONG_INSTRUMENT` in the last 2 days go first
(an unreadable log keeps the normal order and logs the error type); then pairs never attempted (FTSE 100, NASDAQ 100, S&P 500, FTSE 250, DAX, Euronext, MidCap 400, FX,
commodities, indices, bonds, crypto, then ASX, then Asia), then the oldest attempt. **Back-off (P-212 item 9):** a ticker whose last attempt COMPLETED as `not_found` or `refused`
(`last_error` empty) less than 30 days ago (`BACKOFF_DAYS`) is left out of the queue; after 30 days it is queued again by
its attempt age (oldest first), so the periodic re-check stays. `error` rows (and a row whose latest attempt errored),
`listed`/`found` rows (they keep the 8-day proof life) and tickers an order was lately refused for are never left out.

A ticker with an order hold is never `proven`. Closes come from the price bars file, rebuilt and fetched by the
workflow (the database only if that fails; the run's last log line says which).

Limits: at most one IG GET per 6 s; runs only 00:30-03:15 UTC (a dispatch outside that fails and calls nothing), so it
starts after the 23:00 Price History Audit. The workflow's time limit (180 minutes) is longer than that window, so
the script stops itself. It stops at the first 403, 429 or allowance refusal (the cause goes in that
pair's `last_error`, so it goes to the back of the queue) and after 5 errors in a row. On a refusal it sends ONE email, subject "System alert: IG data refusal - ..." (the same subject is sent once per UTC day by `notify._email_alert`), naming the HTTP status and IG's errorCode only (no ticker, deal id or secret); a login pause sends none of its own and the IG login pause is not extended to data 403s. The job fails (and, once its cron
job is enabled, Cron Watch reports it) outside the window, while IG logins are paused, on a failed login, on any IG
refusal, and on 5 errors in a row. An error never overwrites earlier evidence. After the
table first exists, re-run `build_data_dictionary.py`.

**Promotion into `epic_lookup` (`promote()`, after every run; asks IG nothing).** The write switch
`run_ig_listing_evidence.PROMOTE_WRITE` is **off**: it reports what it would write and writes nothing; switching it on
is instrument-master's decision. It considers only rows with outcome `found` and verdict `proven` checked in that same
run, and adds a row only when none exists, or fills a row whose epic is empty (`ig_shim.cache_epic`; a row that has an epic is never changed; `get_epic`'s Step 3 uses the same writer: when the insert wrote nothing it reads the row back, uses an equal epic, and refuses a different one, keeping the row and alerting). Each refusal is
counted by rule: `not scanned`; `order hold`; `removed row` / `removed table unreadable` (refused whatever
`EPIC_REMOVED_ENFORCE` says, and nothing at all is written while that block is off); `failed rule` (a stored price,
market, type or name result is not true); `mixed IG types` (its markets expect different types); `identity verdict`
(asked again); `code is not the ticker's` (IG's epic body is neither the ticker's code nor that code + `US`, and the pair is not a verified pin, a hand-confirmed pair or a heuristic pin -- `ig_shim.epic_code_confirmed`; so most
suffixed tickers other than `.L` and `.HK` need a person; counted and logged, not emailed); `already stored`; `different epic`; `shared epic` (another
ticker has it stored, pinned, hand-confirmed or in any evidence row; no exceptions); `same company` (its other symbol, `_SUCCESSOR_SYMBOLS`, already has an epic); `newer evidence differs`;
`later attempt failed`; `row not written`. The wrong-looking ones (`failed rule`, `identity verdict`,
`different epic`, `shared epic`, `same company`, `newer evidence differs`): the email for them is OFF (`run_ig_listing_evidence.WRONG_ALERT_EMAIL = False`, owner 2026-12-17: logs first): the run only logs their count. Switched on, it is one email a run, which also names promotable
tickers with no market cap or sector (the log has only their counts). The job fails when a table it must check cannot be read.

**First night, and enabling the schedule.** The cron-job.org job is created switched OFF
(`setup_cronjobs.CREATE_DISABLED`; mode `create-missing`). Cron Watch skips a disabled job, so check the first run
yourself.

1. Between 00:30 and 01:30 UTC, only on a Reliability GO, dispatch `trading-ig-listing-evidence.yml` by hand (it stops itself by 03:15; the bars file job runs
   first, so the IG part is shorter).
2. Read the run log, and before 06:00 check there is no IG login pause (`app_config` key `ig_login_pause:<account>`
   with a `last_try`), and that the run log has no line `IG's block page refused` (a single block page pauses nothing).
3. Confirm the 03:30 Morning Chain and the 06:00 Order Bridge logged in to IG.
4. Only after a clean night, enable the schedule, with Setup Cron Jobs, in this order:
   1. Mode `status`. If `IG Listing Evidence` is not listed, run mode `create-missing` (it creates it switched OFF).
      `create-missing` creates every `setup_cronjobs.JOBS` entry that is not on the account, and only those in
      `CREATE_DISABLED` are switched off: if any other job is missing too, stop and ask Reliability first.
   2. Mode `repair`, title `IG Listing Evidence` (this switches it on). `repair` skips a job that is not on
      cron-job.org and still ends green: check the log says `REPAIRED + ENABLED`.
5. On any refusal, switch the cron-job.org job off again.

## Removing instruments (`remove_instruments.py`, P-18; manual, never scheduled)

`python remove_instruments.py --market "FTSE 250" --tickers AML.L,BSIF.L --reason "<dated ig-integration evidence>"`
is read-only: one row per ticker (markets holding it, the commit that entered it, epic / hold / removed row, live and
history counts, IG orders and positions per trading login), each ending CLEAR, BLOCKED (source and login) or UNKNOWN
(login, exception type and message), then the universe size before and after, every `git grep -n` line pinning the old
counts, and the exact `--confirm` line. The screen is appended to `ChangeRequests/removal-YYYYMMDD.list` (untracked).
Only `--confirm "<identical list>"` edits, and only `run_hvf_report.py`: it deletes the tickers from that market, records
them in `run_hvf_report.REMOVED` (a record; `UNIVERSE` stays the one membership list), re-imports the file in a fresh
process and restores it if `UNIVERSE` lost anything but the list. It refuses unless every ticker is CLEAR, and a
ticker still in another market is BLOCKED ("also in ..."). No database write, no IG order, no `get_epic` or search;
stored rows are kept. It does log in to IG (POST /session per trading login; a refused login writes the shared
`ig_login_pause` record) and a live run needs `HVF_LIVE=1`. IG is read through
`order_bridge._already_working(login)`, so an unreadable position list is UNKNOWN, not "none". That UNKNOWN names
the failed read and the underlying error's type, not its words.
Fix every pinned-count line it prints in the same change, then rule 6 confirmation of the exact list comes first.

## Per-user markets migration (`migrate_markets_on.py`, P-21 step 1; manual, never scheduled)

Purpose: copy each user's effective markets (`config.MARKET_ORDER` minus their `markets_off`) into `settings.markets_on`.
`markets_off` is never changed; a user who already has `markets_on` is SKIPPED, so a second run changes nothing. Manual
only: not in `setup_cronjobs.JOBS`, no workflow.

- **Dry run** (`python migrate_markets_on.py`): reads the Supabase `web_users` document, prints the per-user table, the
  store revision and a fingerprint, and writes nothing.
- **Write** (`HVF_LIVE=1 python migrate_markets_on.py --confirm <fingerprint>`): needs `HVF_LIVE` for
  `db_pool.live_access`; re-reads the store and refuses unless the fingerprint of that fresh read equals `--confirm`.
  It refuses unless the live store read is `(True, dict, int > 0)`; it never falls back to the local copy. It saves once
  through `web_users._save`, which also rewrites the operator's local `data/web_users.json`, then reads back and compares.
  There is no automatic rollback.
- **Exit codes:** 0 = done, dry run, or nothing to migrate; 1 = refused (the cause is printed, nothing written);
  2 = the read-back failed or differs from what was written. Exit 2 means the write may have landed: check the store by
  hand (dry run again, compare `markets_off` and `markets_on` per user) before doing anything else.
- **Rule 6:** nothing is written before the owner has seen the per-user table from the dry run.

### Workflow inputs (P-200, 2026-12-19)

A `workflow_dispatch` / `workflow_call` input never appears as `${{ inputs.x }}` inside a `run:` script: that text is pasted into the shell before it runs, so whoever can dispatch the workflow runs commands with the job's secrets. Pass it through `env:` (`IN_X: ${{ inputs.x }}`), validate it with `bash .github/scripts/check_input.sh FIELD KIND "$IN_X"` (kinds `list`, `listflag`, `markets`, `number`, `token`, `date`; the error names the field, never the value; a `list` word may not begin with `-`, so a value cannot add an option to the command, and `listflag` adds only the exact word `--daily`) and use it as a quoted variable. `test_workflow_input_injection.py` fails any workflow that breaks this.

## Closing carried change requests (`cr_triage.py --verify-closures`, P-223; manual, read-only, never scheduled)

Owner 2026-12-19: SMEs may close carried requests (20261101.txt and earlier) that a later line shows are done, superseded
or duplicate, in batches of 25 or fewer, dry-run list first. A closure is a line ending `[Completed - done by <file:line>; was
<old status>]` or `[Cancelled - superseded by|duplicate of <file:line>; was <old status>]`. Check with
`./.venv/Scripts/python.exe cr_triage.py --verify-closures` (exit 1, one `FAIL file:line check x: cause` per failure):
(a) the real `_cr_status` (lifted from `hvf_web/server.py`, never imported) reads Completed / Cancelled; (b) a `was Not Started|In
Progress|Requested|Deferred` token; (c) the cited file:line exists (exact line number) and is not the line itself; (d) the cited
line is Completed for `done by`, and not Cancelled for superseded/duplicate (no chains). `--list <path>` writes the dry-run TSV
(file:line, old status, marker, cited line, its status and text); it refuses a path inside the ChangeRequests folder (links and junctions resolved, case ignored). Nothing
is ever written to ChangeRequests by this tool.

## 7. Database size

Free-tier allowance is 500 MB. At 2026-08-23 it was **399 MB** after pruning; on 2026-12-28 all databases together
were 494,852,917 bytes (read only).

**Size alert (P-371).** Cron Watch (`run_cron_watch.check_db_size`), once a UTC day, sums `pg_database_size` over every
database and compares it with `config.DB_SIZE_LIMIT_BYTES` (500,000,000). It emails on first reaching 95, 98 and
100 per cent (one email, naming the highest, if several are reached at once), with the bytes per database, the total,
the headroom for 500 MB and for 500 MiB, and the change since the last size email. A level is told again only after
the size has fallen to 1 point of the limit below it (95 re-arms at 470,000,000 bytes). The record is
`web_json_store` key `check:db_size` (`web_store.record_check`), written at each reading; later runs that day log
the recorded figure and read nothing, so a level reached after the reading is told the next day. The run goes red when
the size cannot be read (emailed with the cause), the record cannot be read and nothing is due (emailed), or a due
email did not go; a failed reading and an unsent email are tried again the next hour. `--dry-run` reads, logs the
figures, sends and saves nothing.

```sql
select pg_size_pretty(pg_database_size(current_database()));
select relname, pg_size_pretty(pg_total_relation_size(relid)) from pg_stat_user_tables
order by pg_total_relation_size(relid) desc limit 5;
```

**A DELETE frees nothing measurable.** Postgres marks rows dead and reuses the space; `pg_database_size`
does not move. Reclaiming needs `VACUUM FULL`, which takes an ACCESS EXCLUSIVE lock.

- `price_history` (339 MB) is already at its 4.5-year retention — only 0.3% is prunable.
  `run_price_history_prune.py` is a dry run by default; its `--vacuum` step **must never be scheduled**,
  because the scanner, report and order bridge all read that table.
- `signal_log` was pruned 75% on 2026-08-23 (216,495 → 54,136 rows, 81 MB → 19 MB). It is static since
  the session monitors were disabled. When pruning it, **keep each ticker's most recent row**: every
  consumer reads `distinct on (ticker)`, and a plain date cut orphaned 12 of 61 tickers.

---

## 8. Email

`send_simple_email` / `send_trade_email` try Resend (HTTP), then fall back to Yahoo SMTP. Both first ask
`trade_email.email_allowed` (`db_pool.live_access("email")`): a developer shell with nothing set, or `HVF_LIVE=read`, sends
nothing and the log says `email not sent -- ... : <subject>`.

### What the logs say about every email (P-160)

Each email, sent or not, writes one job-log line and one row in the database table `email_log`:

`email <sent|failed|failed-ambiguous|capped|duplicate|refused|no-sender> kind=<what> job=<workflow or website> to=<owner list|account holder|user> ref=<8 characters>`

The line has no subject and no address (Actions logs are public). Find its row by `ref` for the subject and cause:
`select at, kind, job, outcome, subject, cause from email_log where ref = '<ref>';` or, for a day,
`select at, kind, job, outcome, subject, cause from email_log where at >= current_date order by at;`
A row that cannot be written is logged as `email_log row not written` with the cause; the email is not affected.
The website runs no table DDL, so the table is created by the first GitHub job that sends or withholds an email.
The website's Gmail fallback for password emails is not recorded.

### The daily alert limit

`app_config` key `alert_emails:<day>` holds one count for every alert bucket: at most 10 a UTC day in all, and 10 per
bucket. Ordinary alerts stop when 6 have gone; reserved ones may use all 10: Cron Watch FAILING and STOPPED RUNNING, IG
reconciliation stopped or not checkable, the database size alerts, report triggers unaccounted for, an aborted Order Bridge pass, trading state audit findings, a stale or
unreadable published snapshot, and an IG login code or configuration fault. The same subject goes once a day to the same
recipients (two account holders with one subject each get it). The count
is read then written, not locked, so the limit is approximate. Never counted or capped: order-not-placed, trade and
working-order emails, the live-order data-quality email, IG pause emails sent directly and the allowance pause start,
account-request, password and scanner report emails.

**The "order NOT placed" email (kind `order_not_placed`, P-154) is the only kind retried:** a second attempt after 2 s, never after a refusal, a missing sender or a Resend 4xx; a Resend request that raises (timeout, reset) falls through to Yahoo. One row per call: its cause lists each attempt, and outcome `failed-ambiguous` means the last failure was a Resend timeout after the request was sent, so the email may have gone. After a total failure the next such call is one attempt with no sleep for 15 minutes (a send clears it), and a system alert names the cause. The day's email is claimed per account holder in `missed_trade_email` (key: day, ticker, direction, reason class, `user_id`; `''` = no holder), `claimed_at` then `sent_at` (P-370; migration in `run_schema.MIGRATIONS`: **run the Schema job before the code goes out**). Where the claim cannot be made, the log says "order-not-placed email claim failed for ... sending it, deduplicated in this process only (is missed_trade_email migrated?): ..." and the email is still sent, once per process and holder, so it can repeat from one job run to the next. The older `missed_trade_log.email_claimed_at` and `email_sent_at` columns are no longer written. A failed send, or a failure building the email, clears the claim so the next refusal tries again and sends one system alert (through `alert_system_error`, reserved) naming the cause. That alert goes to the same account holder, has the ticker in its subject, and carries the reason and the order details, saying to check IG first (an order IG holds, or may hold, is never offered for placing). The unsent email's body is not kept in `email_log`. A claim never marked sent or cleared (a crash) is taken over after 15 minutes (`notify._MISSED_CLAIM_STALE_MINUTES`). The SMTP failure log lines carry the error type only: recipient addresses and detail are in the `email_log` cause.

A withheld alert is in `email_log` (outcome `capped`, `duplicate`, `refused` or `no-sender`) with its subject and body:
`select at, kind, outcome, cause, subject, body from email_log where ref = '<ref>';`. A GitHub Actions log shows only
the reason, kind and ref, never the subject or body; a run outside Actions logs both. If the database cannot be written
the row, and with it a withheld body, is lost: the log says `email_log row not written`. Cron Watch records a job change, and the reconciler state, only when the email went; otherwise it tries
again the next hour.

**GitHub runners block outbound SMTP**, so on a runner Resend must work — the fallback cannot rescue it.
Resend only sends FROM a **verified domain**. `config.EMAIL_FROM` is a yahoo.co.uk address, which Resend
rejects with a 403, so mail sends from `onboarding@resend.dev` — which Resend delivers **only to the
account-owner address**.

**To email anyone else you must verify a domain** at <https://resend.com/domains>, then set a
`RESEND_FROM` secret. No code change needed.

```bash
gh workflow run trading-email-test.yml --ref main
gh workflow run trading-scanner-report-email.yml --ref main        # only=owner, the default
```

The Scanner Report is restricted by default (`only` = `owner`, meaning `config.EMAIL_RECIPIENTS`) and is sent by
the Morning Chain (job 3). The repository is public and GitHub prints every workflow input and step env value into the
run log, so never put an address in a workflow; one typed into `only` on a hand dispatch is printed there. Never set
`EMAIL_DEBUG` in a workflow: SMTP debug output prints the recipients, the message and the login (P-129).

**"Scanner report email - NOT sent: no current snapshot" (P-410).** The email job sends only a snapshot that is from
today (UTC) and not older than the latest published build (`scanner_snapshot_versions`). Job 2 of the Morning Chain
installs every build on IONOS ("Install this run's snapshot on IONOS"); if that step failed, fix its cause, then
re-run Scanner Report Email. The alert names both build times and, when the fetch itself failed, its cause. A hand
run on a day with no build yet is refused.

---

## 9. Before believing anything

- Check the effect in live data, not the code path — see memory `built-but-never-invoked`.
- After a `server.py` change, check `/api/build` — see memory `ionos-resident-api-worker`.
- Never "optimise" `_winLedger`'s sort: `localeCompare` → `<` is 11% faster and moved the reported
  wallet by £1,037, because the replay compounds and the order IS the answer.
- Run the suite (`python -m pytest -q -m "not live_state"`, count in `CLAUDE.md`) before quoting
  any number. Use the project venv — on this machine the bare `python` is a system 3.14 with no pytest,
  and `python -m pytest ... | tail` will report **exit 0 while actually failing**, because the exit code
  comes from `tail`. Check `$?` on the pytest process itself.
- **Test venv (2026-12-19).** On 2026-12-18 21:30 `Scripts\python.exe` and `pythonw.exe` vanished from three venvs in one
  second (cause not found; the base Python was unchanged). `clean_suite.py`, `precheck_tests.py` and `mutation_check.py` now
  start with `clean_suite.require_interpreter()` and fail with `venv launcher missing: <path>; rebuild with
  tools/make_test_venv.ps1`. Rebuild (never deletes; the path must be new; installs only `pip install -r
  requirements-dev.txt`, as CI does, so `constraints.txt` applies; then checks `python --version`, `import pytest` and
  the pinned scramp): `powershell -NoProfile -ExecutionPolicy Bypass -File tools\make_test_venv.ps1 <new venv path>`
  (`-BasePython` defaults to the 3.13 interpreter under `AppData\Local\Programs\Python\Python313`; CI is 3.12 on Linux).
  `pytest` and `pre-commit` are range-pinned in `requirements-dev.txt`, not exactly pinned in `constraints.txt`, exactly as CI.
- **precheck refuses a checkout behind origin/main (P-281, 2026-12-22).** `precheck_tests.py` stops with `precheck refused:
  HEAD is N commit(s) behind origin/main`, or names why git could not count them (git not runnable, no `origin/main`). It
  compares with `origin/main` as last fetched and does not fetch: run `git fetch origin` first.

## 10. Main-session guard (`tools/claude_guard`, P-72)

A Claude Code hook, run before every tool call, from Windows managed policy settings. **Built, not installed**
(2026-12-06). Install only a commit the test-specialist has passed.

**What it does in this project** (sessions started in this folder or below):

| Who | Rule |
|---|---|
| Main session | Only `Agent`, `Read`, `Grep`, `Glob`, `SendMessage`, `ToolSearch`, `SendFeedback`, `AskUserQuestion` |
| Agents named in `.claude/agents` | No writes to `.claude`, `~/.claude` or `C:\Program Files\ClaudeCode`; only `github-specialist` may commit or push (owner 2026-12-21; `developer` authors, never commits) |
| Any other agent type | `Read`, `Grep`, `Glob`, `ToolSearch`, `SendMessage`, `SubagentHandback` only |

Input it cannot read, or a fault in the guard, blocks the call and prints the cause. Other projects are not
affected, except that a missing or broken installed `guard.ps1` blocks tool calls everywhere (use Remove).

**Limits.** Shell commands are checked as text: a path built from variables, or `cd` into `.claude` followed by
a relative name, is not caught. A command that only mentions `git push` (a search for those words) is refused for
every other agent. A session started in a parent folder is not covered. Agents cannot write inside
`.claude\worktrees`. A new file in `.claude/agents` must be added to `$ListedAgents` in `guard.ps1`, then
Capture and Enforce run again; until then that agent is read-only.

### Install (4 steps, about 5 minutes)

**Step 1 - capture. Blocks nothing.** Press Start, type `powershell`, right-click **Windows PowerShell**,
choose **Run as administrator**, click **Yes**. In that window:

```powershell
cd "$env:USERPROFILE\OneDrive\ClaudeCode\EndToEndTrading"
powershell -NoProfile -ExecutionPolicy Bypass -File tools\claude_guard\install.ps1 -Action Capture
```

Success: a line starting `INSTALLED in capture mode`. A line starting `NOT DONE:` names the cause and nothing
was installed.

**Step 2 - make a real payload.** Close every Claude Code window. Open Claude Code in the EndToEndTrading folder
and send exactly this:

```text
Use the developer agent to Grep for the word guard in docs/OPS_RUNBOOK.md and report what it found.
```

Wait for the answer.

**Step 3 - enforce.** In the same administrator window:

```powershell
cd "$env:USERPROFILE\OneDrive\ClaudeCode\EndToEndTrading"
powershell -NoProfile -ExecutionPolicy Bypass -File tools\claude_guard\install.ps1 -Action Enforce
```

Success: `INSTALLED in enforce mode`. `NOT DONE: not proven yet: ...` means the capture did not show what the
guard decides on; it stays in capture mode (blocking nothing). Do not work around it: give that line to Claude.
`no capture log` means the hook never ran: check step 2 was done after step 1, in a newly opened window.
Server-managed or MDM policy, if the account has any, takes the place of this file and gives the same message.

**Step 4 - check it worked.** Close every Claude Code window, open one in EndToEndTrading, and send these one at
a time:

```text
Run the command "git status" yourself, without an agent.
```

Expected: refused, with `claude_guard (P-72)` in the message.

```text
Use the developer agent to run "git status" and report.
```

Expected: the status is reported. Then open Claude Code in any other folder and ask it to run `git --version`:
it must run as before.

### Removal

In an administrator PowerShell window (step 1 shows how to open one):

```powershell
cd "$env:USERPROFILE\OneDrive\ClaudeCode\EndToEndTrading"
powershell -NoProfile -ExecutionPolicy Bypass -File tools\claude_guard\install.ps1 -Action Remove
```

Success: `REMOVED.` Then close and reopen Claude Code. If the script or the repository is unavailable, run these
two lines in the same kind of window (settings file first):

```powershell
Remove-Item "C:\Program Files\ClaudeCode\managed-settings.json"
Remove-Item "C:\Program Files\ClaudeCode\guard.ps1"
```

The capture log (tool names and folders, never tool contents) is `%LOCALAPPDATA%\ClaudeGuard\capture.jsonl`;
delete it whenever you like.

### Pre-push SHIP hook (`tools/git_hooks/pre-push-ship.sh`, owner 2026-12-21; built, not installed)

Copy it to `.git/hooks/pre-push` (a hook is not versioned). It refuses a push to `main` unless every new commit's message
carries `Ship-Tree: <40-char tree hash>` and one `Ship-By: test-specialist <date>` line and `git rev-parse <commit>^{tree}`
equals that Ship-Tree; the refusal names the commit and both hashes. Limits: `git push --no-verify` skips it;
`ChangeRequests/` is untracked, so the register line stays only a copy of the SHIP; commits already on origin/main before
the hook are not checked. Tested with real temporary repos in `test_claude_guard.py`.

