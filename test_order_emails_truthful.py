"""Owner 2026-12-08: "stop incorrect triggers and incorrect emails". Real rows read that day (read-only):
missed_trade_log 12-07 and 12-08 (SGO.PA), the scan snapshot of 12-08 19:29 UTC (SGO.PA, a READY setup; AIR.PA) and
epic_lookup (AIR.PA). SGO's IG epic and name are ig-integration's 12-08 finding; IG prices are DERIVED as the stored
close x 100 (IG quotes these in cents). IG, Yahoo, the database and email are replaced: nothing real is touched."""
import pytest

import config_store
import ig_shim
import notify
import order_metrics
import trade_email
import trading_limits
from test_ig_listing_evidence import _Db

pytestmark = pytest.mark.usefixtures('live_search', "empty_database", "order_bindings")

SGO_REASON = ("SGO.PA: calculated size is 0 because no IG epic was found -- IG's market search returned no market for "
              "any search term tried. No order can be placed. Check epic_lookup and data_quality_log; do not loosen the "
              "match.")
SGO_SIG = {"ticker": "SGO.PA", "direction": "BUY", "hvf_type": "BULLISH", "hvf_signal": "READY",
           "hvf_h3_level": 75.18, "hvf_stop_level": 72.774158, "hvf_target": 97.709999, "hvf_quality": 60,
           "hvf_risk_reward": 9.36, "index": "Euronext", "location": "Europe", "above_vwap": True, "atr_expanding": True,
           "rvol": 2.0, "volume_score": 8, "mcap": 3.7e10}
SGO_IG = {"epic": "EC.D.SGO.DAILY.IP", "instrumentName": "Cie de St-Gobain", "expiry": "DFB",
          "instrumentType": "SHARES", "bid": 7469.0, "offer": 7471.0}
AIR_IG = {"epic": "EC.D.EAD.DAILY.IP", "instrumentName": "Airbus Group NV (FR)", "expiry": "DFB",
          "instrumentType": "SHARES", "bid": 19677.0, "offer": 19679.0}
IN_LINE = "the scanner's, unchanged; they are in line with IG's live price"
PROFILE = {"user_id": "u1", "name": "Owner", "risk_per_trade": 0.02, "email": "holder@example.com"}


