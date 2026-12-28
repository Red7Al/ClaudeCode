"""Test specialist, P-396: the daily cap when a step around it really fails. The direction-flip tests run the REAL
delete_working_order against an IG that refuses; test_p396_daily_cap.py stubs the delete as always succeeding."""
import pytest
import requests

import ig_shim
from test_p396_daily_cap import (EARLIER, HOLDER, P1, TODAY, _market, _pending_sell, _promote, _refused_with,
                                  _working, w)  # noqa: F401

pytestmark = pytest.mark.usefixtures("empty_database")
REAL_DELETE = ig_shim.delete_working_order


def _http_error(*a, **k):
    r = requests.Response()
    r.status_code, r._content = 404, b'{"errorCode":"error.service.marketdata.position.details.null.error"}'
    raise requests.HTTPError("404", response=r)


def _rejected(*a, **k):
    return {"dealReference": "DELREF"}


def _real_delete(w, monkeypatch, answer):
    """The real delete; IG answers `answer`. A rejected delete is confirmed REJECTED, any new order ACCEPTED."""
    monkeypatch.setattr(ig_shim, "delete_working_order", REAL_DELETE)
    monkeypatch.setattr(w.ig, "delete", answer, raising=False)
    get = w.ig.get
    monkeypatch.setattr(w.ig, "get", lambda path, **k: {"dealStatus": "REJECTED", "reason": "UNKNOWN"}
                        if path == "/confirms/DELREF" else get(path, **k))


@pytest.mark.parametrize("answer", [_http_error, _rejected])
def test_a_flip_whose_delete_fails_does_not_go_over_the_cap(w, monkeypatch, answer):
    """The old order still stands (or has just filled), so it counts: a second order at cap 1 is one too many."""
    w.cap(1)
    _pending_sell(w)
    _real_delete(w, monkeypatch, answer)
    assert _working(w) is None
    assert w.ig.posts == [], "two orders on one instrument at a cap of 1"
    (subject, _text, to), = w.mail
    assert subject == "Order NOT placed: ARM BUY (TRADE_CAP)" and to == [HOLDER]


def test_a_flip_over_a_watching_row_is_still_placed(w, monkeypatch):
    """A WATCHING row was never sent to IG: it has nothing to delete there and is not a trade."""
    w.cap(1)
    w.db.add("working_orders", deal_id="WATCH-ARM-1", status="WATCHING", placed_at=TODAY)
    _real_delete(w, monkeypatch, _http_error)
    _working(w)
    assert len(w.ig.posts) == 1 and w.mail == []


def test_a_flip_whose_delete_works_is_asked_once_and_placed(w, monkeypatch):
    w.cap(1)
    _pending_sell(w)
    _real_delete(w, monkeypatch, lambda *a, **k: {})
    _working(w)
    assert len(w.ig.posts) == 1 and w.mail == []
    assert w.db.c.execute("select status from working_orders").fetchall() == [("CANCELLED",)]


def test_a_row_promoted_today_counts_today(w):
    """A WATCHING row queued on an earlier day and sent to IG today is an order sent today."""
    w.cap(1)
    w.db.add("working_orders", deal_id="WATCH-1", status="WATCHING", placed_at=EARLIER, direction="BUY")
    assert _promote(w) is True
    assert w.db.c.execute("select status, deal_id from working_orders").fetchall() == [("PENDING", "NEW")]
    assert _market(w) is None
    assert len(w.ig.posts) == 1, "a second order on the instrument at a cap of 1"


def test_a_login_whose_settings_record_is_broken_is_refused(w):
    w.users["Carl"] = "not a record"
    _refused_with(w, "working", "TRADE_CAP_UNREAD",
                  "no stored settings record for this account")


def test_no_stored_users_document_at_all_is_unread_not_unset(w):
    """The store answers, with no web_users row (payload None)."""
    w.users = None
    _refused_with(w, "working", "TRADE_CAP_UNREAD", "the stored user settings could not be read")


