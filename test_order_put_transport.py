"""The three IG order PUTs (amend a working order, move a stop, attach a trailing stop) went through IGSession.put on
2026-12-05 (P-24 safeguard 1) instead of a raw requests.put. Test specialist 2026-12-05: nothing pinned what they send,
so a regression in the URL, the IG API version, the body, the login-first order or the HTTPError handling would pass the
suite. These pin it, in an allowed process (HVF_LIVE=1), and pin that HVF_LIVE=read sends none of them."""
import datetime

import pytest
import requests

import db_pool
import ig_shim

_REAL = db_pool.live_access          # bound before conftest opens the gate for a test (test_live_access.py does the same)


class _Resp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload = status, payload or {}
        self.headers = headers or {"X-SECURITY-TOKEN": "t", "CST": "c"}
        self.text = "IG says no" if status >= 400 else ""

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error", response=self)

    def json(self):
        return self._payload


@pytest.fixture
def ig(monkeypatch):
    """An allowed process (HVF_LIVE=1) with a fresh session; every IG verb recorded in order, nothing sent."""
    monkeypatch.setattr(db_pool, "live_access", _REAL)
    for name in ("GITHUB_ACTIONS", "HVF_WEB_TIER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HVF_LIVE", "1")
    monkeypatch.setattr(ig_shim, "_read_block", lambda acct: None)
    sent = {"calls": [], "put_status": 200}

    def post(url, headers=None, json=None, **k):
        sent["calls"].append(("POST", url, headers.get("Version"), json))
        return _Resp()

    def put(url, headers=None, json=None, timeout=None, **k):
        sent["calls"].append(("PUT", url, headers.get("Version"), json, headers.get("X-SECURITY-TOKEN"), timeout))
        return _Resp(sent["put_status"], {"dealReference": "REF1"})

    monkeypatch.setattr(ig_shim.requests, "post", post)
    monkeypatch.setattr(ig_shim.requests, "put", put)
    monkeypatch.setattr(ig_shim, "session",
                        ig_shim.IGSession(api_key="k", username="u", password="p", account_id="TEST"))
    return sent


def _put(sent):
    puts = [c for c in sent["calls"] if c[0] == "PUT"]
    assert len(puts) == 1, sent["calls"]
    return puts[0]


def test_update_stop_logs_in_first_then_puts_v2_with_the_level(ig):
    assert ig_shim.update_stop("DIAAAA1", 99.5) is True
    assert [c[0] for c in ig["calls"]] == ["POST", "PUT"]                  # login before the amend
    assert ig["calls"][0][1] == f"{ig_shim.IG_BASE_URL}/session"
    _, url, version, body, token, timeout = _put(ig)
    assert url == f"{ig_shim.IG_BASE_URL}/positions/otc/DIAAAA1" and version == "2" and token == "t" and timeout == 15
    assert body == {"stopLevel": 99.5, "limitLevel": None, "trailingStop": False}


def test_attach_trailing_stop_puts_v2_with_the_distance(ig):
    assert ig_shim.attach_trailing_stop("DIAAAA1", 12.345, 0.5) is True
    _, url, version, body, token, _t = _put(ig)
    assert url == f"{ig_shim.IG_BASE_URL}/positions/otc/DIAAAA1" and version == "2" and token == "t"
    assert body == {"trailingStop": True, "trailingStopDistance": "12.35", "trailingStopIncrement": "0.5",
                    "stopLevel": None, "limitLevel": None, "guaranteedStop": False}


@pytest.mark.parametrize("call", [lambda: ig_shim.update_stop("DIAAAA1", 99.5),
                                  lambda: ig_shim.attach_trailing_stop("DIAAAA1", 10.0)])
def test_an_ig_refusal_returns_false_and_logs_igs_status_and_text(ig, caplog, call):
    ig["put_status"] = 400
    assert call() is False
    assert "400" in caplog.text and "IG says no" in caplog.text


def test_update_working_order_puts_v2_and_confirms(ig, monkeypatch):
    monkeypatch.setattr(ig_shim, "get_epic", lambda t, store=True: "UA.D.SHOP.DAILY.IP")
    monkeypatch.setattr(ig_shim, "get_snapshot", lambda epic: {"bid": 104.0, "offer": 105.0, "decimalPlacesFactor": 2})
    monkeypatch.setattr(ig_shim, "detect_ig_scale", lambda current, level: 1.0)
    monkeypatch.setattr(ig_shim.time, "sleep", lambda s: None)
    monkeypatch.setattr(ig_shim.IGSession, "get",
                        lambda self, path, version="1", params=None: {"dealStatus": "ACCEPTED", "dealId": "DIAAAA2"})

    class _Db:
        def run(self, sql, **kw):
            return []

        def close(self):
            pass
    monkeypatch.setattr(ig_shim, "get_db", lambda: _Db())
    import notify
    monkeypatch.setattr(notify, "working_order_updated", lambda *a, **k: None)
    existing = {"deal_id": "DIAAAA1", "direction": "BUY", "entry_level": 100.0, "stop_level": 90.0,
                "limit_level": 120.0, "otype": "STOP", "good_till": datetime.datetime(2026, 12, 31, 21, 0)}
    out = ig_shim.update_working_order("DIAAAA1", "SHOP", "BUY", 110.0, 99.0, 130.0, existing, "s", "u")
    assert out and out["deal_id"] == "DIAAAA2" and out["updated"] is True
    _, url, version, body, token, _t = _put(ig)
    assert url == f"{ig_shim.IG_BASE_URL}/workingorders/otc/DIAAAA1" and version == "2" and token == "t"
    assert body == {"level": "110.0", "type": "STOP", "timeInForce": "GOOD_TILL_DATE", "guaranteedStop": False,
                    "stopLevel": "99.0", "limitLevel": "130.0", "goodTillDate": "2026/12/31 21:00:00"}


def test_update_working_order_ig_refusal_returns_none_and_logs_it(ig, monkeypatch, caplog):
    ig["put_status"] = 400
    monkeypatch.setattr(ig_shim, "get_epic", lambda t, store=True: "UA.D.SHOP.DAILY.IP")
    monkeypatch.setattr(ig_shim, "get_snapshot", lambda epic: {"bid": 104.0, "offer": 105.0})
    existing = {"deal_id": "DIAAAA1", "entry_level": 100.0, "stop_level": 90.0, "limit_level": 120.0, "good_till": None}
    assert ig_shim.update_working_order("DIAAAA1", "SHOP", "BUY", 110.0, 99.0, 130.0, existing, "s", "u") is None
    assert "IG API error amending working order DIAAAA1: 400" in caplog.text and "IG says no" in caplog.text


@pytest.mark.parametrize("call", [lambda: ig_shim.update_stop("DIAAAA1", 99.5),
                                  lambda: ig_shim.attach_trailing_stop("DIAAAA1", 10.0)])
def test_read_mode_sends_no_stop_amend(ig, monkeypatch, call):
    monkeypatch.setenv("HVF_LIVE", "read")
    with pytest.raises(db_pool.LiveAccessRefused, match="IG order write refused: HVF_LIVE=read"):
        call()
    assert ig["calls"] == []            # refused before the login, so not even /session was sent
