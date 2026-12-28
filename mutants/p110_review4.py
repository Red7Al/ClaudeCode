"""Test-specialist 2026-12-14, fourth review of P-110 (74edfa3): mutants of _price_units / _price_units_line and the
factor combined at placement that the earlier mutant files do not carry.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p110_review4.py"""
TE = ["test_order_emails_truthful.py", "test_missed_trade_classes_specialist.py", "test_p110_gbx_units_claim.py",
      "test_p110_review3.py", "test_p110_review4.py"]


def m(id_, file, find, replace, tests=TE):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests}


MUTANTS = [
    m("scale_reported_without_price", "ig_shim.py", "{\"ig_scale\": scale if current else None,", "{\"ig_scale\": scale,"),
    m("band_widened_low", "ig_shim.py", "scale == 1.0 and 0.5 < entry / current < 2}", "scale == 1.0 and 0.4 < entry / current < 2}"),
    m("band_inclusive_high", "ig_shim.py", "scale == 1.0 and 0.5 < entry / current < 2}", "scale == 1.0 and 0.5 < entry / current <= 2}"),
    m("unread_sizing_factor_zero", "ig_shim.py", "(order.get(\"ig_scale\") or 1.0) * usd_to_ig * scale",
      "(order.get(\"ig_scale\") or 0.0) * usd_to_ig * scale"),
    m("pence_rate_dropped", "ig_shim.py", "(order.get(\"ig_scale\") or 1.0) * usd_to_ig * scale",
      "(order.get(\"ig_scale\") or 1.0) * scale"),
    m("sub_one_factor_unnamed", "notify.py", "    if scale is not None and scale != 1:", "    if scale is not None and scale > 1:"),
    m("in_line_checked_first", "notify.py", "    if o[\"ig_units\"]:\n        return \"the scanner's, unchanged;",
      "    if o[\"ig_units\"] or scale == 1:\n        return \"the scanner's, unchanged;"),
]
