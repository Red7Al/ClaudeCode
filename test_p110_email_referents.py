"""data-quality's real-row check of P-110 (2026-12-14) found emails whose advice referred to things the email did not
hold: "the epic named above" where none was, "whether our own record was written" where the reason said nothing, and
a pending-order note for an order that had already filled. One test per path that produces a class, through the real
code that writes the reason; IG, Yahoo, the database and email are replaced."""
import re

import pytest

import ig_shim
import notify
import trade_email
from test_order_emails_truthful import (AIR_IG, PROFILE, SGO_IG, SGO_SIG, _bridge_gates, _ig_price, _search,
                                        mails)  # noqa: F401  (mails is a fixture)

pytestmark = pytest.mark.usefixtures('live_search', "empty_database", "order_bindings")


# What the advice may point at, and what must then be in the reason paragraph.
_REFERS_TO = [
    (r"reason above", r"\S"),
    (r"error is (quoted|named) above", r"\w+(Error|Exception)\b"),
    (r"code and text are above", r"IG API error \d{3}: \S"),
    (r"reason code", r"rejected the pending order: \S"),
    (r"record was written", r"\brecord(ed)?\b"),
    (r"epic named above", r"\b[A-Z]{2}\.D\.\w+\."),
]


def _check(subject, text, cls):
    assert subject.endswith(f"({'risk cap' if cls == 'RISK_CAP' else cls})"), subject
    reason = text.split("\n\n")[1]
    advice = text.split("What to do:")[1].split("\nORDER DETAILS")[0]
    for says, needs in _REFERS_TO:
        if re.search(says, advice):
            assert re.search(needs, reason), f"the advice says {says!r} but the reason is: {reason}"
    assert "nothing was sent to IG" not in text, "searches and reads are sent; only no ORDER was"
    assert "data_quality_log" not in text and "check epic_lookup" not in text.lower(), "there may be no row to check"
    assert not re.search(r"\d\.\d{9,}", text), "an unrounded level"
    return reason, advice


def _one(mails, cls):
    (subject, text, _), = mails
    return (text, *_check(subject, text, cls))


def _bridge(monkeypatch, sig=None):
    _bridge_gates(monkeypatch)
    assert ig_shim.place_hvf_order_from_sig(dict(sig or SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0) is None


# --- get_epic refuses: the sizing path's email -----------------------------------------------------------------------
US_LINE = dict(SGO_IG, epic="UA.D.SGOUS.DAILY.IP")
SANOFI = ("EC.D.SAN.DAILY.IP", "Sanofi", None)
SGO_NAME = "Compagnie de Saint-Gobain S.A."


def _row(monkeypatch, row=None, hold=None):
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: ([row] if row else [], hold))


@pytest.mark.parametrize("sig,answers,yahoo,row", [
    (SGO_SIG, {}, SGO_NAME, (US_LINE["epic"], "Cie de St-Gobain", None)),        # stored row: another market's listing
    (dict(SGO_SIG, ticker="AIR.PA"), {}, "Airbus SE", SANOFI),                   # stored row: another company's name
    (SGO_SIG, {"SGO.PA": [US_LINE]}, SGO_NAME, None),                            # search: other markets' listings only
    (SGO_SIG, {"SGO.PA": [SGO_IG]}, SGO_NAME, None),                             # search: no name matches
], ids=["stored-listing", "stored-name", "search-listing", "search-name"])
def test_a_wrong_instrument_email_names_no_epic_it_does_not_carry(monkeypatch, mails, sig, answers, yahoo, row):
    _search(monkeypatch, answers, yahoo, [74.699997])
    _row(monkeypatch, row)
    _bridge(monkeypatch, sig)
    text, reason, advice = _one(mails, "WRONG_INSTRUMENT")
    assert "IG epic none confirmed for this ticker" in text
    assert "stored epic" not in text.split("ORDER DETAILS")[1], "there may be no stored epic to speak of"
    assert "The stored epic needs correcting" not in advice and "no order was sent" in advice
    assert "to place it yourself on IG" not in text


def test_an_automatic_hold_from_the_identity_check(monkeypatch, mails):
    _search(monkeypatch, {}, SGO_NAME, [74.699997])
    _row(monkeypatch, hold="order hold: 2026-12-14: identity check: cached epic does not match")
    _bridge(monkeypatch)
    text, _, advice = _one(mails, "WRONG_INSTRUMENT")
    assert "epic for this ticker, do not use it until it has been checked" in advice


