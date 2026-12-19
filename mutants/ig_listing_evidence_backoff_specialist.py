"""Test-specialist mutants for P-212 items 8 and 9 (pending() back-off, the IG data-refusal email). Measured 2026-12-19:
11 of 18 are killed by test_ig_listing_evidence.py alone; the other 7 (boundary_ge, days_31, error_is_none, first_row_seen,
last_row_seen, subject_varies, prefix_kept_in_body) need test_ig_listing_evidence_backoff_specialist.py.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/ig_listing_evidence_backoff_specialist.py"""
T = ["test_ig_listing_evidence.py", "test_ig_listing_evidence_backoff_specialist.py"]
JOB = "run_ig_listing_evidence.py"


def m(id_, find, replace):
    return {"id": id_, "file": JOB, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("boundary_ge", "and not error and at > since", "and not error and at >= since"),
    m("days_29", "BACKOFF_DAYS = 30 ", "BACKOFF_DAYS = 29 "),
    m("days_31", "BACKOFF_DAYS = 30 ", "BACKOFF_DAYS = 31 "),
    m("since_hours", "timedelta(days=BACKOFF_DAYS)", "timedelta(hours=BACKOFF_DAYS)"),
    m("error_ignored", "and not error and at", "and at"),
    m("error_is_none", "and not error and at", "and error is None and at"),
    m("refused_not_backed_off", 'BACKOFF_OUTCOMES = ("not_found", "refused")', 'BACKOFF_OUTCOMES = ("not_found",)'),
    m("not_found_not_backed_off", 'BACKOFF_OUTCOMES = ("not_found", "refused")', 'BACKOFF_OUTCOMES = ("refused",)'),
    m("any_outcome_backs_off", "outcome in BACKOFF_OUTCOMES", "outcome is not None"),
    m("lately_ignored", "return item[0] not in first and outcome", "return outcome"),
    m("first_row_seen", "if ticker not in by_ticker or at > by_ticker[ticker][0]:", "if ticker not in by_ticker:"),
    m("last_row_seen", "if ticker not in by_ticker or at > by_ticker[ticker][0]:", "if True:"),
    m("pair_ignored", "return by_pair.get((ticker, epic)) if epic else by_ticker.get(ticker)", "return by_ticker.get(ticker)"),
    m("every_stop_emailed", "refusal = stop if stop.startswith(REFUSED_PREFIX) else None", "refusal = stop"),
    m("subject_varies", '"IG refused a data call mid-run; the run stopped",',
      'f"IG refused a data call mid-run; the run stopped {stop}",'),
    m("email_off", '"IG logins were not paused by this.", email=True)', '"IG logins were not paused by this.", email=False)'),
    m("prefix_kept_in_body", 'f"{stop[len(REFUSED_PREFIX):]}\\n', 'f"{stop}\\n'),
    m("alert_inside_loop_before_save", "            code = 1\n            refusal = stop if",
      "            _alert_refusal(stop)\n            code = 1\n            refusal = stop if"),
]
