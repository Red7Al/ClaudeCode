"""P-118 / G2 test-specialist additions (2026-12-15). What the author's tests leave open:
  * the Order Bridge end to end with the REAL config read and a real failing step (db_pool.get_db raises):
    nothing reaches IG, no get_epic, every refusal is a MARKET_GATE alert carrying the order;
  * a ticker in no market through place_hvf_order_from_sig (the bridge entry point), and an empty 'index';
  * the occurrences>1 change in alert_missed_trade does not repeat any other class (capped or not);
  * where the refusal email goes when the account holder's email cannot be read (the database is down too).
Real failing step everywhere: db_pool.get_db raises ConnectionError. Stubs: network edges and post-gate steps only."""
import logging

import pytest

import config_store
import ig_shim
import notify

POOL_FULL = "simulated: Supabase session pool full (15 clients)"


def _db_down(monkeypatch):
    def _refused(*a, **k):
        raise ConnectionError(POOL_FULL)
    monkeypatch.setattr("db_pool.get_db", _refused)


def _nothing_after_the_gate(monkeypatch):
    for name in ("get_epic", "check_circuit_breakers", "place_working_order", "size_working_order", "_get_session"):
        if hasattr(ig_shim, name):
            monkeypatch.setattr(ig_shim, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} reached past the gate"))


# ---- Order Bridge, real config read, real DB failure -----------------------------------------------------------------

def test_bridge_with_the_database_down_places_nothing_and_alerts_each_order(monkeypatch, caplog):
    import test_bridge_disabled_market as tb
    from hvf_web import order_bridge
    real_get_value = config_store.get_value
    placed, _ = tb._wire(monkeypatch, [tb.READY_ZC, tb.ICG_READY], [], tb.OLD_DENY)
    monkeypatch.setattr(config_store, "get_value", real_get_value)          # the REAL read, through db_pool.get_db
    monkeypatch.setattr(config_store, "_ensure", lambda d: None)
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.invalid"])

    class _Db:
        """app_config answers every key but the deny-list, whose query fails as a dropped connection would."""
        def run(self, sql, **k):
            if k.get("k") == "markets_disabled":
                raise ConnectionError(POOL_FULL)
            return [["10"]] if k.get("k") == "bridge_min_quality" else []
        def close(self): pass
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: _Db())
    monkeypatch.setattr(ig_shim, "get_epic", lambda *a, **k: pytest.fail("get_epic reached past the gate"))
    alerts = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: alerts.append((a, k)))
    caplog.set_level(logging.INFO)
    order_bridge.run_bridge()
    assert placed == [], "an order reached the IG placement call with the deny-list unreadable"
    assert sorted(a[0] for a, _ in alerts) == ["ICG.L", "ZC=F"]
    for a, k in alerts:
        assert a[2].startswith(config_store.GATE_FAIL_CLOSED) and "ConnectionError" in a[2] and POOL_FULL in a[2]
        assert k["capped"] is True and k["email"] is True and k["order"]["ticker"] == a[0]


def test_bridge_control_same_wiring_database_up_places_the_ftse_order(monkeypatch):
    """Anti-vacuity for the test above: the same wiring with a readable deny-list places ICG.L."""
    import test_bridge_disabled_market as tb
    from hvf_web import order_bridge
    placed, _ = tb._wire(monkeypatch, [tb.READY_ZC, tb.ICG_READY], [], tb.OLD_DENY)
    order_bridge.run_bridge()
    assert "ICG.L" in placed


# ---- place_hvf_order_from_sig: unknown market, empty index ----------------------------------------------------------

SIG = {"direction": "BUY", "hvf_type": "BULLISH", "hvf_signal": "READY", "hvf_h3_level": 10.0,
       "hvf_stop_level": 9.0, "hvf_target": 14.0, "hvf_quality": 60, "location": "US"}


def test_a_signal_for_a_ticker_in_no_market_is_refused_and_mailed(monkeypatch, caplog):
    monkeypatch.setattr(config_store, "get_value", lambda key, default="", **k: default)
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: ["holder@example.invalid"])
    _nothing_after_the_gate(monkeypatch)
    alerts = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: alerts.append((a, k)))
    caplog.set_level(logging.INFO)
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, ticker="NOSUCH.XX"), {"name": "Owner"}, "WEB_BRIDGE") is None
    (a, k), = alerts
    assert a[2] == "market gate failed closed: market of NOSUCH.XX unknown (not in run_hvf_report.UNIVERSE)"
    assert k["recipients"] == ["holder@example.invalid"] and k["order"]["entry"] == 10.0
    assert notify._classify_missed_trade(a[2])[0] == "MARKET_GATE"