def test_a_hand_set_hold(monkeypatch, mails):
    _search(monkeypatch, {}, SGO_NAME, [74.699997])
    _row(monkeypatch, hold="order hold: wrong company")
    _bridge(monkeypatch)
    text, _, _ = _one(mails, "ORDER_HOLD")
    assert "this ticker is on hold" in text


def _boom(*a, **k):
    raise TimeoutError("read timed out")


def _setup_no_market(mp):
    _search(mp, {}, SGO_NAME, [74.699997])


def _setup_removed(mp):
    _search(mp, {}, SGO_NAME, [74.699997])
    mp.setattr(ig_shim, "_removed_epic_refusal", lambda t: "this ticker's epic was removed as the wrong instrument")
    mp.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", True)


def _setup_no_name(mp):
    mp.delenv("HVF_WEB_TIER", raising=False)
    _search(mp, {}, "", [74.699997])


def _setup_closes_unreadable(mp):
    _search(mp, {"SGO.PA": [SGO_IG]}, "St-Gobain", [74.699997])
    mp.setattr(ig_shim, "_last_close", _boom)


def _setup_no_close(mp):
    _search(mp, {"SGO.PA": [SGO_IG]}, "St-Gobain", [])


def _setup_off_price(mp):
    _search(mp, {"SGO.PA": [dict(SGO_IG, bid=1.0, offer=2.0)]}, "St-Gobain", [74.699997])


def _setup_no_reason(mp):
    mp.setattr(ig_shim, "get_epic", lambda t: None)


@pytest.mark.parametrize("setup,says", [
    (_setup_no_market, "returned no market for 'SGO.PA'"),
    (_setup_removed, "removed as the wrong instrument"),
    (_setup_no_name, "could not be identity-checked"),
    (_setup_closes_unreadable, "stored closes for the price check could not be read"),
    (_setup_no_close, "no stored close in the last 14 days"),
    (_setup_off_price, "not at the last close"),
    (_setup_no_reason, "recorded no reason"),
], ids=lambda v: v.__name__[7:] if callable(v) else "")
def test_a_no_epic_email_sends_the_reader_only_to_what_it_holds(monkeypatch, mails, setup, says):
    ig_shim.LAST_EPIC_WHY.pop("SGO.PA", None)
    setup(monkeypatch)
    _bridge(monkeypatch)
    text, reason, _ = _one(mails, "NO_EPIC")
    assert says in reason and "IG epic none confirmed for this ticker" in text


# --- the size could not be made --------------------------------------------------------------------------------------
def _known_epic(monkeypatch, price=7471.0):
    ig_shim.LAST_SIZE_SKIP.pop(SGO_IG["epic"], None)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: SGO_IG["epic"])
    _ig_price(monkeypatch, price)


def test_step_failed_while_sizing(monkeypatch, mails):
    _known_epic(monkeypatch)
    monkeypatch.setattr(ig_shim, "get_snapshot", _boom)
    _bridge(monkeypatch)
    _one(mails, "STEP_FAILED")


def test_step_failed_inside_the_size_calculation(monkeypatch, mails):
    real = ig_shim.calculate_position_size
    _known_epic(monkeypatch)
    monkeypatch.setattr(ig_shim, "calculate_position_size", real)
    monkeypatch.setattr(ig_shim.session, "get", _boom)
    _bridge(monkeypatch)
    _one(mails, "STEP_FAILED")


def _sized_to_nothing(monkeypatch, skip):
    _known_epic(monkeypatch)

    def size(epic, distance, risk, **k):
        if skip:
            ig_shim.LAST_SIZE_SKIP[epic] = skip
        return 0.0, distance

    monkeypatch.setattr(ig_shim, "calculate_position_size", size)
    try:
        _bridge(monkeypatch)
    finally:
        ig_shim.LAST_SIZE_SKIP.pop(SGO_IG["epic"], None)


def test_the_risk_cap_email_does_not_invite_the_order_it_calls_deliberate(monkeypatch, mails):
    _sized_to_nothing(monkeypatch, ("RISK_CAP", 40.0, 20.0, 0.5))
    text, _, advice = _one(mails, "RISK_CAP")
    assert "no action needed" in advice and "to place it yourself" not in text
    assert "not ordered on purpose" in text
    assert "Stop level: 7277.4158" in text, "the levels are still there, rounded"


