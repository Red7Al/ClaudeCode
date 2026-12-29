"""Identity rules, the nightly sweep and the order_hold write (architect design 2026-11-30). Rows are epic_lookup /
epic_lookup_removed rows read 2026-11-30; second names are the snapshot's (Yahoo-first). sqlite runs the real SQL."""
import logging
import sqlite3

import pytest

import ig_shim
import run_data_quality_audit as dqa
import web_store

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)

# (ticker, epic, IG description, stored name)
NBIS = ("NBIS", "UD.D.YNDX.DAILY.IP", "Nebius Group NV (24 Hours) - uses old Yandex epic", "Nebius Group N.V.")
MGM = ("MGM", "SE.D.MGG.DAILY.IP", "MGM Resorts - SP (24 Hours)", "MGM Resorts")
FOXA = ("FOXA", "UB.D.FOXCAUS.DAILY.IP", "Fox Corporation - A (24 Hours)", "Fox Corporation")
MRSH = ("MRSH", "SE.D.MMC.DAILY.IP", "Marsh (24 Hours)", "Marsh & McLennan Companies, Inc.")
PYPL = ("PYPL", "SI.D.PYPYUS.DAILY.IP", "YieldMax PYPL Option Income Strategy ETF", "PayPal Holdings, Inc.")
CRH = ("CRH", "EE.D.CRH.DAILY.IP", "CRH PLC (Euronext Dublin)", "CRH PLC")
SLB = ("SLB", "EC.D.SLBFP.DAILY.IP", "SLB Ltd", "SLB N.V.")
STM = ("STM", "EC.D.STM.DAILY.IP", "STMicroelectronics NV (FR)", "STMicroelectronics N.V.")   # name: Yahoo's, not stored
NIPPON = ("9147.T", "AJ.D.9062JT.DAILY.IP", "Nippon Express Co Ltd", "Nippon Express Holdings, Inc.")
PDI = ("PDI.AX", "AJ.D.1328JT.DAILY.IP", "NEXT Funds Gold Price Exchange Traded Fund", "PDI Gold Limited")
PLTR = ("PLTR", "SE.D.PLTRUS.DAILY.IP", "Palantir (24 Hours)", "Palantir Technologies Inc.")
DSM = ("DSFIR.AS", "EG.D.DSFIRNA.DAILY.IP", "DSM-Firmenich AG", "DSM-Firmenich AG")
ASAHI = ("3407.T", "AJ.D.3407JT.DAILY.IP", "Asahi Kasei Corp", "Asahi Kasei Corporation")
MEITUAN = ("3690.HK", "AC.D.3690HK.DAILY.IP", "Meituan", "Meituan")
BTC = ("BTCUSD", "CS.D.BITCOIN.TODAY.IP", "Bitcoin/USD Spot", "Bitcoin/USD Spot")
ANSS = ("ANSS", "UA.D.ANSS.DAILY.IP", "ANSYS Inc", "Leverage Shares 1X Short Anthropic Daily ETF")   # Yahoo 2026-11-30
HELD_2502 = ("2502.T", "AJ.D.3407JT.DAILY.IP", "Asahi Kasei Corp", "Asahi Group Holdings, Ltd.")


@pytest.mark.parametrize("row", [PYPL, CRH, SLB, STM, NIPPON, PDI], ids=lambda r: r[0])
def test_another_listing_or_company_is_wrong(row):
    assert ig_shim._wrong_market(*row)
    assert ig_shim.identity_verdict(*row) == "WRONG"


@pytest.mark.parametrize("suffix,own", [("X.AX", ("AA", "AB", "AF")), ("X.AS", ("EG",)), ("X.BR", ("EA",)),
                                       ("X.PA", ("EC",))])
def test_the_new_suffix_families(suffix, own):
    for family in own:
        assert not ig_shim._wrong_market(suffix, f"{family}.D.X.DAILY.IP")
    assert ig_shim._wrong_market(suffix, "AJ.D.1328JT.DAILY.IP")
    assert ig_shim._wrong_market(suffix, "PK.D.X.DAILY.IP")          # a family no exchange owns (P-417: AJ is .T's)


def test_a_plain_us_ticker_takes_only_the_us_share_families():
    for family in [f"S{c}" for c in "ABCDEFGHI"] + [f"U{c}" for c in "ABCD"]:
        assert not ig_shim._wrong_market("CRH", f"{family}.D.CRH.DAILY.IP")
    for family in ("SJ", "UE", "EE", "KC", "AB"):
        assert ig_shim._wrong_market("CRH", f"{family}.D.CRH.DAILY.IP")
    assert ig_shim._wrong_market("BRK.B", "EE.D.BRKB.DAILY.IP")               # a share class is still a US ticker (EE: no owner)


@pytest.mark.parametrize("family", ["IX", "CS", "CC", "CO", "EN", "MT", "IN", "IR", "CF"])
def test_a_plain_us_ticker_is_not_exempt_on_a_non_share_family(family):
    assert ig_shim._wrong_market("LDO", f"{family}.D.USDCAD.TODAY.IP")


def test_a_pinned_commodity_on_a_non_share_family_is_not_wrong():
    assert not ig_shim._wrong_market("OIL", "CC.D.CL.USS.IP", "Oil - US Crude", "Crude Oil Jan 27")


def test_a_different_us_code_alone_or_a_different_name_alone_is_not_wrong():
    assert not ig_shim._wrong_market(*PLTR)                                   # names differ strictly, code is PLTR
    assert not ig_shim._wrong_market("FOXA", FOXA[1])                         # code differs, no names to judge
    assert not ig_shim._wrong_market("XXX", "SE.D.MGG.DAILY.IP", "MGM Resorts", "MGM Resorts")   # same core name
    assert ig_shim._wrong_market("XXX", "SE.D.MGG.DAILY.IP", MGM[2], MGM[3])
    assert ig_shim.identity_verdict(*PLTR) == "NAME_REVIEW"


