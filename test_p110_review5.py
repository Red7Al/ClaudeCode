"""Test-specialist 2026-12-24 (P-110, fifth review, tree 5f2341bd): cases the mutants in mutants/p110_review5.py showed
no test held. IG, email and the database are replaced; nothing real is touched."""
import notify


def test_a_no_market_gate_refusal_does_not_say_limits_were_passed():
    _, text = notify._missed_order_email("AAA.L", "BUY", "this market is switched off", "NO_MARKET", "advice",
                                         {"ticker": "AAA.L", "trig_date": "2026-12-08"})
    assert "passed your limits" not in text and "triggered" not in text
    assert "Your trading limits were not checked" in text
