"""The order path's name retry compares the name term with the NORMALIZED ticker only, not with alias terms already sent
(ig_shim.get_epic: `already = [normalized] if store else sent`). Kills mutant live_already_uses_sent, which survived
mutants/get_epic_live_path.py on 2026-12-01. Test specialist 2026-12-01. The alias is set by the test (the only real one,
^NSEI, has no Yahoo company name to compare); the market rows are test_epic_listing's Prudential rows."""
import ig_shim
from test_get_epic_live_unchanged import OTHER, _wire
from test_ig_listing_evidence import PRU

import pytest

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)


def test_an_alias_equal_to_the_name_term_is_still_searched_by_name_on_the_order_path(monkeypatch):
    monkeypatch.setattr(ig_shim, "_SEARCH_TERM_ALIASES", {"PRU.L": ["Prudential"]})
    _, alerts, asked = _wire(monkeypatch, {"Prudential": [OTHER], "prudential": [PRU]})
    assert ig_shim.get_epic("PRU.L") == PRU["epic"]
    assert asked == ["Prudential", "prudential"] and not alerts
