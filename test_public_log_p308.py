"""P-308, second set (owner 2026-12-22, "A": all public job logs): scanner setup lines, ticker-to-epic and identity
lines, and the yfinance library's own lines name no instrument in a GitHub Actions run; a run outside Actions is unchanged.

Line SHAPES of the yfinance messages were read from public run logs on 2026-12-22 and yfinance 1.5.2's source; company
names, prices, epics and failures are CONSTRUCTED.
"""
import ast
import datetime
import logging
import pathlib
import types

import pytest

import ig_shim
import intraday_signals
import log_mask
import quality_report
import run_data_quality_audit as dqa

pytestmark = pytest.mark.usefixtures("live_search")   # these cases drive the live IG search (ig_shim.EPIC_STORED_ONLY off)

HERE = pathlib.Path(__file__).resolve().parent
TICKER, EPIC = "RR.L", "KA.D.RR.DAILY.IP"


@pytest.fixture(params=[True, False], ids=["actions", "elsewhere"])
def actions(request, monkeypatch, caplog):
    monkeypatch.setenv("GITHUB_ACTIONS", "true" if request.param else "")
    caplog.set_level(logging.INFO)
    return request.param


def said(caplog, words, actions, private=(TICKER,)):
    """The lines holding `words`: each shows every private value outside Actions and none of them inside."""
    lines = [r.getMessage() for r in caplog.records if words in r.getMessage()]
    assert lines, (words, caplog.text)
    for line in lines:
        assert [p for p in private if (p in line) is actions] == [], line
    return lines


def boom(*a, **k):
    raise OSError(f"no answer for {TICKER}")


# ---- the yfinance library's own lines --------------------------------------------------------------------------------
NOT_FOUND = ('HTTP Error 404: {"quoteSummary":{"result":null,"error":{"code":"Not Found","description":'
             '"%s for symbol: %s"}}}')
YAHOO = [  # message, what must go, what must stay
    (NOT_FOUND % ("No fundamentals data found", "^GSPC"), "GSPC", "No fundamentals data found"),
    (NOT_FOUND % ("Quote not found", "USDJPY"), "USDJPY", "404"),
    ("$EA: possibly delisted; no price data found  (period=90d)", "$EA", "no price data found  (period=90d)"),
    ("$^FTXIN9: No data found, symbol may be delisted", "FTXIN9", "symbol may be delisted"),
    ("['EA', 'M&M.NS']: possibly delisted; no timezone found", "M&M", "no timezone found"),
    ("Failed to get ticker 'BRK-B' reason: Expecting value", "BRK-B", "reason: Expecting value"),
    ("GC=F: Yahoo web request for share count failed", "GC=F", "share count failed"),
    ("7203.T: auto_adjust failed with 'Close'", "7203", "auto_adjust failed"),
    ("500 Server Error for url: https://query2.finance.yahoo.com/v8/finance/chart/0700.HK?range=1d", "0700",
     "500 Server Error"),
    ("\n1 Failed download:", "no symbol here", "1 Failed download:"),
    ("YFRateLimitError: Too Many Requests. Rate limited. Try after a while.", "no symbol here", "YFRateLimitError"),
    ('HTTP Error 401: {"finance":{"result":null,"error":{"code":"Unauthorized","description":"Invalid Crumb"}}}',
     "no symbol here", "Invalid Crumb"),
]


@pytest.fixture
def masked_logger():
    """A handler that formats as a job's log does, with the mask installed for this test only."""
    original = logging.Formatter.format
    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    handler = Keep()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    added = []

    def use(name):
        log = logging.getLogger(name)
        log.addHandler(handler)
        added.append(log)
        return log, lines

    log_mask.install()
    try:
        yield use
    finally:
        logging.Formatter.format = original
        for log in added:
            log.removeHandler(handler)


@pytest.mark.parametrize("message, gone, kept", YAHOO)
def test_a_yfinance_line_keeps_the_reason_and_loses_the_symbol(masked_logger, message, gone, kept):
    log, lines = masked_logger("yfinance")

    log.error(message)

    assert gone not in lines[-1] and kept in lines[-1], lines[-1]
    assert " [ERROR] " in lines[-1]