@pytest.mark.parametrize("row", [NBIS, MGM, FOXA, MRSH], ids=lambda r: r[0])
def test_the_four_confirmed_pairs_are_not_flagged_but_only_on_their_own_epic(row):
    t, epic, ig, y = row
    assert not ig_shim._wrong_market(*row) and ig_shim.identity_verdict(*row) == "OK"
    assert t not in ig_shim._EPIC_VERIFIED_OVERRIDES                          # not a pin: an order_hold still applies
    assert ig_shim.identity_verdict(t, "SE.D.ZZZZ.DAILY.IP", ig, "Another Company plc") == "WRONG"


@pytest.mark.parametrize("row", [(ASAHI[0], ASAHI[1], None, ASAHI[3]), (ASAHI[0], ASAHI[1], ASAHI[2], ""),
                                 (MRSH[0], MRSH[1], MRSH[2], "")], ids=["no_ig", "no_name", "confirmed"])
def test_a_missing_name_is_unverified_never_ok(row, monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    assert ig_shim.identity_verdict(*row) == "UNVERIFIED"


@pytest.mark.parametrize("row", [MEITUAN, BTC], ids=["identical", "btc"])
def test_equal_names_are_circular_only_on_the_website(row, monkeypatch):
    """The website's name is the scan's stored one; a job asks Yahoo itself (architect 2026-11-30)."""
    monkeypatch.setenv("HVF_WEB_TIER", "1")
    assert ig_shim.identity_verdict(*row) == "UNVERIFIED"
    monkeypatch.delenv("HVF_WEB_TIER")
    assert ig_shim.identity_verdict(*row) == "OK"


def test_strict_mode_needs_the_same_core_name_and_the_default_is_unchanged():
    assert ig_shim.instrument_names_match(*(PLTR[0], PLTR[2], PLTR[3]))
    assert not ig_shim.instrument_names_match(PLTR[0], PLTR[2], PLTR[3], strict=True)
    assert ig_shim.instrument_names_match(ASAHI[0], ASAHI[2], ASAHI[3], strict=True)
    assert ig_shim.instrument_names_match("X", "Adobe Inc (24 Hours)", "Adobe Incorporated", strict=True)
    assert not ig_shim.instrument_names_match("X", "", "", strict=True)


# ---- the sweep over both tables -----------------------------------------------------------------------------------------
class _Sql:
    def __init__(self, cached=(), removed=()):
        self.con = sqlite3.connect(":memory:")
        self.sql = []
        self.con.execute("create table epic_lookup (ticker text, epic text, description text, order_hold text)")
        self.con.execute("create table epic_lookup_removed (ticker text, epic text, description text, cleared_at text, "
                         "order_hold text, removed_at text, reason text)")      # get_epic Step 1c reads the last two (live shape)
        self.con.executemany("insert into epic_lookup values (?,?,?,?)", [(*r[:3], r[4] if len(r) > 4 else None)
                                                                          for r in cached])
        self.con.executemany("insert into epic_lookup_removed (ticker, epic, description, cleared_at, order_hold) "
                             "values (?,?,?,?,?)", [(*r[:3], None, "hold 2026-11-30") for r in removed])

    def run(self, sql, **kw):
        self.sql.append(sql)
        return self.con.execute(sql, kw).fetchall()

    def close(self):
        pass

    def holds(self):
        return dict(self.con.execute("select ticker, order_hold from epic_lookup").fetchall())

    def writes(self):
        return [s for s in self.sql if s.lstrip().lower().startswith(("delete", "insert", "update"))]


@pytest.fixture
def sweep(monkeypatch):
    store = {}
    state = {"store": store, "available": True, "saved": True}

    def wire(cached, removed=(), names=None):
        db = _Sql(cached, removed)
        names = {r[0]: r[3] for r in list(cached) + list(removed)} if names is None else names
        monkeypatch.setattr("db_pool.get_db", lambda: db)
        monkeypatch.setattr(ig_shim, "get_db", lambda: db)
        monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: names[t])
        monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
        monkeypatch.setattr(web_store, "read_json_store",
                            lambda k: (state["available"], store.get(k) if state["available"] else None))
        monkeypatch.setattr(web_store, "save_json_store",
                            lambda k, v: bool(state["saved"] and (store.update({k: v}) or True)))
        return db
    return wire, state


def test_the_sweep_prints_the_counts_and_returns_wrong_and_unmatched_rows(sweep, caplog):
    wire, state = sweep
    held = (*SLB, "held 2026-11-30")
    db = wire([PYPL, PLTR, ASAHI, MEITUAN, ANSS, held], removed=[HELD_2502],
              names={**{r[0]: r[3] for r in (PYPL, PLTR, ASAHI, ANSS, SLB, HELD_2502)}, MEITUAN[0]: ""})
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        found = dqa._identity_sweep_all_cached()
    line = "checked 7 of 7: WRONG 3, NAME_REVIEW 2, UNVERIFIED 1, OK 1; could not check (Yahoo unreachable) 0; canaries 2/2"
    assert f"Identity sweep: {line}" in caplog.text
    assert sorted(f["ticker"] for f in found) == ["2502.T", "ANSS", "PYPL", "SLB"]        # PLTR: review, loose match
    assert {f["verdict"] for f in found} == {"IDENTITY_MISMATCH"}
    assert state["store"]["identity_sweep"] == {"unverified": 1, "summary": line}
    assert db.writes() == []                                                              # the switch is off


def test_with_the_switch_on_only_wrong_rows_are_held_and_nothing_is_deleted(sweep, monkeypatch):
    wire, _ = sweep
    db = wire([PYPL, PLTR, ASAHI, ANSS, (*SLB, "held 2026-11-30")])
    assert ig_shim.IDENTITY_AUTO_HOLD is False
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)
    dqa._identity_sweep_all_cached()
    holds = db.holds()
    assert "identity check" in holds["PYPL"] and "SI.D.PYPYUS.DAILY.IP" in holds["PYPL"]
    assert holds["SLB"] == "held 2026-11-30" and holds["ANSS"] is None and holds["PLTR"] is None and len(holds) == 5
    assert len(db.writes()) == 1 and db.writes()[0].startswith("update epic_lookup set order_hold")


def _failed(match):
    with pytest.raises(dqa.IdentitySweepFailed, match=match) as e:
        dqa._identity_sweep_all_cached()
    return e.value


