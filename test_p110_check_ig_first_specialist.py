"""Test-specialist 2026-12-22 (P-110 rebase): owner 2026-11-14, "on a retry - check it is not there first". Every email that
offers the order for placing by hand must say to check IG first, through the real code that writes each reason."""
import re

import pytest

import ig_shim
import notify
import trade_email
from test_order_emails_truthful import PROFILE, SGO_IG, SGO_SIG, _bridge_gates, _ig_price, mails  # noqa: F401
from test_p110_email_referents import (SGO_NAME, _boom, _bridge, _ig, _known_epic, _place, _refused, _row, _search,
                                       _sized_to_nothing)

pytestmark = pytest.mark.usefixtures("empty_database", "order_bindings")
CHECK = re.compile(r"check(ing)?\b[^.]*\b(working orders|IG does not already hold)", re.I)


def _says_check_first(text):
    offers = re.search(r"place it by hand|to place it yourself|placing it yourself|be placed by hand|find it on IG", text)
    assert offers, "this case no longer offers the order: move it out of the list"
    assert CHECK.search(text), text


def _wrong(mp):
    _search(mp, {}, SGO_NAME, [74.699997])
    _row(mp, ("UA.D.SGOUS.DAILY.IP", "Cie de St-Gobain", None))
    _bridge(mp)


def _step(mp):
    _known_epic(mp)
    mp.setattr(ig_shim, "get_snapshot", _boom)
    _bridge(mp)


def _zero(mp):
    _sized_to_nothing(mp, None)


def _refusal(mp):
    _ig(mp, _refused(400, "bad level"))
    _place()


def _reject(mp):
    _ig(mp, {"dealReference": "R1"}, confirm={"dealStatus": "REJECTED", "reason": "MARKET_CLOSED"})
    _place()


def _absent(mp):
    _ig(mp, TimeoutError("read timed out"))
    _place()


def _no_epic(mp):
    _search(mp, {}, SGO_NAME, [74.699997])
    _bridge(mp)


@pytest.mark.parametrize("make", [_no_epic, _absent, _wrong, _step, _zero, _refusal, _reject],
                         ids=lambda f: f.__name__[1:])
def test_an_email_offering_the_order_says_to_check_ig_first(monkeypatch, mails, make):
    make(monkeypatch)
    _says_check_first(mails[0][1])


def _failed_send_alert(monkeypatch, reason):
    got = []
    monkeypatch.setattr("db_pool.get_db", _boom)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr(trade_email, "send_simple_email", lambda *a, **k: False)
    monkeypatch.setattr(notify, "alert_system_error", lambda *a, **k: got.append(k["detail"]))
    notify._EMAILED_NO_DB.clear()
    notify.alert_missed_trade("SGO.PA", "BUY", reason, "", email=True, order={"ticker": "SGO.PA"})
    (detail,), = [got]
    return detail


def test_the_unsent_email_alert_says_to_check_ig_first(monkeypatch):
    """P-154's own alert, the only thing the reader gets when the order email could not be sent."""
    _says_check_first(_failed_send_alert(monkeypatch, "[working order] NOT PLACED -- the request failed (x)"))


@pytest.mark.parametrize("reason", [
    "[working order] LIVE AT IG (deal DIAAAA1) -- the request failed (x) and the order was found; recorded",
    "[working order] UNKNOWN -- the request failed (x) and IG could not be read (y); check IG before any retry"],
    ids=["live", "unknown"])
def test_the_unsent_email_alert_never_calls_a_live_or_unknown_order_not_placed(monkeypatch, reason):
    detail = _failed_send_alert(monkeypatch, reason)
    assert "an order was not placed" not in detail and "so the order can be placed by hand" not in detail, detail


def test_a_hold_that_could_not_be_read_while_sizing_warns_of_the_hold(monkeypatch, mails):
    """Register P-110, data-quality 2026-12-14: 'fix before push'. The real failing step is the epic_lookup read."""
    _search(monkeypatch, {}, SGO_NAME, [74.699997])
    monkeypatch.setattr(ig_shim, "_epic_row", _boom)
    _bridge(monkeypatch)
    text = mails[0][1]
    assert "to place it yourself on IG" not in text and re.search(r"\bon hold\b|order hold", text), text


def test_a_gate_refusal_never_says_triggered_or_passed_even_with_a_trigger_date():
    """The gate runs before the trading limits (P-118): the merge must keep its lead above the trigger lead."""
    _, text = notify._missed_order_email("SGO.PA", "BUY", "market gate failed closed: x", "MARKET_GATE", "y",
                                         {"ticker": "SGO.PA", "trig_date": "2026-12-08"})
    assert "Your trading limits were not checked" in text
    assert "triggered on" not in text and "passed your limits" not in text
