"""Independent test specialist additions for the IG listing evidence job (2026-12-01). Failure paths with a real failing
step, the held rows read from epic_lookup / epic_lookup_removed on 2026-12-01 (read-only), and the login pacing. IG, Yahoo
and the database are replaced: nothing real is read."""
import pytest

import ig_shim
from test_ig_listing_evidence import EPIC, PATH, PRU, _job, _wire

# The 22 held rows, (ticker, epic, IG description) as read from the database 2026-12-01 (select ... where order_hold <> '',
# both tables), with the market each ticker is scanned in, and the Yahoo name: the canaries' names from
# test_identity_sweep.CANARIES (Yahoo 2026-11-30); ANSS and 9147.T as Yahoo gave them 2026-12-01; '' for the four
# commodity/index symbols (Yahoo rate-limited the read; '' is also what a symbol with no company gives).
HELD = [
    ("MRK", "ED.D.MRCG.DAILY.IP", "MERCK Kommanditgesellschaft auf Aktien", "Merck & Co., Inc.", "S&P 500"),
    ("XYZ", "AB.D.SQ2AU.SEP.IP", "Block Inc (AU)", "Block, Inc.", "S&P 500"),
    ("TFC", "UD.D.TFSLUS.DAILY.IP", "TFS Financial Corporation", "Truist Financial Corporation", "S&P 500"),
    ("WTW", "UD.D.WLFCUS.DAILY.IP", "Willis Lease Finance Corporation", "Willis Towers Watson Public Limited Company",
     "S&P 500"),
    ("PDI.AX", "AJ.D.1328JT.DAILY.IP", "NEXT Funds Gold Price Exchange Traded Fund", "PDI Gold Limited", "ASX"),
    ("CRH", "EE.D.CRH.DAILY.IP", "CRH PLC (Euronext Dublin)", "CRH plc", "S&P 500"),
    ("ANSS", "UA.D.ANSS.DAILY.IP", "ANSYS Inc", "Leverage Shares 1X Short Anthropic Daily ETF", "S&P 500"),
    ("9147.T", "AJ.D.9062JT.DAILY.IP", "Nippon Express Co Ltd", "Nippon Express Holdings, Inc.", "Nikkei 225"),
    ("MMC", "PK.D.TMNOD.DAILY.IP", "MMC Norilsk Nickel OJSC - GDR", "", "S&P 500"),
    ("SLB", "EC.D.SLBFP.DAILY.IP", "SLB Ltd", "SLB N.V.", "S&P 500"),
    ("^SSMI", "EJ.D.SMICHASW.DAILY.IP", "UBS SMI ETF", "", "Indices"),
    ("NATGAS", "CC.D.LGO.USS.IP", "London Gas Oil", "", "Commodities"),
    ("PALLADIUM", "AR.D.ETFPLDSJ.DAILY.IP", "1nvest Palladium ETF", "", "Commodities"),
    ("PLATINUM", "AR.D.ETFPLTSJ.DAILY.IP", "1nvest Platinum ETF", "", "Commodities"),
    ("2502.T", "AJ.D.3407JT.DAILY.IP", "Asahi Kasei Corp", "Asahi Group Holdings, Ltd.", "Nikkei 225"),
    ("ABDN.L", "KA.D.ABD.DAILY.IP", "Aberdeen New Dawn Investment Trust PLC", "Aberdeen Group Plc", "FTSE 100"),
    ("FI", "SC.D.FIUS.DAILY.IP", "Expro Ltd", "", "S&P 500"),
    ("FLEX", "UB.D.FLKSUS.DAILY.IP", "Flex Pharma Inc", "Flex Ltd.", "S&P 500"),
    ("M&M.NS", "PK.D.MHID.DAILY.IP", "Mahindra & Mahindra Ltd - GDR", "Mahindra & Mahindra Limited", "NSE (India)"),
    ("MEGP.L", "EJ.D.MOVESW.DAILY.IP", "Medacta International SA", "ME Group International plc", "FTSE 250"),
    ("STM", "EC.D.STM.DAILY.IP", "STMicroelectronics NV (FR)",
     "STMicroelectronics N.V.", "S&P 500"),
    ("XRP", "SI.D.UXRPUS.DAILY.IP", "Proshares Ultra XRP ETF", "Bitwise XRP ETF", "Crypto"),
]


@pytest.mark.parametrize("web", [None, "1"])
@pytest.mark.parametrize("row", HELD, ids=[r[0] for r in HELD])
def test_no_held_row_comes_out_proven_even_when_type_and_price_pass(monkeypatch, row, web):
    """The worst case the four rules can face: IG's type is the one expected and the price matches. The name and
    listing rules alone must keep every known-wrong row from PROVEN."""
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    if web:
        monkeypatch.setenv("HVF_WEB_TIER", web)
    t, epic, ig, ours, market = row
    expected = _job().IG_TYPES.get(market, "SHARES")
    assert ig_shim.identity_verdict(t, epic, ig, ours, ig_type=expected, expected_type=expected,
                                    price_match=True, listing_ok=True) != "PROVEN"


