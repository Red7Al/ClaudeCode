"""S1 review (test-specialist, 2026-12-21): every dispatch input's own `default:` must pass the check_input.sh kind
its workflow validates it with. Otherwise the scheduled run (cron-job.org dispatches with no inputs, so the default
is used) fails at the check step: measured, the quality-reports step reverted to kind `list` refuses its default
`--daily` and no other test noticed."""
import re

import pytest
import yaml

from test_workflow_input_injection import _check
from test_workflow_input_runs import CHECK, STEPS, WORKFLOWS


def _defaults():
    out = []
    for path in WORKFLOWS:
        d = yaml.safe_load(open(path, encoding="utf-8"))
        on = d.get("on", d.get(True)) or {}
        inputs = {}
        for trig in ("workflow_dispatch", "workflow_call"):
            inputs.update(((on.get(trig) or {}) if isinstance(on, dict) else {}).get("inputs") or {})
        fname = path.replace("\\", "/").rsplit("/", 1)[-1]
        for f, j, i, s, ins in STEPS:
            if f != fname:
                continue
            for ln in s["run"].splitlines():
                m = re.search(rf'{re.escape(CHECK)} (\w+) (\w+) "\$(IN_[A-Z_]+)"', ln)
                if not m:
                    continue
                src = str(s["env"][m.group(3)])
                name = re.search(r"inputs\.(\w+)", src)
                default = (inputs.get(name.group(1)) or {}).get("default") if name else None
                if isinstance(default, str) and default:
                    out.append((fname, m.group(1), m.group(2), default))
    return out


DEFAULTS = _defaults()


def test_the_defaults_found_include_the_quality_reports_flag():
    assert ("trading-quality-reports.yml", "args", "listflag", "--daily") in DEFAULTS, DEFAULTS


@pytest.mark.parametrize("fname,field,kind,default", DEFAULTS, ids=lambda x: str(x))
def test_every_input_default_passes_its_own_check(fname, field, kind, default):
    r = _check(field, kind, default)
    assert r.returncode == 0, (fname, field, kind, r.stderr)