@pytest.mark.parametrize("index", ["", None])
def test_an_empty_index_falls_back_to_the_ticker_market(monkeypatch, caplog, index):
    monkeypatch.setattr(config_store, "get_value",
                        lambda key, default="", **k: "Commodities" if key == "markets_disabled" else default)
    _nothing_after_the_gate(monkeypatch)
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: [])
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: pytest.fail("ordinary refusal mailed"))
    caplog.set_level(logging.INFO)
    assert ig_shim.place_hvf_order_from_sig(dict(SIG, ticker="ZC=F", index=index), {"name": "Owner"},
                                            "WEB_BRIDGE") is None
    assert any("market Commodities is disabled" in r.getMessage() for r in caplog.records)


# ---- alert_missed_trade: occurrences > 1 does not repeat other classes ----------------------------------------------

class _Occ:
    def __init__(self, n): self.n = n
    def run(self, *a, **k): return [[self.n]]
    def close(self): pass


@pytest.mark.parametrize("reason,email,capped", [
    ("over the risk cap", False, False),                          # RISK_CAP, the original once-a-day email
    ("over the risk cap", True, False),
    ("size <= 0 at IG minimum", True, False),                     # the P-04 post-limit email
    ("market gate failed closed: x", False, True),                # capped but not emailed: no repeat either
    ("some other failure", False, False),
], ids=["riskcap", "riskcap-email", "p04-email", "capped-no-email", "plain"])
def test_a_repeat_occurrence_sends_and_posts_nothing_unless_capped_and_emailed(monkeypatch, reason, email, capped):
    sent, mailed, posted = [], [], []
    monkeypatch.setattr("trade_email.send_simple_email", lambda *a, **k: sent.append(a) or True)
    monkeypatch.setattr(notify, "_email_alert", lambda *a, **k: mailed.append(a) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: posted.append(a))
    monkeypatch.setattr("db_pool.get_db", lambda: _Occ(2))
    notify.alert_missed_trade("AAPL", "BUY", reason, "s", email=email, capped=capped)
    assert (sent, mailed, posted) == ([], [], [])


def test_a_capped_emailed_repeat_reaches_only_the_deduping_email_alert(monkeypatch):
    sent, mailed, posted = [], [], []
    monkeypatch.setattr("trade_email.send_simple_email", lambda *a, **k: sent.append(a) or True)
    monkeypatch.setattr(notify, "_email_alert", lambda *a, **k: mailed.append(a) or True)
    monkeypatch.setattr(notify, "_send", lambda *a, **k: posted.append(a))
    monkeypatch.setattr("db_pool.get_db", lambda: _Occ(2))
    notify.alert_missed_trade("AAPL", "BUY", "market gate failed closed: x", "s", email=True, capped=True)
    assert sent == [] and len(mailed) == 1 and posted == []


# ---- G2: the release writes the list as read, never a re-read ------------------------------------------------------

def test_a_release_after_a_failed_re_read_keeps_the_days_earlier_claims(monkeypatch):
    """The release must write back `sent` as first read. If it re-read and that read failed (returned the default),
    it would wipe the day's count; here the second read returns '' to prove it is not used."""
    import json
    import trade_email
    store, reads = {}, []

    def get_value(k, d="", **kw):
        reads.append(k)
        return store.get(k, d) if len(reads) == 1 else d
    monkeypatch.setattr(config_store, "get_value", get_value)
    monkeypatch.setattr(config_store, "set_value", lambda k, v, updated_by="": store.__setitem__(k, v) or True)
    monkeypatch.setattr(trade_email, "email_allowed", lambda subject: True)
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **kw: False)
    monkeypatch.setattr(notify, "_ALERTED_NO_DB", set())
    monkeypatch.setenv("RESEND_API_KEY", "ci-placeholder")
    # seed one earlier claim for today's key, discovered by a first successful call
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **kw: True)
    notify._email_alert("earlier", "b")
    (key, val), = store.items()
    earlier = json.loads(val)["sent"]
    reads.clear()
    monkeypatch.setattr(trade_email, "send_simple_email", lambda **kw: False)
    assert notify._email_alert("fails", "b") is False
    assert json.loads(store[key])["sent"] == earlier and len(earlier) == 1


# ---- where the refusal email goes when the database is down too ----------------------------------------------------

def test_refusal_recipients_with_the_database_down_are_measured(monkeypatch):
    """MEASUREMENT, not a design assertion: the bridge's profile has no 'email' (run_session.get_user_profile), so
    _profile_recipients looks the login up; with the database down that lookup's result is recorded here."""
    _db_down(monkeypatch)
    monkeypatch.setattr("web_store.read_json_store_versioned", lambda *a, **k: (_ for _ in ()).throw(ConnectionError(POOL_FULL)),
                        raising=False)
    got = ig_shim._profile_recipients({"name": "Owner", "user_id": "x"})
    print("RECIPIENTS_WITH_DB_DOWN", got)
    assert got is None or isinstance(got, list)
