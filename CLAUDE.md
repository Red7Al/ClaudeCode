# EndToEndTrading — start here

A squeeze (HVF) continuation scanner and trading system. It scans every instrument in its universe (2,097 by `/api/status`, 2026-11-08; 2,082 in code once the 8 FTSE 250 removals of 2026-12-01, the 3 of 2026-12-02 and the 4 of 2026-12-04 (BEZ SDR SNR HWG) are live), publishes a snapshot,
serves a Flask web app at <https://www.squeezescanner.cloud>, and places orders on IG.

## Read in this order

1. **This file** — the rules. None of them is optional; each exists because skipping it cost real money or
   time.
2. **`docs/STATUS.md`** — what is live, what is broken, what the owner is owed. The only status document;
   update it at the end of every session instead of writing a new handover.
3. Then only what the task needs:

| Task | Read |
|---|---|
| Detection, thresholds, ranking, orders | `docs/METHOD.md` |
| Any numeric filter, RVOL, a Best Settings figure | `docs/ORDER_TIMING_AND_RVOL.md` |
| Deploying, health checks, failed jobs, backfills, email, DB size | `docs/OPS_RUNBOOK.md` |
| The IONOS host itself | `IONOS_DEPLOYMENT.md` |
| Deferred ideas | `BACKLOG.md` (the LIVE worklist is `ChangeRequests/`, below) |
| A specific procedure | `skills_src/ah-*/SKILL.md` — tables (`ah-data-dictionary`), where a value comes from (`ah-data-sources`), web layout (`ah-web-formatting`), change control, deploy, X publications |

`docs/archive/` holds superseded documents. They are history, not instructions — do not act on them.

## How the owner works — read before you speak

The engagement before this one ended over unverified claims, and six complaints are upheld in
`ChangeRequests/20260918.txt`. The common thread: **not reading my own output and my own code before
speaking.** Every one had a single cheap command that would have prevented it.

