"""Test-specialist mutants, 2026-12-17: P-162 (hvf_web/order_bridge._already_working fails closed when IG's open positions
cannot be read) and the two other halves of the duplicate-order guard it now matches. Each mutant lets a pass place on
an account whose orders or positions were not read, hides the abort, or drops the cause.
Run from the worktree:  python mutation_check.py mutants/order_bridge_positions_fail_closed.py"""
T = ["test_order_bridge.py", "test_order_bridge_identity_guard.py", "test_order_bridge_positions_fail_closed.py",
     "test_order_bridge_positions_specialist2.py", "test_remove_instruments.py", "test_remove_instruments_specialist.py",
     "test_bridge_report_triggers_qa.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


_POS = ('        raise IdentityUnresolved(f"IG open positions could not be read ({type(e).__name__}: {e}); refusing to place "\n'
        '                                 f"this pass -- the account may already hold a position")')
_WO = ('        raise IdentityUnresolved(f"IG working orders could not be read ({type(e).__name__}: {e}); refusing to place "\n'
       '                                 f"this pass -- IG may already hold an order our table does not show")')

MUTANTS = [
    # ---- the open-position half (P-162) ----
    m("positions_fail_open", "hvf_web/order_bridge.py", _POS,
      '        log.warning(f"bridge: open-position lookup failed, duplicate guard is weaker this pass: {e}")'),
    m("positions_cause_dropped", "hvf_web/order_bridge.py", _POS,
      '        raise IdentityUnresolved("IG open positions could not be read; refusing to place this pass")'),
    m("positions_wrong_exception", "hvf_web/order_bridge.py", _POS,
      _POS.replace("raise IdentityUnresolved(", "raise RuntimeError(")),
    m("positions_not_skipped", "hvf_web/order_bridge.py",
      '        _note_source(sources, held, "IG open position")\n        skip |= held',
      '        _note_source(sources, held, "IG open position")'),
    m("positions_shared_epic_one_ticker", "hvf_web/order_bridge.py",
      '(p.get("market") or {}).get("epic") for p in raw), every=True)',
      '(p.get("market") or {}).get("epic") for p in raw), every=False)'),
    m("positions_read_swallows_every_http_error", "ig_shim.py",
      "            return []   # No open positions — normal condition\n        raise",
      "            return []   # No open positions — normal condition\n        return []"),
    m("positions_lookup_swallows_db_error", "ig_shim.py",
      '        rows = db.run("select ticker, epic from epic_lookup where epic = any(:e) order by ctid", e=epics) or []\n    finally:',
      '        rows = db.run("select ticker, epic from epic_lookup where epic = any(:e) order by ctid", e=epics) or []\n'
      "    except Exception:\n        rows = []\n    finally:"),
    # ---- the IG working-order half ----
    m("working_orders_fail_open", "hvf_web/order_bridge.py", _WO, "        pass"),
    m("working_orders_not_skipped", "hvf_web/order_bridge.py",
      '        _note_source(sources, at_ig, "IG working order")\n        skip |= at_ig',
      '        _note_source(sources, at_ig, "IG working order")'),
    # ---- the table half ----
    m("table_fail_open", "hvf_web/order_bridge.py",
      '        raise IdentityUnresolved(f"working_orders lookup failed ({e}); refusing to place this pass")',
      "        pass"),
    m("no_profile_places", "hvf_web/order_bridge.py",
      "    if not account_scope.row_profile_ids(owner):\n        raise IdentityUnresolved(",
      "    if False:\n        raise IdentityUnresolved("),
    # ---- what the pass does with the refusal ----
    m("abort_places_anyway", "hvf_web/order_bridge.py",
      '        summary["aborted"] = str(exc)\n        return summary',
      "        skip = set()"),
    m("abort_not_recorded", "hvf_web/order_bridge.py",
      '        summary["aborted"] = str(exc)\n        return summary',
      "        return summary"),
    m("abort_exits_0", "hvf_web/order_bridge.py",
      '    return 1 if summary.get("aborted") else 0', "    return 0"),
    m("abort_cause_not_logged", "hvf_web/order_bridge.py",
      '        log.error(f"bridge: ABORTED before placing any order - {exc}")\n        summary["aborted"] = str(exc)',
      '        summary["aborted"] = str(exc)'),
    m("held_ticker_ordered", "hvf_web/order_bridge.py",
      "        if tk in skip:\n            continue", "        if False:\n            continue"),
    # ---- the other caller: remove_instruments ----
    m("removal_reads_unknown_as_clear", "remove_instruments.py",
      '            out[login] = f"UNKNOWN: {cause(e)}"', "            out[login] = {}"),
]