@pytest.fixture(autouse=True)
def _not_the_website(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


@pytest.fixture
def mails(monkeypatch):
    got = []
    monkeypatch.setattr("trade_email.send_simple_email",
                        lambda subj, text, html=None, recipients=None, **kw: got.append((subj, text, recipients)) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr("db_pool.get_db", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    notify._EMAILED_NO_DB.clear()
    return got


def _bridge_gates(monkeypatch):
    """Everything the bridge asks before sizing, answered so that the order reaches get_epic."""
    monkeypatch.setattr(config_store, "monitor_enabled", lambda s: True)
    monkeypatch.setattr(config_store, "trade_allowed", lambda **k: (True, ""))
    monkeypatch.setattr(config_store, "cfg_num", lambda k, d=None: d)
    monkeypatch.setattr(order_metrics, "live_order_metrics", lambda *a, **k: {})
    monkeypatch.setattr(trading_limits, "login_for_profile", lambda p: "Alex")
    monkeypatch.setattr(trading_limits, "check_limits", lambda *a, **k: None)
    monkeypatch.setattr(trading_limits, "user_limits", lambda n: {"min_rvol": 1.7})


def _bridge_no_epic(monkeypatch, sig):
    """The bridge's own call, with get_epic finding nothing -- SGO.PA on 12-07 and 12-08."""
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: ig_shim._no_epic(
        t, "IG's market search returned no market for any search term tried"))
    assert ig_shim.place_hvf_order_from_sig(dict(sig), PROFILE, "WEB_BRIDGE", 1.0) is None


def test_a_ready_setup_is_never_called_triggered_and_the_email_is_true(monkeypatch, mails):
    _bridge_no_epic(monkeypatch, SGO_SIG)
    (subject, text, to), = mails
    assert to == ["holder@example.com"]
    assert subject == "Order NOT placed: SGO.PA BUY (NO_EPIC)"
    assert "is a READY setup (not a Scanner Report trigger)" in text and "triggered" not in text.lower()
    assert "Take-profit (limit): 97.709999" in text and "winners" not in text
    assert "IG epic none confirmed for this ticker" in text
    assert "Good till: 20" in text
    assert "the scanner's, NOT converted to IG's" in text
    advice = text.split("What to do:")[1].split("ORDER DETAILS")[0]
    assert "not a stop distance or account size problem" in advice
    assert "bet size" not in advice and "Review the stop distance" not in advice


def test_a_report_trigger_is_called_triggered_with_its_date(monkeypatch, mails):
    _bridge_no_epic(monkeypatch, dict(SGO_SIG, hvf_signal="TRIGGERED", trig_date="2026-12-08"))
    assert "triggered on 2026-12-08 (a Scanner Report trigger)" in mails[0][1]


def test_a_scan_status_of_triggered_alone_is_not_a_report_trigger(monkeypatch, mails):
    _bridge_no_epic(monkeypatch, dict(SGO_SIG, hvf_signal="TRIGGERED"))
    assert "(not a Scanner Report trigger)" in mails[0][1] and "triggered on" not in mails[0][1]


def test_the_report_setup_is_the_only_sig_that_carries_a_trigger_date():
    from hvf_web import server
    pick = {"direction": "BULL", "entry": 75.18, "stop": 72.774158, "target": 97.709999, "quality": 60, "rr": 9.36,
            "timeframe": "daily-240", "above_vwap": True, "atr_expanding": True, "rvol": 2.0, "volume_score": 8,
            "trig_date": "2026-12-08"}
    assert server._sig_from_pick(pick, {"ticker": "SGO.PA"}, 3.7e10)["trig_date"] == "2026-12-08"


@pytest.mark.parametrize("state,subject,says,heading", [
    ("LIVE AT IG (deal DIAAAA1) -- IG accepted it but our record was NOT written (x); NOT retried",
     "Order IS at IG", "do NOT place it again", "IG already holds this order"),
    ("UNKNOWN -- the request failed (x) and IG could not be read (y); check IG before any retry",
     "Order state UNKNOWN", "not known whether IG holds the order", "ONLY after checking IG"),
])
def test_an_order_at_ig_or_in_doubt_is_not_mailed_as_not_placed(mails, state, subject, says, heading):
    notify.alert_missed_trade("SGO.PA", "BUY", f"[working order] {state}", "", email=True,
                              order={"ticker": "SGO.PA", "epic": SGO_IG["epic"], "direction": "BUY", "setup": "READY",
                                     "limit": "9771.0"})
    got_subject, text, _ = mails[0]
    assert got_subject.startswith(subject)
    assert says in text and heading in text
    assert "no order was placed" not in text and "to place it yourself" not in text
    assert "it has been recorded" not in text and "triggered" not in text.lower()


def test_a_watching_row_held_at_promotion_is_not_called_triggered(monkeypatch, mails):
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ([], "order hold: held by hand"))
    monkeypatch.setattr(ig_shim, "_order_gate", lambda *a, **k: None)     # the market gate has its own tests
    monkeypatch.setattr("account_scope.bindings", lambda: {})
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: None)
    row = ("WATCH-SGO.PA-1", "WATCH-SGO.PA-1", "u1", "SGO.PA", SGO_IG["epic"], "BUY", 0.5, 7518.0, 7277.0, 9771.0,
           "STOP", "WEB_BRIDGE", "s", None, "BULLISH", False)
    assert ig_shim._promote_watching_order(row) is False
    subject, text, _ = mails[0]
    assert "(ORDER_HOLD)" in subject
    assert "is a WATCHING order that was due to be sent to IG" in text and "triggered" not in text.lower()
    assert "this ticker is on hold" in text and "to place it yourself" not in text
    assert "Take-profit (limit): 9771.0" in text


@pytest.mark.parametrize("reason,cls", [
    ("TST: calculated size is 0 because of an order hold: checking. No order placed.", "ORDER_HOLD"),
    ("TST: order size could not be calculated because a step FAILED -- IG epic lookup raised TimeoutError: x. This is a "
     "failure, not a missing instrument. No order placed.", "STEP_FAILED"),
    (SGO_REASON, "NO_EPIC"),
    ("TST: calculated size is 0 because no IG epic was found -- identity check: IG returned markets but none matches. "
     "No order can be placed.", "WRONG_INSTRUMENT"),
    ("[working order] IG API error 403: error.public-api.exceeded-api-key-allowance", "IG_API_ERROR"),
])
def test_the_advice_is_about_the_real_cause(reason, cls):
    got, advice = notify._classify_missed_trade(reason)
    assert got == cls
    assert "Review the stop distance" not in advice