def test_the_size_zero_advice_agrees_with_its_reason(monkeypatch, mails):
    _sized_to_nothing(monkeypatch, None)
    _, reason, advice = _one(mails, "SIZE_ZERO")
    assert "rounded to 0" in reason and "was zero" in advice
    assert "minimum bet size" not in advice and "wrong epic rather than" not in advice


@pytest.mark.parametrize("key,value,shown", [("entry", 3909.0000000000005, "Entry (order level): 3909.0"),
                                             ("stop", 72.774158, "Stop level: 72.774158"),
                                             ("limit", 9770.999900000001, "Take-profit (limit): 9770.9999")])
def test_levels_are_printed_rounded(key, value, shown):
    assert "  " + shown in notify.format_order_details({key: value}).splitlines()


def test_the_target_beside_let_winners_run_is_rounded_too():
    assert "(target 3909.0)" in notify.format_order_details({"let_run": True, "target": 3909.0000000000005})


# --- place_working_order: after IG was asked -------------------------------------------------------------------------
def _ig(monkeypatch, post, *, orders=None, positions=(), recorded=False, write=None, confirm=None):
    """IG and our record around one order POST. `post` is the reply dict or the exception it raises."""
    class _Sess:
        def get(self, path, *a, **k):
            if path.startswith("/confirms"):
                if isinstance(confirm, Exception):
                    raise confirm
                return confirm
            return {"snapshot": {"bid": 7469.0, "offer": 7471.0, "decimalPlacesFactor": 1},
                    "instrument": {"currencies": [{"code": "EUR"}]}}

        def post(self, path, body=None, version=None):
            if isinstance(post, Exception):
                raise post
            return post

    def find(*a, **k):
        if isinstance(orders, Exception):
            raise orders
        return orders

    monkeypatch.setattr(ig_shim, "session", _Sess())
    monkeypatch.setattr(ig_shim.time, "sleep", lambda s: None)
    monkeypatch.setattr(ig_shim, "_get_pending_working_order", lambda t, u: None)
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: SGO_IG["epic"])
    monkeypatch.setattr(ig_shim, "find_live_working_order", find)
    monkeypatch.setattr(ig_shim, "get_open_positions", lambda: list(positions))
    monkeypatch.setattr(ig_shim, "_deal_recorded", lambda d: recorded)
    monkeypatch.setattr(ig_shim, "_log_working_order_to_db", lambda *a, **k: write)


def _place():
    return ig_shim.place_working_order(user_id="u1", ticker="SGO.PA", direction="BUY", size=1.0, entry_level=7518.0,
                                       stop_level=7277.4, limit_level=9771.0, session_name="WEB_BRIDGE",
                                       signal_summary="s", proximity_pct=5.0, watch=False, setup={"setup": "READY"})


def _refused(status, body):
    return ig_shim.requests.HTTPError(response=type("R", (), {"status_code": status, "text": body})())


POSITION = {"position": {"dealId": "DIPOS1", "direction": "BUY", "size": 1.0}, "market": {"epic": SGO_IG["epic"]}}
TIMEOUT = TimeoutError("read timed out")


@pytest.mark.parametrize("kw,cls,says", [
    (dict(orders={"dealId": "DIAAAA1"}), "ORDER_LIVE_AT_IG", "recorded"),
    (dict(orders={"dealId": "DIAAAA1"}, write="OSError: pool"), "ORDER_LIVE_AT_IG", "record was NOT written (OSError"),
    (dict(orders={"dealId": "DIAAAA1"}, recorded=True), "ORDER_LIVE_AT_IG", "recorded"),
    (dict(positions=[POSITION]), "ORDER_LIVE_AT_IG", "this run wrote no order record"),
    (dict(), "ORDER_NOT_PLACED", "IG holds no such order"),
    (dict(orders=OSError("down")), "ORDER_UNKNOWN", "IG could not be read (OSError"),
], ids=["live-recorded", "live-write-failed", "live-already-recorded", "filled", "absent", "unknown"])
def test_each_unconfirmed_outcome(monkeypatch, mails, kw, cls, says):
    _ig(monkeypatch, TIMEOUT, **kw)
    _place()
    _, reason, _ = _one(mails, cls)
    assert says in reason


@pytest.mark.parametrize("post,confirm", [
    (_refused(502, "bad gateway"), None),
    ({}, None),
    ({"dealReference": "R1"}, TimeoutError("confirm timed out")),
], ids=["http-5xx", "no-reference", "confirm-unread"])
def test_the_other_ways_an_outcome_is_unconfirmed(monkeypatch, mails, post, confirm):
    _ig(monkeypatch, post, confirm=confirm)
    assert _place() is None
    _one(mails, "ORDER_NOT_PLACED")


