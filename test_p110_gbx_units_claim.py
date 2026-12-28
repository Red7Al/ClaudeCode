"""Test-specialist 2026-12-14 (P-110, third review): ACCEPTANCE TEST for the fix, FAILS on fa8188d. A USD share that IG
quotes in pence (GBX, the case place_working_order converts by baseExchangeRate since 2026-06-11): IG 12,700p for a
$100 entry at GBP/USD 1.27. size_working_order's x100 guess gives 10,000, 21% under IG's price, and fa8188d marks it
ig_units=True, so the missed-order email says "levels matched to IG's live price" over a level the user must not type.
The email may give the level; it must not claim it is in IG's units. IG and the database are replaced."""
import pytest

import ig_shim
import notify

pytestmark = pytest.mark.usefixtures("empty_database")


def test_a_hundredfold_guess_on_a_pence_quoted_us_share_is_not_called_igs_units(monkeypatch):
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: "UB.D.XXX.DAILY.IP")
    monkeypatch.setattr(ig_shim, "get_snapshot", lambda e: {"bid": 12700.0, "offer": 12700.0})
    monkeypatch.setattr(ig_shim, "get_account_balance", lambda: {"balance": 100.0, "available": 100.0})
    monkeypatch.setattr(ig_shim, "calculate_position_size", lambda e, d, r, **k: (0.0, d))
    out = ig_shim.size_working_order("XXX", "BUY", 100.0, 95.0, 120.0,
                                     {"user_id": "u", "name": "n", "risk_per_trade": 0.02})
    # 2026-12-24 (fifth review): the wording asserted here before no longer exists anywhere, so the test could not fail.
    assert out["entry"] == 10000.0 and out["ig_scale"] == 100 and out["ig_units"] is False, out
    text = notify.format_order_details({"ticker": "XXX", "entry": out["entry"], "ig_units": out["ig_units"],
                                        "ig_scale": out["ig_scale"]})
    assert "in line with IG's live price" not in text and "the scanner's x100" in text, text
