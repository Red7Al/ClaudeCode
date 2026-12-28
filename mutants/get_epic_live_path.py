"""Mutants on the LIVE (store=True) path of get_epic and the shared helpers that 914be35..24d23c3 changed (test specialist
2026-12-01). Each one makes the order path behave differently from ac32c2f while the evidence path is unchanged; a test
must fail for each. Run: ./.venv/Scripts/python.exe mutation_check.py mutants/get_epic_live_path.py"""
T = ["test_epic_identity_checks.py", "test_epic_alert_gate.py", "test_epic_alert_gate_specialist.py", "test_epic_listing.py",
     "test_epic_order_hold.py", "test_epic_removed_guard.py", "test_epic_why_surfaced.py", "test_error_clarity.py",
     "test_identity_sweep.py", "test_price_check_recent_closes.py", "test_dqa_findings_email.py",
     "test_ig_one_login_per_run.py", "test_ig_login_retry.py", "test_ig_allowance_stop.py",
     "test_ig_listing_evidence.py", "test_ig_listing_evidence_adds.py", "test_get_epic_live_unchanged.py",
     "test_get_epic_live_alias_specialist.py", "test_order_emails_truthful.py"]
IG = "ig_shim.py"


def m(id_, find, replace, file=IG):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("live_drops_suffix", "if not store and _is_suffixed(normalized) else normalized",
      "if _is_suffixed(normalized) else normalized"),
    m("live_name_search_on_empty", "name_still_to_try = not store and bool(y_name)", "name_still_to_try = bool(y_name)"),
    m("live_name_search_error_raises", "                        if not store:\n                            raise",
      "                        if True:\n                            raise"),
    m("live_never_caches", "    if not store:\n        return epic\n", "    if True:\n        return epic\n"),
    m("live_mismatch_no_hold_no_alert", "        if not store:\n            return _no_epic(ticker, f\"{_IDENTITY}{why} (wrong instrument), so it was refused\")",
      "        if True:\n            return _no_epic(ticker, f\"{_IDENTITY}{why} (wrong instrument), so it was refused\")"),
    # 2026-12-01: the block is enforced and store=False never reaches it, so the alert is unconditional (specialist).
    m("live_removed_no_alert", "        _epic_alert(ticker, f\"{ticker}: {_blocked}\")\n        return _no_epic(ticker, _blocked)",
      "        return _no_epic(ticker, _blocked)"),
    m("live_own_market_no_alert", "markets = _own_market(ticker, markets, y_name, alert=store)",
      "markets = _own_market(ticker, markets, y_name, alert=False)"),
    m("live_name_mismatch_no_alert", "                        if store:\n                            _epic_alert(ticker,\n                                           f\"{ticker} ({y_name}): no IG",
      "                        if False:\n                            _epic_alert(ticker,\n                                           f\"{ticker} ({y_name}): no IG"),
    m("live_price_no_alert", "                if store:\n                    _epic_alert(ticker,\n                                   f\"{ticker}: no IG search result trades near",
      "                if False:\n                    _epic_alert(ticker,\n                                   f\"{ticker}: no IG search result trades near"),
    m("live_already_uses_sent", "already = [normalized] if store else sent", "already = sent"),
    m("name_results_unfiltered_for_price", "markets = own_by_name            #", "markets = name_markets           #"),
    m("no_market_reason_hides_the_terms", "returned no market for {', '.join(map(repr, sent))}", "returned no market for any search term tried"),
    m("pacing_always_on", "due = self.last_call + self.min_interval - time.monotonic() if self.min_interval else 0",
      "due = self.last_call + 6 - time.monotonic()"),
    m("price_match_wrong_band", "if 0.92 <= mid / c / scale <= 1.08), None)", "if 0.90 <= mid / c / scale <= 1.10), None)"),
    m("web_tier_equal_names_ok", "(os.environ.get(\"HVF_WEB_TIER\") == \"1\" and ig == yahoo)", "False"),
    m("verdict_ok_without_name", "    if not name_confirmed(ticker, epic, ig_name, yahoo_name, proof=evidence):\n        return \"NAME_REVIEW\"\n",
      ""),
]
