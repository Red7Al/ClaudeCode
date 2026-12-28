"""P-370: two account holders, the same ticker, direction, day and reason class, through the real bridge and WATCHING
paths. The claim was on missed_trade_log, one row per setup whoever the holder, so the second holder got no email."""
import pytest

import ig_shim
import notify
import run_schema
import trade_email
from test_order_emails_truthful import PROFILE, SGO_SIG, _bridge_gates

pytestmark = pytest.mark.usefixtures("empty_database")
A, B = "a@example.invalid", "b@example.invalid"
IDS = {A: "ua", B: "ub"}
NO_EPIC = "IG's market search returned no market for any search term tried"


class Db:
    """missed_trade_log keyed as its unique constraint is, missed_trade_email as its primary key is."""
    def __init__(self):
        self.log, self.email, self.claims, self.broken = {}, {}, 0, False

    def __call__(self):
        return self

    def close(self):
        pass

    def run(self, sql, **k):
        sql = " ".join(sql.split())
        if sql.startswith("insert into missed_trade_log"):
            key = (k["t"], k["d"], k["c"])
            self.log[key] = self.log.get(key, 0) + 1
            return [[self.log[key]]]
        if "missed_trade_email" not in sql:
            assert "missed_trade" not in sql, sql
            return []
        if self.broken:
            raise RuntimeError({"C": "42P01", "M": 'relation "missed_trade_email" does not exist'})
        key = (k["t"], k["d"], k["c"], k["u"])
        row = self.email.setdefault(key, {"claim": None, "sent": False})
        if sql.startswith("insert into missed_trade_email"):
            if row["sent"] or row["claim"] is not None:
                return []
            self.claims += 1
            row["claim"] = self.claims
            return [[self.claims]]
        assert row["claim"] == k["ts"], (sql, k)
        if "set sent_at = now()" in sql:
            row["sent"] = True
        else:
            assert "set claimed_at = null" in sql, sql
            row["claim"] = None
        return []


@pytest.fixture
def w(monkeypatch):
    st = {"db": Db(), "mail": [], "ok": True, "mp": monkeypatch}
    cfg = {}

    def send(subject, text, html=None, recipients=None, kind="", **k):
        if kind == "order_not_placed" and not st["ok"]:
            return False
        st["mail"].append((kind, (recipients or ["GLOBAL"])[0]))
        return True

    monkeypatch.setattr("db_pool.get_db", st["db"])
    monkeypatch.setattr(trade_email, "send_simple_email", send)
    monkeypatch.setattr(trade_email, "last_send_cause", lambda: "failed: Resend API 503")
    monkeypatch.setattr(trade_email, "record_email", lambda *a, **k: "ref")
    monkeypatch.setattr(notify, "_send", lambda *a, **k: None)
    monkeypatch.setattr(notify, "_EMAILED_NO_DB", set())
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    _bridge_gates(monkeypatch)
    monkeypatch.setattr("config_store.get_value", lambda k, d="": cfg.get(k, d))
    monkeypatch.setattr("config_store.set_value", lambda k, v, updated_by="": cfg.__setitem__(k, v) or True)
    monkeypatch.setattr(ig_shim, "_order_gate", lambda *a, **k: None)
    monkeypatch.setattr("account_scope.bindings", lambda: {})
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: [p.get("email") or {"ua": A, "ub": B}[p["user_id"]]])
    return st


def _held(ticker):
    return ([], "order hold: wrong company")


def bridge(w, who, held=False):
    if held:
        w["mp"].setattr(ig_shim, "_epic_row", _held)
    else:
        w["mp"].setattr(ig_shim, "get_epic", lambda t: ig_shim._no_epic(t, NO_EPIC))
    prof = dict(PROFILE, user_id=IDS[who], email=who)
    assert ig_shim.place_hvf_order_from_sig(dict(SGO_SIG), prof, "WEB_BRIDGE", 1.0) is None


def watching(w, who):
    w["mp"].setattr(ig_shim, "_epic_row", _held)
    row = ("W1", "W1", IDS[who], "SGO.PA", "EC.D.SGO.DAILY.IP", "BUY", 0.5, 7518.0, 7277.0, 9771.0,
           "STOP", "WEB_BRIDGE", "s", None, "BULLISH", False)
    assert ig_shim._promote_watching_order(row) is False


def holders(w):
    return [who for kind, who in w["mail"] if kind == "order_not_placed"]


@pytest.mark.parametrize("run", [
    pytest.param(lambda w, who: bridge(w, who), id="bridge-no-epic"),
    pytest.param(lambda w, who: bridge(w, who, held=True), id="bridge-held"),
    pytest.param(watching, id="watching-held"),
])
def test_each_holder_gets_the_order_email_once(w, run):
    for who in (A, B, A, B):
        run(w, who)
    assert holders(w) == [A, B]
    assert sorted(k[3] for k in w["db"].email) == ["ua", "ub"] and all(r["sent"] for r in w["db"].email.values())
    assert len(w["db"].log) == 1                                    # missed_trade_log: still one row per setup


def test_a_watching_refusal_for_one_holder_does_not_stop_the_other_on_the_bridge(w):
    watching(w, A)
    bridge(w, B, held=True)
    assert holders(w) == [A, B]


def test_a_failed_send_releases_only_that_holders_claim(w):
    bridge(w, A)
    w["ok"] = False
    bridge(w, B)
    w["ok"] = True
    bridge(w, A)
    bridge(w, B)
    assert holders(w) == [A, B]


def test_a_claim_that_cannot_be_made_still_sends_once_per_holder_and_logs_why(w, caplog):
    w["db"].broken = True
    for who in (A, B, A, B):
        bridge(w, who)
    assert holders(w) == [A, B]
    assert "claim failed" in caplog.text and "missed_trade_email" in caplog.text


def test_the_migration_keys_the_claim_by_holder_and_turns_row_level_security_on():
    m = dict(run_schema.MIGRATIONS)
    sql = " ".join(m["create missed_trade_email"].split())
    assert "primary key (trade_date, ticker, direction, reason_class, user_id)" in sql
    assert "user_id text not null" in sql and "claimed_at timestamptz," in sql and "sent_at timestamptz," in sql
    assert m["missed_trade_email: row level security"] == "ALTER TABLE missed_trade_email ENABLE ROW LEVEL SECURITY"