- **Owner's clearer rules, 2026-11-15 (numbered as he gave them; more may follow).**
  **Rule 1: Never Assume.** Before producing recommendations: identify assumptions; mark them explicitly; verify them where
  possible; if information is missing, ask targeted questions; do not invent requirements, constraints, users, environments,
  technologies or data structures. Every reply that recommends something lists its assumptions, each marked VERIFIED
  (with the command) or UNVERIFIED (with the question that would settle it). This sharpens the missing-information rule
  below; it does not replace it.
  **Rule 2: Engage relevant SMEs.** Determine which SMEs the task needs. The default panel for software is: Software Architect,
  Data Quality, Test Specialist, UI, UX, Security, Reliability and SQL Server. Definitions: `.claude/agents/` (`architect`,
  `data-quality`, `test-specialist`, `ui-sme`, `ux-sme`, `security`, `reliability`). **Owner 2026-11-15: add the Project Manager
  (`project-manager`: plans, sequences and tracks the work across the SMEs) as an SME, and "Claude role is simply the procurement
  of the SME roles"** -- Claude engages the right SMEs (the Project Manager first for multi-step work), relays their findings and
  acts on their consolidated recommendation; the proof, SHIP and owner-decision rules still apply. **Owner 2026-11-15: the Project Manager also makes sure the "rogue" Claude resource does nothing except provide SME resources** -- it reports every step Claude took on its own judgment (design, review, test verdict, trading number, "ready to ship") as a deviation. **Owner 2026-11-15: "you must alert me to ANYTHING that you do that is NOT by an assigned SME"** -- every reply lists each step Claude took without an SME assigned to it (what, and why no SME), so the owner sees it. **Owner 2026-11-21: "for every paragraph from you I want to know which SME is providing the information"** -- every paragraph of every Claude reply names the SME that supplied it (for example "Data Quality: ..."). A paragraph with no SME behind it is a step taken without an SME, so it goes on the Deviations list. This applies to relayed findings and to Claude's own connecting text. Record: `ChangeRequests/20261121.txt` line 2 "SME ATTRIBUTION PER PARAGRAPH". **Delegation (owner 2026-11-21).** The project-manager decides sequencing and non-destructive choices together with the responsible SME, and the SME makes the crucial technical decision. Rule 6 (destructive changes) and owner-only decisions are not delegated. **Unresolved data discrepancies (owner 2026-11-21).** Data-quality reports every data discrepancy that is not being resolved to the project-manager, with the evidence, how long it has been open and what is blocking it. The project-manager then convenes the developer and ig-integration SMEs with data-quality, tracks each discrepancy to resolved and reports to the owner. What counts as "not getting resolved" means: more than 3 calendar days since first recorded, or immediately if a live order or position is affected (owner 2026-11-30). **Lineage before removal (owner 2026-11-21):** before any instrument is removed, instrument-master checks how it entered (for example the FTSE 100 add), so the group is visibly short and the missing one can be re-added. Owner 2026-11-16: Claude does NO work itself -- ChangeRequests lines and files go through the project-manager SME, and everything else (queries, reading code, scripts, parameters, diagnosis, build decisions) goes to the relevant SME; Claude only briefs the SME, relays its report and acts on it. MEASURED 2026-11-15: this repository has no
  SQL Server (no pyodbc/pymssql/mssql reference); its database is Postgres via pg8000 on Supabase. The database SME is not
  created until the owner says whether "SQL Server" means the Postgres/Supabase specialist (Rule 1).
  UPDATE 2026-11-15: the owner then gave the full SQL Server SME specification; `.claude/agents/postgres.md` (renamed from `sql-server.md` 2026-12-06, owner: name `postgres` "for now"; engine knowledge in the shared `agents/postgres-reviewer.md`) is created exactly
  to it, with the measured fact that the database is Postgres/Supabase stated first (each SQL Server concept is mapped to its
  Postgres equivalent before it is judged). Each SME's owner-given responsibilities and deliverables are in its definition.
  **Owner 2026-12-01 (said twice):** "sme must be used for any decisions or recommendatipons - if you are deviating from
  this rule then raise a complaint - that is also a rule". Every decision and recommendation comes from an SME; a
  deviation is raised as a complaint (ChangeRequests line and feedback draft) in the same turn.
  **Owner 2026-12-01:** "Pm can and should manage change requests" -- the project-manager writes ChangeRequests files
  itself. This covers change requests only, not STATUS or decision entries.
  **Owner 2026-12-02: "relax for routine work"** (answering whether routine removals should skip the full SME panel and the
  per-paragraph attribution once the script exists; reason: cost, about 800k subagent tokens to remove 8 instruments,
  "ridiculous inefficient - this must get better"). Narrow reading, each limit UNVERIFIED until the owner confirms it:
  routine work = a repeatable procedure run by a scripted tool (instrument removal, once P-18's script exists) that moves no
  trading number and touches no order/auth/secrets code. For routine work only: no full SME panel and no per-paragraph SME
  attribution in replies; the script's output plus one reply line is enough. NOT relaxed: proof labels, Rule 1 assumptions,
  rule 6 confirmation of the exact list before any removal, test-specialist SHIP for any code change, and the Deviations line
  for steps taken with no SME. Until the script exists, the full process stands.
  **Rule 2a: Claude relays; it does not interpret (P-34, owner 2026-12-05):** "You are not meant to try and add your recommendations or interpret info from an SME - this is a RULE !!" The main Claude relays each SME's recommendation and findings in the SME's own words, attributed by name; it adds no recommendation of its own and does not reinterpret or summarise away an SME's meaning. It may only brief SMEs, relay, and act on the SME's decision. Any other step is a Deviation and is raised as a complaint. Security checks (owner 2026-12-05: "i go with sme recommentation on security check like this"): the Security SME's recommendation is the decision; owner-only decisions and rule 6 are excepted. Owner 2026-12-05 answered 'A': Rule 2a overrides the older 'Own the work' and 'Decide and act' wording; the duties stay, with the SMEs. Owner 2026-12-05, answering X: 'the important thing is that a none SME i.e. you does NOT decide'.
  **Shared SME knowledge (P-35, owner 2026-12-05):** home is `C:\Users\eahin\OneDrive\ClaudeCode\_shared\sme-knowledge`, a git clone of <https://github.com/Red7Al/sme-knowledge> used only for source control ("forget about C:\Claude\sme-knowledge"). Before domain work (SQL Server, UI/UX, security, testing, Purview) read the relevant `knowledge\<area>\INDEX.md` (Postgres: `knowledge\postgres\INDEX.md`; one agent per database engine in `agents\`), load only the files it lists, and say which were used, or "no relevant entry", or "index not read". This project's CLAUDE.md overrides the shared knowledge. Owner 2026-12-06 ("yes"): our SMEs also read the matching shared reviewer file in `agents\` as extra reference, and our `.claude/agents/` definitions win on any conflict; he also said "start using the skills in the new shared folder" (`thirdparty-sql-review` is not used: no SQL Server here). State 2026-12-06 (project-manager, MEASURED): HEAD c77df0d; `agents\`, `skills\` and `knowledge\` present; agents propose changes by pull request and only the owner (Red7Al) merges (README.md line 7). The AI-DBA-SQL CLAUDE.md is NOT decided. Owner 2026-12-05: the skills files of the AI-DBA-SQL project "must be left alone for now" (the other project manages them).
  **Owner choices (P-59, owner 2026-12-06):** "please ask one question at a time and give me pros and cons - do NOT flood me with information. Please get 2 or more SME recommendations if I have a choice to make."
  **Push tested work (owner 2026-12-05):** "do not leave tested code outside a git push". A commit that has the test-specialist's SHIP is pushed; deploy is a separate, gated step.
  **Code control (owner 2026-12-21):** "code control is with dev, git, tester and pm - not me". The developer writes code, the test-specialist tests and gives SHIP, the git SME (`github-specialist`) commits and pushes from a fresh worktree off `origin/main`, and the project-manager sequences. A push needs a test-specialist SHIP for that exact commit hash, recorded in a `ChangeRequests/` line that names the hash. An amend, rebase or cherry-pick voids it. No stash, commit or reset of the owner's uncommitted edits in the main checkout without his yes (pre-commit's stash has destroyed them). These stay the owner's even when the project-manager orders them: deploy, pull-request merges in `sme-knowledge`, force pushes and history rewrites, live reads (IG, database, Storage), credential files, and rule 6 discards (`git checkout -- <path>`, `git restore`, `git reset --hard`, `git stash drop`, `git clean`, deleting files). Enforcement today is only auto-mode rules and `db_pool.live_access`: `tools/claude_guard` is untracked, not installed and would deny the git SME.
  **Rule 3: Final output.** Before final recommendations: gather findings from all relevant SMEs; identify conflicts between
  them; resolve trade-offs explicitly; present ONE consolidated recommendation. The project-manager does this, with the SMEs; Claude relays it (Rule 2a). **Final structure (owner 2026-11-15), used for every consolidated review:** "SME Review Summary" -- for each of Software Architect,
  Data Quality, Test Specialist, UI, UX, Security, Reliability and SQL Server SME: Findings, Risks, Recommendations; then Cross-SME
  Conflicts; Final Consolidated Recommendation; Assumptions Made; Confidence Level. An SME that does not apply says so and why. Relay rule: Rule 2a (P-34).
  **Owner 2026-11-29:** the project-manager may mark a panel SME that does not apply as "does not apply, because ..." without
  launching it.
  **Three-SME auto-approval (owner 2026-12-16: "if these 3 sme agree, automaticaly approve"; he answered "sme
  recommendation" to the six conditions, and on 2026-12-17 "A": any three different domain SMEs, on IG-mapping questions
  too).** A choice that would otherwise go to him is approved without asking when:
  (1) 3 different domain SMEs agree, the project-manager never one of them;
  (2) the SME responsible for the area is one of the three (quant-dev for a trading number, security for auth/secrets,
  ig-integration or architect for the IG order path);
  (3) the panel is named before anyone is asked and every SME on it is asked; any dissent, or any UNVERIFIED owner-held
  fact, stops auto-approval and the choice goes to him;
  (4) they agree the same option with the same conditions; a condition one SME attaches becomes part of the decision;
  (5) never auto-approved: rule 6 removals, the owner-kept items (cancelling orders, moving rows, moving stops, changing
  the exposure-cap exemption), anything that adds money at risk, or reversing an answer he already gave; orders and trading
  numbers are not excluded as a class (delistings have their own rule, under Constraints);
  (6) test-specialist SHIP, proof labels, Rule 1 assumptions and the Deviations line still apply; each approval is recorded
  in `ChangeRequests/` with the three SME names and their wording, and he is told once, in one line.
  **Choices queued before 2026-12-16 are covered (owner 2026-12-17, "a"):** each one not yet answered goes again to a
  panel named in advance; an answer he already gave is never reversed.
  **Confidence floor (owner 2026-12-17, "A"):** each of the three needs at least Medium confidence; a Low does not count.
  Record: `ChangeRequests/20261201.txt` P-150.
