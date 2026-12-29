"""The ORDER path's get_epic (store=True, the default) after the evidence-job change (914be35..24d23c3) behaves exactly as at
ac32c2f, the build last deployed: same terms sent to IG, same answer, same cache write, same alerts. Test specialist
2026-12-01. Every case passes on ac32c2f's ig_shim.py and on 24d23c3's (proved by swapping the file); each live-path mutant
in mutants/get_epic_live_path.py fails at least one. IG, Yahoo and the database are replaced: nothing real is read.
The market row is test_epic_listing's Prudential PLC row (via test_ig_listing_evidence)."""
import pytest

import ig_shim
from test_ig_listing_evidence import PRU, _Db

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)

OTHER = {**PRU, "instrumentName": "Aviva PLC"}
US_LINE = {**PRU, "epic": "UA.D.PRUUS.DAILY.IP"}


@pytest.fixture(autouse=True)
def _not_the_website(monkeypatch):
    monkeypatch.delenv("HVF_WEB_TIER", raising=False)


def _wire(monkeypatch, answers, yahoo="Prudential plc", closes=(1180.0,), cached=None, removed=None):
    """answers: search term -> markets, or an exception to raise. Records the terms asked and every alert with its kwargs."""
    db, alerts, asked = _Db(cached), [], []

    def get(path, params=None, version=None):
        term = params["searchTerm"] if params else path
        asked.append(term)
        answer = answers.get(term, [])
        if isinstance(answer, Exception):
            raise answer
        return {"markets": answer}

    monkeypatch.setattr(ig_shim, "get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: yahoo)
    monkeypatch.setattr(ig_shim, "_last_close", lambda t: list(closes))
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: removed)
    monkeypatch.setattr(ig_shim, "EPIC_REMOVED_ENFORCE", True)
    monkeypatch.setattr(ig_shim, "hold_wrong_identity", lambda *a, **k: False)
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: alerts.append((a, k)))
    monkeypatch.setattr(ig_shim.session, "get", get)
    return db, alerts, asked


def _cache_writes(db):
    return [s for s in db.writes() if "epic_lookup" in s]


# (id, ticker, answers, wire kwargs, expected epic, expected terms asked, expected alert count, expected cache write)
CASES = [
    ("found_and_cached", "PRU.L", {"PRU": [PRU]}, {}, PRU["epic"], ["PRU"], 0, True),
    # the live search never strips an exchange suffix and never goes on to the name when the ticker search is empty
    ("suffix_kept_no_name_search", "SAP.DE", {}, {"yahoo": "SAP SE"}, None, ["SAP.DE"], 0, False),
    ("empty_ticker_search_stops", "PRU.L", {"prudential": [PRU]}, {}, None, ["PRU"], 0, False),
    # a failed name search reads as "no match" on the order path: refused, alerted, never raised
    ("name_search_error_is_no_match", "PRU.L", {"PRU": [OTHER], "prudential": ig_shim.requests.ConnectionError("reset")},
     {}, None, ["PRU", "prudential"], 1, False),
    ("name_mismatch_alerts", "PRU.L", {"PRU": [OTHER]}, {}, None, ["PRU", "prudential"], 1, False),
    ("found_by_name_cached", "PRU.L", {"PRU": [OTHER], "prudential": [PRU]}, {}, PRU["epic"], ["PRU", "prudential"], 0, True),
    ("every_result_another_market_alerts", "PRU.L", {"PRU": [US_LINE]}, {}, None, ["PRU"], 1, False),
    ("not_at_the_close_alerts", "PRU.L", {"PRU": [PRU]}, {"closes": (50.0,)}, None, ["PRU"], 1, False),
    ("removed_epic_alerts_no_search", "PRU.L", {"PRU": [PRU]}, {"removed": "removed as wrong"}, None, [], 1, False),
    ("wrong_cached_row_alerts_always", "PRU.L", {}, {"cached": ("KA.D.PRU.DAILY.IP", "4imprint Group PLC")}, None, [], 1,
     False),
]


@pytest.mark.parametrize("ticker,answers,kw,epic,terms,n_alerts,cached", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_order_path_get_epic_unchanged(monkeypatch, ticker, answers, kw, epic, terms, n_alerts, cached):
    db, alerts, asked = _wire(monkeypatch, answers, **kw)
    assert ig_shim.get_epic(ticker) == epic
    assert asked == terms
    assert len(alerts) == n_alerts, alerts
    assert bool(_cache_writes(db)) is cached
    if epic is None:
        assert ig_shim.epic_missing_why(ticker)           # the order path still says why there is no epic


def test_wrong_cached_row_alert_is_sent_regardless_of_live_orders(monkeypatch):
    _, alerts, _ = _wire(monkeypatch, {}, cached=("KA.D.PRU.DAILY.IP", "4imprint Group PLC"))
    ig_shim.get_epic("PRU.L")
    assert alerts and alerts[0][1].get("always") is True


def test_an_order_path_session_is_never_paced(monkeypatch):
    """min_interval defaults to 0: IGSession.get sleeps for no caller but the evidence job."""
    s = ig_shim.IGSession.__new__(ig_shim.IGSession)
    waits = []
    monkeypatch.setattr(ig_shim.IGSession, "ensure_authenticated", lambda self: None)
    monkeypatch.setattr(ig_shim.IGSession, "_headers", lambda self, v: {}, raising=False)
    monkeypatch.setattr(ig_shim, "_wait", lambda s: waits.append(s))
    resp = type("R", (), {"status_code": 200, "ok": True, "json": lambda self: {"markets": []},
                          "raise_for_status": lambda self: None, "headers": {}, "text": "{}"})()
    monkeypatch.setattr(ig_shim.requests, "get", lambda *a, **k: resp)
    for _ in range(3):
        try:
            s.get("/markets", params={"searchTerm": "PRU"})
        except Exception:
            pass                                          # only the pacing is under test
    assert getattr(s, "min_interval", 0) == 0 and waits == []