def test_the_failure_after_ig_was_asked_says_the_take_profit_sent_and_the_trigger(monkeypatch, mails):
    """place_working_order's own emails carry the setup it was given."""
    class _Sess:
        def get(self, path, version=None):
            return {"snapshot": {"bid": 7469.0, "offer": 7471.0, "decimalPlacesFactor": 1},
                    "instrument": {"currencies": [{"code": "EUR"}]}}

        def post(self, path, body=None, version=None):
            response = type("R", (), {"status_code": 400, "text": "bad level"})()
            raise ig_shim.requests.HTTPError(response=response)

    monkeypatch.setattr(ig_shim, "session", _Sess())
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: SGO_IG["epic"])
    assert ig_shim.place_working_order(user_id="u1", ticker="SGO.PA", direction="BUY", size=1.0, entry_level=7518.0,
                                       stop_level=7277.4, limit_level=9771.0, session_name="WEB_BRIDGE",
                                       signal_summary="s", proximity_pct=5.0, watch=False,
                                       setup={"trig_date": None, "setup": "READY"}) is None
    text = mails[0][1]
    assert "is a READY setup" in text and "triggered" not in text.lower()
    assert "Take-profit (limit): 9771.0" in text and IN_LINE in text


def _ig_price(monkeypatch, price):
    """Sizing's IG reads: this price (0 = not quoted), and a balance that sizes to nothing."""
    monkeypatch.setattr(ig_shim, "get_snapshot", lambda e: {"bid": price, "offer": price})
    monkeypatch.setattr(ig_shim, "get_account_balance", lambda: {"balance": 100.0, "available": 100.0})
    monkeypatch.setattr(ig_shim, "calculate_position_size", lambda e, d, r, **k: (0.0, d))


# SGO.PA's entry is 75.18: IG's price in cents, the same units, 3x away, and not quoted.
@pytest.mark.parametrize("price,scale,units,says", [
    (7471.0, 100.0, False, "the scanner's x100. The factor was estimated from IG's live price, not read from IG"),
    (75.2, 1.0, True, IN_LINE),
    (225.0, 1.0, False, "the scanner's, not converted; IG's live price is more than 2x away"),
    (0, None, False, "the scanner's, NOT converted to IG's (IG's price was not read)"),
])
def test_the_missed_order_email_says_what_was_done_to_the_price_units(monkeypatch, mails, price, scale, units, says):
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: SGO_IG["epic"])
    _ig_price(monkeypatch, price)
    out = ig_shim.size_working_order("SGO.PA", "BUY", 75.18, 72.774158, 97.709999, PROFILE)
    assert (out["ig_scale"], out["ig_units"]) == (scale, units)
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0) is None
    (_, text, _), = mails
    line, = [l for l in text.splitlines() if "Price units:" in l]
    assert says in line, line
    assert (IN_LINE in line) is units


def _ig_refuses_the_order(monkeypatch, price):
    """IG answers the order POST with HTTP 400, at this live price."""
    class _Sess:
        def get(self, path, *a, **k):
            return {"snapshot": {"bid": price, "offer": price, "decimalPlacesFactor": 1},
                    "instrument": {"currencies": [{"code": "EUR"}]}}

        def post(self, path, body=None, version=None):
            raise ig_shim.requests.HTTPError(response=type("R", (), {"status_code": 400, "text": "bad level"})())

    monkeypatch.setattr(ig_shim, "session", _Sess())
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: SGO_IG["epic"])


def test_igs_refusal_email_keeps_the_factor_sizing_guessed(monkeypatch, mails):
    """The bridge's whole path: sizing scales x100, so placement sees levels that need nothing more."""
    _bridge_gates(monkeypatch)
    _ig_refuses_the_order(monkeypatch, 7471.0)
    _ig_price(monkeypatch, 7471.0)
    monkeypatch.setattr(ig_shim, "calculate_position_size", lambda e, d, r, **k: (1.0, d))
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: None)
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0, watch=False) is None
    (_, text, _), = mails
    assert "IG API error 400" in text and "Price units: the scanner's x100." in text and IN_LINE not in text


