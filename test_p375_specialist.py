"""P-375, test specialist: refusals from real failing queries, the manual order, the public log, and no vacuous passes."""
import pytest

import ig_shim
from test_order_emails_truthful import SGO_SIG, _bridge_gates, mails  # noqa: F401  (mails is a fixture)
from test_p368_identities_specialist import P1, Db, place  # noqa: F401  (place is a fixture)

pytestmark = pytest.mark.usefixtures("empty_database")
READS = [("positions", "our record of open positions"), ("working_orders", "our record of pending orders")]


def _without(table):
    db = Db()
    db.c.execute(f"drop table {table}")
    return db


@pytest.mark.parametrize("table, named", READS)
def test_a_query_the_database_itself_rejects_refuses(place, table, named):  # noqa: F811
    assert place(_without(table), recipients=["h@example.invalid"]) is False
    assert f"{named} could not be read (OperationalError)" in ig_shim.order_skip_reason("ARM")
    assert len(place.mail) == 1


@pytest.mark.parametrize("table, named", READS)
def test_a_manual_order_is_refused_with_the_reason_and_no_email(place, monkeypatch, table, named):  # noqa: F811
    place(_without(table))
    ig_shim.order_skip_reason("ARM")
    place.mail.clear()
    assert ig_shim.place_working_order(P1, "ARM", "SELL", 1.0, 266.1, 280.5, 200.2, "WEB_MANUAL", "s", watch=False,
                                       recipients=["h@example.invalid"]) is None
    assert named in ig_shim.order_skip_reason("ARM")
    (args, kw), = place.mail
    assert kw["email"] is False and args[1] == "SELL" and kw["order"]["direction"] == "SELL"


@pytest.mark.parametrize("table, named", READS)
def test_the_public_log_names_the_cause_but_not_the_ticker(place, monkeypatch, caplog, table, named):  # noqa: F811
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    db = Db()
    real = db.run
    db.run = lambda sql, **k: (_ for _ in ()).throw(OSError("no answer for ARM")) if f"from   {table}" in sql or \
        f"from {table}" in sql else real(sql, **k)
    assert place(db) is False
    lines = [r.getMessage() for r in caplog.records if "order refused" in r.getMessage()]
    assert len(lines) == 1 and f"{named} could not be read (OSError)" in lines[0] and "ARM" not in lines[0]


def test_a_position_without_a_deal_id_still_stops_the_order(place):  # noqa: F811
    assert place(Db(positions=[(None, "ARM", P1)])) is False
    assert place.mail == []


def test_the_direction_flip_never_deletes_the_old_order_when_the_reads_failed(place, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ig_shim, "delete_working_order", lambda *a, **k: pytest.fail("deleted an order blind"))
    assert place(_without("positions")) is False


@pytest.mark.parametrize("status", ["PENDING", "WATCHING"])
def test_a_pending_or_watching_row_at_the_same_levels_stops_the_order(place, status):  # noqa: F811
    assert place(Db(pending=[("D", "ARM", P1, status)])) is False


class _Pooled(Db):
    """Counts connections handed out and given back: the session pool holds 15 clients."""
    def __init__(self, table=None, **k):
        super().__init__(**k)
        self.out = self.back = 0
        if table:
            self.c.execute(f"drop table {table}")

    def close(self):
        self.back += 1


@pytest.mark.parametrize("table", [None, "positions", "working_orders"])
def test_every_connection_taken_is_given_back(monkeypatch, place, table):  # noqa: F811
    db = _Pooled(table)
    place(db)                     # points everything else (IG, alerts) at the stand-ins

    def take(*a, **k):
        db.out += 1
        return db
    db.out = db.back = 0
    monkeypatch.setattr("db_pool.get_db", take)
    monkeypatch.setattr(ig_shim, "get_db", take)
    ig_shim.place_working_order(P1, "ARM", "BUY", 1.0, 280.5, 266.1, 360.2, "WEB_BRIDGE", "s", proximity_pct=5.0,
                                good_till_days=28)
    assert db.out >= 2 and db.out == db.back


# The profile as run_session.get_user_profile returns it: it has no "email" key, so the address comes from the user store.
BRIDGE_PROFILE = {"user_id": P1, "name": "Owner", "risk_per_trade": 0.02, "daily_loss_limit": 3.0, "max_open_pos": 5,
                  "paper_trade": False}


@pytest.mark.parametrize("trig_date, said", [(None, "is a READY setup (not a Scanner Report trigger)"),
                                             ("2026-12-28", "triggered on 2026-12-28 (a Scanner Report trigger)")])
@pytest.mark.parametrize("table, named", READS)
def test_the_bridges_own_profile_mails_the_holder_with_the_order(monkeypatch, mails, table, named, trig_date, said):  # noqa: F811
    from hvf_web import web_users
    _bridge_gates(monkeypatch)
    monkeypatch.setattr(web_users, "_ensure_seeded", lambda: {"Alex": {"email": "alex-holder@example.invalid", "pwd_hash": "x"}})
    monkeypatch.setattr(ig_shim, "size_working_order", lambda t, d, e, s, tg, *a, **k: {
        "size": 1.5, "epic": "EC.D.SGO.DAILY.IP", "entry": e, "stop": s, "target": tg, "min_size": 0.1, "reason": ""})
    monkeypatch.setattr(ig_shim, "sizing_sanity_check", lambda *a, **k: None)
    monkeypatch.setattr("account_scope.identities_for_order", lambda uid: [uid])
    monkeypatch.setattr(ig_shim, "get_db", lambda: _without(table))
    monkeypatch.setattr(ig_shim, "get_epic", lambda t: pytest.fail("went on towards IG"))
    sig = dict(SGO_SIG, **({"trig_date": trig_date, "hvf_signal": "TRIGGERED"} if trig_date else {}))
    assert ig_shim.place_hvf_order_from_sig(sig, dict(BRIDGE_PROFILE), "WEB_BRIDGE", 1.0) is None
    (subject, text, to), = mails
    assert to == ["alex-holder@example.invalid"] and "Order NOT placed: SGO.PA BUY" in subject
    assert said in text and f"{named} could not be read (OperationalError)" in text
    for line in ("IG epic EC.D.SGO.DAILY.IP", "Direction: BUY", "Order type: STOP/LIMIT", "Size: 1.5",
                 "Entry (order level): 75.18", "Stop level: 72.774158", "Take-profit (limit): 97.709999", "Good till: 20"):
        assert line in text, line
