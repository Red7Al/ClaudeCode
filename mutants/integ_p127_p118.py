"""Test-specialist mutants, 2026-12-16: the integration of P-118 (market gate fails closed, strict config read) with
P-127 (IG's block page). Each mutant breaks one decision; a test must fail. Run from the worktree:
    python mutation_check.py mutants/integ_p127_p118.py"""
T = ["test_ig_deny_page.py", "test_ig_deny_page_specialist.py", "test_ig_login_allowance.py",
     "test_market_gate_fail_closed.py", "test_market_gate_paths.py", "test_market_gate_specialist.py",
     "test_bridge_disabled_market.py", "test_integ_strict_config.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


_R1 = ("    except Exception as e:\n        if strict:\n            raise ConfigUnreadable(f\"app_config '{key}' unreadable: "
       "{type(e).__name__}: {e}\") from e\n        log.warning(f\"config read failed for {key} (default '{default}'): "
       "{e}\")\n        return default\n    try:\n        from db_pool")

MUTANTS = [
    # --- config_store.get_value(strict=True): both read paths must raise
    m("cs_request_path_not_strict", "config_store.py", _R1,
      _R1.replace("        if strict:\n            raise ConfigUnreadable", "        if False:\n            raise ConfigUnreadable")),
    m("cs_db_path_not_strict", "config_store.py",
      "            return rows[0][0] if rows else default\n        finally:\n            db.close()\n    except Exception as e:\n        if strict:",
      "            return rows[0][0] if rows else default\n        finally:\n            db.close()\n    except Exception as e:\n        if False:"),
    m("cs_missing_key_raises", "config_store.py",
      "            return rows[0][0] if rows else default",
      "            return rows[0][0] if rows else (default if not strict else (_ for _ in ()).throw(ConfigUnreadable('x')))"),
    m("cs_unreadable_not_subclass_of_exception", "config_store.py",
      "class ConfigUnreadable(RuntimeError):", "class ConfigUnreadable(BaseException):"),
    # --- P-127's strict caller
    m("deny_read_not_strict", "ig_shim.py",
      "        rec = _read_deny(acct, strict=True)", "        rec = _read_deny(acct)"),
    m("deny_read_swallows", "ig_shim.py",
      "    except Exception as e:\n        if strict:\n            raise\n        log.warning(f\"IG login block-page record",
      "    except Exception as e:\n        if False:\n            raise\n        log.warning(f\"IG login block-page record"),
    m("deny_unreadable_no_pause", "ig_shim.py",
      "        _write_deny(acct, {\"denies\": [mine], \"accepted\": 0.0})       # replaces a corrupt record\n        return why",
      "        _write_deny(acct, {\"denies\": [mine], \"accepted\": 0.0})       # replaces a corrupt record\n        return None"),
    m("deny_second_runner_same", "ig_shim.py",
      "d[\"runner\"] != runner and d[\"t\"] > rec[\"accepted\"]", "d[\"runner\"] == runner and d[\"t\"] > rec[\"accepted\"]"),
    m("deny_accepted_ignored", "ig_shim.py",
      "d[\"runner\"] != runner and d[\"t\"] > rec[\"accepted\"]", "d[\"runner\"] != runner"),
    m("deny_count_off_by_one", "ig_shim.py",
      "    if len(recent) >= DENY_PAUSE_COUNT:", "    if len(recent) > DENY_PAUSE_COUNT:"),
    m("deny_window_ignored", "ig_shim.py",
      "    recent = [d for d in rec[\"denies\"] if now - d[\"t\"] <= DENY_WINDOW_S]",
      "    recent = list(rec[\"denies\"])"),
    m("deny_shortens_pause", "ig_shim.py",
      "    if deny and block:      # the pause", "    if False:      # the pause"),
    m("deny_single_emails_during_pause", "ig_shim.py",
      "        if not block and not why:", "        if not why:"),
    m("deny_runner_not_held", "ig_shim.py",
      "        if refused:\n            raise IGRunnerDenied(refused)", "        if False:\n            raise IGRunnerDenied(refused)"),
    m("deny_errorcode_ignored", "ig_shim.py",
      "    if resp.status_code != 403 or code is not None:", "    if resp.status_code != 403:"),
    m("deny_record_write_fail_ignored", "ig_shim.py",
      "        return \"this block page could not be recorded for the other jobs\"",
      "        pass"),
    m("deny_accept_not_stamped", "ig_shim.py",
      "        _stamp_accepted(acct, denies)", "        pass"),
    # --- P-118 gate, re-checked on the merged tree
    m("gate_fails_open", "config_store.py",
      "            denied = get_disabled_markets(strict=True)", "            denied = get_disabled_markets()"),
    m("gate_catchall_open", "ig_shim.py",
      # re-anchored 2026-12-17: 05d4821 made the reason type-only, which left this mutant STALE
      "        return f\"market gate failed closed: the trade gate raised {type(e).__name__}\"",
      "        return None"),
]