def test_a_canary_that_comes_out_ok_fails_the_sweep_and_keeps_the_findings(sweep):
    wire, _ = sweep
    wire([PYPL, (*ASAHI, "held")])
    e = _failed(r"canary 3407\.T \(AJ\.D\.3407JT\.DAILY\.IP\) came out OK")
    assert [f["ticker"] for f in e.findings] == ["PYPL"]


def test_a_cleared_removed_row_and_an_empty_hold_are_no_canaries(sweep, caplog):
    wire, _ = sweep
    db = wire([(*ASAHI, "")], removed=[HELD_2502], names={"3407.T": ASAHI[3], "2502.T": HELD_2502[3]})
    db.con.execute("update epic_lookup_removed set cleared_at = '2026-12-01'")
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        assert dqa._identity_sweep_all_cached() == []
    assert "checked 1 of 1: WRONG 0, NAME_REVIEW 0, UNVERIFIED 0, OK 1; could not check (Yahoo unreachable) 0; canaries 0/0" in caplog.text


def test_a_row_that_cannot_be_checked_fails_the_sweep_and_names_the_cause(sweep, caplog, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # what a run outside Actions logs; Actions hides names (P-308)
    wire, _ = sweep
    wire([ASAHI, PLTR], names={"3407.T": ASAHI[3]})            # PLTR's name lookup raises KeyError
    _failed("only 1 of 2 rows were checked")
    assert "PLTR (SE.D.PLTRUS.DAILY.IP) could not be checked: KeyError" in caplog.text


def test_unverified_rising_above_the_previous_run_fails_and_equal_does_not(sweep):
    wire, state = sweep
    names = {MEITUAN[0]: "", BTC[0]: "", ASAHI[0]: ASAHI[3]}     # no name: unverified
    wire([MEITUAN, ASAHI], names=names)
    assert dqa._identity_sweep_all_cached() == []              # first run: nothing to compare with
    assert dqa._identity_sweep_all_cached() == []              # the same count again
    wire([MEITUAN, BTC], names=names)
    _failed(r"UNVERIFIED or could not check rose from 1 to 2 \(Yahoo was unreachable for 0 rows\)")


@pytest.mark.parametrize("key,words", [("available", "could not be read"), ("saved", "could not be saved")])
def test_a_counts_store_failure_is_named(sweep, key, words):
    wire, state = sweep
    wire([ASAHI])
    state[key] = False
    _failed(words)


def test_a_hold_that_cannot_be_written_fails_the_sweep_and_the_other_rows_are_checked(sweep, monkeypatch, caplog):
    wire, _ = sweep
    db = wire([PYPL, ASAHI])
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)
    db.con.execute("create trigger no_write before update on epic_lookup begin select raise(abort, 'read only'); end")
    e = _failed(r"order hold for PYPL could not be written \(IntegrityError\)")
    assert "read only" not in str(e) and "could not be written: IntegrityError: read only" in caplog.text
    assert [f["ticker"] for f in e.findings] == ["PYPL"]


def test_a_failed_sweep_still_saves_and_emails_then_fails_the_run(monkeypatch):
    import trade_email
    sent, saved, batches = [], [], []
    finding = {"ticker": "PYPL", "verdict": "IDENTITY_MISMATCH", "detail": "wrong"}

    def sweep_fails():
        raise dqa.IdentitySweepFailed("canary 3407.T came out OK", [finding])
    monkeypatch.setattr(dqa.sys, "argv", ["run_data_quality_audit.py", "0"])
    monkeypatch.setattr(dqa, "_pick_batch", lambda cap: [])
    monkeypatch.setattr(dqa, "_identity_sweep_all_cached", sweep_fails)
    monkeypatch.setattr(dqa, "_pin_sweep", lambda: [])
    monkeypatch.setattr(dqa, "_save", saved.extend)
    monkeypatch.setattr(dqa, "_post_slack", lambda *a: None)
    monkeypatch.setattr(dqa, "_absurd_outcomes", lambda *a, **k: [])
    monkeypatch.setattr(dqa, "_live_tickers", lambda: {"PYPL"})
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **k: sent.append(k) or True)
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **k: batches.append(a))
    with pytest.raises(SystemExit, match="identity sweep FAILED: canary 3407.T came out OK"):
        dqa.main()
    assert saved == [finding] and len(sent) == 1 and "identity sweep FAILED: canary" in batches[0][1]


@pytest.mark.parametrize("desc,yahoo,says", [("Bar Industries", "Foo Corp", "wrong instrument"),
                                             ("Foo Bar Industries", "Foo Corp", "wrong listing")])
def test_a_different_code_hit_alerts_when_the_names_share_nothing(monkeypatch, desc, yahoo, says):
    """The code rule must not take the cache hit off the always-emailed wrong-instrument path."""
    db = _Sql([("FOO", "UB.D.BARUS.DAILY.IP", desc)])
    alerts = []
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: yahoo)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda t, s, detail="", always=False: alerts.append(always))
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: pytest.fail("IG must not be searched"))
    assert ig_shim.get_epic("FOO") is None
    assert says in ig_shim.epic_missing_why("FOO") and db.writes() == []
    assert alerts == ([True] if says == "wrong instrument" else [])


# ---- a name lookup that did not happen is no verdict (P-95) ---------------------------------------------------------------
# M&M.NS and AMOX: rows as the run logs of 2026-12-07..15 print them; the rate-limit error is that of those logs.
MM = ("M&M.NS", "PK.D.MHID.DAILY.IP", "Mahindra & Mahindra Ltd - GDR", "")
AMOX = ("AMOX", "EC.D.ALMIBFP.DAILY.IP", "Amoeba SA", "")


def _rate_limited(monkeypatch, *tickers):
    monkeypatch.setattr(ig_shim, "_YNAME_WHY",
                        {t: f"{ig_shim._WHY_UNREACHABLE}: YFRateLimitError" for t in tickers})