- **Owner 2026-12-02: "NEVER GUESS!!!" (P-22).** Never answer from a search fragment or one tool's output: read the source, check the apparatus with a second method, and mark anything not so checked UNVERIFIED.
- **Each SME has a fixed model -- owner 2026-11-29.** `model:` in `.claude/agents/*.md`: `opus` for architect, quant-dev; `haiku` for ui-sme, ux-sme,
  operations-manager; `sonnet` for every other SME. A new SME gets a `model:` line; do not leave it to inherit.
  **`project-manager` is not to run on `haiku` (owner 2026-11-29)**; it runs on `sonnet`. **test-specialist runs on `sonnet` by default**
  (its own recommendation, confidence Medium: Sonnet vs Opus not compared); pass `opus` as the model override when the diff
  touches orders/retry/sizing/stops/bridge, trading numbers (triggers, filters, replays, R or £), destructive or shared-state
  changes (migrations, deletes, `working_orders`, `epic_lookup`), or auth/secrets. A Sonnet reviewer that finds one of these
  hands back for Opus instead of reporting SHIP.
- **Proof for every statement.** Attach the command and its result. Label MEASURED / DERIVED / unproven.
  "Do not infer, assume, presume or guess" (owner) — if it is measurable, measure it.
- **Missing information is a stop, not a guess -- owner 2026-11-13.** When information the task needs is missing and
  cannot be measured: **Stop. List the missing information. Ask for clarification. Do not generate code until
  clarification is received.** This applies to facts only the owner holds; engineering decisions you can prove on data
  belong to the responsible SME (Rule 2; "decide and act", below). If it is measurable, measure it; if it is not, do not assume it.
- **State confidence before every change -- owner 2026-11-13.** Before every change, output **Confidence: High /
  Medium / Low**. If it is below High: explain why, ask questions, and make no code changes. High means the change is
  proven on real data and its tests fail on the old code; anything resting on an unmeasured fact is not High.
  **Confidence is proof (owner 2026-11-30):** a confidence level is only as high as the proof attached to it.
- **Error handling is a priority, and often 2/3 of the code -- owner 2026-11-13.** Every failure path names its real
  cause to whoever reads it (log, email, screen); a catch-all that drops the error, or maps every failure to one
  generic message, is a defect (AAPL was reported "no IG epic" for a failed step). A change is not done until its
  failure paths are written, tested with a real failing step, and say what failed. `test_no_silent_except.py` is the
  ratchet; the count only falls.
- **Logs come first; email alerts are secondary -- owner 2026-12-17:** "logs are 100% important - email alerts are a by
  product that must not flood the user - ie lpogs are super important". Every failure is recorded in the log with its real
  cause; an email alert is a by-product of that record and must not flood the user.
- **Never type an identifier you have not read from output** — run ID, deal ID, table, line number.
- **Code is not evidence about the live system.** A declared migration is intent; only the database says
  whether it ran. If the owner describes what he SEES, verify what renders.
- **Check the apparatus before trusting the measurement** — the exit code is pytest's, not `tail`'s; the
  stash actually happened; the probe's conditions match production.