def test_the_count_query_parses_as_pg8000_sends_it(w):
    """pg8000 turns :names into $n itself: a colon inside a quoted 'p:' must not become a parameter."""
    from pg8000.native import to_statement
    seen = []
    run = w.db.run
    w.db.run = lambda sql, **k: seen.append((sql, k)) or run(sql, **k)
    ig_shim._trades_today("ARM", [P1])
    (sql, k), = seen
    out, vals = to_statement(sql)
    assert ":" not in out.replace("'p:'", "").replace("'t:'", "").replace("'w:'", "")
    assert set(vals(k)) >= {"ARM"} if not isinstance(k["ids"], list) else "ARM" in vals(k) and k["ids"] in vals(k)
    assert k["since"].utcoffset().total_seconds() == 0      # aware, so timestamptz is compared as UTC


def test_the_count_closes_its_connection_even_when_it_fails(w, monkeypatch):
    closed = []
    monkeypatch.setattr(w.db, "close", lambda: closed.append(1))
    w.db.broken = "count"
    with pytest.raises(ConnectionError):
        ig_shim._trades_today("ARM", [P1])
    assert closed == [1]


def test_a_deleted_order_does_not_count_when_our_row_could_not_be_updated(w, monkeypatch):
    """IG confirmed the delete; only our status write failed (it never raises)."""
    w.cap(1)
    _pending_sell(w)
    _real_delete(w, monkeypatch, lambda *a, **k: {})
    monkeypatch.setattr(ig_shim, "_set_working_order_status", lambda *a, **k: None)
    _working(w)
    assert len(w.ig.posts) == 1 and w.mail == []


@pytest.mark.parametrize("path", [_working, _promote, _market])
def test_trades_held_under_the_login_name_count_for_the_profile(w, path):
    w.db.trades(5, user="Carl")
    assert not path(w)
    assert w.ig.posts == []


def test_rows_with_no_deal_id_and_the_same_row_number_are_two_trades(w):
    w.db.add("positions", opened_at=TODAY)
    w.db.add("trade_log", opened_at=TODAY)
    w.db.add("working_orders", status="FILLED", placed_at=TODAY, filled_at=TODAY)
    assert ig_shim._trades_today("ARM", [P1]) == 3


def test_a_paper_flip_is_not_capped(w):
    w.db.trades(5)
    _pending_sell(w)
    assert _working(w, paper_trade=True)["deal_id"].startswith("PAPER-")
    assert w.deleted == ["OLDSELL"] and w.mail == []


@pytest.mark.parametrize("broken, heading", [
    (None, "ORDER DETAILS (not ordered on purpose -- placing it yourself would go beyond your daily cap)"),
    ("count", "ORDER DETAILS (place it ONLY after checking IG does not already hold it)")])
def test_the_email_heading_does_not_invite_an_order_over_the_cap(w, broken, heading):
    w.db.trades(5)
    w.db.broken = broken
    _working(w)
    assert heading in w.mail[0][1]


@pytest.mark.parametrize("path", [_working, _promote, _market])
@pytest.mark.parametrize("entry", [None, [], "", 0, False])
def test_an_account_entry_that_is_not_a_record_is_refused_not_given_5(w, path, entry):
    """quant-dev 2026-12-28: a null entry is a damaged record, not an account with nothing saved."""
    w.users["Carl"] = entry
    assert not path(w)
    assert w.ig.posts == []
    (subject, _text, to), = w.mail
    assert subject == "Order NOT placed: ARM BUY (TRADE_CAP_UNREAD)" and to == [HOLDER]


def test_a_promoted_row_with_no_queued_time_says_so_and_keeps_its_note(w):
    w.db.add("working_orders", deal_id="WATCH-1", status="WATCHING", placed_at=None, notes="kept", direction="BUY")
    assert _promote(w) is True
    assert w.db.c.execute("select notes from working_orders").fetchall() == [("kept | queued unknown",)]


def test_a_bad_saved_value_is_in_the_email_and_not_in_the_log(w, caplog):
    w.cap(-7319)
    assert _working(w) is None
    assert "-7319" in w.mail[0][1]
    lines = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert any("not a whole number" in x for x in lines) and not any("-7319" in x for x in lines)