def test_the_symbol_the_library_puts_in_front_of_a_repair_message_goes(masked_logger):
    from yfinance import utils
    log, lines = masked_logger("yfinance")

    utils.get_yf_logger().error("price repair failed", extra={"yf_symbol": "NVDA", "yf_interval": "1d"})

    assert "NVDA" not in lines[-1] and "price repair failed" in lines[-1], lines[-1]


def test_the_same_words_from_another_logger_are_left_alone(masked_logger):
    log, lines = masked_logger("price_action")

    log.error("ERROR: see $PATH for symbol: none")

    assert lines[-1].endswith("ERROR: see $PATH for symbol: none")


# ---- scanner setups --------------------------------------------------------------------------------------------------
def test_the_quality_report_lines(actions, caplog, monkeypatch):
    import notify
    import requests
    monkeypatch.setattr(notify, "slack_enabled", lambda channel: True)
    monkeypatch.setenv("SLACK_TWITTER", "https://slack.invalid/hook")
    monkeypatch.setattr(requests, "post", lambda *a, **k: None)
    monkeypatch.setattr(quality_report, "build_report", lambda r, change_note=None: ("title", "body"))
    monkeypatch.setattr(quality_report, "paginate_report_thread", lambda *a: ["part"])
    monkeypatch.setattr(intraday_signals, "_x_market_tags", lambda r: "")
    monkeypatch.setattr(intraday_signals, "_resolve_name", lambda t: "Name")

    quality_report._post("tweet", ["part"], TICKER, "Name", 1, 1)
    quality_report.publish_long_report_for({"ticker": TICKER})
    monkeypatch.setattr(quality_report, "_changes", lambda *a: (False, None))
    quality_report.publish_quality_reports([{"ticker": TICKER}], changed_only=True)
    monkeypatch.setattr(requests, "post", boom)
    quality_report._post("tweet", ["part"], TICKER, "Name", 1, 1)
    quality_report.publish_long_report_for({"ticker": TICKER})

    for words in ("quality report posted", "long quality report posted", "unchanged",
                  "quality report Slack post failed", "long quality report Slack post failed"):
        said(caplog, words, actions)


def test_the_report_is_not_printed_to_a_public_log_without_a_webhook(actions, caplog, monkeypatch):
    import notify
    monkeypatch.setattr(notify, "slack_enabled", lambda channel: True)
    monkeypatch.delenv("SLACK_TWITTER", raising=False)

    quality_report._post(f"${TICKER} tweet", [f"{TICKER} part"], TICKER, "Name", 1, 1)

    said(caplog, "SLACK_TWITTER not set", actions)


def test_the_fundamentals_and_change_lookup_lines(actions, caplog, monkeypatch):
    import sys
    caplog.set_level(logging.DEBUG, logger=quality_report.log.name)
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=boom))
    monkeypatch.setattr("db_pool.get_db", boom)

    quality_report.fundamentals(TICKER)
    quality_report._changes(TICKER, 1, 1, 1, 1)

    said(caplog, "fundamentals fetch failed", actions)
    said(caplog, "change lookup failed", actions)


def test_the_watch_failure_and_upload_lines(actions, caplog, monkeypatch):
    import price_action
    import requests
    monkeypatch.setattr(price_action, "get_trend_structure", boom)
    monkeypatch.setattr(intraday_signals, "_post_hvf_watch", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(requests, "post", boom)

    intraday_signals.hvf_watch_us_equities(session_tickers=[TICKER])
    intraday_signals.upload_png_to_slack(b"x", "x_post_RR_L.png", "title", "C1", "token")

    said(caplog, "HVF watch failed for", actions)
    said(caplog, "Slack PNG upload failed", actions, private=("x_post_RR_L.png",))


# ---- ticker-to-epic and identity -------------------------------------------------------------------------------------
@pytest.fixture
def epic_world(monkeypatch):
    """get_epic with its database, name source and pins stood in; `row` is epic_lookup's row for TICKER."""
    state = {"row": [], "hold": "", "name": "Rolls-Royce Holdings plc"}
    monkeypatch.setattr(ig_shim, "_EPIC_VERIFIED_OVERRIDES", {})
    monkeypatch.setattr(ig_shim, "_heuristic_epic", lambda t: None)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: state["name"])
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    monkeypatch.setattr(ig_shim, "_epic_row", lambda t: (state["row"], state["hold"]))
    monkeypatch.setattr(ig_shim, "_epic_alert", lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: None)
    return state