@pytest.mark.parametrize("held", [None, "held 2026-11-30"], ids=["plain", "canary"])
def test_a_rate_limited_row_is_could_not_check_never_wrong(sweep, monkeypatch, caplog, held):
    wire, state = sweep
    db = wire([(*MM, held), ASAHI])
    _rate_limited(monkeypatch, "M&M.NS")
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        assert dqa._identity_sweep_all_cached() == []
    canaries = "0/1" if held else "0/0"
    line = f"checked 1 of 2: WRONG 0, NAME_REVIEW 0, UNVERIFIED 0, OK 1; could not check (Yahoo unreachable) 1; canaries {canaries}"
    assert f"Identity sweep: {line}" in caplog.text
    assert state["store"]["identity_sweep"] == {"unverified": 1, "summary": line}     # still in the rise total
    assert db.writes() == []


def test_more_rate_limited_rows_than_last_run_still_fails_the_sweep(sweep, monkeypatch):
    wire, state = sweep
    state["store"]["identity_sweep"] = {"unverified": 0}
    wire([MM, ASAHI])
    _rate_limited(monkeypatch, "M&M.NS")
    e = _failed(r"UNVERIFIED or could not check rose from 0 to 1 \(Yahoo was unreachable for 1 rows\)")
    assert e.findings == []


def test_an_epic_the_code_alone_condemns_stays_wrong_and_says_the_name_was_not_checked(sweep, monkeypatch):
    wire, _ = sweep
    wire([AMOX])
    _rate_limited(monkeypatch, "AMOX")
    found = dqa._identity_sweep_all_cached()
    assert [(f["ticker"], f["verdict"]) for f in found] == [("AMOX", "IDENTITY_MISMATCH")]
    assert "the Yahoo name could not be checked" in found[0]["detail"] and "Yahoo says" not in found[0]["detail"]


def test_a_ticker_whose_price_check_raises_is_counted_and_gets_no_row(monkeypatch, caplog):
    saved, batches = [], []

    class YFRateLimitError(Exception):
        pass

    def audit(ticker):
        raise YFRateLimitError("Too Many Requests")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # in Actions the line hides the instrument (test_public_log_p257)
    monkeypatch.setattr(dqa.sys, "argv", ["run_data_quality_audit.py", "RR.L"])
    monkeypatch.setattr(ig_shim, "login_for_job", lambda job: None)
    monkeypatch.setattr(dqa, "_audit_ticker", audit)
    monkeypatch.setattr(dqa, "_identity_sweep_all_cached", lambda: [])
    monkeypatch.setattr(dqa, "_pin_sweep", lambda: [])
    monkeypatch.setattr(dqa, "_save", saved.extend)
    monkeypatch.setattr(dqa, "_absurd_outcomes", lambda *a, **k: [])
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **k: batches.append(a))
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        dqa.main()
    assert saved == [] and "could not check 1: RR.L" in batches[0][1]
    assert "RR.L: could not check — YFRateLimitError: Too Many Requests" in caplog.text
    assert "0 tickers, 1 could not be checked" in caplog.text


@pytest.mark.parametrize("why", ["_WHY_NO_NAME", "_WHY_WEB_NO_NAME"])
def test_a_name_yahoo_answered_without_is_unverified_not_could_not_check(sweep, monkeypatch, caplog, why):
    """Only an UNREACHABLE lookup is 'could not check'. Yahoo answering with no name (a 404) stays UNVERIFIED (P-95,
    test-specialist 2026-12-17: kills the mutant that treats any reason for an empty name as Yahoo being down)."""
    wire, state = sweep
    wire([ASAHI], names={ASAHI[0]: ""})
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {ASAHI[0]: getattr(ig_shim, why)})
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        assert dqa._identity_sweep_all_cached() == []
    assert ("checked 1 of 1: WRONG 0, NAME_REVIEW 0, UNVERIFIED 1, OK 0; could not check (Yahoo unreachable) 0; "
            "canaries 0/0") in caplog.text


def test_a_rate_limit_then_an_answer_in_the_same_process_is_judged_on_the_answer(sweep, monkeypatch, caplog):
    """The REAL _yahoo_name over a stand-in yfinance: rate limited on the first sweep, answering on the second. The second
    sweep must judge the row on the name (no stale 'unreachable' left in _YNAME_WHY), here WRONG by the depositary rule."""
    import sys
    import types
    real_name = ig_shim._yahoo_name
    calls = {"n": 0}

    class YFRateLimitError(Exception):
        pass

    def ticker(t):
        calls["n"] += 1
        if calls["n"] == 1:
            raise YFRateLimitError("Too Many Requests")
        return types.SimpleNamespace(info={"longName": "Mahindra & Mahindra Limited"})
    wire, state = sweep
    wire([MM])
    monkeypatch.setattr(ig_shim, "_yahoo_name", real_name)
    monkeypatch.setattr(ig_shim, "_YNAME_CACHE", {})
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=ticker,
        config=types.SimpleNamespace(debug=types.SimpleNamespace(hide_exceptions=True))))
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        assert dqa._identity_sweep_all_cached() == []
        assert "could not check (Yahoo unreachable) 1" in caplog.text
        caplog.clear()
        found = dqa._identity_sweep_all_cached()
    assert [(f["ticker"], f["verdict"]) for f in found] == [("M&M.NS", "IDENTITY_MISMATCH")]
    assert "Yahoo says M&M.NS is 'Mahindra & Mahindra Limited'" in found[0]["detail"]
    assert "WRONG 1" in caplog.text and "could not check (Yahoo unreachable) 0" in caplog.text
    assert calls["n"] == 2 and "M&M.NS" not in ig_shim._YNAME_WHY


# ---- get_epic: the purge is now a hold ----------------------------------------------------------------------------------
@pytest.fixture
def cached_anss(monkeypatch):
    db = _Sql([ANSS])
    alerts = []
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: ANSS[3])
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda t, s, detail="", always=False: alerts.append((s, always)))
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: pytest.fail("IG must not be searched"))
    return db, alerts


def test_a_wrong_name_cache_hit_is_refused_and_the_row_kept(cached_anss):
    db, alerts = cached_anss
    assert ig_shim.get_epic("ANSS") is None
    why = ig_shim.epic_missing_why("ANSS")
    assert "does not match" in why and "no order hold written (automatic holds are off)" in why
    assert db.writes() == [] and db.holds() == {"ANSS": None}
    assert len(alerts) == 1 and alerts[0][1] is True and "the row is kept" in alerts[0][0]


