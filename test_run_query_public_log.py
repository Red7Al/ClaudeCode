"""P-178: run_query.py is a hand-started workflow (trading-query.yml) whose stdout is a public GitHub Actions log. It
printed instrument, entry, stop and signal_summary for every position and trade -- and signal_summary now ends with the
owner's personal limits (' | limits rvol=.../floor ...'). In Actions it prints counts and one line saying why; a hand run
prints everything. The stub database returns rows shaped like the real positions / trade_log / daily_pnl selects.
Mutants: mutants/run_query_public_log.py."""

import pytest

import run_query

LIMITS = "HVF long | limits rvol=1.84/floor 1.10 vs=2.3/floor 1.5"
POS = ("ZZTOP.L", "BUY", 3.0, 101.5, 99.25, 110.0, False, "UK Open", "2026-12-17 08:05", LIMITS)
OPENED = ("ZZTOP.L", "BUY", 3.0, 101.5, 99.25, False, "UK Open", "2026-12-18 08:05", LIMITS)
CLOSED = ("QQBOT.L", "SELL", 2.0, 50.5, 48.75, 12.5, "STOP", False, "2026-12-18 10:00")
DAILY = ("SecretUser", 12.5, 2, 1, 1, False)
SIGNAL = ("SIGTK.L", "UK Open", 3, 1, "BUY", True, "OK", "BULL", "UP", None, None, None, None, None, "2026-12-18 08:00")
SECRETS = ["ZZTOP", "QQBOT", "SIGTK", "101.5", "99.25", "rvol", "limits", "SecretUser", "12.5", "48.75"]


class _Conn:
    def run(self, sql, **kw):
        s = " ".join(sql.split())
        if "from positions" in s:
            return [POS]
        if "from trade_log" in s and "close_price" in s:
            return [CLOSED]
        if "from trade_log" in s:
            return [OPENED]
        if "from daily_pnl" in s:
            return [DAILY]
        if "from signal_log" in s and "primary_count, confirmation_count," in s and "ticker," in s:
            return [SIGNAL]
        return []

    def close(self):
        pass


def _run(monkeypatch, capsys, actions, spotlight=""):
    monkeypatch.setattr(run_query, "get_db", lambda: _Conn())
    monkeypatch.setenv("GITHUB_ACTIONS", "true" if actions else "false")
    monkeypatch.setenv("SPOTLIGHT_TICKER", spotlight)
    run_query.main()
    return capsys.readouterr().out


def test_actions_run_prints_counts_and_no_instrument_or_limits(monkeypatch, capsys):
    out = _run(monkeypatch, capsys, True, spotlight="ZZTOP.L")
    for secret in SECRETS:
        assert secret not in out, f"{secret!r} reached the public log"
    assert "OPEN POSITIONS (1)" in out
    assert "TRADES OPENED TODAY (1)" in out
    assert "TRADES CLOSED TODAY (1)" in out
    assert out.count("rows not printed: public Actions log") >= 5


def test_hand_run_prints_the_full_rows(monkeypatch, capsys):
    out = _run(monkeypatch, capsys, False)
    for shown in ["ZZTOP.L", "101.5", "99.25", LIMITS, "QQBOT.L", "SecretUser", "SIGTK.L"]:
        assert shown in out, f"{shown!r} missing from a hand run"
    assert "rows not printed" not in out


def test_hand_run_still_prints_the_spotlight(monkeypatch, capsys):
    """Test specialist 2026-12-19: the spotlight block must stay on a hand run (a mutant hiding it always survived)."""
    out = _run(monkeypatch, capsys, False, spotlight="ZZTOP.L")
    assert "SPOTLIGHT: ZZTOP.L" in out and "ticker(s) requested" not in out


def test_actions_run_hides_rows_whose_printing_would_raise(monkeypatch, capsys):
    """A closed trade with no P&L (pnl None) makes the hand-run line raise; in Actions the row is never formatted, so
    neither the row nor a traceback quoting it reaches the log."""
    monkeypatch.setattr(_Conn, "run", lambda self, sql, **kw: [CLOSED[:5] + (None,) + CLOSED[6:]]
                        if "close_price" in sql else [])
    out = _run(monkeypatch, capsys, True)
    assert "QQBOT" not in out and "TRADES CLOSED TODAY (1)" in out


def test_actions_run_with_no_rows_still_says_none(monkeypatch, capsys):
    monkeypatch.setattr(_Conn, "run", lambda self, sql, **kw: [])
    out = _run(monkeypatch, capsys, True)
    assert "(none)" in out and "rows not printed" not in out
