"""Mutants for P-95 (a Yahoo name lookup that did not happen is "could not check", never WRONG). Test-specialist 2026-12-17.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p95_could_not_check.py   -- every one must be KILLED."""
T = ["test_identity_sweep.py", "test_dqa_findings_email.py"]
DQA = "run_data_quality_audit.py"
DOWN = "            down = str(ig_shim._YNAME_WHY.get(t, \"\")).startswith(ig_shim._WHY_UNREACHABLE)\n"

MUTANTS = [
    {"id": "fix_removed_down_never_true", "file": DQA, "find": DOWN, "replace": "            down = False\n"},
    {"id": "any_empty_name_reason_is_down", "file": DQA, "find": DOWN,
     "replace": "            down = bool(ig_shim._YNAME_WHY.get(t))\n"},
    {"id": "code_rules_not_consulted_when_down", "file": DQA,
     "find": "\"COULD_NOT_CHECK\" if down and not ig_shim._wrong_market(t, e)", "replace": "\"COULD_NOT_CHECK\" if down"},
    {"id": "depositary_rule_applied_when_down", "file": DQA,
     "find": "\"COULD_NOT_CHECK\" if down and not ig_shim._wrong_market(t, e)",
     "replace": "\"COULD_NOT_CHECK\" if down and not ig_shim._wrong_market(t, e, d, y)"},
    {"id": "could_not_not_counted", "file": DQA, "find": "            could_not += 1 ", "replace": "            pass "},
    {"id": "could_not_check_tallied_as_a_verdict", "file": DQA,
     "find": "            could_not += 1          # a held row here counts in canaries but is not claimed as caught\n"
             "            continue\n",
     "replace": "            could_not += 1\n"},
    {"id": "could_not_check_not_in_rise_total", "file": DQA,
     "find": "    unchecked = tally[\"UNVERIFIED\"] + could_not ", "replace": "    unchecked = tally[\"UNVERIFIED\"] "},
    {"id": "could_not_check_is_unchecked_row_failure", "file": DQA,
     "find": "    if checked + could_not < len(cached):\n", "replace": "    if checked < len(cached):\n"},
    {"id": "raised_row_not_a_failure", "file": DQA,
     "find": "    if checked + could_not < len(cached):\n", "replace": "    if checked + could_not < 0:\n"},
    {"id": "detail_claims_yahoo_name_when_down", "file": DQA,
     "find": "f\"checked — {what}\" if down else", "replace": "f\"checked — {what}\" if False else"},
    {"id": "price_rotation_failure_not_listed", "file": DQA,
     "find": "            not_checked.append(ticker) ", "replace": "            pass "},
    {"id": "price_rotation_failure_hidden_from_batch", "file": DQA,
     "find": "+ (f\"; could not check {len(not_checked)}: {', '.join(not_checked[:10])}\" if not_checked else \"\")",
     "replace": "+ \"\""},
    {"id": "price_rotation_failure_error_type_dropped", "file": DQA,
     "find": "could not check — {type(e).__name__}: {hide_in(e, ticker)}", "replace": "could not check — {hide_in(e, ticker)}"},
]
for _m in MUTANTS:
    _m.setdefault("tests", T)
MUTANTS.append({"id": "stale_unreachable_kept_after_an_answer", "file": "ig_shim.py",
                "find": "    if name:\n        _YNAME_WHY.pop(ticker, None)\n", "replace": "    if name:\n        pass\n",
                "tests": ["test_identity_sweep.py"]})
for _id, _find, _rep in (
        ("yahoo_http_errors_left_swallowed", "        debug.hide_exceptions = False\n", "        pass\n"),
        ("yahoo_switch_not_put_back", "            debug.hide_exceptions = hidden\n", "            pass\n"),
        ("real_404_read_as_unreachable", "if status == 404 and", "if status == 0 and"),
        ("any_404_read_as_no_name", ' and "Quote not found" in response.text', ""),
        ("any_http_error_read_as_no_name", 'if status == 404 and "Quote not found" in response.text:', "if status:")):
    MUTANTS.append({"id": _id, "file": "ig_shim.py", "find": _find, "replace": _rep, "tests": ["test_identity_sweep.py"]})
MUTANTS.append({"id": "unreachable_lookup_cached", "file": "ig_shim.py",
                "find": "    if not unreachable:\n        _YNAME_CACHE[ticker] = name\n",
                "replace": "    _YNAME_CACHE[ticker] = name\n", "tests": ["test_identity_sweep.py"]})

# Second review (test-specialist, 2026-12-17): restore on error, status in the reason, loose 404 matches.
T2 = ["test_identity_sweep.py", "test_epic_identity_checks.py", "test_error_clarity.py", "test_dqa_findings_email.py"]
MUTANTS += [dict(m, tests=T2) for m in (
    {"id": "restore_only_on_success", "file": "ig_shim.py",
     "find": "        finally:\n            debug.hide_exceptions = hidden\n",
     "replace": "            debug.hide_exceptions = hidden\n        finally:\n            pass\n"},
    {"id": "why_drops_http_status", "file": "ig_shim.py",
     "find": "{_WHY_UNREACHABLE}: {type(e).__name__}{http}", "replace": "{_WHY_UNREACHABLE}: {type(e).__name__}"},
    {"id": "loose_not_found_match", "file": "ig_shim.py",
     "find": '"Quote not found" in response.text', "replace": '"Not Found" in response.text'},
    {"id": "any_4xx_is_no_name", "file": "ig_shim.py",
     "find": 'if status == 404 and "Quote not found" in response.text:', "replace": "if status and 400 <= status < 500:"},
    {"id": "switch_forced_true_after", "file": "ig_shim.py",
     "find": "            debug.hide_exceptions = hidden\n", "replace": "            debug.hide_exceptions = True\n"},
)]
