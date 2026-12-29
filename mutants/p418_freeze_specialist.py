"""P-418 freeze (squeeze_history.store): mutants of the conflict clause and of the count of refused readings.
    usage: mutation_check.py mutants/p418_freeze_specialist.py"""
_T = ["test_squeeze_history_freeze.py", "test_squeeze_history_freeze_specialist.py"]
_F = "squeeze_history.py"


def _m(i, find, replace):
    return {"id": i, "file": _F, "find": find, "replace": replace, "tests": _T}


_FROZEN = '_FROZEN_ON_TRIGGER = ("hvf_type", "entry_level", "stop_level", "target_level", "quality", "risk_reward")'
_WHERE = """            where squeeze_history.triggered_date is null
               or coalesce(excluded.hvf_type,squeeze_history.hvf_type)
                  =coalesce(squeeze_history.hvf_type,excluded.hvf_type)
"""
_CASE = 'f"{c}=case when squeeze_history.triggered_date is null then coalesce(excluded.{c},squeeze_history.{c}) "'
_ELSE = 'f"else squeeze_history.{c} end," for c in _FROZEN_ON_TRIGGER)'
_COUNT = "unchanged += (Counter(r.get(\"ticker\") for r in batch) - Counter(row[0] for row in done)).elements()"

MUTANTS = [_m(f"unfreeze_{c}", _FROZEN, _FROZEN.replace(f'"{c}", ', '').replace(f', "{c}"', ''))
           for c in ("hvf_type", "entry_level", "stop_level", "target_level", "quality", "risk_reward")] + [
    _m("always_moves", _CASE, _CASE.replace("triggered_date is null", "ticker is not null")),
    _m("never_moves", _CASE, _CASE.replace("triggered_date is null", "ticker is null")),
    _m("frozen_only_when_finished", _CASE, _CASE.replace("triggered_date is null", "outcome is distinct from 'STOPPED'")),
    _m("empty_reading_blanks_untriggered", _CASE, _CASE.replace("coalesce(excluded.{c},squeeze_history.{c})", "excluded.{c}")),
    _m("empty_frozen_value_filled", _ELSE, _ELSE.replace("squeeze_history.{c}", "coalesce(squeeze_history.{c},excluded.{c})")),
    _m("no_where", _WHERE, ""),
    _m("where_blocks_same_direction", "                  =coalesce(squeeze_history.hvf_type,excluded.hvf_type)\n",
       "                  <>coalesce(squeeze_history.hvf_type,excluded.hvf_type)\n"),
    _m("where_blocks_untriggered_flip", "            where squeeze_history.triggered_date is null\n               or ",
       "            where "),
    _m("where_unknown_new_direction", "               or coalesce(excluded.hvf_type,squeeze_history.hvf_type)\n",
       "               or excluded.hvf_type\n"),
    _m("where_unknown_stored_direction", "                  =coalesce(squeeze_history.hvf_type,excluded.hvf_type)\n",
       "                  =squeeze_history.hvf_type\n"),
    _m("ready_moves_after_trigger", " or squeeze_history.triggered_date is not null\n", "\n"),
    _m("ready_never_moves", "excluded.ready_date is null or squeeze_history.triggered_date is not null",
       "excluded.ready_date is null or squeeze_history.ticker is not null"),
    _m("ready_not_filled", "ready_date=case when squeeze_history.ready_date is null then excluded.ready_date",
       "ready_date=case when squeeze_history.ready_date is null then squeeze_history.ready_date"),
    _m("batch_not_reported", _COUNT, "pass"),
    _m("batch_reports_all", _COUNT, 'unchanged += [r.get("ticker") for r in batch]'),
    _m("batch_reports_by_name_only", _COUNT,
       'unchanged += set(r.get("ticker") for r in batch) - set(row[0] for row in done)'),
    _m("batch_reports_inserts_only", "if update_existing and len(done) < len(batch):", "if len(done) < len(batch):"),
    _m("rowwise_not_reported", "                        unchanged.append(r.get(\"ticker\"))", "                        pass"),
    _m("rowwise_reports_inserts_only", "                    elif update_existing:", "                    else:"),
    _m("returning_id", '            returning ticker"""', '            returning id"""'),
    _m("log_unmasked", "str(hide(t)) for t in unchanged", "str(t) for t in unchanged"),
    _m("log_wrong_count", "\"on the same pivots: %s\", len(unchanged),", "\"on the same pivots: %s\", len(rows),"),
]
