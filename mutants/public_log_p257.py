"""Test-specialist mutants for P-257 / P-308 (narrow public-log set, tree a1eeca3c, 2026-12-22): each changed line gets its
instrument back, loses its pointer or loses its private record, and the epic mask is weakened.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/public_log_p257.py"""
T = ["test_public_log_p257.py", "test_public_log_p257_specialist.py", "test_log_mask.py"]
IG, PA, DQ, RP, TE, LM = ("ig_shim.py", "price_action.py", "run_data_quality_audit.py", "run_hvf_report.py",
                          "trade_email.py", "log_mask.py")


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("wick_names", PA, "OHLC sanitise {hide(ticker)}", "OHLC sanitise {ticker}"),
    m("trend_up_names", PA, "trend {hide(ticker)}: 10wk structure said up", "trend {ticker}: 10wk structure said up"),
    m("trend_down_names", PA, "trend {hide(ticker)}: 10wk structure said down", "trend {ticker}: 10wk structure said down"),
    m("stale_names", PA, "dropped {hide(ticker)} [", "dropped {ticker} ["),
    m("invariant_names", PA, "violation {hide(ticker)}:", "violation {ticker}:"),
    m("invariant_pointer_lost", PA, "\"instrument in hvf_suppressed_log\")", "\"instrument\")"),
    m("stale_row_hidden", PA, "t=ticker, tf=_stale[0]", "t=hide(ticker), tf=_stale[0]"),
    m("invariant_row_hidden", PA, "t=ticker, tf=best.get(", "t=hide(ticker), tf=best.get("),
    m("tradeable_names", RP, "TRADEABLE: {hide(r['ticker'])}", "TRADEABLE: {r['ticker']}"),
    m("developing_names", RP, "DEVELOPING: {hide(r['ticker'])}", "DEVELOPING: {r['ticker']}"),
    m("yahoo_404_names", IG, "lookup for {hide(ticker)}: 404", "lookup for {ticker}: 404"),
    m("yahoo_fail_names", IG, "lookup failed for {hide(ticker)}{http}", "lookup failed for {ticker}{http}"),
    m("yahoo_fail_error_names", IG, "{type(e).__name__}: {hide_in(e, ticker)} \"\n                        f\"(not cached",
      "{type(e).__name__}: {e} \"\n                        f\"(not cached"),
    m("yahoo_pointer_always", IG, "to see which instrument\" if in_actions() else \"\"", "to see which instrument\""),
    m("yahoo_pointer_never", IG, "to see which instrument\" if in_actions() else \"\"", "to see which instrument\" if False else \"\""),
    m("cached_names", IG, "Epic cached: {hide(ticker)}", "Epic cached: {ticker}"),
    m("cached_epic", IG, "{hide(epic)} (the row", "{epic} (the row"),
    m("cached_pointer_lost", IG, " (the row is in epic_lookup)", ""),
    m("audit_names", DQ, "{hide(ticker)}: could not check", "{ticker}: could not check"),
    m("audit_error_names", DQ, "why = f\"{type(e).__name__}: {hide_in(e, ticker)}\"",
      "why = f\"{type(e).__name__}: {e}\""),
    m("audit_pointer_always", DQ, "admin Batch Activity row\" if in_actions()", "admin Batch Activity row\" if True"),
    m("audit_private_name_hidden", DQ, "not_checked.append(ticker)", "not_checked.append(hide(ticker))"),
    m("trade_email_names", TE, "failed for {log_mask.hide(ticker)}:", "failed for {ticker}:"),
    m("trade_email_type_lost", TE, "{type(e).__name__} (instrument", "error (instrument"),
    m("epic_mask_off", LM, "EPIC.sub(\"<epic>\", DEAL.sub(\"<deal>\", EMAIL.sub(\"<email>\", text)))",
      "DEAL.sub(\"<deal>\", EMAIL.sub(\"<email>\", text))"),
    m("epic_one_part_only", LM, "(?:[A-Za-z0-9_&-]+\\.)+IP", "(?:[A-Za-z0-9_&-]+\\.)IP"),
    m("epic_upper_only", LM, "(?:[A-Za-z0-9_&-]+\\.)+IP", "(?:[A-Z0-9_&-]+\\.)+IP"),
    m("epic_no_left_guard", LM, "(?<![A-Za-z0-9])[A-Z]{2}\\.[A-Z]", "[A-Z]{2}\\.[A-Z]"),
    m("epic_no_right_guard", LM, "+IP(?![A-Za-z0-9])", "+IP"),
    m("epic_market_letter_d_only", LM, "[A-Z]{2}\\.[A-Z]\\.(", "[A-Z]{2}\\.D\\.("),
    m("epic_underscore_dropped", LM, "[A-Za-z0-9_&-]+\\.)+IP", "[A-Za-z0-9-]+\\.)+IP"),
]
