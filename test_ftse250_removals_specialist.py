"""FTSE 250 removal of 8 names, owner 2026-12-01 "A - yes" (test specialist 2026-12-01).

The count tests in test_universe_markets / test_scan_progress pass if the WRONG 8 names are removed; these pin which.
"""
import run_hvf_report
from run_hvf_report import FTSE250, REMOVED, UNIVERSE

# The per-removal pin is now general: run_hvf_report.REMOVED is the record and test_remove_instruments pins that
# nothing in it is scanned. The 8 of 2026-12-01 and the 3 of 2026-12-02 (CCR IBST JIGI, owner-approved list) stay named
# here only so the 237 count below cannot be met by other names.
EIGHT = {"AML.L", "BSIF.L", "CHRY.L", "GBG.L", "IEM.L", "IPF.L", "JTC.L", "MSLH.L"}
THREE = {"CCR.L", "IBST.L", "JIGI.L"}
# Named in STATUS 2026-12-01 as NOT approved for removal and still kept after 2026-12-02.
KEPT_FTSE250 = {"HWG.L"}
KEPT_ELSEWHERE = {"BEZ.L", "SDR.L", "SNR.L"}


def test_the_eight_are_recorded_as_removed():
    assert EIGHT <= set(REMOVED), sorted(EIGHT - set(REMOVED))


def test_the_three_of_2026_12_02_are_recorded_and_gone():
    assert THREE <= set(REMOVED), sorted(THREE - set(REMOVED))
    assert all(REMOVED[t].startswith("2026-12-02 |") for t in THREE)
    scanned = {t for ts in UNIVERSE.values() for t in ts}
    assert not THREE & scanned, sorted(THREE & scanned)


def test_only_the_eight_left_the_ftse_250():
    assert len(FTSE250) == len(set(FTSE250)) == 237
    assert KEPT_FTSE250 <= set(FTSE250)
    scanned = {t for ts in UNIVERSE.values() for t in ts}
    assert KEPT_ELSEWHERE <= scanned, sorted(KEPT_ELSEWHERE - scanned)


def test_the_uk_universe_of_the_data_quality_audit_drops_them():
    import run_data_quality_audit as dqa
    uk = dqa._uk_universe()
    assert not set(REMOVED) & set(uk) and len(uk) == len(run_hvf_report.FTSE100) + 237


def test_history_lookups_for_a_removed_ticker_fall_back_rather_than_fail():
    """Stored rows are kept: the X market label and the price audit map give '' / no entry, not an error."""
    import price_audit
    import publish_one_to_x
    assert publish_one_to_x._market_of("AML.L") == ""
    assert "AML.L" not in price_audit._markets() and "AML.L" not in price_audit._universe()