def test_with_the_switch_on_the_cache_hit_writes_a_hold_that_then_applies(cached_anss, monkeypatch):
    db, _ = cached_anss
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)
    assert ig_shim.get_epic("ANSS") is None
    assert "order hold written" in ig_shim.epic_missing_why("ANSS")
    assert "does not match" in db.holds()["ANSS"]
    assert not [s for s in db.writes() if s.lstrip().lower().startswith(("delete", "insert"))]
    assert ig_shim.get_epic("ANSS") is None
    assert ig_shim.epic_missing_why("ANSS").startswith("order hold: ")


def test_a_failed_hold_write_still_refuses_and_names_the_type_only(cached_anss, monkeypatch, caplog):
    def broken(*a):
        raise RuntimeError("connect to db.secret.example refused")
    monkeypatch.setattr(ig_shim, "hold_wrong_identity", broken)
    with caplog.at_level(logging.INFO):
        assert ig_shim.get_epic("ANSS") is None
    why = ig_shim.epic_missing_why("ANSS")
    assert "could NOT be written (RuntimeError" in why and "secret.example" not in why
    assert not any("secret.example" in r.getMessage() for r in caplog.records)
    assert any(r.exc_info and "secret.example" in str(r.exc_info[1]) for r in caplog.records)


# ---- architect decisions 2026-11-30 --------------------------------------------------------------------------------------
# The 16 held rows of both tables, with the name Yahoo gave on 2026-11-30 ('' where it gave none).
CANARIES = [
    ("MRK", "ED.D.MRCG.DAILY.IP", "MERCK Kommanditgesellschaft auf Aktien", "Merck & Co., Inc.", "WRONG"),
    ("XYZ", "AB.D.SQ2AU.SEP.IP", "Block Inc (AU)", "Block, Inc.", "WRONG"),
    ("TFC", "UD.D.TFSLUS.DAILY.IP", "TFS Financial Corporation", "Truist Financial Corporation", "WRONG"),
    ("WTW", "UD.D.WLFCUS.DAILY.IP", "Willis Lease Finance Corporation",
     "Willis Towers Watson Public Limited Company", "WRONG"),
    ("PDI.AX", "AJ.D.1328JT.DAILY.IP", "NEXT Funds Gold Price Exchange Traded Fund", "PDI Gold Limited", "WRONG"),
    ("CRH", "EE.D.CRH.DAILY.IP", "CRH PLC (Euronext Dublin)", "CRH plc", "WRONG"),
    ("MMC", "PK.D.TMNOD.DAILY.IP", "MMC Norilsk Nickel OJSC - GDR", "", "WRONG"),
    ("SLB", "EC.D.SLBFP.DAILY.IP", "SLB Ltd", "SLB N.V.", "WRONG"),
    ("2502.T", "AJ.D.3407JT.DAILY.IP", "Asahi Kasei Corp", "Asahi Group Holdings, Ltd.", "WRONG"),
    ("ABDN.L", "KA.D.ABD.DAILY.IP", "Aberdeen New Dawn Investment Trust PLC", "Aberdeen Group Plc", "NAME_REVIEW"),
    ("FI", "SC.D.FIUS.DAILY.IP", "Expro Ltd", "", "UNVERIFIED"),
    ("FLEX", "UB.D.FLKSUS.DAILY.IP", "Flex Pharma Inc", "Flex Ltd.", "WRONG"),
    ("M&M.NS", "PK.D.MHID.DAILY.IP", "Mahindra & Mahindra Ltd - GDR", "Mahindra & Mahindra Limited", "WRONG"),
    ("MEGP.L", "EJ.D.MOVESW.DAILY.IP", "Medacta International SA", "ME Group International plc", "WRONG"),
    ("STM", "EC.D.STM.DAILY.IP", "STMicroelectronics NV (FR)", "STMicroelectronics N.V.", "WRONG"),
    ("XRP", "SI.D.UXRPUS.DAILY.IP", "Proshares Ultra XRP ETF", "Bitwise XRP ETF", "WRONG"),
]


def test_all_sixteen_canaries_are_flagged(sweep, caplog):
    for t, e, d, y, verdict in CANARIES:
        assert ig_shim.identity_verdict(t, e, d, y) == verdict, t
    wire, _ = sweep
    wire([(t, e, d, y, "held") for t, e, d, y, _ in CANARIES])
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        dqa._identity_sweep_all_cached()
    assert len(CANARIES) == 16 and "canaries 16/16" in caplog.text


# Rows whose snapshot name is the symbol itself (snapshot and epic_lookup, 2026-11-30).
SYMBOL_ONLY = [("0006.HK", "AC.D.6HK.DAILY.IP", "Power Assets Holdings Ltd", "0006.HK"),
               ("VGSH", "UD.D.VGSHUS.DAILY.IP", "Vanguard Short-Term Treasury ETF", "VGSH")]


@pytest.mark.parametrize("row", SYMBOL_ONLY, ids=lambda r: r[0])
def test_a_name_that_is_only_the_symbol_is_no_name(row, monkeypatch, caplog):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)      # what a run outside Actions logs; Actions hides names (P-308)
    t, epic, desc, name = row
    db = _Sql([row])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: name)
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: pytest.fail("no wrong-instrument alert"))
    with caplog.at_level(logging.WARNING, logger=ig_shim.log.name):
        assert ig_shim.get_epic(t) == epic
    assert "UNCHECKED" in caplog.text and f"only the symbol ('{name}')" in caplog.text
    assert db.writes() == [] and ig_shim.identity_verdict(*row) == "UNVERIFIED"


def test_a_cache_miss_with_only_the_symbol_for_a_name_is_refused_without_an_ig_search(monkeypatch):
    db = _Sql()
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "VGSH")
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: pytest.fail("IG must not be searched"))
    assert ig_shim.get_epic("VGSH") is None
    assert "only the symbol" in ig_shim.epic_missing_why("VGSH")


# epic_lookup row read 2026-11-30; name Yahoo gave the same day.
EWG = ("EWG.L", "KA.D.WPSLN.DAILY.IP", "W.A.G payment solutions PLC", "Eurowag Group plc")


