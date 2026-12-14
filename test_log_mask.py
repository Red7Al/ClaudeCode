"""P-78 (security, 2026-12-07): a public Actions run log must not show deal ids, email addresses or trade details.

Line SHAPES are those this code writes (and two read from run logs on 2026-12-07); every id, instrument, address and
figure is substituted, because this repository is public.
"""

import os
import pathlib
import subprocess
import sys

import pytest

import log_mask
from test_reconcile_history import world  # noqa: F401  (fixture)

HERE = pathlib.Path(__file__).resolve().parent
DEAL = "DIAAAAZZZZZZZ99"
STAMP = "2026-12-07 09:31:46,670 [INFO] "

LINES = [
    "Trade email sent via Resend to ['holder@example.invalid'] (0 charts)",
    f"Working order amended: AAA.AX SELL entry 1000.5→1001.5 stop 1009.0→1010.0 ({DEAL})",
    "Placing working order: BUY STOP 2.5 x BBB (epic=XX.D.BBB.IP) | entry=101.5 stop=99.5 limit=111.5",
    f"Deal confirmed: {DEAL} at level 101.5  stop=99.5  limit=111.5",
    f"Position {DEAL} closed at 101.5 — reason: SYSTEM",
    "CCC.L: entry 505.5 is 3.5% away — logged as WATCHING",
    "[PAPER] working order BUY 2.5 x BBB @ 101.5 (epic=XX.D.BBB.IP)",
    "Daily loss limit reached: day P&L £-42.5",
    "WATCH-CCC.L-1700000000 promoted",
    "   keeping CCC.L      PENDING   -> LIVE",                      # run log, 2026-12-07
]
SECRETS = ("holder@", "DIAAAA", "AAA.AX", "1000.5", "1001.5", "1009.0", "1010.0", " 2.5 ", "101.5", "99.5", "111.5",
           " BBB ", "CCC.L", "505.5", "-42.5", "1700000000")


@pytest.mark.parametrize("line", LINES)
def test_nothing_private_survives_and_the_stamp_does(line):
    out = log_mask.mask(STAMP + line)

    assert out.startswith(STAMP)
    assert [s for s in SECRETS if s in out] == []


@pytest.mark.parametrize("line", [
    "Scanned 2082 instruments in 431.2s",
    "  plan: 0 position row(s), 0 close(s), 9 mismatch(es)",
    "Supabase pool full -- waiting 5s (attempt 2 of 10)",
    "AAPL: no price bars since 2026-12-04",
    "1 row(s) marked PENDING/WATCHING; 0 are DEAD, 1 left alone (live, filled or still watching)",
])
def test_ordinary_lines_are_left_alone(line):
    assert log_mask.mask(STAMP + line) == STAMP + line


_PROBE = r'''
import logging, sys, types
for name in ("pg8000", "pg8000.native", "dotenv"):        # no network, no .env: this child is not guarded by conftest
    sys.modules[name] = types.ModuleType(name)
def refuse(*a, **k):
    raise RuntimeError("no database in this test")
sys.modules["pg8000"].native = sys.modules["pg8000.native"]
sys.modules["pg8000.native"].Connection = refuse
sys.modules["dotenv"].load_dotenv = lambda *a, **k: None
logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
import db_pool
log = logging.getLogger("probe")
log.info("Trade email sent to ['holder@example.invalid'] for DIAAAAZZZZZZZ99")
try:
    raise ValueError("IG rejected DIAAAAZZZZZZZ99 BUY 2.5 x BBB @ 101.5")
except ValueError:
    log.exception("order failed")
'''


@pytest.mark.parametrize("actions, masked", [("true", True), ("", False)])
def test_a_real_run_that_imports_db_pool_masks_only_in_actions(actions, masked):
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME")}
    env.update(GITHUB_ACTIONS=actions, PYTHONIOENCODING="utf-8")

    done = subprocess.run([sys.executable, "-c", _PROBE], cwd=HERE, env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)

    assert done.returncode == 0, done.stderr
    out = done.stdout
    assert "order failed" in out and "Traceback" in out
    for private in ("holder@example.invalid", "DIAAAAZZZZZZZ99", "101.5"):
        assert (private not in out) is masked, (private, out)


def test_the_working_order_lines_carry_no_deal_id_ticker_or_level():
    """security named these two: they must not rely on the mask."""
    source = (HERE / "ig_shim.py").read_text(encoding="utf-8")
    for start in ('log.info("Working order logged to Supabase', 'log.info("Working order confirmed'):
        (line,) = [l.strip() for l in source.splitlines() if l.strip().startswith(start.replace('("', '(f"'))
                   or l.strip().startswith(start)]
        assert not any(name in line for name in ("deal_id", "ticker", "entry_level", "direction")), line


def test_the_reconciler_logs_counts_not_what_the_mismatch_is(world, caplog):
    import logging

    import reconcile_fills as rf
    with caplog.at_level(logging.INFO):
        rf.run(user="Alex", apply=True)

    assert "mismatches by kind: order 1" in caplog.text
    assert [s for s in ("AAA.AX", "EPIC.A", "ORDER9", "1000.5") if s in caplog.text] == []


# ── Added by the test-specialist (2026-12-08): cases the mutation run showed were unpinned ──────────────────────────

def test_an_at_price_alone_makes_a_trade_line():
    assert log_mask.mask_line("Order 7 filled @ 101.5") == "Order # filled @ #"


def test_a_keyword_without_a_figure_is_not_a_trade_line():
    line = "Retry limit reached after 3 attempts; stop requested"
    assert log_mask.mask_line(line) == line