def test_twenty_two_held_rows():
    assert len(HELD) == 22 and len({r[0] for r in HELD}) == 22


@pytest.mark.parametrize("row", HELD, ids=[r[0] for r in HELD])
def test_the_job_gives_no_held_row_a_proven_verdict(monkeypatch, row):
    """The same, through the job's own check_pair: IG answers with the stored name, the expected type and a price at
    the close."""
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    t, epic, ig, ours, market = row
    kind = _job().IG_TYPES.get(market, "SHARES")
    details = {"instrument": {"name": ig, "type": kind, "unit": "AMOUNT", "currencies": [{"code": "USD"}]},
               "snapshot": {"bid": 10000.0, "offer": 10000.0, "marketStatus": "EDITS_ONLY"}}
    _wire(monkeypatch, {f"/markets/{epic}": details}, yahoo=ours, closes=(98.0, 99.0, 100.0, 101.0, 100.0))
    got, stop = _job().collect(t, epic, market)
    assert stop is None and got["outcome"] == "listed" and got["verdict"] == "person", got["why"]


def test_an_unreadable_close_in_the_search_is_an_error_not_a_refusal(monkeypatch):
    """A real failing step (the price bars read raises) on the SEARCH path: get_epic(store=False) turns it into a
    refusal reason; the job must record an error (no verdict, evidence kept), not 'refused'."""
    _wire(monkeypatch, {"PRU": [PRU]})
    monkeypatch.setattr(ig_shim, "_last_close", lambda t: (_ for _ in ()).throw(OSError("bars file truncated")))
    row, stop = _job().collect("PRU.L", None, "FTSE 100")
    assert (row["outcome"], row["verdict"], stop) == ("error", None, None)
    assert "could not be read (OSError" in row["last_error"]


def test_yahoo_unreachable_in_the_search_is_an_error_and_nothing_is_sent_to_ig(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)       # an earlier test module leaves it set (measured, full suite)
    _, _, asked = _wire(monkeypatch, {"PRU": [PRU]}, yahoo="")
    monkeypatch.setitem(ig_shim._YNAME_WHY, "PRU.L", f"{ig_shim._WHY_UNREACHABLE}: YFRateLimitError")
    row, _ = _job().collect("PRU.L", None, "FTSE 100")
    assert (row["outcome"], row["verdict"], asked) == ("error", None, [])


def test_no_yahoo_name_is_a_refusal_never_not_found(monkeypatch):
    """Nothing was searched, so it can never read as 'IG does not list it'."""
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    _, _, asked = _wire(monkeypatch, {}, yahoo="")
    monkeypatch.setitem(ig_shim._YNAME_WHY, "PRU.L", ig_shim._WHY_NO_NAME)
    row, _ = _job().collect("PRU.L", None, "FTSE 100")
    assert (row["outcome"], row["verdict"], row["terms"], asked) == ("refused", "person", "", [])


def test_a_hold_on_a_removed_row_is_refused_without_a_search(monkeypatch):
    db, alerts, asked = _wire(monkeypatch, {"PRU": [PRU]})
    monkeypatch.setattr(db, "run", lambda sql, **k: [(None, None, "wrong-company match (data-quality) 2026-11-30")]
                        if "from epic_lookup where" in " ".join(sql.split()).lower() else [])
    row, _ = _job().collect("PRU.L", None, "FTSE 100")
    assert (row["outcome"], row["verdict"], asked) == ("refused", "person", [])
    assert row["why"].startswith("order hold: ") and not alerts


def test_an_empty_ig_answer_is_an_error_not_evidence(monkeypatch):
    _wire(monkeypatch, {PATH: {"instrument": {}, "snapshot": {}}})
    row, _ = _job().collect("PRU.L", EPIC, "FTSE 100")
    assert (row["outcome"], row["verdict"]) == ("error", None)
    assert "no instrument" in row["last_error"]


def test_the_first_get_after_the_login_waits_too(monkeypatch):
    """The login is a request as well: the first GET is paced from it."""
    clock, waits = [100.0], []
    monkeypatch.setattr(ig_shim.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ig_shim, "_wait", lambda s: (waits.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(ig_shim, "_read_block", lambda a: None)
    ok = type("R", (), {"status_code": 200, "headers": {"X-SECURITY-TOKEN": "t", "CST": "c"},
                        "raise_for_status": lambda self: None, "json": lambda self: {}})()
    monkeypatch.setattr(ig_shim.requests, "post", lambda *a, **k: ok)
    monkeypatch.setattr(ig_shim.requests, "get", lambda *a, **k: ok)
    session = ig_shim.IGSession(api_key="k", username="u", password="p", account_id="A")
    session.min_interval = 6
    session.get("/markets")
    assert waits == [6] and session.calls == 1
