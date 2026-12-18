"""P-175 test-specialist mutants (2026-12-18, Opus review of 4dc322f): reader edges the developer's five leave open.
Run from the worktree:  python mutation_check.py mutants/ig_read_unproven_p175_specialist.py"""
T = ["test_p175_ig_reads_specialist.py", "test_p175_ig_reads.py"]


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    m("paused_404_becomes_unproven", "ig_shim.py",
      "        if isinstance(e, IGLoginBlocked) or resp is None or resp.status_code != 404:\n",
      "        if resp is None or resp.status_code != 404:\n"),
    m("no_response_not_reraised", "ig_shim.py",
      "        if isinstance(e, IGLoginBlocked) or resp is None or resp.status_code != 404:\n",
      "        if isinstance(e, IGLoginBlocked) or (resp is not None and resp.status_code != 404):\n"),
    m("every_4xx_unproven", "ig_shim.py",
      "        if isinstance(e, IGLoginBlocked) or resp is None or resp.status_code != 404:\n",
      "        if isinstance(e, IGLoginBlocked) or resp is None or resp.status_code < 400:\n"),
    m("non_json_404_escapes", "ig_shim.py",
      "        except ValueError:      # IG's own refusal text", "        except KeyError:      # IG's own refusal text"),
    m("list_body_accepted", "ig_shim.py",
      "    found = data.get(key) if isinstance(data, dict) else None\n",
      "    found = data.get(key) if isinstance(data, dict) else data\n"),
    m("unnamed_alert_not_reserved", "hvf_web/order_bridge.py",
      "\"instrument:\\n\" + \"\\n\".join(f\"epic={epic_of(x)!r} name={name_of(x)!r}\" for x in unnamed),\n"
      "                           reserved=True)",
      "\"instrument:\\n\" + \"\\n\".join(f\"epic={epic_of(x)!r} name={name_of(x)!r}\" for x in unnamed))"),
    m("unnamed_epic_in_public_log", "hvf_web/order_bridge.py",
      "f\"{len(unnamed)} not named (details emailed)\")",
      "f\"{len(unnamed)} not named (details emailed) {[epic_of(x) for x in unnamed]}\")"),
    m("missing_count_off", "ig_shim.py", "    if missing:\n        log.warning(f\"epic_lookup: {missing}",
      "    if False:\n        log.warning(f\"epic_lookup: {missing}"),
    m("no_result_wording_doubled", "hvf_web/order_bridge.py",
      "                raise RuntimeError(\"working_orders read returned no result set\")",
      "                raise IdentityUnresolved(\"working_orders read returned no result set; refusing to place this pass\")"),
]
