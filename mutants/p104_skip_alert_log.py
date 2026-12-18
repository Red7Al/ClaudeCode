"""Mutants for P-104 residue: a failed skipped-order alert in place_hvf_order_from_sig (size <= 0) is logged with its
cause (exception TYPE only, instrument hidden in an Actions run), not dropped. Architect's design: no fallback email, no
_reason, levels or exception text in the log line. Test specialist 2026-12-18.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/p104_skip_alert_log.py"""
T = ["test_risk_cap_qa.py"]
LOG = ('            log.error(f"{hide(ticker)}: the skipped-order alert FAILED ({type(e).__name__}) -- the account holder "\n'
       '                      f"was not emailed that this order was not placed; the reason is in LAST_ORDER_SKIP")')


def m(id_, find, replace):
    return {"id": id_, "file": "ig_shim.py", "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("swallow_again", LOG, "            pass"),
    m("raise_instead", LOG, "            raise"),
    m("drop_hide", "log.error(f\"{hide(ticker)}: the skipped-order alert FAILED",
      "log.error(f\"{ticker}: the skipped-order alert FAILED"),
    m("log_the_reason", "the reason is in LAST_ORDER_SKIP\")", "the reason is {_reason}\")"),
    m("log_exception_text", "the skipped-order alert FAILED ({type(e).__name__})",
      "the skipped-order alert FAILED ({e})"),
    m("log_exception_traceback", LOG, LOG.replace("log.error(", "log.exception(")),
    m("exc_info_true", "the reason is in LAST_ORDER_SKIP\")", "the reason is in LAST_ORDER_SKIP\", exc_info=True)"),
    m("warning_not_error", LOG, LOG.replace("log.error(", "log.warning(")),
    m("no_type_named", "the skipped-order alert FAILED ({type(e).__name__})", "the skipped-order alert FAILED"),
    m("log_the_levels", "the reason is in LAST_ORDER_SKIP\")", "the reason is in LAST_ORDER_SKIP; entry {entry}\")"),
]
