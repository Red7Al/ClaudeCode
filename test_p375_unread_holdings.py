"""P-375: when our record of open positions or of pending orders cannot be read, no order goes to IG, the real cause is
named and the account holder is emailed the order (owner 2026-11-14: check it is not there first). Before: a warning, and
the order was placed. The failing step is the real query, refused by the database stand-in. No IG, no mail sent."""
import pytest

import ig_shim
import notify
from test_order_emails_truthful import PROFILE, SGO_SIG, _bridge_gates, mails  # noqa: F401  (mails is a fixture)
from test_p368_identities_specialist import P1, Db, place  # noqa: F401  (place is a fixture)

pytestmark = pytest.mark.usefixtures("empty_database")
READS = [("positions", "our record of open positions"), ("working_orders", "our record of pending orders")]


class DownDb(Db):
    """The P-368 database, with reads of one table refused; `after` reads of it succeed first."""
    def __init__(self, table, after=0, **k):
        super().__init__(**k)
        self.table, self.after, self.closed = table, after, 0

    def run(self, sql, **k):
        if f"from {self.table} " in " ".join(sql.split()):
            if self.after == 0:
                raise ConnectionError(f"pool full reading {self.table} for ARM")
            self.after -= 1
        return super().run(sql, **k)

    def close(self):
        self.closed += 1


@pytest.mark.parametrize("table, named", READS)
def test_a_failed_read_refuses_the_order_and_names_the_cause(place, caplog, table, named):  # noqa: F811
    db = DownDb(table)
    assert place(db, recipients=["holder@example.invalid"]) is False, "the order went on to IG"
    cause = f"{named} could not be read (ConnectionError)"
    why = ig_shim.order_skip_reason("ARM")
    assert cause in why and "nothing sent to IG" in why
    (args, kw), = place.mail
    assert cause in args[2] and args[3] == "limits rvol=1/2"
    assert kw["email"] is True and kw["recipients"] == ["holder@example.invalid"] and kw["user_id"] == P1
    order = kw["order"]
    assert (order["ticker"], order["direction"], order["size"], order["entry"], order["stop"], order["limit"]) == (
        "ARM", "BUY", 1.0, 280.5, 266.1, 360.2)
    assert order["good_till"] and order["otype"] and order["epic"].startswith("not looked up")
    assert any(r.levelname == "ERROR" and cause in r.getMessage() for r in caplog.records)
    assert db.closed, "the pooled connection was not given back"


@pytest.mark.parametrize("table", ["positions", "working_orders"])
def test_the_same_order_goes_on_to_ig_when_the_reads_answer(place, table):  # noqa: F811
    assert place(DownDb(table, after=99)) is True
    assert not any("cannot be checked" in a[2] for a, _ in place.mail)


def test_a_read_that_fails_on_the_accounts_second_identity_refuses(place):  # noqa: F811
    assert place(DownDb("positions", after=1)) is False
    assert "open positions could not be read" in ig_shim.order_skip_reason("ARM")


def test_an_open_position_still_stops_the_order_without_an_alert(place):  # noqa: F811
    assert place(Db(positions=[("P", "ARM", P1)])) is False
    assert place.mail == [] and ig_shim.order_skip_reason("ARM") is None


@pytest.mark.parametrize("table, named", READS)
def test_no_known_holder_tells_the_owner_without_the_order(place, table, named):  # noqa: F811
    from config import EMAIL_RECIPIENTS
    assert place(DownDb(table), recipients=None) is False
    (args, kw), = place.mail
    assert kw["recipients"] == list(EMAIL_RECIPIENTS) and kw["order"] is None and args[3] == ""


@pytest.mark.parametrize("table", ["positions", "working_orders"])
def test_a_failed_alert_still_refuses_and_says_so(place, monkeypatch, caplog, table):  # noqa: F811
    db = DownDb(table)
    place(db)                                                    # points ig_shim and db_pool at the stand-in
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: (_ for _ in ()).throw(OSError("smtp")))
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: pytest.fail("went on towards IG"))
    assert ig_shim.place_working_order(P1, "ARM", "BUY", 1.0, 280.5, 266.1, 360.2, "WEB_BRIDGE", "s") is None
    assert "refused-order alert FAILED (OSError)" in caplog.text


@pytest.mark.parametrize("read", [ig_shim._get_pending_working_order, lambda t, ids: ig_shim._open_position_deal(t, ids)])
def test_the_reads_raise_and_never_answer_none_for_a_failure(monkeypatch, read):
    monkeypatch.setattr(ig_shim, "get_db", lambda: (_ for _ in ()).throw(ConnectionError("pool full")))
    with pytest.raises(ConnectionError):
        read("ARM", [P1])


@pytest.mark.parametrize("table, named", READS)
def test_the_real_bridge_email_carries_the_order_and_says_to_check_ig_first(monkeypatch, mails, table, named):  # noqa: F811
    """The bridge's own call and notify's own text, with SGO.PA's real levels."""
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(ig_shim, "size_working_order", lambda t, d, e, s, tg, *a, **k: {
        "size": 1.5, "epic": "EC.D.SGO.DAILY.IP", "entry": e, "stop": s, "target": tg, "min_size": 0.1, "reason": ""})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: None)
    monkeypatch.setattr("account_scope.identities_for_order", lambda uid: [uid])
    monkeypatch.setattr(ig_shim, "get_db", lambda: DownDb(table))
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: pytest.fail("went on towards IG"))
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), PROFILE, "WEB_BRIDGE", 1.0) is None
    (subject, text, to), = mails
    assert to == ["holder@example.com"] and subject == "Order NOT placed: SGO.PA BUY (HOLDINGS_UNREAD)"
    assert f"{named} could not be read (ConnectionError)" in text and "Unclassified" not in text
    assert "ORDER DETAILS (place it ONLY after checking IG does not already hold it)" in text
    for line in ("IG epic EC.D.SGO.DAILY.IP", "Direction: BUY", "Order type: STOP/LIMIT", "Size: 1.5",
                 "Entry (order level): 75.18", "Stop level: 72.774158", "Take-profit (limit): 97.709999", "Good till: 20"):
        assert line in text, line
