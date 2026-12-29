"""P-417: the line proven must be the ticker's own. The rows are real: (ticker, epic, IG name, our name) as
ig_listing_evidence / epic_lookup held them on 2026-12-29 (read-only dump by ig-integration)."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import ig_shim
import run_ig_listing_evidence as job

# Six Shanghai tickers marked proven against their Hong Kong H-share lines.
SS = [
    ("600276.SS", "AC.D.1276HK.DAILY.IP", "Jiangsu Hengrui Pharmaceuticals Co Ltd",
     "Jiangsu Hengrui Pharmaceuticals Co.,Ltd"),
    ("600585.SS", "AC.D.914HK.DAILY.IP", "Anhui Conch Cement Co Ltd", "Anhui Conch Cement Company Limited"),
    ("600690.SS", "AC.D.6690HK.DAILY.IP", "Haier Smart Home Company Limited", "Haier Smart Home Co., Ltd."),
    ("601318.SS", "AC.D.2318HK.DAILY.IP", "Ping An Insurance Group Co of China Ltd",
     "Ping An Insurance (Group) Company of China, Ltd."),
    ("601328.SS", "AC.D.3328HK.DAILY.IP", "Bank of Communications Co Ltd", "Bank of Communications Co., Ltd."),
    ("601899.SS", "AC.D.2899HK.DAILY.IP", "Zijin Mining Group Co Ltd", "Zijin Mining Group Company Limited"),
]
# German preference tickers on a line that is not the preference share's.
DE_WRONG = [("VOW3.DE", "ED.D.VOW.DAILY.IP", "Volkswagen AG (Ord)", "Volkswagen AG"),
            ("HEN3.DE", "ED.D.HENGY.DAILY.IP", "Henkel AG & Co KGaA", "Henkel AG & Co. KGaA")]
DE_RIGHT = [("FPE3.DE", "ED.D.FPE3GY.DAILY.IP", "FUCHS SE", "Fuchs SE"),
            ("STO3.DE", "ED.D.STO3GY.DAILY.IP", "Sto SE & Co. KGaA", "Sto SE & Co. KGaA"),
            ("JUN3.DE", "ED.D.JUN3GY.DAILY.IP", "Jungheinrich AG - Pfd", "Jungheinrich Aktiengesellschaft"),
            ("SRT3.DE", "ED.D.SRT3GY.DAILY.IP", "Sartorius AG - Pfd", "Sartorius Aktiengesellschaft"),
            ("PAH3.DE", "ED.D.PSHG_p.DAILY.IP", "Porsche Automobil Holding SE - Pfd", "Porsche Automobil Holding SE")]


def _ids(rows):
    return [r[0] for r in rows]


@pytest.mark.parametrize("row", SS + DE_WRONG, ids=_ids(SS + DE_WRONG))
def test_another_line_is_wrong_and_never_proven(row):
    assert ig_shim._wrong_market(*row)
    assert ig_shim.identity_verdict(*row, ig_type="SHARES", expected_type="SHARES", price_match=True,
                                    listing_ok=True) == "WRONG"


@pytest.mark.parametrize("row", DE_WRONG, ids=_ids(DE_WRONG))
def test_the_search_drops_a_preference_tickers_wrong_line(row):
    ticker, epic, ig_name, ours = row
    assert ig_shim._own_market(ticker, [{"epic": epic, "instrumentName": ig_name}], ours, alert=False) == []


@pytest.mark.parametrize("row", DE_RIGHT, ids=_ids(DE_RIGHT))
def test_a_preference_tickers_own_line_passes(row):
    assert not ig_shim._wrong_market(*row)


def test_the_code_alone_or_the_name_alone_is_enough_and_ord_refuses_either():
    assert not ig_shim._wrong_market("VOW3.DE", "ED.D.VOW3.DAILY.IP", "Volkswagen AG", "Volkswagen AG")
    assert not ig_shim._wrong_market("VOW3.DE", "ED.D.VOWP.DAILY.IP", "Volkswagen AG Vorzug", "Volkswagen AG")
    assert ig_shim._wrong_market("VOW3.DE", "ED.D.VOW3GY.DAILY.IP", "Volkswagen AG (Ord)", "Volkswagen AG")
    assert ig_shim._wrong_market("VOW3.DE", "ED.D.VOW.DAILY.IP")          # no name: nothing shows it is the line
    assert not ig_shim._wrong_market("VOW.DE", "ED.D.VOW.DAILY.IP", "Volkswagen AG (Ord)", "Volkswagen AG")


@pytest.mark.parametrize("family,owner", [("KA", ".L"), ("AJ", ".T"), ("AC", ".HK"), ("ED", ".DE"), ("AA", ".AX"),
                                          ("AB", ".AX"), ("AF", ".AX"), ("EG", ".AS"), ("EA", ".BR"), ("EC", ".PA"),
                                          ("PO", ".LS"), ("EL", ".OL")])
def test_a_family_is_refused_for_every_other_exchange(family, owner):
    epic = f"{family}.D.8.DAILY.IP"
    for other in ("8.SS", "8.NS", "8.MI", "ZZZ"):
        assert ig_shim._wrong_market(other, epic), other
    assert not ig_shim._wrong_market("8" + owner, epic)


@pytest.mark.parametrize("ticker", ["ZZZ.LS", "ZZZ.OL"])
def test_lisbon_and_oslo_take_only_their_own_family(ticker):
    assert ig_shim._wrong_market(ticker, "SA.D.ZZZ.DAILY.IP")


@pytest.mark.parametrize("name", ["Alphaco Depositary Receipt", "Alphaco Depositary Receipts",
                                  "Alphaco American Depositary Shares", "Alphaco Depositary Interest"])
def test_a_depositary_line_is_wrong_for_a_suffixed_ticker_only(name):
    assert ig_shim._wrong_market("ZZZ.NS", "PK.D.ZZZ.DAILY.IP", name, "Alphaco Ltd")
    assert not ig_shim._wrong_market("ARM", "SA.D.ARM.DAILY.IP", name, "Alphaco Ltd")


@pytest.mark.parametrize("ticker,epic,kind,refused", [
    ("^FTSE", "IX.D.FTSE.CASH.IP", "INDICES", None), ("^FTSE", "CS.D.FTSE.CASH.IP", "INDICES", "IX.D."),
    ("ZZZ.SS", "SA.D.ZZZ.DAILY.IP", "SHARES", ".SS"), ("ZZZ.SZ", "SA.D.ZZZ.DAILY.IP", "SHARES", ".SZ"),
    ("ZZZ.NS", "SA.D.ZZZ.DAILY.IP", "SHARES", ".NS"), ("ZZZ.BO", "SA.D.ZZZ.DAILY.IP", "SHARES", ".BO"),
    ("ZZZ.MI", "SA.D.ZZZ.DAILY.IP", "SHARES", ".MI"), ("ZZZ.IR", "SA.D.ZZZ.DAILY.IP", "SHARES", ".IR"),
    ("ZZZ.L", "SA.D.ZZZ.DAILY.IP", "SHARES", "family of .L"), ("ZZZ.L", "KA.D.ZZZ.DAILY.IP", "SHARES", None),
    ("ZZZ", "IX.D.ZZZ.CASH.IP", "SHARES", "US share"), ("ZZZ", "UA.D.ZZZUS.DAILY.IP", "SHARES", None),
    ("XAUUSD", "CS.D.USCGC.TODAY.IP", "COMMODITIES", None),
])
def test_the_proof_takes_only_a_known_line(ticker, epic, kind, refused):
    got = ig_shim.listing_refusal(epic, "TRADEABLE", ticker, kind)
    assert got is None if refused is None else refused in got


def test_a_suffix_with_no_family_is_not_judged_for_an_order():
    assert not ig_shim._wrong_market("ZZZ.NS", "SA.D.ZZZ.DAILY.IP")


@pytest.fixture
def stored(monkeypatch):
    """The six .SS rows and the two German ones as stored 'proven', beside one good row."""
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    rows = SS + DE_WRONG + [("STO3.DE",) + DE_RIGHT[1][1:], ("ZZZ.MI", "DF.D.ZZZ.DAILY.IP", "Alphaco", "Alphaco")]
    con = sqlite3.connect(":memory:")
    con.execute("create table ig_listing_evidence (ticker, epic, verdict, listing_ok, checked_at, ig_name, our_name, "
                "ig_type)")
    con.executemany("insert into ig_listing_evidence values (?,?,'proven',1,?,?,?,'SHARES')",
                    [(t, e, (now - timedelta(days=1)).isoformat(), ig, ours) for t, e, ig, ours in rows])
    monkeypatch.setattr(job, "_db_run", lambda sql, **kw: con.execute(
        sql, {k: v.isoformat() if isinstance(v, datetime) else v for k, v in kw.items()}).fetchall())
    monkeypatch.setattr(job, "_now", lambda: now)
    return con


def test_stored_proofs_are_judged_again_and_not_rewritten(stored):
    before = stored.execute("select * from ig_listing_evidence").fetchall()
    assert job._proven_now() == 1                                   # STO3.DE only
    assert job._proven_epic("STO3.DE") == "ED.D.STO3GY.DAILY.IP"
    for ticker, *_ in SS + DE_WRONG + [("ZZZ.MI",)]:
        assert job._proven_epic(ticker) is None, ticker
    assert stored.execute("select * from ig_listing_evidence").fetchall() == before