def test_eurowag_is_used_and_not_flagged(monkeypatch):
    db = _Sql([EWG])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: EWG[3])
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: pytest.fail("no wrong-instrument alert"))
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: pytest.fail("IG must not be searched"))
    assert ig_shim.get_epic("EWG.L") == EWG[1]
    assert db.writes() == [] and ig_shim.identity_verdict(*EWG) == "OK"
    assert ig_shim.identity_verdict("EWG.L", "KA.D.ZZZ.DAILY.IP", EWG[2], EWG[3]) == "NAME_REVIEW"   # that pair only


def test_adding_the_pair_releases_a_false_name_refusal_everywhere(monkeypatch):
    """EWG.L's row under another ticker form is not needed: take the pair out, see it refused, put it back."""
    t, epic, desc, name = EWG
    db = _Sql([EWG])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: name)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    monkeypatch.delitem(ig_shim._IDENTITY_CONFIRMED, t)
    assert ig_shim.get_epic(t) is None and ig_shim.identity_verdict(*EWG) == "NAME_REVIEW"
    monkeypatch.setitem(ig_shim._IDENTITY_CONFIRMED, t, epic)
    assert ig_shim.get_epic(t) == epic and ig_shim.identity_verdict(*EWG) == "OK"
    # the code-differs-and-name-differs rule is a name rule too
    assert ig_shim._wrong_market("XXX", MGM[1], MGM[2], "Another Company plc")
    monkeypatch.setitem(ig_shim._IDENTITY_CONFIRMED, "XXX", MGM[1])
    assert not ig_shim._wrong_market("XXX", MGM[1], MGM[2], "Another Company plc")


@pytest.mark.parametrize("row", [NIPPON, CRH, PDI], ids=["tokyo_code", "us_family", "suffix_family"])
def test_a_confirmed_pair_does_not_release_a_listing_refusal(monkeypatch, row):
    t, epic = row[0], row[1]
    db = _Sql([row])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: row[3])
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: pytest.fail("IG must not be searched"))
    monkeypatch.setitem(ig_shim._IDENTITY_CONFIRMED, t, epic)
    assert ig_shim.identity_verdict(*row) == "WRONG"
    assert ig_shim.get_epic(t) is None
    assert "wrong listing" in ig_shim.epic_missing_why(t) and db.writes() == []


@pytest.mark.parametrize("yahoo", ["Mahindra & Mahindra Limited", "Another Company"], ids=["alike", "unlike"])
def test_a_confirmed_depositary_row_is_still_refused_on_the_cache_read(monkeypatch, yahoo):
    row = ("M&M.NS", "PK.D.MHID.DAILY.IP", "Mahindra & Mahindra Ltd - GDR", yahoo)
    db = _Sql([row])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: yahoo)
    monkeypatch.setitem(ig_shim._IDENTITY_CONFIRMED, row[0], row[1])
    assert ig_shim.get_epic(row[0]) is None
    assert "wrong listing" in ig_shim.epic_missing_why(row[0])


def test_oil_and_eth_are_not_judged_as_us_shares_and_the_list_covers_our_other_markets():
    import run_hvf_report as r
    assert not ig_shim._wrong_market("OIL", "CC.D.CL.USS.IP") and not ig_shim._wrong_market("ETH", "CS.D.ETHUSD.TODAY.IP")
    ig_shim_plain = [t for t in r.COMMODITIES + r.INDICES + r.FX + r.CRYPTO if ig_shim._is_plain_us(t)]
    assert ig_shim_plain == []


def test_every_pin_and_confirmed_pair_passes_the_listing_rules():
    for t, epic in [*ig_shim._EPIC_VERIFIED_OVERRIDES.items(), *ig_shim._IDENTITY_CONFIRMED.items()]:
        assert not ig_shim._wrong_market(t, epic), t


def test_the_price_audit_accepts_a_confirmed_pair_whose_names_do_not_match(monkeypatch):
    import pandas
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: ANSS[1])
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: ANSS[3])
    monkeypatch.setattr("db_pool.get_db", lambda: type("D", (), {
        "run": lambda s, q, **k: [[ANSS[2]]], "close": lambda s: None})())
    monkeypatch.setattr(ig_shim, "get_prices_df", lambda *a, **k: (pandas.DataFrame(), 9000))
    assert dqa._audit_ticker("ANSS")["verdict"] == "IDENTITY_MISMATCH"
    monkeypatch.setitem(ig_shim._IDENTITY_CONFIRMED, "ANSS", ANSS[1])
    assert dqa._audit_ticker("ANSS")["verdict"] == "NO_IG_DATA"


@pytest.mark.parametrize("row,says", [(NIPPON, "wrong listing"), (ANSS, "does not match")], ids=["listing", "name"])
def test_a_refusal_emails_the_account_holder_the_order(monkeypatch, row, says):
    """The bridge's own path (place_hvf_order_from_sig) on real rows the new rules refuse, by the listing rule and by the
    name (the second added by the test specialist: the path that used to purge). Levels are illustrative."""
    import config_store
    import order_metrics
    import trade_email
    import trading_limits
    db = _Sql([row])
    sent = []
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: row[3])
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "get_snapshot", lambda *a: pytest.fail("a refused epic reached IG"))
    monkeypatch.setattr(ig_shim.session, "post", lambda *a, **k: pytest.fail("an order was sent"))
    monkeypatch.setattr(config_store, "monitor_enabled", lambda s: True)
    monkeypatch.setattr(config_store, "trade_allowed", lambda **k: (True, ""))
    monkeypatch.setattr(config_store, "cfg_num", lambda k, d: d)
    monkeypatch.setattr(order_metrics, "live_order_metrics", lambda *a, **k: {})
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "Holder")
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **k: None)
    monkeypatch.setattr(trading_limits, "user_limits", lambda login: {})
    monkeypatch.setattr("db_pool.get_db", lambda: type("D", (), {
        "run": lambda s, q, **k: [[1]], "close": lambda s: None})())
    monkeypatch.setattr(trade_email, "send_simple_email", lambda *a, **k: sent.append((a, k)) or True)
    sig = {"ticker": row[0], "direction": "BUY", "hvf_h3_level": 3100.0, "hvf_stop_level": 2950.0,
           "hvf_target": 3600.0, "hvf_type": "BULLISH", "hvf_quality": 90}
    profile = {"user_id": "u1", "name": "Holder", "email": "holder@example.invalid"}
    assert ig_shim.place_hvf_order_from_sig(sig, profile, "WEB_BRIDGE") is None
    assert len(sent) == 1
    text = " ".join(str(x) for x in list(sent[0][0]) + list(sent[0][1].values()))
    assert sent[0][1]["recipients"] == ["holder@example.invalid"]
    for part in (f"Order NOT placed: {row[0]} BUY (WRONG_INSTRUMENT)", says, "ORDER DETAILS", "3100", "2950", "3600",
                 "What to do: IG's market for this ticker could not be confirmed as this instrument", "not an account size or stop problem",
                 "place it by hand"):
        assert part in text, part
    assert "minimum bet size" not in text and "2% of available balance" not in text