@pytest.mark.parametrize("body,shown", [("bad level", "IG API error 400: bad level"),
                                        ("", "IG API error 400: (IG sent no text)")], ids=["text", "no-text"])
def test_igs_refusal_carries_the_code_and_text_the_advice_points_at(monkeypatch, mails, body, shown):
    _ig(monkeypatch, _refused(400, body))
    assert _place() is None
    _, reason, _ = _one(mails, "IG_API_ERROR")
    assert shown in reason


def test_ig_rejects_the_order(monkeypatch, mails):
    _ig(monkeypatch, {"dealReference": "R1"}, confirm={"dealStatus": "REJECTED", "reason": "MARKET_CLOSED"})
    assert _place() is None
    _one(mails, "REJECTED")


def test_accepted_but_our_record_failed(monkeypatch, mails):
    _ig(monkeypatch, {"dealReference": "R1"}, confirm={"dealStatus": "ACCEPTED", "dealId": "DIAAAA1"},
        write="OSError: pool")
    assert _place()["deal_id"] == "DIAAAA1"
    _one(mails, "ORDER_LIVE_AT_IG")


@pytest.mark.parametrize("kw,note", [
    (dict(positions=[POSITION]), "Already filled"),
    (dict(orders={"dealId": "DIAAAA1"}), "A pending order held at IG"),
], ids=["filled", "pending"])
def test_the_placed_email_after_a_timeout_says_whether_it_has_filled(monkeypatch, mails, kw, note):
    """The bridge's whole path: an adopted order also gets the "Working order placed" email."""
    _bridge_gates(monkeypatch)
    _ig(monkeypatch, TIMEOUT, **kw)
    _ig_price(monkeypatch, 7471.0)
    monkeypatch.setattr(ig_shim, "calculate_position_size", lambda e, d, r, **k: (1.0, d))
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: None)
    monkeypatch.setattr(notify, "working_order_placed", lambda *a, **k: None)
    placed = []
    monkeypatch.setattr(trade_email, "send_trade_email",
                        lambda t, d, sig, result, **k: placed.append(trade_email._investment_case(
                            t, d, k["size"], k["session_name"], sig, result, event=k["event"],
                            deal_ref=k["deal_ref"])))
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0, watch=False)
    (text, html), = placed
    for body in (text, html):
        assert note in body
        assert ("A pending order held at IG" in body) is (note != "Already filled")


# --- a WATCHING row at promotion -------------------------------------------------------------------------------------
def _promote(monkeypatch, epic_row):
    monkeypatch.setattr(ig_shim, "_epic_row", epic_row)
    monkeypatch.setattr(ig_shim, "_order_gate", lambda *a, **k: None)     # the market gate has its own tests
    monkeypatch.setattr("account_scope.bindings", lambda: {})
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: None)
    row = ("WATCH-SGO.PA-1", "WATCH-SGO.PA-1", "u1", "SGO.PA", SGO_IG["epic"], "BUY", 0.5, 7518.0, 7277.0, 9771.0,
           "STOP", "WEB_BRIDGE", "s", None, "BULLISH", False)
    assert ig_shim._promote_watching_order(row) is False


@pytest.mark.parametrize("epic_row,cls", [
    (lambda t: ([], "order hold: wrong company"), "ORDER_HOLD"),
    (lambda t: ([], "order hold: 2026-12-14: identity check: name"), "WRONG_INSTRUMENT"),
    (_boom, "HOLD_UNREAD"),
], ids=["held", "identity-hold", "hold-unread"])
def test_a_watching_email_never_offers_the_epic_it_could_not_clear(monkeypatch, mails, epic_row, cls):
    _promote(monkeypatch, epic_row)
    text, reason, _ = _one(mails, cls)
    assert SGO_IG["epic"] not in text and "IG epic none confirmed for this ticker" in text
    assert "to place it yourself" not in text and "Unclassified" not in text


# --- rebase onto main (2026-12-22) -----------------------------------------------------------------------------------
def test_the_not_placed_advice_says_to_check_ig_before_placing_by_hand():
    """ux-sme on P-110; owner 2026-11-14: never send an order again without checking it is not already there."""
    cls, advice = notify._classify_missed_trade("[working order] NOT PLACED -- the request failed (x) and IG holds no "
                                                "such order or position; safe to retry")
    assert cls == "ORDER_NOT_PLACED"
    place = advice.index("place it yourself only if it is not there")
    assert 0 <= advice.index("check IG working orders and positions for this instrument first") < place
    assert "place it yourself." not in advice


