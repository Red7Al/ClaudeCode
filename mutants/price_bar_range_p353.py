"""Mutants for P-353, the bar-range guard (price_store.upsert_bars, price_audit). Test specialist 2026-12-26.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/price_bar_range_p353.py"""
T = ["test_price_bar_range.py", "test_price_bar_range_review.py", "test_trigger_age_last_bar_qa.py", "test_price_wick_check.py", "test_price_audit_prev_bar.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


S, A = "price_store.py", "price_audit.py"
MUTANTS = [
    # the wick check must not see a bad bar: it rebuilds the high as max(hourly high, open, close)
    m("wick_check_sees_bad_bars", S, "_verify_wicks(ticker, yahoo_symbol, rows)\n    fixes", "_verify_wicks(ticker, yahoo_symbol, _df_to_rows(df))\n    fixes"),
    m("guard_off", S, "        if _outside_range(o, h, l, c):\n            refused.add", "        if False:\n            refused.add"),
    m("open_not_checked", S, "for v in (o, c))", "for v in (c,))"),
    m("close_not_checked", S, "for v in (o, c))", "for v in (o,))"),
    m("high_side_off", S, "v > h + abs(h) * RANGE_ROUNDING", "False"),
    m("low_side_off", S, "v < l - abs(l) * RANGE_ROUNDING", "False"),
    m("no_rounding", S, "RANGE_ROUNDING = 1e-9", "RANGE_ROUNDING = 0"),
    m("rounding_1pct", S, "RANGE_ROUNDING = 1e-9", "RANGE_ROUNDING = 1e-2"),
    m("rounding_10pct", S, "RANGE_ROUNDING = 1e-9", "RANGE_ROUNDING = 1e-1"),
    m("ig_exempt", S, "    rows, refused = _refuse_invalid(ticker, source, rows)", "    rows, refused = _refuse_invalid(ticker, source, rows) if source != 'IG' else (rows, set())"),
    m("not_counted", S, "    refused_bars += len(refused)", "    refused_bars += 0"),
    m("ticker_unmasked", S, 'f"{hide(ticker)} {bd}: bar REFUSED', 'f"{ticker} {bd}: bar REFUSED'),
    m("log_dropped", S, '            log.warning(f"{hide(ticker)} {bd}: bar REFUSED', '            log.debug(f"{hide(ticker)} {bd}: bar REFUSED'),
    m("fix_kept_for_refused", S, "if f[0] not in refused]", "]"),
    m("all_fixes_dropped", S, "if f[0] not in refused]", "if False]"),
    m("empty_batch_continues", S, "is not written\n    if not rows:\n        return 0", "is not written\n    if not rows:\n        pass"),
    m("valid_rows_unfiltered", S, "if not _outside_range(*r[1:5])]", "]"),
    m("drift_reports_refused", A, "in price_store.valid_rows(dl):", "in price_store._df_to_rows(dl):"),
    m("newest_counts_refused", A, "for r in price_store.valid_rows(df)", "for r in price_store._df_to_rows(df)"),
    m("count_not_delta", A, "price_store.refused_bars - refused_before", "price_store.refused_bars"),
    m("note_missing_in_log", A, '            notes += "; " + refused_note', "            pass"),
    m("note_missing_in_summary", A, 'f"; {refused_note}" if refused_note', 'f"" if refused_note'),
    m("zero_noted", A, "outside low-high\" if refused else \"\"", "outside low-high\""),
]