def test_a_row_is_never_deleted_before_or_after_it_is_held(monkeypatch):
    db = _Sql([ANSS])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr("db_pool.get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: ANSS[3])
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: {"markets": []})
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True, raising=False)
    assert ig_shim.get_epic("ANSS") is None and ig_shim.get_epic("ANSS") is None
    assert not [s for s in db.writes() if s.lstrip().lower().startswith("delete")]
    assert db.con.execute("select ticker, epic, description from epic_lookup").fetchall() == [ANSS[:3]]


# ---- test specialist 2026-11-30: cases the mutation check found untested (mutants/identity_check.py) ------------------
def test_a_hold_write_never_replaces_an_existing_hold(monkeypatch):
    db = _Sql([(*ANSS, "2026-11-30: stored IG epic not confirmed as this instrument; blocked until corrected")])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)
    assert ig_shim.hold_wrong_identity("ANSS", ANSS[1], "identity check") is True
    assert db.holds()["ANSS"].startswith("2026-11-30: stored IG epic not confirmed")


def test_a_hold_write_misses_a_row_whose_epic_changed_since_it_was_read(monkeypatch):
    """The sweep reads, judges, then writes: a row re-resolved in between is not the row that was judged."""
    db = _Sql([("ANSS", "UA.D.OTHER.DAILY.IP", "Another row", None)])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)
    ig_shim.hold_wrong_identity("ANSS", ANSS[1], "identity check")
    assert db.holds() == {"ANSS": None}


# epic_lookup rows read 2026-11-30 with the name Yahoo gave that day: legal forms the stopwords do not hold ('company', '&').
@pytest.mark.parametrize("row", [("DE", "SB.D.DE.DAILY.IP", "Deere & Co (24 Hours)", "Deere & Company"),
                                 ("LLY", "SD.D.LLY.DAILY.IP", "Eli Lilly & Co (24 Hours)", "Eli Lilly and Company")],
                         ids=lambda r: r[0])
def test_strict_mode_drops_legal_forms_on_real_rows(row):
    assert ig_shim.instrument_names_match(row[0], row[2], row[3], strict=True)
    assert ig_shim.identity_verdict(*row) == "OK"


def test_an_epic_code_that_is_a_prefix_of_the_ticker_is_the_same_code():
    """Real rows 2026-11-30: KELL on SD.D.K (Kellanova, formerly Kellogg), CDNS on UA.D.CDN. A renamed company keeps its
    code: the rename alone is a review, not a wrong instrument."""
    assert not ig_shim._share_code_differs("KELL", "K") and not ig_shim._share_code_differs("CDNS", "CDN")
    assert ig_shim._share_code_differs("TFC", "TFSLUS")
    assert ig_shim.identity_verdict("KELL", "SD.D.K.DAILY.IP", "Kellanova", "Kellogg Company") == "NAME_REVIEW"


def test_a_confirmed_pair_waives_the_name_rule_only(monkeypatch):
    monkeypatch.setitem(ig_shim._IDENTITY_CONFIRMED, "EWG.L", "AJ.D.9062JT.DAILY.IP")         # a Tokyo code for a .L
    assert ig_shim._wrong_market("EWG.L", "AJ.D.9062JT.DAILY.IP")
    monkeypatch.setitem(ig_shim._IDENTITY_CONFIRMED, "M&M.NS", "PK.D.MHID.DAILY.IP")         # a GDR for a local share
    assert ig_shim._wrong_market("M&M.NS", "PK.D.MHID.DAILY.IP", "Mahindra & Mahindra Ltd - GDR",
                                 "Mahindra & Mahindra Limited")


def test_every_identity_refusal_and_automatic_hold_gets_the_identity_advice(monkeypatch):
    """The second refusal of an auto-held ticker is a hold message; a search refusal has no cached row."""
    import notify
    db = _Sql([ANSS])
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: ANSS[3])
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)

    def cls(t):
        return notify._classify_missed_trade(ig_shim.describe_size_skip(t, None))[0]
    assert ig_shim.get_epic("ANSS") is None and cls("ANSS") == "WRONG_INSTRUMENT"
    assert ig_shim.get_epic("ANSS") is None and cls("ANSS") == "WRONG_INSTRUMENT"          # now through the hold
    other = {"epic": "UB.D.FOOUS.DAILY.IP", "instrumentName": "Foo Corp", "expiry": "DFB"}
    for markets in ([other], [{**other, "epic": "KA.D.FOO.DAILY.IP"}]):                    # no name match; wrong market
        monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: {"markets": markets})
        monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Zzyzx Holdings plc")
        assert ig_shim.get_epic("ZZYZ") is None and cls("ZZYZ") == "WRONG_INSTRUMENT"
    assert notify._classify_missed_trade("XOM: calculated size is 0")[0] == "SIZE_ZERO"