def test_each_missed_trade_class_has_one_entry():
    """P-110 and P-151 each added a NO_EPIC entry: the email took the first, the digest the last."""
    names = [c for c, _, _ in notify._MISSED_TRADE_CLASSES]
    assert sorted(names) == sorted(set(names))


def test_a_no_market_refusal_names_no_instrument_in_a_public_actions_log(monkeypatch, caplog):
    """P-78 on main; P-110 moved the line into _no_market."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    ig_shim._no_market("SGO.PA", ["SGO.PA", "SGO"])
    assert "No IG market found" in caplog.text and "SGO" not in caplog.text
    assert "'SGO.PA', 'SGO'" in ig_shim.epic_missing_why("SGO.PA")      # the alert still names what was asked


# --- review of the rebased tree (2026-12-22): the unsent-email alert and the no-epic refusals ------------------------
def _unsent(monkeypatch, reason, cause="failed: Resend API 503", order=None):
    got = []
    monkeypatch.setattr("db_pool.get_db", _boom)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr(trade_email, "send_simple_email", lambda *a, **k: False)
    monkeypatch.setattr(trade_email, "last_send_cause", lambda: cause)
    monkeypatch.setattr(notify, "_email_alert", lambda subject, text, **k: got.append((subject, text, k)))
    notify._EMAILED_NO_DB.clear()
    notify.alert_missed_trade("SGO.PA", "BUY", reason, "", recipients=["holder@example.invalid"], email=True,
                              order=order or {"ticker": "SGO.PA", "entry": 75.18, "stop": 72.77})
    (alert,) = got
    return alert


def test_the_unsent_email_alert_carries_the_order_to_the_account_holder(monkeypatch):
    subject, text, kw = _unsent(monkeypatch, "TST: order hold: by hand")
    assert "SGO.PA BUY: NOT sent (ORDER_HOLD)" in subject and kw["recipients"] == ["holder@example.invalid"]
    assert "Entry (order level): 75.18" in text and "Stop level: 72.77" in text and "order hold: by hand" in text
    assert "this ticker is on hold -- read the reason" in text and "email_log" not in text


def test_a_timed_out_order_email_is_not_said_to_be_unsent(monkeypatch):
    subject, text, _ = _unsent(monkeypatch, "x", cause="failed-ambiguous: Resend request timed out")
    assert "may not have been sent" in subject and "may not have been sent" in text
    assert "could not be sent" not in text and "NOT sent" not in subject


@pytest.mark.parametrize("state,says", [("LIVE AT IG (deal D1) -- x", "Do NOT place it again. Open IG"),
                                        ("UNKNOWN -- the request failed (x)", "Do not place it from this message")])
def test_the_unsent_email_alert_wording_depends_on_the_class(monkeypatch, state, says):
    _, text, _ = _unsent(monkeypatch, f"[working order] {state}")
    assert says in text and "if the order is not there" not in text


def test_the_unsent_email_alert_still_goes_when_the_order_cannot_be_laid_out(monkeypatch):
    monkeypatch.setattr(notify, "format_order_details", lambda *a: 1 / 0)
    _, text, _ = _unsent(monkeypatch, "x")
    assert "could not be laid out (ZeroDivisionError" in text and "'entry': 75.18" in text
    assert "Check IG working orders and positions before using these values" in text


def test_a_no_epic_refusal_of_a_working_order_says_to_check_ig_not_our_tables(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda t, d, reason, *a, **k: got.append(reason))
    ig_shim._no_epic("SGO.PA", "no market")
    ig_shim._refuse_working_order_no_epic("SGO.PA", "BUY", "place")
    assert "Check IG working orders and positions for this instrument first" in got[0]
    assert "epic_lookup" not in got[0] and "EPIC_MAP" not in got[0]


@pytest.mark.parametrize("reason,cls", [("no IG epic was found", "NO_EPIC"), ("identity check: x", "WRONG_INSTRUMENT")])
def test_advice_offering_the_trade_says_to_check_ig_first_by_itself(reason, cls):
    """The advice also reaches the digest and the missed_trade_log rows, with no order-details heading to carry it."""
    got, advice = notify._classify_missed_trade(reason)
    assert got == cls
    assert advice.index("Check IG working orders and positions for this instrument first") < advice.index("place it by hand")
