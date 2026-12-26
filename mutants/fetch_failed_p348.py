"""Mutants for the failed snapshot fetch (P-348; test specialist 2026-12-26).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/fetch_failed_p348.py"""
T = ["test_fetch_failed_p348.py", "test_fetch_failed_p348_specialist.py"]
SH, WF, OB = ".github/scripts/fetch_ionos_evening.sh", ".github/workflows/trading-order-bridge.yml", "hvf_web/order_bridge.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # ---- the script ----
    m("no_retry", SH, "for attempt in 1 2 3; do", "for attempt in 1; do"),
    m("four_attempts", SH, "for attempt in 1 2 3; do", "for attempt in 1 2 3 4; do"),
    m("retry_everything", SH, '[ "$rc" -eq 255 ] || break', '[ "$rc" -ne 0 ] || break'),
    m("wait_after_last", SH, 'if [ "$attempt" -lt 3 ]; then sleep', 'if [ "$attempt" -lt 9 ]; then sleep'),
    m("wait_changed", SH, "IONOS_RETRY_SLEEP:-15", "IONOS_RETRY_SLEEP:-1"),
    m("partial_appended", SH, '> "$part" 2> "$err"', '>> "$part" 2> "$err"'),
    m("ssh_words_printed", SH, '> "$part" 2> "$err" || rc=$?', '> "$part" 2> >(tee "$err" >&2) || rc=$?'),
    m("key_left_behind", SH, 'rm -f -- "${key:?}" "${err:?}" "${part:?}"', 'rm -f -- "${err:?}" "${part:?}"'),
    m("err_left_behind", SH, 'rm -f -- "${key:?}" "${err:?}" "${part:?}"', 'rm -f -- "${key:?}" "${part:?}"'),
    m("part_left_behind", SH, 'rm -f -- "${key:?}" "${err:?}" "${part:?}"', 'rm -f -- "${key:?}" "${err:?}"'),
    m("no_trap", SH, "trap cleanup EXIT\n", "\n"),
    m("missing_is_ssh", SH, "44)  fail 3", "44)  fail 4"),
    m("ssh_is_missing", SH, "255) fail 4", "255) fail 3"),
    m("unreadable_code", SH, "*)   fail 5", "*)   fail 3"),
    m("bad_json_code", SH, "fail 6 ", "fail 5 "),
    m("json_not_checked", SH, "json.load(open(sys.argv[1], encoding='utf-8'))", "None"),
    m("missing_not_told_apart", SH, "|| exit 44; cat", "&& cat"),
    m("cause_not_output", SH, 'echo "fetch_cause=$2" >> "$GITHUB_OUTPUT"', ":"),
    m("level_ignored", SH, "::${IONOS_FETCH_LEVEL:-error}::", "::error::"),
    m("connect_timeout_lost", SH, " -o ConnectTimeout=20", ""),
    m("unknown_cause_lost", SH, 'echo "cause not recognised"', 'echo "network unreachable"'),
    # ---- the workflow ----
    m("wf_rc_not_recorded", WF, 'echo "fetch_rc=$?" >> "$GITHUB_OUTPUT"', ":"),
    m("wf_failure_swallowed", WF, "            exit 1\n          }", "            exit 0\n          }"),
    m("wf_email_always", WF, "if: failure() && steps.snapshot.outputs.fetch_rc != ''", "if: failure()"),
    m("wf_real_ig_key", WF, "IG_API_KEY:    no-ig-in-this-step", "IG_API_KEY:    ${{ secrets.IG_API_KEY }}"),
    m("wf_ig_word_missing", WF, "          IG_ACCOUNT_ID: no-ig-in-this-step\n", ""),
    m("wf_cause_not_passed", WF, "steps.snapshot.outputs.fetch_cause }}", "steps.snapshot.outputs.cause }}"),
    m("wf_summary_level", WF, "IONOS_FETCH_LEVEL: warning", "IONOS_FETCH_LEVEL: error"),
    # ---- the email ----
    m("runs_the_pass", OB, 'if "--fetch-failed" in (argv or []):', "if False:"),
    m("argv_not_passed", OB, "raise SystemExit(main(sys.argv[1:]))", "raise SystemExit(main())"),
    m("cause_ignored", OB, 'os.environ.get("FETCH_CAUSE") or (', '"" or ('),
    m("not_unfetched", OB, "unfetched = isinstance(exc, SnapshotNotFetched)", "unfetched = False"),
    m("no_pass_time", OB, 'subject += f", pass of {datetime.now(timezone.utc):%H:%M} UTC"', "pass"),
    m("cause_not_in_label", OB, "detail = str(exc) if unfetched else kind", "detail = kind"),
    m("unknown_candidates_unsaid", OB, "The candidates are unknown, so no order list is available. ", ""),
    m("profile_dropped", OB, "_abort(SnapshotNotFetched(cause), [], profile)", "_abort(SnapshotNotFetched(cause), [], None)"),
]