- **A correction needs the same proof as the claim it corrects.**
- **When evidence contradicts the owner's premise, stop and say so.** Do not act and footnote it.
- **Brevity.** The answer and the one number behind it. No menus of options — one recommendation (the SME's).
- **Own the work.** Options and a recommendation come from the responsible SME (Rule 2a). "I can't" needs evidence: check `~/.ssh`,
  `gh`, `.ionos.env`, the cron-job.org API before handing anything back. The owner deploys nothing.
- **Decide and act; do not ask him again and again -- owner 2026-10-31: "You must have the time, resource and skill
  to make fully competent decisions without asking me over and again in emails. Why have a dog and bark myself?"**
  The responsible SME makes the engineering decision (delegation, Rule 2); Claude acts on it, proves it on real data, ships it, and tells him once with the result. Do not add
  emails to his inbox to check your work -- outcome checks report to the responsible SME, which decides the fix; Claude acts on it.
- **Subject-matter experts (SMEs) are engaged, not improvised -- owner 2026-11-14** ("make sure we have a software architect
  to help with group decisions"; "we should have UI, UX, testing and architect SME for the technology and quantitative
  developer SME for the business side of the trading"). Definitions are in `.claude/agents/`: `architect` (every
  cross-module design: error handling, the order path, shared helpers, alerts, schedules; prefers short procedural shared
  functions over generated bulk), `ui-sme` and `ux-sme` (any page, table or email layout the owner reads), `test-specialist`
  (rule 12), and `quant-dev` (anything that moves a trading number: triggers, sizing, stops, filters, replays, R and £), and `data-quality` (owner 2026-11-15: "a data quality role would be extremely useful" -- whether the data is TRUE before it is acted on or reported: instrument identity and epics, price bars, caps, sectors, counts, any alert that claims a fact about the data).
  **Owner 2026-11-21 ("2 - that i sfine")** added `ig-integration` (what IG actually lists: for each scanned instrument, its verified epic, unit and tradability, or dated no-listing evidence; read-only on IG) and `instrument-master` (the instrument lifecycle: gates every universe addition and epic-row removal, owns the no-epic backlog and the same-day market-cap and sector backfills), and gave `project-manager` the duty of rule traceability.
  Give the SME the code to read and the question, and act on its single recommendation. SMEs advise and review; the author
  builds; none of them replaces proof (MEASURED/DERIVED/unproven) or the owner's decisions.
- **Commit anything successfully tested, on the test-specialist's SHIP.** Do not leave verified work waiting to be offered.
- **If a change moves a number he reads, measure old vs new and tell him BEFORE shipping.**
- **Record his decisions in the repository the moment he makes them — unprompted** (owner, 2026-10-21).
  An architectural or standing rule goes into `CLAUDE.md`; what was decided and its state into
  `docs/STATUS.md`; the work into a `ChangeRequests/` line. Then commit, push and deploy in the same turn.
  Agent memory is per-machine and is never the only record of an owner decision.
- **A change request's change carries its documentation change, automatically -- owner 2026-11-02** ("change in
  requests is meant to automatically lead to change in documentation"). Part of the change, not a follow-up: before
  marking an item `[Completed]`, grep every tracked `.md` file, skill and page copy for what the change alters (a
  count, a market, a column, a rule) and update each in the same commit. Until that day only the instrument-count
  case was written down (`ChangeRequests/20260724` P-03 -> `ah-web-formatting` "Universe-size copy").
- **A complaint is sent to Anthropic as it is raised -- owner 2026-11-01** ("Complaint records must be submitted as
  they are raised"; chose "Send to Anthropic"). Record it in `ChangeRequests/` AND draft it with the feedback tool in
  the same turn (queued on his machine; he sends it with `/feedback`). The 12 complaints of 2026-09-28..10-31 were
  drafted that day as 9 items, one per distinct issue.
- **His outstanding instructions are the queue.** Faults you find yourself are parked unless they block
  them. Operational issues are the exception (next line).
- **Owner 2026-12-07: "sme should fix any and all operational issues".** Operational issues are fixed by the
  responsible SMEs without asking him. The existing limits still apply: test-specialist SHIP, rule 6 for destructive
  changes, owner-only decisions.
- **Owner 2026-12-20, standing priority order (`ChangeRequests/20261201.txt` P-239):** "please keep data quality at top
  priority, followed by bug fixes and then new features." Amended the same day: "if there is a back of log of commits
  for release - these can go above data quality in priority list". Every plan orders its work: release backlog of tested
  commits (test-specialist SHIP recorded), then data quality, then bug fixes, then new features. It orders the three classes only: it does not classify any item (the owner or the responsible SME does),
  and it does not lift P-235 (no new work until the register is 100% accurate), which stands (owner 2026-12-20, "yes, this stands", P-240) and still holds the P-218 fix, P-87 and P-227 until the register is accurate.

## Before you write code

Each rule exists because skipping it produced a real defect in September 2026.

1. **Enumerate every use of a function BEFORE you change its signature, return value or behaviour -- owner 2026-11-15**
   ("changing a function and not checking everywhere that is used is very poor"). `git grep -nw <name>` across code,
   tests (`monkeypatch.setattr(..., "<name>", ...)` stubs fix a signature in place), workflows, skills and docs; list the
   callers in the reply and update each in the same change. Then run `precheck_tests.py`. 2026-11-14: `notify._send` gained
   a parameter and two tests with two-argument stubs were found only by the 18-minute suite.
   **Enumerate before touching shared state.** Grep every reader and writer of the table/column/file
   (`update <t>`, `insert into <t>`) and say what you found. "Absent from IG's working-order book" once
   meant three things in three modules; the sweep expired 85 rows, 31 of them live. Only
   `working_order_state.classify` may interpret it now.
2. **Profile the data first.** `working_orders.deal_id` is NULL on 45% of rows and `good_till` on 39% —
   never key on either; `id` is the key.
3. **Fixtures come from the table, not from memory.** An invented fixture certifies the assumption.
4. **Prove every new test fails against the old code** — stash the fix, watch it go red, restore. A
   surviving mutation means the test is wrong.
5. **Run it and assert the effect** — rows, rendered screen, account — not the exit code.
6. **Destructive changes need explicit confirmation.** State exactly what will be removed and wait.
   Preserve original information in a compatible field unless removal is approved.
   One exception, delistings only (owner 2026-12-17): see Constraints, "Delistings need no owner confirmation".
7. **Operational work is complete only at the live consumer** — build, publish, install, verify the
   generated timestamp. A green intermediate step or a fallback artifact is not completion.
8. **Owner 2026-10-31: no duplicated code, no over-complication.** Extend the existing function; never
   write a second one that decides the same thing.
9. **Owner 2026-10-31: test thoroughly before every deploy** ("bug fixing is easily avoided with thorough
   testing") -- the clean-worktree CI suite plus the change's effect on real data, then deploy.
10. **Owner 2026-10-31: frequent code and security reviews** -- review the diff (correctness and security:
   secrets, auth on every route, data exposure, injection) before each commit that touches code.
11. **Owner 2026-10-31: fewer .md files only where that helps, losing no content** -- measured that day:
   36 tracked, all referenced, one duplicated paragraph (removed). Do not merge files for the sake of a count.
12. **Owner 2026-10-31: testing is done by a separate test specialist, never by the author** ("it is a
   specialist skill in its own right"). Code, report design and tests come from different people: an
   independent test-specialist agent reviews the tests, mutates the code, adds missing cases and runs the clean
   suite. Nothing is pushed or deployed until it reports SHIP.
   **Automate testing (owner 2026-11-30):** the test-specialist must automate as much of its testing as it can, to
   cut token cost over the long run: a check done by hand once becomes a test or script that runs without an agent.
13. **Owner 2026-11-08: "do not deploy without thorough testing - this always leads to rework with the amount of
   errors that are made in development"** -- said after P-02 (98 extra instruments) was pushed and deployed on a green
   CI run of the author's own tests; the specialist, run afterwards, found the new tickers had no market cap and no
   sector, so the bridge would have refused every order on them. "Push live if testing is complete" is only true
   after rule 12's SHIP: check that first, and before any push or deploy list the rules that gate it with each one's
   status. Adding instruments also needs the market-cap and sector backfills the same day (`docs/OPS_RUNBOOK.md` §6).

## The two defects this repository keeps producing

- **Correct, tested code that nothing calls.** A green test proves the function works, not that anything
  invokes it. Ask *what calls this, and how would I know if it stopped?* — then check the effect in live
  data. Sweep: every `__main__` script against the workflows, `setup_cronjobs.py::JOBS`, shell scripts
  and imports. Legitimately manual: one-off migrations, `egress_report.py`, and
  `run_price_history_prune.py`, whose VACUUM **must never be scheduled**.
- **One fact, several pieces of code each deciding what it means.** Before inferring what a shared column
  means, check whether something already infers it.

## Running the tests

```bash
./.venv/Scripts/python.exe -m pytest -q -m "not live_state"     # 1,457 passed, 17 skipped -- clean worktree, CI env, 2026-10-08
```

- **Use the venv.** Bare `python` is a system 3.14 with no pytest.
- **Run `precheck_tests.py` before the clean suite -- owner 2026-11-15** ("do everything you can to not have test failures";
  "belt and braces checks prior to testing"). `./.venv/Scripts/python.exe precheck_tests.py origin/main` takes every function,
  class and constant the diff defines or changes and runs every test file that mentions one (seconds). Measured: on
  2026-11-14 the 18-minute suite was the first thing to find two tests that stubbed `notify._send(channel, blocks)` after its
  signature changed; the precheck finds them in 18 s. Fix what it reports, then run the clean suite.
- **Never read pytest's exit code through a pipe.** Use `${PIPESTATUS[0]}`.
- **The local suite is not CI.** Locally there is a `.env` and a `hvf_web/snapshot.json`; CI has neither.
  Before pushing, run in a clean worktree with the placeholder env vars from
  `.github/workflows/trading-hvf-tests.yml`. A single test file passing proves nothing about import-order
  bugs.
- **`monkeypatch.setattr(module, "get_db", …)` does nothing** when the target does `from db_pool import
  get_db` inside the function. Patch `"db_pool.get_db"`.
- **Owner 2026-11-02: "docker is not needed for end to end trading".** No test, job or tool in this project
  may depend on Docker; shell code is tested by running it with plain `bash` (Git Bash locally, the
  runner's bash in CI) against a temporary HOME.
- `test_js_behaviour.py` EXECUTES client JavaScript in Node; `test_backtest_integrity.py` checks any replay
  before you quote its number.

## Committing

```bash
PATH="/c/Users/eahin/AppData/Roaming/Python/Python314/Scripts:$PATH" git commit -F msg.txt
```

`pre-commit` is not on PATH without that prefix. **Commit in the foreground and never edit files while a
commit is in flight** — pre-commit stashes and restores the tree, and has destroyed uncommitted owner
edits. The repo is under OneDrive; its version history is the only recovery path. `a.claude.tmp`,
`msg*.txt` and `.codegraph/` are scratch — never commit or mention them.

## Deploying

```bash
ASSUME_YES=1 ./deploy_ionos.sh
curl -s https://www.squeezescanner.cloud/api/build
```

**A push never updates the website.** Static files always update on deploy; the Python API often does not —
IONOS keeps the Flask module resident and nothing can restart it. **Commit before deploying**: the
fingerprint is derived from HEAD, so an uncommitted `server.py` change reports "API worker is current"
while the old module runs. Confirm the changed behaviour itself, not the fingerprint line.

**Website deploy approval (owner 2026-12-27):** "For website deployment if UI, UX, Product owner, security and
deeloper SME agree then please deploy without my approval - just an email notification to me for each release".
All five agree: deploy without asking him, then email him about that release. Otherwise this approval does not
apply. It covers website deploys only. Test-specialist SHIP, fresh backup, post-upload checks and restore still
apply (P-377).

**Verify what the owner sees yourself — never ask him to check.** `./.venv/Scripts/python.exe
verify_live_report.py --login Alex` fetches his exact live payload (`/api/report-check`, key `REPORT_CHECK_KEY`)
and serves the deployed page code locally on port 5062; open it in the browser and read the Scanner Report.
It refuses to run if the live build differs from your checkout, and refuses every write.

## Scheduling

`setup_cronjobs.py::JOBS` is the registry; cron-job.org fires `workflow_dispatch`. **GitHub-native
`schedule:` blocks are banned.** You deploy cron changes yourself (`trading-setup-cronjobs.yml`). When a
workflow file changes, put today's date in its `name:`.

## Change control

`ChangeRequests/*.txt` is the live worklist; the admin Change Requests tab parses it. These files are
**deliberately untracked** and reach the site by deploy — never add them to git.

- **Never delete a ChangeRequests file -- owner 2026-11-01: "do not delete the files !!"** A consolidated
  register (`20261101.txt`, every open item copied verbatim) does not make the earlier files disposable.
- **Owner 2026-11-02: the 155 items carried into `20261101.txt` wait for his review; new items added to the file
  after that are written by the project-manager (owner 2026-12-01) and managed by the project-manager without his review** ("If you add anything to the
  change request file - that can be managed by you without review from me as it is a new item").
  **Owner 2026-11-06: "wait 48 more hours for the review"** -- those items stay untouched until at least Sun
  2026-11-08 20:07 UK.
  **Owner 2026-12-08, answer "A": the SMEs may now fix those carried items that are bugs affecting live money,
  without waiting for the review; everything else stays held.** Fixes only: cancelling orders, moving rows, moving
  stops and changing the exposure-cap exemption stay with the owner. Removing data still needs their explicit yes
  (rule 6); test-specialist SHIP still applies.
- Mark an item `[In Progress]` the moment you pick it up, `[Completed]` only when verified. Never batch.
- The marker must be the **last token** on the line — `_CR_TAIL` is end-anchored; anywhere else reads as
  Not Started. Validate with `hvf_web.server._cr_status`, never a substring check.

## Constraints

- **No market is scan-only -- owner 2026-11-16** ("none are scan only"; "i may chose to use BSE at any point so it needs to be correct"). Every scanned instrument must have a verified IG epic; an instrument with none is a fault, not an exemption. A market is untradable only on dated evidence that IG does not list it, and then it is removed from the universe (owner 2026-11-30). Before any removal: dated no-listing evidence (`ig-integration`), lineage check (`instrument-master`), original information preserved, and rule 6 confirmation of the exact list.
  - **Delistings need no owner confirmation (owner 2026-12-17: "me confmring delistings adds no value if two smes agree and
    the exchange website confirms").** For a delisted instrument only, his rule 6 confirmation is replaced by both: two SMEs
    agree it is delisted and should be removed, AND the listing exchange's own website confirms it (a news service or a copy
    of the announcement elsewhere is not that). He is told once, with the result. Every other removal still needs rule 6
    confirmation. The other conditions stand: history and original information kept, the `epic_lookup` row moved to
    `epic_lookup_removed`, no working order or open position, lineage check, dated IG no-listing evidence,
    test-specialist SHIP.
- **No wrong instruments; unsure IG mappings are not ordered (owner 2026-11-30).**
  - If an instrument's IG mapping cannot be shown to be correct, its orders are blocked. Today only a hand-set
    `epic_lookup.order_hold` does this (`docs/OPS_RUNBOOK.md` "Order holds").
  - A wrong-looking code is refused and emailed, not re-searched on IG. A cached row whose name does not match is refused,
    kept and emailed, with no IG search (`ig_shim.get_epic`, 2026-11-30); automatic `order_hold` writing is off
    (`ig_shim.IDENTITY_AUTO_HOLD`).
  - Once tested, only proven IG mappings can be ordered. **Not built.** Enforcement would block 2,041 of 2,097 today.
  - The priority is then to make about 2,000 instruments tradeable (proven), then get it tested and live.
  - **The market gate fails closed (owner 2026-12-11: "yes, during database hiccup new orders should not go in"; P-118).** If
    `markets_disabled` or the gate cannot be read or raises, a new order is refused, the cause is logged and the account holder is
    emailed the order details (`config_store.trade_allowed`, `GATE_FAIL_CLOSED`). Only the market deny-list does this: the direction/
    location filters and the exec switch (`monitor_enabled`) still fail open on a read error. Built and test-specialist SHIP'd
    2026-12-16; NOT pushed, NOT deployed (`docs/STATUS.md` 0i).
  - **The removed-row block is enforced (owner 2026-12-01: "B - enforce the block - i want to trust trades 100%").** A
    ticker with an uncleared `epic_lookup_removed` row and no cached or pinned epic is not searched on IG and not ordered
    until instrument-master clears the row (`ig_shim.EPIC_REMOVED_ENFORCE`). The evidence search
    `get_epic(store=False)` is exempt. Not live until tested, shipped and verified (`docs/STATUS.md`).

- **CHANGE FREEZE until Friday 2026-11-06 20:00 UK -- owner 2026-11-02** ("do all 3 and then that's plan for no more
  changes until Friday at 8pm!!!"). After the three agreed changes (new-user request email alert, 100 extra
  instruments, better insights) no product enhancement is committed, pushed or deployed until then. **Faults in live
  trading ARE fixed during the freeze -- owner 2026-11-02: "faults in live trading should be fixed - product
  enhancements can wait"** (with the usual specialist SHIP, clean suite and live proof). Any other fault found is
  recorded in `ChangeRequests/`, not fixed.

- **Never send an order to IG again without first checking it is not already there -- owner 2026-11-14** ("on a retry -
  check it is not there first"). A timeout after the order request leaves it unknown whether IG holds the order; a blind
  retry can double the risk. Any retry or re-attempt of an order query IG's working orders (and positions) for that
  instrument, direction and level first; if it is there, record it and say so; place only when it is absent. Read-only
  IG calls may retry freely.
- **A failed-order alert is an EMAIL to the account holder that carries the order -- owner 2026-11-14** ("so long as an
  alert email is sent to give the user a chance to place an order - include the details of the order that has not been
  placed so the user can place it"; "email recipients must be the account holder for IG specific account alerts"; "slack
  has not been used for so long"). Every email about an order that was not placed or is in doubt lists instrument, IG epic,
  direction, type, size, entry, stop, take-profit and good-till (`notify.format_order_details`), and goes to the holder of
  that IG account (`ig_shim._profile_recipients`), not the global list. An alert that only reaches Slack reaches nobody. **Owner 2026-11-14: "slack only alerts should go to email - if we get too much email then that will need to be managed"**:
  every message `notify._send` posts to the `alerts` channel is also emailed (`_email_alert`: once a UTC day per subject and recipients, so two account holders with one subject each get it (P-110); ordinary alerts stop at 6 a day (`notify.ALERT_EMAILS_ORDINARY`), reserved ones may use up to 10 in all
  (`notify.ALERT_EMAILS_PER_DAY`), EXCEPT while the database is down: then it is sent anyway, but ONE email per running
  process in total (owner 2026-11-15, option B: at most one email per job run while the count cannot be kept); a caller that already emails passes `email=False`. Routine reports are NOT emailed (owner 2026-11-15: "if I am getting too many emails I will ignore them"): the
  end-of-day missed-trade digest, the post-trade review and the first-occurrence missed-trade post pass `email=False`; ordinary alerts stop at 6 a day (`notify.ALERT_EMAILS_ORDINARY`), reserved ones may use up to 10 in all (`notify.ALERT_EMAILS_PER_DAY`). The first-occurrence post
  is not emailed (deliberately quiet classes; the daily digest carries them). Direct posters in `run_lwr_watchdog`,
  `run_self_audit`, `run_session_watchdog`, `working_orders_report`, `run_hvf_orders` are not yet converted
  (`ChangeRequests/20261101.txt`).
  **The Slack code stays (it may be used in future) but nothing posts to it now -- owner 2026-11-14:** `notify.slack_enabled`
  is OFF unless `slack_ch_<channel>` is explicitly on, and an unreadable config is OFF (measured that day: `alerts` was
  unset, therefore ON, with a webhook configured). `test_slack_is_off.py` also fails any module that posts without asking it.
  **Aborted Order Bridge pass email (P-288; owner 2026-12-15):** P-143 "C": its own bucket `bridge_abort_emails`, at most 3 a
  day (inside the shared daily total of 10, which may use up the places first). P-144 "A": it lists order details only for
  Scanner Report triggers and counts the READY setups left out. P-145 "B": the error's words, masked and cut to 200
  characters, go only in the holder's email body, never in the subject, and the bridge never logs them.
- **The Order Bridge places orders for a user only if they have set up a trading profile (owner 2026-11-30).** Refusing a
  user without one is expected behaviour, not a fault (`hvf_web/order_bridge._already_working`).
- **Instruments with no matching IG instrument are quarantined, originals kept, and index gaps are then filled (owner 2026-11-30).**
  A missing `epic_lookup` row is not evidence of no IG instrument: evidence, lineage check, exact-list confirmation (rule 6) and the
  addition gates (`instrument-master`, same-day market-cap and sector backfills) apply.
- **The FTSE 100 is kept at 100 tradable instruments, topped up where short (owner 2026-11-30).** Extended 2026-11-30 to the FTSE 250 (kept at 250); no other index;
  additions pass the `instrument-master` gates and same-day backfills. But no non-member stand-in is added where IG does not list a FTSE 100/250 member; the index stays short on tradable names (owner 2026-11-30).
- **Market membership:** a share in two indices shows in both, its membership held once in one single place; overall totals count it once (owner 2026-11-30). A shared share is traded if any of its markets is on, in either direction (owner 2026-11-30). Not built.
- FTSE 350 is not a separate market: it is the FTSE 100 and FTSE 250 together, derived, not stored separately (owner 2026-11-30).
- **Quality first (owner 2026-11-30):** build three safeguards first, ahead of other work: (1) SME work cannot reach IG or the real database (BUILT 2026-12-05; opus test-specialist SHIP recorded in the 7e25bcd commit message (clean suite 2956 passed, 39/39 mutants); committed 7e25bcd and pushed with 8218c07, whose push CI (tests and secret scan) was green (7e25bcd has no run of its own); NOT deployed (UNVERIFIED without live access; no deploy is recorded in STATUS or ChangeRequests): release is gated on the IONOS `.env` switch-name check, parked by the owner because the IONOS ssh key is unset: `db_pool.live_access` refuses everything (database, IG, Storage, every email) unless Actions, the website, `HVF_LIVE=1`, or `HVF_LIVE=read` for reads only; it also refuses, naming the key, when `.env` sets any of the four process-mode switches; `docs/OPS_RUNBOOK.md` Live access); (2) live_state tests run only when explicitly enabled; (3) the identity audit must flag seeded known-wrong rows and print rows checked of the total. State of (2) and (3), checked on origin/main 2026-12-22: (2) BUILT (16e376b: `conftest.py` skips `live_state` tests unless `HVF_LIVE_STATE_TESTS=1`); (3) PARTLY BUILT (P-24): the nightly identity sweep prints rows checked of the total and fails when a held row (canary) comes out OK, but its canaries are only the rows held at the time; seeded known-wrong rows judged on every run are not built.
- **Per-user markets (owner 2026-12-02).** DECIDED, NOT BUILT (tracked `ChangeRequests/20261201.txt` P-21; build starts only after the owner sees the per-user migration table).
  (1) A market trades for a user only if BOTH that user's setting and the system setting allow it. The system setting is the gate; a user's choice can only narrow it. Owner verbatim: "different users will have different markets they can trade - they can only be traded if the system settings allow them to be traded" and "The users settings are a subset of the system settings".
  (2) Users OPT IN (`markets_on`); a new user starts with none; one list controls both what the user sees and what they trade (Q6 B, Q12 A).
  (3) Bridge READY pre-orders must obey the user's market choice too (Q11 A).
  (4) When the SYSTEM switches a market off, existing IG working orders and open positions in it are NOT cancelled; the account holder is emailed their details once (Q10 C, Q14 A). A user's own opt-out sends no email (Q13 B).
  (5) Today (architect, from code): `markets_off` is the stored list and READY pre-orders skip it; nothing enforces (3) yet.
- **Owner 2026-12-08:** "Crypto, FX and Government Bonds are not considered for trading currently - THIS MAY CHANGE in 2027".
- **Public job logs (owner 2026-12-22, answer "A"):** Actions job logs must not print scanner results, tickers or IG
  epics (see also 2026-10-21, no scanner data to GitHub). The SMEs may fix this as an exception to P-235: all jobs, a
  narrow fix first. The exception covers nothing else.
- **Owner 2026-12-22, answer "B":** P-301, P-300 and P-288 are fixed as a second exception to P-235: code only, each
  with test-specialist SHIP; no IG reads, data or settings changes; monitor jobs stay off; the X posting wait is not
  approved.
- **`WEB_BRIDGE` is the only enabled execution source.** Bridge changes are production trading changes.
- **Daily loss limit on Order Bridge orders (owner 2026-12-08: "what ever quant dev suggests", asked A leave as is / B daily
  loss limit only / C loss and open-position limits).** quant-dev: **B**, switched on only once `daily_pnl` is shown true
  (P-80/P-70 applied and data-quality verified); not C until the `positions` table follows IG (P-64/P-69). Replaces the
  2026-07-11 exemption for the daily loss limit only; the open-position limit exemption stands. **DECIDED, NOT BUILT:**
  `ig_shim.place_working_order` still applies neither limit.
- **Moving stops before target (owner 2026-12-08, answer "B", asked A leave stops / B test first then decide / C switch a
  trailing stop on now).** No stop is moved at IG before target until the measured test is run and the owner decides on
  its figures; not C now. quant-dev recommended B; project-manager A now while measuring B. **Not tested, not built.**
- **A new position that cannot be tested on the volume tests is emailed, not closed (owner 2026-12-12, answer "B", asked
  A leave as is / B email you with the position details and you decide / C test it the next trading day and close it if it
  failed).** Today such a position stays open and nobody is told. project-manager and quant-dev recommended B: one email
  per position, with the position details and the missing break-bar measure; C is not to be built until a next-day-close
  replay has been run. **DECIDED, NOT BUILT.**
  **Late figures (owner 2026-12-12, answer "B"):** the figures can arrive after the day the position opened, and the system
  looks only at today's positions, so nothing happens. Asked what should happen if the late figures show the position failed
  the volume tests (A nothing / B email you once with the details, nothing is closed / C close it automatically): one email,
  nothing closed. project-manager and quant-dev recommended B (Medium). **DECIDED, NOT BUILT.**
  **Second email (owner 2026-12-12, answer "A", asked A send the second email / B one email per position):** a position
  already emailed as "could not test" that late figures then show failed gets the "failed" email too: at most two emails
  per position, nothing closed. project-manager and quant-dev recommended A (Medium). **DECIDED, NOT BUILT.**
  **Auto-close switched off (owner 2026-12-12, answer "B", asked A no emails / B still email, nothing closed):** neither
  email depends on the auto-close switch. quant-dev recommended B (Medium). **DECIDED, NOT BUILT.**
- **The automatic close leaves the account holder's own trades alone (owner 2026-12-22, answering "Yes, leave mine
  alone" to "Should the automatic close leave your own trades alone?"; an exception to P-235; register P-311).**
  `auto_close_failed_opens` acts only on a position the system placed: its IG deal id is `working_orders.deal_id` for that
  account, any status (never `fill_deal_id`, which can be an inferred match). No match: left open and counted. Lookup
  fails: nothing is closed, the cause is named, the run fails. The trading state audit uses the same function.
- **ONE trigger calculation, used by everything -- owner 2026-10-31: "never was more than one calculation needed".**
  The Scanner Report's trigger set (`server._open_trigger_setups` / `_report_setup`, judged on trigger-date values) is
  the only definition of "a trigger to act on". The Order Bridge, emails and every other consumer call it; none
  re-derives triggers or limits from the snapshot or the latest bar. Measured 2026-10-30: the bridge kept its own
  definition and 40 of 66 report triggers got no order.
- **The bridge orders a report trigger only on its trigger day or the next trading day -- owner 2026-10-31**
  (`order_bridge.BRIDGE_MAX_TRIGGER_AGE_TRADING_DAYS`, applied in `order_bridge._candidates`: at most 1 weekday since
  the trigger date AND, when the summary's `last_bar` section has the instrument, no bar after the trigger bar -- a gap
  in the bars can only tighten it; a one-day exchange holiday after a trigger costs that order). Replay of every report
  trigger of the last 90 days at its original entry: +1.29R on the trigger day, +0.14R one day late, -0.23R to -0.51R
  at 2-10 days late (89 triggers passing his limits). Older triggers stay on the report, unordered.
- **No order risks more than 2x the risk per trade because of IG's minimum deal size -- owner 2026-11-01**
  ("please progress with this"). Measured that day: the 43 filled bridge trades made +4.70R but lost £16.84; the
  10 placed at IG's minimum with > 2x the 2% risk held 73% of all £ at risk and returned -0.79R. Such an order is
  skipped with a logged reason, not placed at the minimum (`ig_shim.calculate_position_size`).
- **Let Winners Run is to go live, configurable for each user (owner 2026-12-06).** He answered "c" (go live) and said
  "this ability to let winners run must be configurable for each user". Not switched on; preconditions and what is built
  are in `docs/STATUS.md`.
- **Our trade records must follow IG automatically (owner 2026-12-06: "do not resolve manually now as a one off, make sure
  this is never an issue again").** Said of fills and closes missing from or wrong in our tables. Not fixed by hand: fills and
  closes are recorded from IG, reconciled on a schedule, and a mismatch is emailed. Not built (`ChangeRequests/20261201.txt` P-70).
- **AUS Open, UK Open and US Open stay DISABLED on cron-job.org — owner decision, settled 2026-10-08.**
  Last runs 2026-08-06. Do not re-enable them, do not "fix" anything that reports them missing, and do not
  raise them again. Session Watchdog skips any session whose cron-job.org job is disabled.
- **Data-quality findings are resolved by the data-quality SME (with instrument-master for `epic_lookup` rows); they do not go to the owner -- owner 2026-11-06** ("I am still getting
  email each night about 100's of instruments - please resolve them yourself - I do not plan to pick these up"). The
  Data Quality Audit emails only a wrong-instrument finding on a live order or position; the rest stay in
  `data_quality_log` and the run log for the data-quality SME. His "resolve them yourself" is also the approval to change those
  `epic_lookup` rows, removed rows kept in `epic_lookup_removed`.
- **An alert is tested on whether it is true, not whether it was sent -- owner 2026-11-06** ("insufficient testing that
  hit me with conerning alerts - testing must improve !!"). Before any alert reaches the owner, run it on real data,
  read the output, measure how many findings are true, and add a real-row regression test. "Email sent" in a log
  verifies delivery only: the 10-27 audit email was marked verified that way, and 50 of its 52 scanned findings pass
  `get_epic`'s own name check.
- **Alerts go by EMAIL. Slack is no longer used** (owner, 2026-10-08). An alert that only posts to a
  `SLACK_*` webhook reaches nobody. `run_cron_watch._notify` emails. **Every job emails the same way** (owner
  2026-10-27: "use the same method"): the workflow passes `RESEND_API_KEY`, `YAHOO_USER`, `YAHOO_APP_PASSWORD`, and
  the code calls `trade_email.send_simple_email` -- without them the job logs "No email sender configured" and
  sends nothing. `notify.alert_system_error` emails too, **capped** (owner: "140 is way too many"): the same alert
  once a UTC day to the same recipients (P-110); ordinary alerts stop at 6 a day (`notify.ALERT_EMAILS_ORDINARY`), reserved ones may use up to 10 in all (`notify.ALERT_EMAILS_PER_DAY`).
- **Off-hours rule relaxed for one read-only IG search (owner 2026-11-21, "q1) -  run it anytime"; recorded in
  `docs/STATUS.md` the Note 2026-11-21 row).** The read-only IG name search of unresolved tickers may run at any time, not only after
  23:00 UTC. Limits stay: at most 10 searches a minute, and stop for good at the first allowance refusal. All other
  hand-run bulk IG reads still run only after the 23:00 UTC Price History Audit. The 2026-11-08 breach history is unchanged.
- **Supabase free tier**: 500 MB database, 5 GB/month egress, **15-client session pool**. A `DELETE`
  frees nothing. Storage has returned 402 since 2026-08-16 (egress quota); the snapshot publishes to
  IONOS instead.
- **If Supabase refuses reads or writes, the site must keep serving from IONOS without an error** (owner,
  2026-10-08). The web tier fails fast on a DB error so it can fall back; only GitHub Actions jobs wait
  for a free pool slot (`db_pool._pool_full_patience`).
- **A green Scanner Snapshot Publish run does not mean Supabase was published** — the step is
  `continue-on-error`. Ask `scanner_snapshot_store.current_metadata()`. Restore procedure:
  `docs/OPS_RUNBOOK.md` §4.
- **Read files, not the database — owner architectural decision, 2026-10-21.** Price data changes only at
  the twice-daily refresh (03:30 Morning Chain, 18:30 scan), so it is read from the database ONCE per refresh
  into a file, and every later step, job and the website reads that file. Only two things read the
  database: the step that builds the file, and live trading state (working orders, positions, IG login
  pause, sent-email record, user settings). A file is used only when its price-data version matches the
  database's; otherwise fall back to the database. A step moves only when its output from the file is
  identical, row for row, to its output from the database. New code that reads `price_history` or any
  refresh-derived table outside the file builder needs the owner's approval. **The files must be proven
  correct or they are useless** (owner, 2026-10-21): every section of every build is compared with the
  database, and a file that fails, or whose price data has changed since it was built, is not used. Egress was 4.84x the free
  limit when this was decided; progress is in `docs/STATUS.md`. **Owner 2026-10-23 (egress 4.59x): "move this live asap"** -- every job
  that has the file reads it (`PRICE_BARS=on`); new readers still go through shadow first.
- **Scanner output and data never go to GitHub — owner, 2026-10-21.** The repository is PUBLIC. No
  workflow may save scanner output, summaries, price data, database backups or secrets as a GitHub
  artifact: an artifact's listing is public (measured, HTTP 200 anonymously) and, per GitHub's
  documentation, any signed-in GitHub user can download it. Files live on IONOS; jobs fetch them over SSH.
  **Git is for code, never operational files** (owner, 2026-10-21: "stopping use of git for operational
  files is very important"): no workflow commits or pushes to the repository, and no output, report, query
  result or data file is tracked (`test_git_is_for_code.py`).
- **numpy is fatal on the IONOS host** (SIGSYS, uncatchable, shows as HTTP 500 after ~120 s). Compute in
  Actions, store it, have the web tier read it — see `skills_src/ah-data-sources`.
- **Never "optimise" `_winLedger`'s sort** — the replay compounds; `localeCompare` → `<` moved the wallet
  by £1,037.
- **The weekly backup does not dump `price_history`'s rows** (owner, 2026-10-23: "yes") -- its definition only. The
  rows' backup is the verified price bars file on IONOS (`/home/www/data/price_bars`). Most of every dump's egress.
- **Every Python package a job installs is pinned exactly in `constraints.txt`** (2026-10-26), applied by
  `requirements.txt` and by every direct `pip install` (`test_scramp_pin.py`). An unpinned upstream release --
  scramp 1.5.0, PyPI 2026-10-25 17:43Z -- broke every database login from 18:30 that day. Upgrade by changing
  `constraints.txt` and passing the suite, never by letting a job pick up "latest".
- **Secrets** live in Supabase `app_secrets`, GitHub and `.env`. Keep `.env` complete as a cold backup.
  The owner provides none in chat and does not expect to be asked.
