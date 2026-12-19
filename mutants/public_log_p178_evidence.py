"""Mutants for the P-178 evidence follow-up (developer 2026-12-18; the test specialist reviews and extends).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/public_log_p178_evidence.py"""
T = ["test_public_log_p178_evidence.py"]
IG, BR, DR, UK = "ig_shim.py", "hvf_web/order_bridge.py", "run_daily_report.py", "run_uk_morning_brief.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("placed_evidence_not_stored", IG, "session_name=session_name, signal_summary=signal_db,",
      "session_name=session_name, signal_summary=signal_str,"),
    m("evidence_not_capped", IG, "{_evidence[:ORDER_EVIDENCE_MAX_CHARS]}", "{_evidence}"),
    m("evidence_into_the_alerts_message", IG, "session_name, signal_str, user=profile.get(\"name\", \"Owner\"),",
      "session_name, signal_db, user=profile.get(\"name\", \"Owner\"),"),
    m("evidence_into_the_public_log", IG, "    signal_db = f\"{signal_str} | limits {_evidence[:ORDER_EVIDENCE_MAX_CHARS]}\"\n",
      "    signal_db = f\"{signal_str} | limits {_evidence[:ORDER_EVIDENCE_MAX_CHARS]}\"\n    log.info(signal_db)\n"),
    m("refusal_keeps_reason_without_values", IG, "LAST_ORDER_SKIP[ticker] = f\"{_reason} [{_evidence}]\"", "LAST_ORDER_SKIP[ticker] = _reason"),
    m("code_defaults_login_in_actions", IG, "\"<login>\" if in_actions() else repr(_login)", "repr(_login)"),
    m("code_defaults_profile_in_actions", IG, "\"<profile>\" if in_actions() else repr((profile or {}).get(\"name\"))",
      "repr((profile or {}).get(\"name\"))"),
    m("name_retry_names_ticker", IG, "log.info(f\"get_epic {hide(ticker)}: no ticker-name match", "log.info(f\"get_epic {ticker}: no ticker-name match"),
    m("name_retry_names_company", IG, "'{hide_in(name_term, name_term)}'\")", "'{name_term}'\")"),
    m("quality_floor_names_ticker", IG, "log.info(f\"{hide(ticker)}: below the quality floor — no working order\" if in_actions() else _why)",
      "log.info(_why)"),
    m("quality_floor_cause_dropped", IG, "        LAST_ORDER_SKIP[ticker] = _why\n        log.info(f\"{hide(ticker)}: below the quality floor",
      "        log.info(f\"{hide(ticker)}: below the quality floor"),
    m("tight_stop_names_ticker", IG, "log.info(f\"{hide(ticker)}: stop too tight for IG intraday — no working order\" if in_actions() else _why)",
      "log.info(_why)"),
    m("tight_stop_cause_dropped", IG, "        LAST_ORDER_SKIP[ticker] = _why\n        log.info(f\"{hide(ticker)}: stop too tight",
      "        log.info(f\"{hide(ticker)}: stop too tight"),
    m("consensus_names_ticker", IG, "                 if in_actions() else _why)\n        return None", "                 if False else _why)\n        return None"),
    m("consensus_cause_dropped", IG, "        LAST_ORDER_SKIP[ticker] = _why\n        log.info(f\"{hide(ticker)}: funnel direction",
      "        log.info(f\"{hide(ticker)}: funnel direction"),
    m("daily_report_printed_in_actions", DR, "        if in_actions():\n            log.warning(\"Daily report not printed", "        if False:\n            log.warning(\"Daily report not printed"),
    m("daily_report_never_printed", DR, "        else:\n            print(report)", "        else:\n            pass"),
    m("uk_brief_printed_in_actions", UK, "        if in_actions():   # P-178", "        if False:   # P-178"),
    # Test specialist 2026-12-19: a hand run must still print the brief.
    m("uk_brief_never_printed", UK, "                print(txt)", "                pass"),
    m("bridge_stale_reason_kept", BR, "            order_skip_reason(tk)   # forget an earlier trigger's refusal", "            pass   # forget an earlier trigger's refusal"),
]
