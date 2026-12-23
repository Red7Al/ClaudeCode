"""P-288, independent test specialist 2026-12-22: gaps in the aborted-pass email's own tests (six mutants survived), and
two faults of the reviewed tree (the "sent to IG" sentence, the mask's running time). Runs without an agent."""
import re
import subprocess
import sys

import pytest
from pg8000.exceptions import DatabaseError

import log_mask
import test_bridge_accounting as tba
from hvf_web import order_bridge

BLOCK = {"since": "2026-12-22 05:00 UTC", "reason": "HTTP 403", "last_try": 0, "count": 1, "status": 403}


@pytest.fixture(autouse=True)
def _real_abort(_bridge_unaccounted_alert_offline, monkeypatch):
    """conftest swaps _abort for an offline wrapper; undo it here. _wire_abort stubs the address and the sender."""
    wrapped = order_bridge._abort
    real = next((c.cell_contents for c in (wrapped.__closure__ or ()) if getattr(c.cell_contents, "__name__", "") == "_abort"),
                wrapped)
    monkeypatch.setattr(order_bridge, "_abort", real)



def test_an_unexpected_error_is_located_in_the_log_by_file_and_line(monkeypatch, caplog):
    tba._wire_abort(monkeypatch)
    tba._fail(monkeypatch, "account_scope.row_identities", RuntimeError("secretwords"))
    order_bridge.run_bridge()
    assert re.search(r"bridge: unexpected RuntimeError at test_bridge_accounting\.py:\d+", caplog.text), caplog.text
    assert "secretwords" not in caplog.text


def test_the_email_says_what_was_not_checked(monkeypatch):
    _, text = tba._subject_for(monkeypatch, [("AAA", "BUY")])
    assert "Markets Admin was not checked" in text and "No IG epic was looked up" in text


def test_ready_setups_only_is_not_reported_as_no_candidate_list(monkeypatch):
    subject, text = tba._subject_for(monkeypatch, [])
    assert "No Scanner Report trigger was among the candidates" in text and "No candidate list" not in text
    assert "2 READY setup(s) not listed" in text and "ORDER DETAILS" not in text
    assert subject == "Order Bridge pass ABORTED -- no order placed (IG unreadable)"


@pytest.mark.parametrize("code", ["hunter2 secret", "28p01", "28P01 ", "", None])
def test_only_a_real_sqlstate_reaches_the_public_log(monkeypatch, caplog, code):
    tba._wire_abort(monkeypatch)
    tba._fail_sql(monkeypatch, "select distinct ticker from working_orders", DatabaseError({"C": code, "M": "m"}))
    assert order_bridge.run_bridge()["aborted"] == "working orders guard: database unreadable (DatabaseError)"
    assert "hunter2" not in caplog.text


def test_an_unknown_host_in_a_url_is_masked():
    out = log_mask.diagnostic(RuntimeError("no reply from https://db.internal.example:8443/x"))
    assert out == "RuntimeError: no reply from https://<host>:8443/x"


# ---- red on tree 52dd360b ----
def test_a_trigger_our_own_table_shows_ordered_is_not_said_never_sent_to_ig(monkeypatch):
    """IG logins pause AFTER an earlier pass ordered MET; working_orders was read and says so."""
    import ig_shim
    mails, _ = tba._wire_abort(monkeypatch)

    class Db:
        def run(self, sql, **k):
            return [["MET"]] if "select distinct ticker from working_orders" in " ".join(sql.split()) else []

        def close(self):
            pass
    monkeypatch.setattr("db_pool.get_db", lambda *a, **k: Db())
    tba._fail(monkeypatch, "ig_shim.get_working_orders", ig_shim.IGLoginBlocked(BLOCK))
    order_bridge.run_bridge()
    (_, text, _), = mails
    assert "was sent to IG." not in text, "false: an earlier pass sent it; say 'this pass'"


@pytest.mark.parametrize("unit", ["a-", "_-", "a.", "user"])
def test_the_mask_finishes_on_a_long_error(unit):
    """It runs before the ABORTED log line and the email: a slow mask is a silent abort (20-minute job limit)."""
    code = "import log_mask, sys; log_mask.diagnostic(RuntimeError((sys.argv[1] * 50000)[:50000]))"
    subprocess.run([sys.executable, "-c", code, unit], timeout=10, check=True)
