"""Test-specialist mutants for P-178 (review of dc1cd77, rebased 542907a, 2026-12-18): every masked public-log line in
ig_shim.py and hvf_web/order_bridge.py gets its instrument or value back, and the private record is dropped.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/public_log_p178.py"""
T = ["test_public_log_p178.py", "test_public_log_p178_specialist.py"]
IG, BR = "ig_shim.py", "hvf_web/order_bridge.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # --- ig_shim: the personal-limits gate -----------------------------------------------------------------------------
    m("blocked_line_names_ticker", IG, "log.info(f\"{hide(ticker)}: blocked by personal trading limits{_detail}\")",
      "log.info(f\"{ticker}: blocked by personal trading limits{_detail}\")"),
    m("blocked_line_keeps_values_in_actions", IG, "                       if in_actions() else f\" — {_reason}. [{_evidence}]\")",
      "                       if False else f\" — {_reason}. [{_evidence}]\")"),
    m("blocked_line_masked_on_a_hand_run", IG, "                       if in_actions() else f\" — {_reason}. [{_evidence}]\")",
      "                       if True else f\" — {_reason}. [{_evidence}]\")"),
    m("blocked_reason_not_kept_privately", IG, "            LAST_ORDER_SKIP[ticker] = f\"{_reason} [{_evidence}]\"\n            _detail", "            _detail"),
    m("passed_line_names_ticker", IG, "log.info(f\"{hide(ticker)}: PASSED personal trading limits\"",
      "log.info(f\"{ticker}: PASSED personal trading limits\""),
    m("passed_line_keeps_values_in_actions", IG, "(\"\" if in_actions() else f\" [{_evidence}]\")", "(f\" [{_evidence}]\")"),
    m("passed_line_masked_on_a_hand_run", IG, "(\"\" if in_actions() else f\" [{_evidence}]\")", "(\"\")"),
    m("code_defaults_line_names_ticker", IG, "                      hide(ticker), \"<login>\" if in_actions() else repr(_login),",
      "                      ticker, \"<login>\" if in_actions() else repr(_login),"),
    m("evidence_unavailable_names_ticker", IG, "log.warning(f\"{hide(ticker)}: personal trading-limit evidence unavailable",
      "log.warning(f\"{ticker}: personal trading-limit evidence unavailable"),
    m("evidence_unavailable_error_unmasked", IG, "evidence unavailable — no order: {hide_in(e, ticker)}\")",
      "evidence unavailable — no order: {e}\")"),
    # --- ig_shim: trade filters, sizing, epic search -------------------------------------------------------------------
    m("trade_filter_line_names_ticker", IG, "        log.info(f\"{hide(ticker)}: {hide_in(why, ticker)}.\")",
      "        log.info(f\"{ticker}: {hide_in(why, ticker)}.\")"),
    # security 2026-12-18: config_store.no_market_reason quotes the instrument inside `why`
    m("no_market_reason_unmasked", IG, "        log.info(f\"{hide(ticker)}: {hide_in(why, ticker)}.\")",
      "        log.info(f\"{hide(ticker)}: {why}.\")"),
    m("size_fail_names_ticker", IG, "size calc failed for {hide(ticker)}: {hide_in(e, ticker)}\")",
      "size calc failed for {ticker}: {hide_in(e, ticker)}\")"),
    m("size_fail_error_unmasked", IG, "size calc failed for {hide(ticker)}: {hide_in(e, ticker)}\")",
      "size calc failed for {hide(ticker)}: {e}\")"),
    m("epic_cache_miss_unmasked", IG, "log.info(hide_in(f\"Epic cache miss for {ticker} — searching IG markets (term='{_term}')...\", ticker, _term))",
      "log.info(f\"Epic cache miss for {ticker} — searching IG markets (term='{_term}')...\")"),
    m("epic_cache_miss_term_unmasked", IG, "(term='{_term}')...\", ticker, _term))", "(term='{_term}')...\", ticker))"),
    m("no_market_terms_unmasked", IG, "log.warning(hide_in(f\"No IG market found for ticker: {ticker} (tried {_terms})\", ticker, *_terms))",
      "log.warning(f\"No IG market found for ticker: {ticker} (tried {_terms})\")"),
    m("no_market_sent_unmasked", IG, "log.warning(hide_in(f\"No IG market found for ticker: {ticker} (tried {sent})\", ticker, *sent))",
      "log.warning(f\"No IG market found for ticker: {ticker} (tried {sent})\")"),
    # --- order_bridge --------------------------------------------------------------------------------------------------
    m("bridge_to_engine_names_ticker", BR, "log.info(f\"bridge: report trigger {hide(tk)} {sig['direction']} triggered",
      "log.info(f\"bridge: report trigger {tk} {sig['direction']} triggered"),
    m("bridge_to_engine_entry_back", BR, "f\"-> order engine\")", "f\"entry {sig['hvf_h3_level']} -> order engine\")"),
    m("bridge_unreadable_date_names_ticker", BR,
      "                log.warning(f\"bridge: report trigger {hide(tk)} has an unreadable trigger date {trig!r} -- not ordered\")\n                continue\n            try:",
      "                log.warning(f\"bridge: report trigger {tk} has an unreadable trigger date {trig!r} -- not ordered\")\n                continue\n            try:"),
    m("bridge_unparsable_date_names_ticker", BR,
      "            except (TypeError, ValueError):\n                log.warning(f\"bridge: report trigger {hide(tk)} has",
      "            except (TypeError, ValueError):\n                log.warning(f\"bridge: report trigger {tk} has"),
    m("bridge_aged_by_age_names_ticker", BR, "aged.append(f\"{hide(tk)} {trig} ({age}d)\")", "aged.append(f\"{tk} {trig} ({age}d)\")"),
    m("bridge_aged_by_bar_names_ticker", BR, "aged.append(f\"{hide(tk)} {trig} (bar {lb})\")", "aged.append(f\"{tk} {trig} (bar {lb})\")"),
    m("bridge_by_weekday_names_ticker", BR, "', '.join(hide(t) for t in by_weekday)", "', '.join(by_weekday)"),
    m("bridge_already_ordered_names_ticker", BR, "log.info(f\"bridge: report trigger {hide(tk)} {s['trig_date']} already ordered",
      "log.info(f\"bridge: report trigger {tk} {s['trig_date']} already ordered"),
    m("bridge_unaccounted_lines_logged", BR,
      "        log.error(f\"bridge: {len(bad)} report trigger(s) with no order and no recorded reason \"\n                  f\"(listed in the alert email)\")",
      "        log.error(\"bridge: report trigger(s) with no order and no recorded reason: \" + \"; \".join(lines))"),
    m("bridge_working_order_names_ticker", BR, "log.info(f\"bridge: {hide(tk)} -> working order", "log.info(f\"bridge: {tk} -> working order"),
    m("bridge_failed_names_ticker", BR, "log.warning(f\"bridge: {hide(tk)} failed: {hide_in(e, tk)}\")",
      "log.warning(f\"bridge: {tk} failed: {hide_in(e, tk)}\")"),
    m("bridge_failed_error_unmasked", BR, "log.warning(f\"bridge: {hide(tk)} failed: {hide_in(e, tk)}\")",
      "log.warning(f\"bridge: {hide(tk)} failed: {e}\")"),
    m("bridge_email_loses_private_reason", BR, "unordered[tk] = order_skip_reason(tk) or \"no order placed\"",
      "unordered[tk] = \"no order placed\""),
    m("bridge_email_raised_reason_masked", BR, "unordered[tk] = f\"raised: {e}\"", "unordered[tk] = f\"raised: {hide_in(e, tk)}\""),
]