def test_install_wraps_once_and_is_not_installed_under_pytest(monkeypatch):
    import logging
    original = logging.Formatter.format
    assert not getattr(original, "_masks", False)       # db_pool was imported under CI's GITHUB_ACTIONS=true
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    try:
        log_mask.install_if_actions()                     # pytest is loaded: must do nothing
        assert logging.Formatter.format is original
        log_mask.install()
        once = logging.Formatter.format
        log_mask.install()
        assert logging.Formatter.format is once
        record = logging.LogRecord("t", logging.INFO, __file__, 1, f"BUY 2.5 x BBB @ 101.5 {DEAL}", None, None)
        assert logging.Formatter("%(message)s").format(record) == "BUY # x <instrument> @ # <deal>"
    finally:
        logging.Formatter.format = original


def test_a_multi_line_message_is_masked_on_every_line():
    out = log_mask.mask(STAMP + "first\n  BUY 2.5 x BBB @ 101.5\n  AAA.AX: entry 1000.5")
    assert [s for s in ("101.5", "BBB", "AAA.AX", "1000.5") if s in out] == []


def test_the_reconciler_status_lines_name_the_row_not_the_instrument(world, caplog):
    import logging

    import reconcile_fills as rf
    from test_reconcile_history import FILLED, _Book, _order
    for apply in (False, True):
        world["activity"] = [FILLED]
        world["book"] = _Book([_order()])
        caplog.clear()
        with caplog.at_level(logging.INFO):
            rf.run(user="Alex", apply=apply)
        assert "order 515 -> FILLED" in caplog.text
        assert "AAA.AX" not in caplog.text, caplog.text


def test_a_failed_status_write_is_named_and_masked(world, caplog):
    """A real failing write (read-only transaction): the error names the cause; the public log hides the instrument."""
    import logging

    import reconcile_fills as rf
    from test_reconcile_history import FILLED, _Book, _order
    world["activity"] = [FILLED]
    world["book"] = _Book([_order()], fail_status=True)
    with caplog.at_level(logging.INFO):
        result = rf.run(user="Alex", apply=True)

    assert result["errors"] and "read-only transaction" in caplog.text
    public = log_mask.mask(caplog.text)
    assert "read-only transaction" in public and "AAA.AX" not in public, public


# Known gaps (2026-12-08), strict xfail: each turns red the day it is fixed, so the marker is then removed.
@pytest.mark.xfail(strict=True, reason="P-78 gap: an IG epic on a trade line names the instrument")
def test_gap_the_epic_on_a_trade_line_is_masked():
    out = log_mask.mask_line("Placing working order: BUY STOP 2.5 x BBB (epic=XX.D.BBB.IP) | entry=101.5")
    assert "BBB" not in out, out


@pytest.mark.xfail(strict=True, reason="P-78 gap: reconciler position/close errors name the instrument mid-sentence")
def test_gap_a_reconciler_position_error_hides_the_instrument():
    out = log_mask.mask_line(f"could not write the positions row for AAA.AX {DEAL}: RuntimeError: x")
    assert "AAA.AX" not in out, out


# ── P-129: account figures in the public log. Every figure below is an invented sentinel ─────────────────────────────

@pytest.mark.parametrize("line", [
    "balance=918273.55",
    "available: 515151.25",
    "available funds (515151.25) exceeded",
    "Equity 777333.5",
    "open positions=4242",
    "deposit 636363",
    "sizing - balance 918273.55, available 515151.25",
    # A margin deficit makes the free balance negative (test-specialist, P-129: a mutant dropping "-?" survived).
    "available: -515151.25",
    "balance -918273.55",
])
def test_an_account_figure_is_masked(line):
    out = log_mask.mask(STAMP + line)

    assert out.startswith(STAMP)
    assert [s for s in ("918273", "515151", "777333", "4242", "636363") if s in out] == []


def test_diagnostics_prints_no_account_figure(monkeypatch, capsys, caplog):
    """print() is not masked, so the line must not hold the figures at all."""
    import run_diagnostics
    monkeypatch.setattr("ig_shim.health_check", lambda: {"status": "OK", "balance": 918273.55,
                                                          "available": 515151.25, "open_positions": 4242})
    monkeypatch.setattr("notify.slack_enabled", lambda channel: False)

    with caplog.at_level("DEBUG"):
        run_diagnostics.post_report([run_diagnostics.test_ig_health()], ["NVDA"])

    out = capsys.readouterr().out
    assert "IG health" in out and "account figures not logged" in out
    assert [s for s in ("918273", "515151", "4242") if s in out + caplog.text] == []


@pytest.mark.parametrize("risk, alerted", [(17.25, True), (20000.25, False)])
def test_the_sizing_check_logs_no_figure_and_the_email_keeps_them(monkeypatch, capsys, caplog, risk, alerted):
    import ig_shim
    sent = []
    monkeypatch.setattr("notify.alert_system_error", lambda *a, **k: sent.append(a))

    with caplog.at_level("DEBUG"):
        got = ig_shim.sizing_sanity_check(
            "ZZSENT", {"balance": 918273.55, "available": 515151.25, "risk_amount": risk}, {"risk_per_trade": 0.0234})

    shown = caplog.text + capsys.readouterr().out
    assert got is alerted and "sizing checked" in shown
    assert [s for s in ("ZZSENT", "918273", "515151", "17.25", "20000", "2.34", "21487", "%") if s in shown] == []
    if alerted:
        detail = sent[0][3]
        for kept in ("ZZSENT", "0%", "17.25", "2.34%", "918273.55", "21487.60", "515151.25"):
            assert kept in detail, kept
    else:
        assert sent == []
