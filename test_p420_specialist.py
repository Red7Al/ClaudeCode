"""P-420, test specialist: the real writer on a book that fails at a real step, the breakeven through the real writer,
the no-holder email word for word, and what the new log lines show in a public Actions log. No IG, database or email."""
import logging

import pg8000.native
import pytest

import ig_shim
import log_mask
import notify
import test_p420_close_price as dev
import test_reconcile_history as h
from test_p407_stored_epic_only import _run, closure, mail, monitors, world, REAL_LOG_CLOSE   # noqa: F401 (fixtures)
from test_p420_close_price import commodity                                       # noqa: F401 (fixture)


class _Book(h._Ledger):
    """h._Ledger that also answers the writer's own read of the positions row."""

    def __init__(self, row, **kw):
        super().__init__(positions={row["deal_id"]}, **kw)
        self.row, self.error = row, None

    def run(self, sql, **kw):
        text = " ".join(sql.split())
        if text.startswith("select id, user_id, epic"):
            cols = text[len("select "):text.index(" from ")].split(", ")
            return [[self.row[c] for c in cols]] if kw["d"] in self.positions else []
        if self.error and text.startswith("insert into trade_log"):
            raise self.error
        return super().run(sql, **kw)


def _book(monkeypatch, **row):
    import db_pool
    book = _Book(h._prow(**row))
    monkeypatch.setattr(ig_shim, "get_db", lambda: book)
    monkeypatch.setattr(db_pool, "get_db", lambda: book)
    monkeypatch.setattr(ig_shim, "_post_trade_review", lambda *a: None)
    return book


def _close(monkeypatch, confirm, deal="ORDER1"):
    """close_trade against an IG that accepts it: (returned, outcomes, close requests sent)."""
    outcome, sent = [], []
    monkeypatch.setattr(ig_shim, "get_position_by_deal", lambda d: {
        "market": {"epic": "E"}, "position": {"direction": "BUY", "size": 0.5}})
    monkeypatch.setattr(ig_shim.session, "delete", lambda *a, **k: sent.append(a) or {"dealReference": "R1"})
    monkeypatch.setattr(ig_shim.session, "get", lambda *a, **k: dict(confirm))
    monkeypatch.setattr(ig_shim.time, "sleep", lambda s: None)
    monkeypatch.setattr(ig_shim, "_set_close_outcome", lambda *a: outcome.append(a))
    return ig_shim.close_trade(deal, "WEB_USER_CONFIRMED"), outcome, sent


@pytest.mark.parametrize("level,pnl", [(1000.5, 0.0), (990.5, 5.0)], ids=["breakeven", "gain"])
def test_a_confirmed_close_is_written_and_its_row_removed(monkeypatch, level, pnl):
    book = _book(monkeypatch)
    done, outcome, _ = _close(monkeypatch, {"dealStatus": "ACCEPTED", "level": level})
    [trade] = book.trades
    assert done is True and outcome[-1][1] is True
    assert (trade["price"], trade["pnl"]) == (level, pnl) and book.positions == set()


@pytest.mark.parametrize("confirm,error", [({"dealStatus": "ACCEPTED"}, None),
                                           ({"dealStatus": "ACCEPTED", "level": 990.5}, RuntimeError("insert refused"))],
                         ids=["no_price", "write_failed"])
def test_an_unrecorded_close_is_still_one_close_at_ig(monkeypatch, confirm, error, caplog):
    book = _book(monkeypatch)
    book.error = error
    done, outcome, sent = _close(monkeypatch, confirm)
    assert len(sent) == 1 and done is True and outcome[-1][1:3] == (True, "")
    assert book.trades == [] and book.positions == {"ORDER1"}
    assert "NOT fully recorded: " + ("RuntimeError" if error else dev.NO_PRICE) in caplog.text