def test_a_yahoo_401_that_yfinance_swallows_is_could_not_check_never_wrong(sweep, monkeypatch, caplog):
    """Run 49918499367 (data-quality, 2026-12-17): 520 'HTTP Error 401' (Invalid Crumb) lines and no exception, so
    _yahoo_name recorded 'no company name (a 404)', cached '' and M&M.NS (IG 'GDR') came out WRONG. The REAL yfinance
    quote code runs here; only its HTTP call answers 401, as Yahoo did. Network is blocked. A lookup that got an HTTP
    error is no answer: could not check, not cached, never a finding (P-95). Test-specialist 2026-12-17."""
    import socket
    import yfinance._http as yhttp
    from yfinance.data import YfData

    class Response:
        status_code, text = 401, '{"finance":{"error":{"code":"Unauthorized","description":"Invalid Crumb"}}}'

    def unauthorised(self, url, *a, **k):
        e = yhttp.HTTPError("HTTP Error 401: ")
        e.response = Response()
        raise e

    def no_network(*a, **k):
        raise AssertionError("the test reached the network")
    real_name = ig_shim._yahoo_name
    wire, state = sweep
    db = wire([MM])
    monkeypatch.setattr(ig_shim, "_yahoo_name", real_name)
    monkeypatch.setattr(ig_shim, "_YNAME_CACHE", {})
    monkeypatch.setattr(ig_shim, "IDENTITY_AUTO_HOLD", True)
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setattr(YfData, "get_raw_json", unauthorised)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    with caplog.at_level(logging.INFO, logger=dqa.log.name):
        assert dqa._identity_sweep_all_cached() == []
    assert "WRONG 0" in caplog.text and "could not check (Yahoo unreachable) 1" in caplog.text
    assert "M&M.NS" not in ig_shim._YNAME_CACHE and db.writes() == []


# The bodies are Yahoo's own, copied from Actions logs: 404 from 2026-12-02, 401 from 2026-12-16.
_404 = '{"quoteSummary":{"result":null,"error":{"code":"Not Found","description":"Quote not found for symbol: HAB.DE"}}}'
_401 = ('{"finance":{"result":null,"error":{"code":"Unauthorized","description":"User is unable to access this feature - '
        'https://bit.ly/yahoo-finance-api-feedback"}}}')


@pytest.mark.parametrize("status, body, cached", [
    (404, _404, True),
    (404, "<html>Not Found on this server</html>", False),
    (401, _401, False),
    (500, "Internal Server Error", False)])
def test_only_yahoos_quote_not_found_is_no_name_any_other_http_error_is_unreachable(monkeypatch, status, body, cached):
    """The REAL yfinance quote code with only its HTTP calls answering as Yahoo did (curl_cffi does not use Python's
    socket, so both calls are replaced). The yfinance switch is back as it was afterwards."""
    import yfinance as yf
    import yfinance._http as yhttp
    from yfinance.data import YfData

    class Response:
        status_code, text = status, body

    def refused(self, url, *a, **k):
        e = yhttp.HTTPError(f"HTTP Error {status}: ")
        e.response = Response()
        raise e

    monkeypatch.setattr(YfData, "get_raw_json", refused)
    monkeypatch.setattr(YfData, "cache_get", lambda self, *a, **k: type("R", (), {"text": '{"timeseries":{"result":[]}}'})())
    monkeypatch.setattr(ig_shim, "_YNAME_CACHE", {})
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    # setitem on the store behind the proxy: pytest 9.2.0 undoes setattr on yfinance 1.7.0's NestedConfig with a
    # delattr that raises, which also leaves every other patch of the test in place (test specialist 2026-12-18)
    monkeypatch.setitem(yf.config.debug.data, "hide_exceptions", True)     # yfinance's default
    assert ig_shim._yahoo_name("HAB.DE") == ""
    assert yf.config.debug.hide_exceptions is True
    assert ("HAB.DE" in ig_shim._YNAME_CACHE) is cached
    why = ig_shim._YNAME_WHY["HAB.DE"]
    if cached:
        assert why == ig_shim._WHY_NO_NAME
    else:
        assert why.startswith(ig_shim._WHY_UNREACHABLE) and f"(HTTP {status})" in why


@pytest.mark.parametrize("before", [True, False])
def test_the_yfinance_switch_is_put_back_to_what_it_was_not_to_the_default(monkeypatch, before):
    """_yahoo_name sets yfinance's process-wide hide_exceptions off for one lookup and must restore the caller's value,
    whatever it was (test-specialist 2026-12-17: kills the mutant that restores yfinance's default True)."""
    import yfinance as yf
    import yfinance._http as yhttp
    from yfinance.data import YfData

    class Response:
        status_code, text = 401, _401

    def refused(self, url, *a, **k):
        e = yhttp.HTTPError("HTTP Error 401: ")
        e.response = Response()
        raise e

    monkeypatch.setattr(YfData, "get_raw_json", refused)
    monkeypatch.setattr(YfData, "cache_get", lambda self, *a, **k: type("R", (), {"text": '{"timeseries":{"result":[]}}'})())
    monkeypatch.setattr(ig_shim, "_YNAME_CACHE", {})
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)
    monkeypatch.setitem(yf.config.debug.data, "hide_exceptions", before)
    assert ig_shim._yahoo_name("HAB.DE") == ""
    assert yf.config.debug.hide_exceptions is before
    assert ig_shim._YNAME_WHY["HAB.DE"].startswith(ig_shim._WHY_UNREACHABLE) and "HAB.DE" not in ig_shim._YNAME_CACHE


SGO = ("SGO.PA", "EC.D.SGO.DAILY.IP", "Cie de St-Gobain", "Compagnie de Saint-Gobain S.A.")   # ig-integration 2026-12-08


def test_the_saint_gobain_pair_is_what_lets_the_sweep_and_the_cache_accept_it(monkeypatch):
    """P-110 (test-specialist 2026-12-14): the runbook's real-row sweep case for the SGO.PA pair. IG's own description
    shares no core word with Yahoo's name, so the pair alone releases it; without the pair both refuse it."""
    t, epic, desc, name = SGO
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: name)
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ([(epic, desc, None)], None))
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    assert not ig_shim._wrong_market(t, epic)
    assert ig_shim.identity_verdict(*SGO) == "OK" and ig_shim.get_epic(t) == epic
    monkeypatch.delitem(ig_shim._IDENTITY_CONFIRMED, t)
    assert ig_shim.identity_verdict(*SGO) != "OK"
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: {"markets": []})
    monkeypatch.setattr(ig_shim, "get_db", lambda: pytest.fail("a refused row must not be rewritten"))
    assert ig_shim.get_epic(t) is None