PRIVATE = (TICKER, EPIC, "Rolls-Royce")


def test_the_cache_hit_line(actions, caplog, epic_world):
    epic_world["row"] = [(EPIC, "Rolls-Royce Holdings PLC")]

    assert ig_shim.get_epic(TICKER) == EPIC

    said(caplog, "Epic cache hit", actions, private=(TICKER, EPIC))


def test_the_wrong_instrument_line_and_the_private_reason(actions, caplog, epic_world):
    epic_world["row"] = [(EPIC, "Unrelated Widgets")]

    assert ig_shim.get_epic(TICKER) is None

    said(caplog, "wrong-instrument, refusing", actions, private=(TICKER, EPIC, "Widgets", "Rolls-Royce"))
    assert "Unrelated Widgets" in ig_shim.epic_missing_why(TICKER)        # the order page and email keep it


def test_the_hold_line(actions, caplog, epic_world):
    epic_world["hold"] = "held: Rolls-Royce is mapped to another company"

    assert ig_shim.get_epic(TICKER) is None

    said(caplog, f"get_epic ", actions, private=(TICKER, "Rolls-Royce"))
    assert ig_shim.epic_missing_why(TICKER) == epic_world["hold"]


@pytest.mark.parametrize("found, words", [
    ([], "No IG market found"),
    ([{"epic": "KA.D.ZZ.DAILY.IP", "instrumentName": "Unrelated Widgets"}], "no candidate matches Yahoo name"),
])
def test_the_search_lines(actions, caplog, epic_world, monkeypatch, found, words):
    monkeypatch.setattr(ig_shim, "session", types.SimpleNamespace(get=lambda *a, **k: {"markets": found}))

    assert ig_shim.get_epic(TICKER) is None

    said(caplog, "get_epic" if found else words, actions, private=(TICKER,))
    said(caplog, words, actions, private=(TICKER,))
    assert [r for r in caplog.records if "Widgets" in r.getMessage() and actions] == []


def test_a_removed_table_that_could_not_be_read_is_not_reported_as_a_row(actions, caplog, epic_world, monkeypatch):
    why = f"{ig_shim._REMOVED_UNREADABLE} (RuntimeError; the log has the full error)"
    monkeypatch.setattr(ig_shim, "_removed_epic_refusal", lambda t: why)

    assert ig_shim.get_epic(TICKER) is None

    line = said(caplog, "get_epic", actions)[-1]
    assert why in line and "uncleared" not in line


def test_the_order_path_refusal_keeps_the_cause_out_of_the_public_log(actions, caplog, monkeypatch):
    import notify
    emailed = []
    monkeypatch.setattr(notify, "alert_missed_trade", lambda *a, **k: emailed.append(a))
    ig_shim.LAST_EPIC_WHY[TICKER] = "cached epic (Unrelated Widgets) does not match"

    ig_shim._refuse_working_order_no_epic(TICKER, "BUY", "place")

    said(caplog, "no epic found", actions, private=(TICKER, "Widgets"))
    assert emailed[0][0] == TICKER and "Unrelated Widgets" in emailed[0][2]