def test_a_commodity_close_whose_write_fails_is_emailed_not_announced(commodity, monkeypatch):   # noqa: F811
    book = _book(monkeypatch, deal="D1", ticker="XAUUSD")
    book.error = RuntimeError("insert refused")
    commodity["price"] = 2450.0
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", REAL_LOG_CLOSE)
    commodity["run"]()
    [(args, kw)] = commodity["alerts"]
    assert commodity["told"] == [] and book.positions == {"D1"}
    assert "recording failed" in args[2] and "RuntimeError: insert refused" in args[3]
    assert kw["recipients"] == dev.HOLDER


def test_the_session_monitor_emails_a_failed_write(closure, monkeypatch):                         # noqa: F811
    book = _book(monkeypatch, deal="D1", ticker="LT.NS")
    book.error = RuntimeError("insert refused")
    closure["history"] = 3450.0
    monkeypatch.setattr(ig_shim, "_log_trade_close_to_db", REAL_LOG_CLOSE)
    _run("monitor")
    [(args, _)] = closure["alerts"]
    assert closure["told"] == [] and "recording failed" in args[2]


def test_the_no_holder_email_is_word_for_word_what_security_agreed(closure, monkeypatch):         # noqa: F811
    """The text of run_session at 25fceb6 (P-407). Passes there too: it pins the move to ig_shim."""
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: None)
    _run("monitor")
    [(args, kw)] = closure["alerts"]
    assert kw["recipients"] is None
    assert args[2] == "LT.NS: closed at IG but not recorded (no close price); account holder not resolved (u1)"
    assert args[3] == (
        "LT.NS is no longer listed in IG's open positions and no close price could be read, so the close has NOT been "
        "recorded. Nothing was closed or changed at IG.\n"
        "Until it is recorded, our records still list the position, which blocks new orders on LT.NS.\n"
        "No email address could be resolved for the account holder, so this message carries no deal reference, size or "
        "prices. Check the holder's IG account.\n"
        "Account holder reference (first 8 characters of our user id): u1")


# ---- the public Actions log -----------------------------------------------------------------------------------------

DEAL = "DIAAAAXYZ123456"
# pg8000 raises DatabaseError(dict); PostgreSQL's detail ("D") quotes the whole refused row.
ROW = {"S": "ERROR", "C": "23502", "M": 'null value in column "session" violates not-null constraint',
       "D": f"Failing row contains (7, u-1, KA.D.PRU.DAILY.IP, LT.NS, BUY, 2.0, 3500.0, {DEAL})."}
ROW_ERROR = f"DatabaseError: {ROW}"


@pytest.mark.parametrize("cause", [dev.NO_PRICE, ROW_ERROR, "no positions row"], ids=["no_price", "row_error", "no_row"])
def test_the_monitors_new_log_lines_name_nothing_in_a_public_log(monkeypatch, caplog, cause):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(ig_shim, "_profile_recipients", lambda p: 1 / 0)       # so the alert-failed line is written too
    ig_shim.close_not_recorded("UK_MONITOR", DEAL, "LT.NS", "BUY", 2.0, 3500.0, "SYSTEM", "u1", cause)
    shown = "\n".join(log_mask.mask(r.getMessage()) for r in caplog.records if r.levelno >= logging.ERROR)
    assert "NOT recorded" in shown and "alert FAILED (ZeroDivisionError)" in shown
    for secret in ("LT.NS", DEAL, "3500", "KA.D.PRU"):
        assert secret not in shown


@pytest.mark.parametrize("confirm,error", [({"dealStatus": "ACCEPTED"}, None),
                                           ({"dealStatus": "ACCEPTED", "level": 990.5}, pg8000.native.DatabaseError(ROW))],
                         ids=["no_price", "row_error"])
def test_the_close_calls_new_log_lines_name_nothing_in_a_public_log(monkeypatch, caplog, confirm, error):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    book = _book(monkeypatch, deal=DEAL, ticker="LT.NS")
    book.error = error
    done, _, _ = _close(monkeypatch, confirm, DEAL)
    assert done is True
    lines = [log_mask.mask(r.getMessage()) for r in caplog.records if "recorded: " in r.getMessage().lower()]
    assert lines
    for secret in ("LT.NS", DEAL, "3500", "KA.D.PRU"):
        assert secret not in "\n".join(lines)