def test_a_factor_applied_at_placement_is_said_too(monkeypatch, mails):
    """Levels that reach place_working_order unscaled (sizing read no price) are scaled there."""
    _ig_refuses_the_order(monkeypatch, 7471.0)
    assert ig_shim.place_working_order(user_id="u1", ticker="SGO.PA", direction="BUY", size=1.0, entry_level=75.18,
                                       stop_level=72.774158, limit_level=97.709999, session_name="WEB_BRIDGE",
                                       signal_summary="s", proximity_pct=5.0, watch=False,
                                       setup={"setup": "READY", "ig_units": False, "ig_scale": None}) is None
    (_, text, _), = mails
    assert "Price units: the scanner's x100." in text and IN_LINE not in text


def test_reconcile_does_not_invite_a_second_order_or_invent_let_winners_run():
    import reconcile_fills
    row = {"id": 1, "ticker": "SGO.PA", "status": "PENDING", "deal_id": "DIAAAA1", "epic": SGO_IG["epic"],
           "direction": "BUY", "entry_level": 7518.0, "stop_level": 7277.4, "limit_level": None}
    text = reconcile_fills._order_text(row, "unknown")
    assert "do NOT place it again" in text and "to place it yourself" not in text and "winners" not in text


@pytest.mark.parametrize("trig,ref,expect_triggered,note", [
    (None, "DIAAAA1", False, "A pending order held at IG"),
    ("2026-12-08", "PAPER-WO-1", True, "PAPER order"),
])
def test_the_order_placed_email(trig, ref, expect_triggered, note):
    sig = {"hvf_type": "BULLISH", "hvf_signal": "TRIGGERED", "trig_date": trig,
           "primaries_fired": ["HVF BULLISH TRIGGERED (R:R 9.36, quality 60)"]}
    text, html = trade_email._investment_case("SGO.PA", "BUY", 1.0, "WEB_BRIDGE", sig,
                                              {"level": 7518.0, "stop_level": 7277.4, "limit_level": 9771.0,
                                               "deal_id": ref}, event="Working order placed")
    assert ("TRIGGERED" in text) is expect_triggered and ("TRIGGERED" in html) is expect_triggered
    assert note in text and "NOT yet visible" not in text


# --- get_epic: the live miss path ------------------------------------------------------------------------------------
def _search(monkeypatch, answers, yahoo, closes):
    asked, alerts, db = [], [], _Db(None)

    def get(path, params=None, version=None):
        asked.append(params["searchTerm"])
        return {"markets": answers.get(params["searchTerm"], [])}

    monkeypatch.setattr(ig_shim.session, "get", get)
    monkeypatch.setattr(ig_shim, "get_db", lambda: db)    # the cache write of a found epic
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: yahoo)
    monkeypatch.setattr(ig_shim, "_last_close", lambda t: closes)
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ([], None))
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: None)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: alerts.append(a))
    return asked, alerts, db


def test_the_sgo_email_names_the_term_asked_and_claims_no_more(monkeypatch, mails):
    """The order path's own search (unchanged, 2026-12-13): "SGO.PA", once, and nothing back."""
    _bridge_gates(monkeypatch)
    asked, _, db = _search(monkeypatch, {}, "Compagnie de Saint-Gobain S.A.", [74.699997])
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0) is None
    assert asked == ["SGO.PA"] and not db.writes()
    text = mails[0][1]
    assert "returned no market for 'SGO.PA'; this does not show IG does not list it" in text
    assert "(NO_EPIC)" in mails[0][0]


def test_a_price_fallback_never_takes_another_markets_listing_from_the_name_search(monkeypatch):
    """The name search's results are listing-filtered before the price check chooses among them."""
    other = dict(AIR_IG, epic="EC.D.OTHER.DAILY.IP", instrumentName="Sanofi")
    us_line = dict(AIR_IG, epic="UA.D.EADUS.DAILY.IP")
    off_price = dict(AIR_IG, bid=100.0, offer=101.0)
    asked, _, db = _search(monkeypatch, {"AIR.PA": [other], "airbus": [off_price, us_line]}, "Airbus SE", [196.779999])
    assert ig_shim.get_epic("AIR.PA") is None
    assert asked == ["AIR.PA", "airbus"] and not db.writes()


def test_the_saint_gobain_stored_row_is_accepted(monkeypatch):
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Compagnie de Saint-Gobain S.A.")
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ([(SGO_IG["epic"], "Cie de St-Gobain", None)], None))
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    assert ig_shim.get_epic("SGO.PA") == SGO_IG["epic"]