def test_the_identity_sweep_lines_and_what_the_exit_message_says(actions, caplog, monkeypatch):
    import web_store
    rows = [(TICKER, EPIC, "Unrelated Widgets", "")]
    db = types.SimpleNamespace(run=lambda sql, **kw: rows, close=lambda: None)
    monkeypatch.setattr("db_pool.get_db", lambda: db)
    monkeypatch.setattr(ig_shim, "_yahoo_name", lambda t: "Rolls-Royce Holdings plc")
    monkeypatch.setattr(ig_shim, "_YNAME_WHY", {})
    monkeypatch.setattr(ig_shim, "identity_verdict", lambda *a: "WRONG")
    monkeypatch.setattr(ig_shim, "hold_wrong_identity", boom)
    monkeypatch.setattr(web_store, "read_json_store", lambda k: (True, None))
    monkeypatch.setattr(web_store, "save_json_store", lambda k, v: True)

    with pytest.raises(dqa.IdentitySweepFailed) as raised:
        dqa._identity_sweep_all_cached()

    private = (TICKER, EPIC, "Widgets", "Rolls-Royce")
    said(caplog, "vs Yahoo", actions, private=private)
    said(caplog, "could not be written", actions, private=(TICKER,))
    said(caplog, "Identity sweep FAILED", actions, private=(TICKER,))
    assert TICKER in str(raised.value) and raised.value.findings[0]["ticker"] == TICKER     # website and table keep it
    assert (TICKER in raised.value.said) is not actions


def test_the_absurd_outcome_line(actions, caplog, monkeypatch):
    import web_store
    row = {"ticker": TICKER, "triggered_date": datetime.date.today().isoformat(), "outcome": "STOPPED",
           "faults": ["stop 0.20% from entry"]}
    monkeypatch.setattr(dqa.sys, "argv", ["run_data_quality_audit.py", "0"])
    monkeypatch.setattr(dqa, "_pick_batch", lambda cap: [])
    monkeypatch.setattr(dqa, "_identity_sweep_all_cached", lambda: [])
    monkeypatch.setattr(dqa, "_pin_sweep", lambda: [])
    monkeypatch.setattr(dqa, "_absurd_outcomes", lambda *a, **k: [row])
    monkeypatch.setattr(dqa, "_post_absurd_slack", lambda *a: None)
    monkeypatch.setattr(dqa, "_email_findings", lambda rows: False)
    monkeypatch.setattr(web_store, "append_batch", lambda *a, **k: None)
    for name in ("_audit_field_coverage", "_audit_generated_tables", "_audit_current_instrument_metrics"):
        monkeypatch.setattr(dqa, name, lambda *a, **k: None)
    monkeypatch.setattr(ig_shim, "login_for_job", lambda job: None)

    dqa.main()

    said(caplog, "STOPPED", actions)


# ---- ratchet: a new log line in these places cannot name a ticker unwrapped ------------------------------------------
NAMES = {"ticker", "tk", "t", "cached_epic", "cached_desc", "y_name", "name_term", "_pin", "filename"}
WHOLE = ("quality_report.py", "intraday_signals.py", "run_data_quality_audit.py")
IG_FUNCTIONS = {"get_epic", "_heuristic_epic", "hold_wrong_identity", "_epic_alert", "_own_market",
                "_removed_epic_refusal", "_lost_insert", "cache_epic", "_refuse_working_order_no_epic"}


def _bare(node):
    """Names a log call would write that are not passed through hide() or hide_in()."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("hide", "hide_in"):
        return []
    if isinstance(node, ast.FormattedValue) and isinstance(node.value, ast.Name) and node.value.id in NAMES:
        return [node.value.id]
    return [n for child in ast.iter_child_nodes(node) for n in _bare(child)]


def test_no_log_call_in_the_covered_code_names_an_instrument_bare():
    found = []
    for path in WHOLE + ("ig_shim.py",):
        tree = ast.parse((HERE / path).read_text(encoding="utf-8"))
        scopes = [tree] if path in WHOLE else [n for n in ast.walk(tree)
                                              if isinstance(n, ast.FunctionDef) and n.name in IG_FUNCTIONS]
        assert scopes and (path in WHOLE or len(scopes) == len(IG_FUNCTIONS))
        for scope in scopes:
            for call in ast.walk(scope):
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and getattr(call.func.value, "id", "") == "log"):
                    found += [f"{path}:{call.lineno} {name}" for name in _bare(call)]
    assert found == []
