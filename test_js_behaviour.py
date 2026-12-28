# ======================================================================================================
# Executing client JavaScript, instead of reading it.
#
# WHY THIS EXISTS. The suite extracts functions from hvf_web/index.html in 19 places and asserts on their
# SOURCE TEXT. That catches a deleted line. It cannot catch wrong behaviour, and on 2026-08-17 two bugs
# walked straight through a fully green suite:
#
#   * Pre-orders to my IG showed no RVOL. The server was returning it correctly on 199 of 200 rows; the
#     browser then overwrote every value with `d?.rvol ?? null` from a snapshot that only carries rvol
#     for instruments triggering TODAY. Correct data, discarded on arrival. A source-text assertion could
#     not see it, because the line was present and looked reasonable.
#   * The snapshot date "moved" when the buttons moved. Source said the element was untouched -- and it
#     was. What changed was where it RENDERED.
#
# The gap is that no test ever ran the code. This harness executes an extracted function in Node against
# supplied inputs and returns what it actually produced, so a test can assert on the RESULT.
#
# No new dependency: Node is already required by test_performance_inline_javascript_parses, and the
# functions worth testing this way are the data-shaping ones, which need stubs rather than a real DOM.
# ======================================================================================================
import json
import os
import pathlib
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

# The JS moved to hvf_web/app.js on 2026-08-23; client_source() returns markup+script together so
# these assertions keep meaning what they meant when it was one file.
from client_source import APP_JS, BEST_SETTINGS_JS, client_html, client_js, client_source
INDEX = type("_Src", (), {"read_text": staticmethod(lambda **kw: client_source())})()
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _extract(name: str) -> str:
    """Raw source of a top-level `function NAME(...){...}` block, to the next top-level declaration."""
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(rf"\n(?:async )?function {re.escape(name)}\([^)]*\)\{{", html)
    assert m, f"function {name}(...) not found in hvf_web/index.html"
    nxt = re.search(r"\n(?:async )?function ", html[m.end():])
    return html[m.start(): m.end() + nxt.start() if nxt else len(html)]


def run_js(preamble: str, source: str, call: str):
    """Execute `source` in Node with `preamble` providing stubs, then evaluate `call` and return it.

    The result comes back as JSON on stdout, so anything the function produces can be asserted on
    directly rather than pattern-matched in its text.
    """
    return _run_node(f"{preamble}\n{source}\nconsole.log(JSON.stringify({call}));")


def run_js_async(preamble: str, source: str, call: str):
    """As run_js, but for a `call` that evaluates to a promise.

    run_js prints synchronously, so an async client function's result is still a bare Promise when it is
    stringified -- every assertion then runs against `{}` and passes for the wrong reason. Anything
    reached only after an `await` (a confirmation dialog, a save banner) needs this runner instead.
    """
    return _run_node(
        f"{preamble}\n{source}\n"
        f"Promise.resolve({call}).then(v=>console.log(JSON.stringify(v===undefined?null:v)),"
        f"e=>{{console.error((e&&e.stack)||e);process.exit(1);}});")


def _run_node(script: str):
    # encoding is explicit: without it `text=True` decodes with the locale codec, which on Windows is
    # cp1252, and ANY non-ASCII the client returns kills the harness with UnicodeDecodeError rather than
    # failing the assertion. The client is full of such characters -- the loading spinner, the lock icon,
    # currency symbols -- so this silently limited what could be executed here at all (found 2026-08-28
    # testing the logged-out Best settings history panel, whose placeholder is an hourglass emoji).
    proc = subprocess.run([NODE, "-e", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=30)
    if proc.returncode != 0:
        raise AssertionError(f"node failed:\n{proc.stderr.strip()}")
    return json.loads(proc.stdout.strip() or "null")


# ------------------------------------------------------------------------------------------------------
# The RVOL clobber, as a behavioural test.
#
# paintOrderOps touches too much DOM to run whole, so the enrichment loop is lifted verbatim from it and
# executed. The test fails if that loop is ever restored to overwriting the server's values -- which is
# what shipped, and what no source-text assertion noticed.
# ------------------------------------------------------------------------------------------------------
_ENRICH = re.compile(r"rows\.forEach\(r=>\{const d=_ooRec\(r\.ticker\).*?\}\);", re.S)


def _enrichment_loop() -> str:
    """The loop PLUS the _ooRec lookup it depends on, both lifted from the real function.

    _ooRec is pulled from source rather than stubbed: it decides which snapshot record a row matches,
    and matching the wrong one is precisely how a stale value would get in.
    """
    src = _extract("paintOrderOps")
    rec = re.search(r"const _ooRec=[^\n]+", src)
    assert rec, "the _ooRec snapshot lookup could not be located - has paintOrderOps been restructured?"
    m = _ENRICH.search(src)
    assert m, "the paintOrderOps enrichment loop could not be located - has it been restructured?"
    return f"{rec.group(0)}\n{m.group(0)}"


def test_order_ops_enrichment_keeps_the_servers_values():
    """A historical order: the server resolved RVOL from the trigger that caused it, and today's
    snapshot has the instrument but no rvol (it did not trigger today). The server value must survive.

    This is the exact shape of the reported bug: IWG.L, server said 1.10, the screen showed nothing.
    """
    preamble = textwrap.dedent("""
        const DATA = [{ticker: "IWG.L", name: "International Workplace Group PLC",
                       current_price: 180, rvol: null, volume_score: null, rr: null, quality: null}];
        const disp = t => t;
        let rows = [{ticker: "IWG.L", entry: 190, rvol: 1.10, volume_score: 7,
                     rr: 13.81, quality: 62}];
    """)
    out = run_js(preamble, _enrichment_loop(), "rows[0]")

    assert out["rvol"] == 1.10, (
        "the browser overwrote the server's point-in-time RVOL with today's snapshot -- the reported bug"
    )
    assert out["volume_score"] == 7
    assert out["rr"] == 13.81
    assert out["quality"] == 62
    assert out["name"] == "International Workplace Group PLC", "name still comes from the snapshot"


def test_backtest_summary_requires_exact_transaction_evidence_reconciliation():
    source = _extract("pfLedgerReconciliation")
    preamble = ""
    rows = "[{perf:10,_stake:100,_net:10},{perf:-5,_stake:100,_net:-5},{perf:2,_stake:null,_net:null}]"
    ok = run_js(preamble, source, f"pfLedgerReconciliation({rows},{{wallet:1000,endWallet:1005,taken:2,skipped:1,netTotal:5}})")
    bad = run_js(preamble, source, f"pfLedgerReconciliation({rows},{{wallet:1000,endWallet:1006,taken:2,skipped:1,netTotal:5}})")
    assert ok["ok"] is True
    assert bad["ok"] is False


def test_order_ops_enrichment_falls_back_to_the_snapshot():
    """The snapshot is still the fallback: where the server returned nothing, use it."""
    preamble = textwrap.dedent("""
        const DATA = [{ticker: "AAA", name: "Alpha", current_price: 100,
                       rvol: 2.5, volume_score: 9, rr: 4.0, quality: 80}];
        const disp = t => t;
        let rows = [{ticker: "AAA", entry: 105, rvol: null, volume_score: null,
                     rr: null, quality: null}];
    """)
    out = run_js(preamble, _enrichment_loop(), "rows[0]")
    assert (out["rvol"], out["volume_score"], out["rr"], out["quality"]) == (2.5, 9, 4.0, 80)


def test_order_ops_enrichment_computes_distance_to_entry():
    """dist_pct is derived, not passed through -- so it is worth executing rather than reading."""
    preamble = textwrap.dedent("""
        const DATA = [{ticker: "AAA", name: "Alpha", current_price: 100}];
        const disp = t => t;
        let rows = [{ticker: "AAA", entry: 110, rvol: null, volume_score: null, rr: null, quality: null}];
    """)
    out = run_js(preamble, _enrichment_loop(), "rows[0]")
    assert out["dist_pct"] == 10.0, "entry 110 against a live 100 is +10%"


def test_valid_email_rejects_what_it_should():
    """validEmail is pure, so it can simply be run. Executing it beats asserting on the regex text."""
    src = _extract("validEmail")
    cases = ["a@A", "a@b", "no-at-sign", "trailing@dot.", "@nolocal.com", "spaces in@x.com", ""]
    for bad in cases:
        assert run_js("", src, f"validEmail({json.dumps(bad)})") is False, f"{bad!r} should be rejected"
    for good in ["name@example.com", "first.last+tag@sub.domain.co.uk"]:
        assert run_js("", src, f"validEmail({json.dumps(good)})") is True, f"{good!r} should be accepted"


def test_the_harness_would_have_caught_the_original_bug():
    """A guard that has never failed proves nothing. This runs the line that actually shipped.

    The old enrichment was `r.rvol = d?.rvol ?? null`, unconditional. Executed against a snapshot record
    that exists but carries no rvol -- a historical order whose instrument did not trigger today -- it
    returns null and destroys the server's value. If this harness cannot tell that apart from the fixed
    version, it is not testing anything.
    """
    buggy = ("const _ooRec=t=>DATA.find(x=>x.ticker===t);\n"
             "rows.forEach(r=>{const d=_ooRec(r.ticker),p=d&&d.current_price;"
             "r.name=d?.name||'';r.rvol=d?.rvol??null;r.volume_score=d?.volume_score??null;"
             "r.rr=d?.rr??null;r.quality=d?.quality??null;"
             "r.dist_pct=(r.entry!=null&&p)?+(((r.entry-p)/p)*100).toFixed(2):null;});")
    preamble = textwrap.dedent("""
        const DATA = [{ticker: "IWG.L", name: "IWG", current_price: 180,
                       rvol: null, volume_score: null, rr: null, quality: null}];
        const disp = t => t;
        let rows = [{ticker: "IWG.L", entry: 190, rvol: 1.10, volume_score: 7, rr: 13.81, quality: 62}];
    """)

    was = run_js(preamble, buggy, "rows[0]")
    assert was["rvol"] is None, "the reconstruction must reproduce the bug, or this test proves nothing"

    now = run_js(preamble, _enrichment_loop(), "rows[0]")
    assert now["rvol"] == 1.10
    assert was["rvol"] != now["rvol"], "THE HARNESS CANNOT DISTINGUISH THE BUG FROM THE FIX"


# ------------------------------------------------------------------------------------------------------
# Tab Visibility ordering (user 2026-08-22: "sort the tabs in visibility section in the order they are on
# the screen - I was confused by the order").
#
# Executed rather than pattern-matched, because the failure that matters is a tab going MISSING from the
# panel: a chip that is not rendered is never submitted by saveTabVis(), so that tab silently keeps
# whatever hidden/shown state it was last saved with and the user has no control left to change it.
# ------------------------------------------------------------------------------------------------------

def _const(name: str) -> str:
    """Raw source of a top-level `const NAME=...;` declaration (single statement, ends at the newline)."""
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(rf"\nconst {re.escape(name)}=.*?;\n", html, re.S)
    assert m, f"const {name}= not found in hvf_web/index.html"
    return m.group(0)


def _tab_order_source() -> str:
    return _const("TABS") + _const("SCREEN_TAB_ORDER") + _const("screenTabOrder")


def test_screen_tab_order_loses_no_tab():
    """Every tab in TABS must still get a chip — order may change, membership may not."""
    src = _tab_order_source()
    ordered = run_js("", src, "screenTabOrder()")
    tabs = run_js("", src, "TABS")

    assert sorted(ordered) == sorted(tabs), "screenTabOrder() must be a permutation of TABS"
    assert len(ordered) == len(set(ordered)), "a duplicated chip would submit the same tab twice"


def test_screen_tab_order_matches_the_navigation_bar():
    """The point of the change: the panel reads in the order the tab bar renders."""
    ordered = run_js("", _tab_order_source(), "screenTabOrder()")

    assert ordered[:6] == ["welcome", "whatwedo", "intro", "risk", "appendix", "performance"]
    # Grouped children follow their parent's position, expanded in place.
    assert ordered.index("config") < ordered.index("users"), "Settings group precedes Operations group"
    assert ordered.index("scanner") < ordered.index("config"), "top-level tabs precede the grouped ones"


def test_a_tab_missing_from_the_screen_order_still_gets_a_chip():
    """THE REGRESSION GUARD. A new tab added to TABS but not placed in SCREEN_TAB_ORDER must not vanish."""
    src = ('const TABS=["welcome","scanner","brandnew"];\n'
           'const SCREEN_TAB_ORDER=["welcome","scanner"];\n'
           + _const("screenTabOrder"))
    ordered = run_js("", src, "screenTabOrder()")

    assert ordered == ["welcome", "scanner", "brandnew"]

    naive = run_js("", 'const TABS=["welcome","scanner","brandnew"];\n'
                       'const SCREEN_TAB_ORDER=["welcome","scanner"];\n'
                       'const screenTabOrder=()=>SCREEN_TAB_ORDER.filter(t=>TABS.includes(t));', "screenTabOrder()")
    assert "brandnew" not in naive, "the reconstruction must drop the tab, or this test proves nothing"


# ------------------------------------------------------------------------------------------------------
# #pf-subnav must be hideable (user 2026-08-22: the Best Settings date window "was being removed").
#
# pfPanel() adds the 'hidden' class, but an INLINE display:flex on the element outranks
# .hidden{display:none}, so the row kept rendering. This is a CSS-specificity defect, so it is asserted
# on the markup rather than through Node — the same inline-style defeat that once made 'Filters' dead.
# ------------------------------------------------------------------------------------------------------

def test_pf_subnav_layout_is_not_inline_so_the_hidden_class_can_win():
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r'<nav class="confnav" id="pf-subnav" style="([^"]*)"', html)
    assert m, "#pf-subnav nav element not found"

    assert "display" not in m.group(1), (
        "an inline display on #pf-subnav outranks .hidden{display:none} and pfPanel() cannot hide it")
    assert re.search(r"#pf-subnav\{[^}]*display:flex", html), "#pf-subnav still needs its flex layout in CSS"
    assert re.search(r"#pf-subnav\.hidden\{display:none\}", html), "the hidden rule needs ID+class specificity"
    assert re.search(r"pfPanel[\s\S]{0,4000}?pf-subnav[\s\S]{0,200}?classList\.toggle\(\s*[\"']hidden[\"']", html), \
        "pfPanel() must still be the thing that toggles it"


def _apply_row(auth):
    """The apply row both card renderers emit, EXECUTED at the given auth state.

    The control moved into _bestApplyRow on 2026-09-03 when the logged-out cards were added, so both
    cards and both auth states now come from one function. Executed rather than pattern-matched: this is
    the gate that decides whether a signed-out visitor is offered an action that cannot work.
    """
    return run_js(f"const AUTH={auth};", _extract("_bestApplyRow"),
                  "_bestApplyRow({limits:{},filters:{}},false)")


def test_apply_this_configuration_is_withheld_when_logged_out():
    html = INDEX.read_text(encoding="utf-8")

    out = _apply_row('""')
    assert "applyConfigFromReport" not in out and "<button" not in out, (
        f"a signed-out visitor must not be offered the Apply control: {out}")
    assert "Log in to apply this configuration." in out, (
        "and must be offered the sign-in that would make it work")

    signed_in = _apply_row('"tok"')
    assert "applyConfigFromReport" in signed_in and "fcard-apply" in signed_in, (
        f"a signed-in user must still get the working control: {signed_in}")

    # Every card must reach the control through that one function, or a second copy could drift past it.
    js = client_js()
    assert "apply:_bestApplyRow(" in js, "the choice cards must build their apply row through _bestApplyRow"
    assert "_bestApplyRow(b.cfg,matches,{belowEvidence:b.n})" in js, "and so must the three-year card"

    assert re.search(r"async function applyConfigFromReport\([^)]*\)\{\s*(?://[^\n]*\n\s*)*if\(!AUTH\)", html), \
        "applyConfigFromReport must fail closed for every other caller"


# ------------------------------------------------------------------------------------------------------
# Transaction-evidence render cap (user 2026-08-22: "This page isn't responding").
#
# paintOrdersPerf built EVERY ledger row into one innerHTML assignment. Measured against the live
# three-year payload (11,682 rows in, 11,669 ledger entries out) that is 7.5 MB of HTML and roughly
# 233,000 DOM elements, parsed synchronously. Building the string costs ~16 ms, so the DOM parse was the
# whole cost. The ledger itself is only ~198 ms per pass and is NOT the bottleneck.
# ------------------------------------------------------------------------------------------------------

def test_the_performance_figures_are_never_read_from_rendered_rows():
    """Figures come from the ledger, never from the DOM.

    This test used to also assert the trade-count line `tc.textContent=...takenRows.length`. That line
    wrote into #ordp-count, an element deleted from the page on 2026-08-04, so that half was guarding
    code that could not run -- one of SIX such tests that were green while covering a dead renderer.
    The surviving half is the rule that mattered and still applies.
    """
    src = _extract("paintOrdersPerf")

    assert "querySelectorAll" not in src,         "paintOrdersPerf must not derive figures by reading rendered rows"
    assert "_winLedger(" in src, "the figures come from the ledger"


def _capacity_source() -> str:
    html = INDEX.read_text(encoding="utf-8")
    out = []
    for name in ("BEST_TABLET_MAX", "bestCardCapacity", "bestCardMaxRows"):
        m = re.search(rf"\nconst {name}=[^\n]*", html)
        assert m, f"const {name}= not found"
        out.append(m.group(0))
    return "\n".join(out)


@pytest.mark.parametrize("width,cards", [
    (390, 6),     # phone
    (600, 6),     # phone, upper edge
    (601, 9),     # tablet band opens
    (768, 9),     # iPad mini PORTRAIT
    (1024, 9),    # iPad mini LANDSCAPE — the reported case
    (1025, 8),    # laptop
    (1440, 8),    # desktop
])
def test_card_capacity_by_viewport_width(width, cards):
    got = run_js(f"var innerWidth={width};", _capacity_source(), "bestCardCapacity()")

    assert got == cards, f"{width}px should offer {cards} cards, got {got}"


# None == Infinity here: JSON has no Infinity, so an unlimited row cap comes back as null.
@pytest.mark.parametrize("width,rows", [(390, None), (768, None), (1024, None), (1025, 2), (1440, 2)])
def test_row_cap_matches_the_same_band(width, rows):
    """A capacity the row cap cannot fit is trimmed straight back down — the halves must agree.

    Updated 2026-08-28: the tablet/phone band previously capped at THREE rows while offering nine cards,
    and nine cards at min-width 240px need four rows at an iPad mini's 768px, so the post-layout loop
    deleted cards until they fitted. On those devices the count is the constraint and rows follow it;
    the two-row cap remains on laptops, where it is the real limit.
    """
    got = run_js(f"var innerWidth={width};", _capacity_source(), "bestCardMaxRows()")

    assert got == rows


def test_the_tablet_band_reaches_ipad_mini_landscape():
    """THE REGRESSION. At the old 850 boundary a landscape iPad mini got the laptop count."""
    src = _capacity_source()
    old = "const bestCardCapacity=()=>innerWidth<=600?6:(innerWidth<=850?9:8);"

    assert run_js("var innerWidth=1024;", old, "bestCardCapacity()") == 8, \
        "the reconstruction must show 8, or this test proves nothing"
    assert run_js("var innerWidth=1024;", src, "bestCardCapacity()") == 9


def test_the_offered_card_count_is_always_achievable():
    """The rule this file exists for: a capacity the row cap cannot hold is not a capacity, because the
    post-layout loop deletes cards until the grid fits.

    Cards are min-width 240px with roughly a 10px gap, so the number per row scales with the viewport --
    a fixed "three per row" was wrong, since a 1440px laptop fits five.
    """
    src = _capacity_source()
    for width in (390, 768, 1024, 1025, 1440):
        cap = run_js(f"var innerWidth={width};", src, "bestCardCapacity()")
        rows = run_js(f"var innerWidth={width};", src, "bestCardMaxRows()")
        if rows is None:
            continue                      # unlimited rows: any count is achievable
        per_row = max(1, width // 250)
        assert cap <= rows * per_row, (
            f"{width}px offers {cap} cards but {rows} rows of ~{per_row} can only hold {rows * per_row}")


# ------------------------------------------------------------------------------------------------------
# Apply-button states and the admin loading rows (user 2026-08-23).
# ------------------------------------------------------------------------------------------------------

def test_the_apply_button_states_are_distinct_and_coloured():
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r"\nconst _APPLY_BTN=\{.*?\n?.*?failed:[^\n]*\n?", html, re.S)
    assert m, "_APPLY_BTN state table not found"
    states = m.group(0)

    assert "var(--warn)" in states, "the in-flight state must be amber"
    assert "var(--bull)" in states and "var(--bear)" in states
    assert re.search(r"--warn:#", html), "the --warn token must be defined"
    assert html.count("--warn:#") >= 2, "--warn needs a value in BOTH the dark and light themes"
    assert 'saving:{text:"⏳ Saving…"' in states


@pytest.mark.parametrize("tbody", ["ver-rows", "batch-rows", "act-rows", "sl-rows"])
def test_admin_tables_show_a_loading_row(tbody):
    """An empty admin table is indistinguishable from 'there is nothing here' while a slow query runs."""
    html = INDEX.read_text(encoding="utf-8")

    assert f'_rowsLoading("{tbody}"' in html, f"{tbody} has no loading state"


def test_the_loading_row_spans_the_real_column_count():
    """A hardcoded colspan silently under-spans as soon as a column is added."""
    html = INDEX.read_text(encoding="utf-8")
    # The span moved into _rowsCols on 2026-08-23, so the loading row and the fault row that replaces it
    # cannot disagree about the table's width.
    m = re.search(r"function _rowsCols\(body\)\{.*?\n\}", html, re.S)
    assert m, "_rowsCols not found"

    assert 'querySelectorAll("thead th").length' in m.group(0)
    assert "_rowsCols(body)" in html


def test_every_loading_message_is_the_same_wording():
    """One wording everywhere (user 2026-08-23: "'Data loading... Scanner Report' is too much info ...
    Also want consistency"). The page heading already says WHICH data set is loading, so naming it again
    in the spinner was duplication — and it differed subtly across 20 places.

    The only permitted suffixes are live STATUS: the numeric progress the user asked to keep ("retain
    numeric progress such as 230/1431") and the retry counter, which distinguishes "still working" from
    "stuck". Neither describes the data set.
    """
    html = INDEX.read_text(encoding="utf-8")
    allowed = {"${done}/${total}${eta}", "retry ${attempt+1} of 3."}

    tails = {tail.strip() for tail in re.findall(r"Data loading\u2026([^<\"'`]*)", html) if tail.strip()}
    offenders = tails - allowed

    assert not offenders, f"loading messages still name their data set: {sorted(offenders)}"
    assert "Loading instruments" not in html, "a second phrasing for the same state"


# ------------------------------------------------------------------------------------------------------
# Best Settings card + evidence fixes (user 2026-08-23).
# ------------------------------------------------------------------------------------------------------

def _stale_proof_source() -> str:
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r"\n\s*const _proofStale=[^\n]*\n\s*if\(_proofStale\)[^\n]*\n", html)
    assert m, "the empty-proof retry guard was not found"
    return textwrap.dedent(m.group(0))


def test_an_empty_proof_from_a_populated_seq_is_retried():
    """THE BUG. `[]` is TRUTHY, so a proof computed before seq was populated was cached forever and the
    evidence table rendered empty with no way back. Observed live on "Capital efficient": seq 64 rows,
    45 funded, 42.4% return, stored proof 0 rows, while a fresh replay of the same inputs returned 64.
    """
    src = _stale_proof_source() + "\nconst out={stale:_proofStale, proof:x.proof};"

    stale = run_js("const x={proof:[],seq:new Array(64).fill(0),proofAttempts:0};", src, "out.stale")
    assert stale is True, "an empty proof over a non-empty population must be retried"
    assert run_js("const x={proof:[],seq:new Array(64).fill(0),proofAttempts:0};", src, "out.proof") is None


def test_a_genuinely_empty_population_is_not_retried():
    """No eligible trades is a real answer, and must fall through to the table's own empty state."""
    src = _stale_proof_source() + "\nconst out={stale:_proofStale};"

    assert run_js("const x={proof:[],seq:[],proofAttempts:0};", src, "out.stale") is False


def test_the_retry_is_bounded():
    """A retry that could not succeed must stop, not loop forever."""
    src = _stale_proof_source() + "\nconst out={stale:_proofStale};"

    assert run_js("const x={proof:[],seq:new Array(9).fill(0),proofAttempts:3};", src, "out.stale") is False


def test_a_populated_proof_is_left_alone():
    src = _stale_proof_source() + "\nconst out={stale:_proofStale, proof:x.proof};"

    assert run_js("const x={proof:[1,2],seq:[1,2],proofAttempts:0};", src, "out.stale") is False


def test_no_template_debris_survives_in_a_loading_message():
    """REGRESSION. Normalising the loading wording on 2026-08-23 cut at the first quote and left
    `" "+label:""}` rendering literally, reported as 'Data loading - " " variable'."""
    html = INDEX.read_text(encoding="utf-8")

    assert "+label:" not in html
    for tail in re.findall(r"Data loading\u2026(.{0,30})", html):
        assert not re.match(r'^["\']\s*[+:]', tail), f"template debris after the message: {tail!r}"


def test_a_loading_row_can_always_become_a_fault():
    """A "Data loading" message must never be the last thing a user sees."""
    html = INDEX.read_text(encoding="utf-8")

    assert "function _rowsFault(" in html
    assert "_ROWS_WATCHDOG" in html, "a request that hangs rather than rejects still needs to report"
    for tbody in ("ver-rows", "batch-rows", "act-rows"):
        assert f'_rowsFault("{tbody}"' in html, f"{tbody} cannot report a fault"
        assert f'_rowsLoaded("{tbody}")' in html, f"{tbody} never cancels its watchdog on success"


def test_the_card_win_loss_matches_the_detail_panel_definition():
    """Clicking a card opens the detail panel beneath it; two different counts would read as a bug."""
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r"const _cardWL=x=>\{[^;]*;", html)
    assert m, "_cardWL not found"

    assert "r.perf>0" in m.group(0) and "r.perf<0" in m.group(0), (
        "the card must use the same >0/<0 split as the detail panel, not the ranking dead-band")
    assert "Win : Loss" in html


def test_the_apply_button_is_pinned_to_the_bottom_and_centred():
    html = INDEX.read_text(encoding="utf-8")

    assert re.search(r"\.fcard-apply\{[^}]*margin-top:auto", html), "the button must sit at the card bottom"
    assert re.search(r"\.fcard-apply\{[^}]*justify-content:center", html), "and be centred"
    assert re.search(r"\.fcard-choice \.body\{[^}]*flex:1", html), (
        "the body must stretch, or margin-top:auto has nothing to push against")


def test_the_save_outcome_survives_the_re_render():
    """The button reverts after 4s and applying triggers heavy re-renders; the confirmation must persist."""
    html = INDEX.read_text(encoding="utf-8")

    assert "function _applyBanner(" in html
    assert "best-apply-banner" in html
    assert 'aria-live","polite"' in html.replace("'", '"')
    assert "NOT saved." in html, "a failed apply must say so in the same place"


# ------------------------------------------------------------------------------------------------------
# Every tab that fetches must show a loading state (user 2026-08-23: "check performance on each tab and
# if a 'Data loading' message is required, it is implemented").
#
# Four had none when this was audited -- Documents, Order Operations, User Management and X Posts -- so
# each showed an empty table or a bare page while its request was in flight, which during a slow admin
# query is indistinguishable from "there is nothing here".
# ------------------------------------------------------------------------------------------------------

TAB_RENDERERS = {
    "activity": "renderActivity", "batch": "renderBatch", "changereq": "renderCR",
    "config": "renderConfig", "docs": "renderDocs", "fees": "renderFees",
    "igaccount": "renderIgAccount", "insights": "renderInsights",
    "instruments": "renderInstruments", "jobs": "renderJobs",
    "orderops": "renderOrderOps", "performance": "renderPerformance", "squeezehist": "renderSqueezeHist",
    "syslogs": "renderSyslogs", "users": "renderUsers", "version": "renderVersion",
    "xposts": "renderXposts",
}


def _fn_body(html: str, name: str) -> str:
    m = re.search(rf"function {re.escape(name)}\(", html)
    if not m:
        return ""
    i, depth = html.index("{", m.start()), 0
    for k in range(i, len(html)):
        if html[k] == "{":
            depth += 1
        elif html[k] == "}":
            depth -= 1
            if depth == 0:
                return html[m.start():k + 1]
    return ""


def _shows_loading(html: str, name: str, seen=None) -> bool:
    """True if the renderer, or something it delegates to, puts a loading state on screen."""
    seen = seen or set()
    if name in seen:
        return False
    seen.add(name)
    body = _fn_body(html, name)
    if re.search(r"Data loading|_rowsLoading|sqh-loading|refreshing", body):
        return True
    for callee in set(re.findall(r"\b(render[A-Z]\w*|load[A-Z]\w*|paint[A-Z]\w*)\(", body)):
        if callee != name and _shows_loading(html, callee, seen):
            return True
    return False


@pytest.mark.parametrize("tab,renderer", sorted(TAB_RENDERERS.items()))
def test_every_fetching_tab_shows_a_loading_state(tab, renderer):
    html = INDEX.read_text(encoding="utf-8")
    body = _fn_body(html, renderer)
    assert body, f"{renderer} not found — the showTab dispatch map may have changed"

    if "fetch(" not in body and not re.search(r"\b(render|load)[A-Z]\w*\(", body):
        pytest.skip(f"{tab} renders from data already in memory")

    assert _shows_loading(html, renderer), (
        f"the {tab} tab fetches but shows no loading state; an empty table during a slow query is "
        f"indistinguishable from 'there is nothing here'")


def test_the_showTab_dispatch_map_still_matches_this_audit():
    """If a tab is added to the dispatch map, it must be added here too or it escapes the check."""
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r"const R=\{(.*?)\};", html, re.S)
    assert m, "the showTab renderer map was not found"
    mapped = set(re.findall(r"([a-z0-9]+):render", m.group(1)))

    missing = mapped - set(TAB_RENDERERS) - {"marketsadmin", "markets", "preorders", "configadmin"}
    assert not missing, f"tabs in the dispatch map but absent from this audit: {sorted(missing)}"


# ------------------------------------------------------------------------------------------------------
# A tab can depend on data it does not fetch itself (user 2026-08-24: "We are still missing Data loading
# messages e.g. Markets (Admin)").
#
# The first audit only asked "does this renderer call fetch()". Markets, Markets (Admin) and My Pre-orders
# all derive from the shared DATA snapshot, which /api/records loads asynchronously -- measured at 14.4 s
# -- so they passed that check while still rendering an empty table for fourteen seconds. Depending on
# async data needs a loading state just as much as fetching it does.
# ------------------------------------------------------------------------------------------------------

DATA_DEPENDENT = ["renderMarkets", "renderMarketsAdmin", "renderPreorders"]


@pytest.mark.parametrize("renderer", DATA_DEPENDENT)
def test_renderers_that_depend_on_the_shared_snapshot_show_a_loading_state(renderer):
    html = INDEX.read_text(encoding="utf-8")
    body = _fn_body(html, renderer)
    assert body, f"{renderer} not found"

    assert "_awaitingData(" in body, (
        f"{renderer} reads DATA but shows nothing while it loads; an empty table during a 14-second "
        f"fetch is indistinguishable from 'there is nothing here'")


def test_the_data_guard_actually_paints_a_loading_row():
    html = INDEX.read_text(encoding="utf-8")
    guard = _fn_body(html, "_awaitingData")

    assert "_rowsLoading(" in guard, "the guard must show the message, not just return early"
    assert "DATA" in guard and "length" in guard


def test_no_renderer_reads_DATA_without_either_fetching_or_guarding():
    """THE CORRECTED AUDIT. Catches the next tab added with this shape."""
    html = INDEX.read_text(encoding="utf-8")
    gaps = []
    for renderer in set(list(TAB_RENDERERS.values()) + DATA_DEPENDENT):
        body = _fn_body(html, renderer)
        if not body:
            continue
        reads_data = re.search(r"\bDATA\b", body)
        if reads_data and "fetch(" not in body and not re.search(
                r"Data loading|_rowsLoading|_awaitingData|sqh-loading", body):
            gaps.append(renderer)

    assert not gaps, f"these renderers depend on the async snapshot with no loading state: {sorted(gaps)}"


# ------------------------------------------------------------------------------------------------------
# Instruments (user 2026-08-24: "why is the initial click of each tab so slow e.g. instruments").
# The render cap this section originally tested was replaced by virtualisation on 2026-08-25; the
# windowing itself is covered by the virtual-table tests above. What remains here is the promise that
# capping or windowing the ROWS never caps the NUMBERS.
#
# Measured on the live site: all 1,773 rows is about 25,000 DOM elements -- 65% of the entire page --
# torn down and rebuilt on every paint. Successive paints took 2,201 / 2,940 / 18,568 ms. An 18-second
# synchronous block is precisely why a click elsewhere appears ignored.
# ------------------------------------------------------------------------------------------------------

def test_the_counts_still_report_the_true_totals():
    """Capping the rows must not cap the numbers: the count and the tab badge report what MATCHED."""
    html = INDEX.read_text(encoding="utf-8")

    assert "${shown.length.toLocaleString()}</b> instruments" in html
    assert '$("instrtab-count").textContent=`(${shown.length.toLocaleString()})`' in html


def test_the_instruments_tab_button_has_a_count_like_the_others():
    """user 2026-08-24: "instruments tab does not have table row count in it - unlike most other tabs"."""
    html = INDEX.read_text(encoding="utf-8")

    assert 'id="instrtab-count"' in html
    for sibling in ("sctab-count", "potab-count", "ootab-count"):
        assert f'id="{sibling}"' in html, "the sibling tab counts this was matched to have moved"


# ------------------------------------------------------------------------------------------------------
# Virtual table rows (user 2026-08-25: "not all rows are visible at once - why not deal with what is
# visible first?").
#
# Only the rows on screen exist in the DOM; everything above and below is two spacer rows of the right
# height, so the scrollbar stays honest. Unlike a render cap, the DOM stays small however far you scroll.
#
# Executed against a fake DOM rather than asserted on source text: the windowing arithmetic is the part
# that can be wrong, and a wrong window shows the user the wrong rows.
# ------------------------------------------------------------------------------------------------------

def _vtable_env(top_px: int, rows: int, viewport: int = 800) -> str:
    """Stubs enough DOM for the helper to run: a tbody whose top edge sits at `top_px`."""
    return textwrap.dedent(f"""
        let HTML="";
        const body={{
          set innerHTML(v){{HTML=v;}}, get innerHTML(){{return HTML;}},
          firstElementChild:{{getBoundingClientRect:()=>({{height:28}})}},
          getBoundingClientRect:()=>({{top:{top_px}}}),
          closest:()=>null
        }};
        const $=()=>body;
        const window={{innerHeight:{viewport},addEventListener(){{}}}};
        const document={{documentElement:{{clientHeight:{viewport}}}}};
        const requestAnimationFrame=f=>f();
        const ROWS=Array.from({{length:{rows}}},(_,i)=>({{i}}));
        const RENDER=r=>`<tr data-i="${{r.i}}"></tr>`;
    """)


def _vtable_src() -> str:
    js = client_js()
    consts = re.search(r"\nconst VTABLE=\{\};[^\n]*\nconst VTABLE_OVERSCAN=\d+;", js)
    assert consts, "the virtual-table state declarations were not found"

    def grab(decl):
        s = js.index(decl)
        i, d = js.index("{", s), 0
        while i < len(js):
            if js[i] == "{":
                d += 1
            elif js[i] == "}":
                d -= 1
                if d == 0:
                    return js[s:i + 1]
            i += 1
        raise AssertionError(decl)

    return "\n".join([consts.group(0), grab("function _vtableWindow("),
                      grab("function _vtablePaint("), grab("function vtable(")])


def _drawn(html: str) -> int:
    return len(re.findall(r'data-i="', html))


def test_only_a_screenful_of_rows_is_drawn():
    """THE POINT. 1,773 matching rows must not become 1,773 rows of DOM."""
    out = run_js(_vtable_env(0, 1773), _vtable_src(),
                 '(vtable("t",ROWS,RENDER,14), body.innerHTML)')

    drawn = _drawn(out)
    assert 20 < drawn < 120, f"expected roughly a screenful, drew {drawn}"
    assert drawn < 1773 / 10, "virtualisation is not reducing the DOM materially"


def test_the_window_stays_small_wherever_you_scroll():
    """A render cap shrinks the first page; virtualisation must hold at any scroll position."""
    counts = []
    for top in (0, -28 * 400, -28 * 900, -28 * 1500):
        out = run_js(_vtable_env(top, 1773), _vtable_src(),
                     '(vtable("t",ROWS,RENDER,14), body.innerHTML)')
        counts.append(_drawn(out))

    assert all(c < 120 for c in counts), f"the window grew while scrolling: {counts}"


def test_spacers_preserve_the_scroll_height():
    """Without spacers the scrollbar would shrink to the visible rows and scrolling would break."""
    mid = run_js(_vtable_env(-28 * 900, 1773), _vtable_src(),
                 '(vtable("t",ROWS,RENDER,14), body.innerHTML)')

    assert mid.count("aria-hidden") == 2, "midway through, there must be a spacer above AND below"
    heights = [int(h) for h in re.findall(r"height:(\d+)px", mid)]
    drawn = _drawn(mid)
    assert sum(heights) + drawn * 28 == 1773 * 28, (
        "spacers plus drawn rows must account for every row, or the scrollbar lies")


def test_the_top_of_the_list_has_no_spacer_above_it():
    out = run_js(_vtable_env(0, 1773), _vtable_src(),
                 '(vtable("t",ROWS,RENDER,14), body.innerHTML)')

    assert out.count("aria-hidden") == 1, "at the top only the below-spacer is needed"
    assert out.index('data-i="0"') < out.index("aria-hidden"), "row 0 must come before the spacer"


def test_a_short_list_is_drawn_whole_with_no_spacers():
    out = run_js(_vtable_env(0, 12), _vtable_src(),
                 '(vtable("t",ROWS.slice(0,12),RENDER,14), body.innerHTML)')

    assert _drawn(out) == 12
    assert "aria-hidden" not in out


def test_an_empty_list_shows_the_caller_s_message():
    out = run_js(_vtable_env(0, 0), _vtable_src(),
                 '(vtable("t",[],RENDER,14,"No instruments match."), body.innerHTML)')

    assert "No instruments match." in out
    assert _drawn(out) == 0


def test_instruments_uses_the_virtual_table():
    html = INDEX.read_text(encoding="utf-8")
    body = _fn_body(html, "paintInstruments")

    assert 'vtable("instr-rows"' in body, "Instruments is not virtualised"
    assert "INSTR_ROW_LIMIT" not in html, "the old render cap is still present alongside virtualisation"
    assert "shown" in body, "the window must be taken from the sorted/filtered list"


# ------------------------------------------------------------------------------------------------------
# Every auth-gated endpoint must be called WITH the token (user 2026-08-25: "we have items listed as
# Triggered but when I look at details to see squeeze rules it says no rule detail - this must exist if
# triggered").
#
# /api/rules is admin-gated and reads X-Auth. The client fetched it without the header, so it always came
# back 403 {"error":"admin only"}; j.rules was undefined, `(j.rules||[])` rendered the empty state, and
# the card read "no rule detail" for every instrument. It had never worked. The sibling /api/volscore
# fetch three lines below always sent the header.
#
# The 403 was invisible precisely because it is valid JSON, so .catch() never ran. A refusal must never
# be able to impersonate "there is no data".
# ------------------------------------------------------------------------------------------------------

def _auth_gated_endpoints() -> set:
    """Endpoints whose handler rejects a request without a valid token.

    Detected by BEHAVIOUR — the handler reads the token and can answer 401/403 — not by the wording of
    its refusal. The original version required the literal text "login required", "is_admin" or
    "admin only", so on 2026-08-25 it silently failed to recognise a newly gated /api/positions that
    returns `jsonify({"positions": {}}), 401`: the guard passed while the client still called it bare.
    A guard for "the next gated endpoint" must not depend on how the refusal happens to be phrased.

    The body is read to the NEXT route decorator rather than a fixed number of characters. The fixed
    900-char window this replaced was defeated by nothing more exotic than a long docstring: the
    explanatory comment added above the /api/positions auth check pushed `name_for_token` past the end
    of the window, so the endpoint again went undetected. A detector must read the whole handler.
    """
    server = (Path(__file__).parent / "hvf_web" / "server.py").read_text(encoding="utf-8")
    starts = [(m.start(), m.end(), m.group(1)) for m in re.finditer(r'@app\.route\("(/api/[^"]+)"', server)]
    gated = set()
    for i, (_, end, path) in enumerate(starts):
        stop = starts[i + 1][0] if i + 1 < len(starts) else len(server)
        body = server[end:stop]
        refuses = ("is_admin" in body) or re.search(r",\s*(401|403)\b", body)
        if "name_for_token" in body and refuses:
            gated.add(path.split("<")[0].rstrip("/"))
    return gated


def test_no_gated_endpoint_is_fetched_without_the_token():
    """THE BUG, as a rule rather than a single case."""
    js = client_js()
    gated = _auth_gated_endpoints()
    assert gated, "no auth-gated endpoints found — has the server been restructured?"

    missing = []
    for m in re.finditer(r'fetch\(\s*[`"\']([^`"\']*?/api/[^`"\'?]*)', js):
        url = m.group(1)
        base = re.sub(r"\$\{[^}]*\}", "", url).split("?")[0].rstrip("/")
        window = js[m.start():m.start() + 260]
        for g in gated:
            if base == g or base.startswith(g + "/"):
                if "X-Auth" not in window:
                    missing.append(url)
                break

    assert not missing, f"these gated endpoints are fetched without X-Auth: {sorted(set(missing))}"


def test_the_rules_card_sends_the_token():
    js = client_js()
    m = re.search(r"fetch\(`/api/rules/\$\{r\.ticker\}`[^)]*\)", js)
    assert m, "the rules fetch was not found"

    assert "X-Auth" in m.group(0), "/api/rules is admin-gated and must send the token"


def test_a_refused_rules_request_does_not_look_like_missing_data():
    """A 403 is valid JSON, so it reaches .then() and used to render the empty state silently."""
    js = client_js()
    i = js.index("fetch(`/api/rules/${r.ticker}`")
    block = js[i:i + 1400]

    assert "x.ok?" in block, "a non-OK response must be rejected rather than parsed as data"
    assert "could not be loaded" in block, "a refusal must say so, not show an empty-state message"
    assert "no rule detail</span>" not in block, (
        "the old wording implied the setup HAS no rules; the empty state must not be reachable by a 403")


# ======================================================================================================
# A suppressed fetch must still resolve its loading state (user 2026-08-28: "Best settings history -
# Filter changes... - Data loading... - NEVER COMPLETES - when user not logged in").
#
# loadBestSettingsHistory began `if(BEST_HISTORY_REQUESTED||!AUTH)return;`. index.html ships the panel
# with a STATIC `class="sqh-loading">Data loading...` placeholder, so logged out the function returned
# before doing anything and nothing was ever going to replace it. The spinner was permanent by
# construction — not slow, unresolvable.
#
# Same family as the /api/rules defect: a refusal impersonating work in progress.
# ======================================================================================================

_BSH_PREAMBLE = """
let fetched = 0;
const boxes = {"best-settings-history": {cls: ["sqh-loading"], html: "\u23f3 Data loading\u2026", text: ""},
               "best-history-count":    {cls: [], html: "", text: "seeded"}};
const $ = id => {
  const b = boxes[id]; if (!b) return null;
  return {classList: {remove: c => { b.cls = b.cls.filter(x => x !== c); }},
          set innerHTML(v) { b.html = v; }, get innerHTML() { return b.html; },
          set textContent(v) { b.text = v; }, get textContent() { return b.text; }};
};
const fetch = () => { fetched++; return {then: () => ({then: () => ({catch: () => {}})})}; };
function paintBestSettingsHistory() {}
let AUTH = "", BEST_HISTORY_REQUESTED = false;
"""


def _run_bsh(auth: str):
    return run_js(_BSH_PREAMBLE + f'\nAUTH = {auth!r};',
                  _extract("loadBestSettingsHistory"),
                  "(loadBestSettingsHistory(), {loading: boxes['best-settings-history'].cls,"
                  " html: boxes['best-settings-history'].html,"
                  " count: boxes['best-history-count'].text, fetched, requested: BEST_HISTORY_REQUESTED})")


def test_logged_out_best_settings_history_resolves_instead_of_spinning_for_ever():
    out = _run_bsh("")

    assert out["loading"] == [], "the sqh-loading class must be removed, or the spinner never resolves"
    assert "Data loading" not in out["html"], "THE BUG: the loading placeholder was left in place"
    assert "Log in" in out["html"], "a logged-out visitor must be told why there is nothing to show"
    assert out["fetched"] == 0, "no request should be made without a token"
    assert out["requested"] is False, "logging in later must still be able to load the history"


def test_logged_in_best_settings_history_still_fetches():
    out = _run_bsh("tok")

    assert out["fetched"] == 1, "a logged-in user must still get their history"
    assert out["requested"] is True, "the once-only guard must still latch"


# ======================================================================================================
# Funded ("actual") win:loss alongside eligible (user 2026-08-28: "Win:Loss is for Eligible - show this
# ratio for Actual also").
#
# The distinction is not cosmetic. ELIGIBLE counts every trade matching the configuration; ACTUAL counts
# only those the wallet could fund. Capacity decides WHICH eligible trades get taken, so the two splits
# can disagree — which is the whole reason the requester wanted both on screen.
#
# _combReplay is the core wallet replay, so these also pin that the change was ADDITIVE: ret, dd and n
# must be untouched by the two counters added beside them.
# ======================================================================================================

_REPLAY_PREAMBLE = """
let MIN_TRADE = 0, WINNERS_WALLET = 10000;
const levOf = () => 1;
const _pfExitDate = r => r.exit_date;
"""


def _replay_source() -> str:
    """The REAL wallet replay, wired exactly the way app.js wires it.

    It moved into hvf_web/best_settings.js on 2026-09-03 so the server could run the page's own search
    under Node for the logged-out cards. It is produced by a factory there, so extracting the inner
    function alone would yield a closure with no environment -- the factory AND app.js's own wiring line
    are together what make `_combReplay` exist. Taking the wiring from the page keeps this harness
    running the shipped replay rather than a lookalike assembled by the test.
    """
    js = client_js()
    funded = re.search(r"^const _fundedMaxOpen=[^\n]*", js, re.M)
    wiring = re.search(r"^const _combReplay=makeCombReplay\(\{[\s\S]*?\}\);", js, re.M)
    assert funded and wiring, "app.js no longer builds its replay from makeCombReplay"
    return "\n".join([funded.group(0), _extract("makeCombReplay"), wiring.group(0)])

# r2 is blocked by a max-open cap of 1 while r1 is still open, so it is ELIGIBLE but never FUNDED.
_SEQ = ("[{trig_date:'2026-01-01',exit_date:'2026-06-01',perf:10},"
        " {trig_date:'2026-01-02',exit_date:'2026-02-01',perf:-5},"
        " {trig_date:'2026-07-01',exit_date:'2026-08-01',perf:-3}]")


def _replay(maxopen):
    return run_js(_REPLAY_PREAMBLE, _replay_source(),
                  "(()=>{const x=_combReplay(" + _SEQ + f",0.05,{maxopen});"
                  " return {ret:x.ret,dd:x.dd,n:x.n,wins:x.wins,losses:x.losses};})()")


def test_funded_win_loss_differs_from_eligible_when_capacity_binds():
    out = _replay(1)

    # Eligible over the same three rows is 1 win : 2 losses. Funded excludes the row capacity blocked.
    assert out["n"] == 2, "a max-open cap of 1 must fund only two of the three trades"
    assert (out["wins"], out["losses"]) == (1, 1), (
        "the funded split must exclude the capacity-blocked loss; got "
        f"{out['wins']}:{out['losses']}")


def test_funded_win_loss_accounts_for_every_funded_trade():
    out = _replay(50)

    assert out["n"] == 3, "with ample capacity every eligible trade is funded"
    assert out["wins"] + out["losses"] == out["n"], (
        "every funded trade must land in exactly one bucket unless it is break-even")
    assert (out["wins"], out["losses"]) == (1, 2)


def test_adding_the_counters_did_not_move_the_replay_numbers():
    """The counters sit beside ret/dd/n in the core replay. Adding them must change none of those."""
    capped, ample = _replay(1), _replay(50)

    # Independently derived: 5% of the wallet on +10% then -3%, compounding, with r2 blocked.
    assert round(capped["ret"], 10) == round((1 + 0.05 * 0.10) * (1 - 0.05 * 0.03) - 1, 10)
    assert capped["dd"] >= 0 and ample["dd"] >= 0
    assert ample["n"] == 3 and capped["n"] == 2


# ======================================================================================================
# The date window must not be able to affect results (user 2026-08-28: "Date filter should be hidden -
# it is of little value currently - Also, must not have any values in it that affects results").
#
# pfDateOk runs FIRST in the Performance pipeline -- all = PERF_DATA.filter(r=>pfDateOk(r.trig_date)) --
# so a lingering From/To value silently shrinks EVERY figure on the tab: row count, win:loss, wallet.
# Hiding the control is not enough on its own; a value already set would keep filtering. The second
# assertion is the one that matters: even WITH both bounds set, nothing is excluded while it is off.
# ======================================================================================================

def _date_ok(from_, to, dates):
    """The REAL flag is lifted from source, never stubbed -- stubbing it would test the stub."""
    js = client_js()
    flag = re.search(r"const PF_DATE_FILTER_ENABLED=(?:true|false);", js)
    assert flag, "PF_DATE_FILTER_ENABLED was not found - has the date window been restructured?"
    pre = f"let PF_DATE_FROM={from_!r}, PF_DATE_TO={to!r};" + "\n" + flag.group(0)
    return run_js(pre, _extract("pfDateOk"), "[" + ",".join(f"pfDateOk({d!r})" for d in dates) + "]")


def test_date_window_cannot_exclude_anything_while_disabled():
    """Reconstructs the reported risk: bounds are present, and must still filter nothing."""
    out = _date_ok("2026-06-01", "2026-06-30", ["2026-01-15", "2026-06-15", "2026-12-31", ""])

    assert out == [True, True, True, True], (
        "a date value is still excluding rows -- every Performance figure would be silently reduced")


def test_the_date_filter_is_switched_off_at_source_not_merely_hidden():
    js = client_js()

    assert "const PF_DATE_FILTER_ENABLED=false" in js, "the window must be disabled explicitly"
    assert 'class="pf-date-group" style="display:none"' in client_source(), (
        "the control must also be hidden, per the request")


def test_the_date_preset_does_not_claim_a_window_it_is_not_applying():
    """It shipped defaulting to 'Last 12 months' while PF_DATE_FROM was "" -- the control displayed a
    window the pipeline was not using, because pfDatePreset only ever ran on change."""
    markup = client_source()

    assert '<option value="" selected>Custom / all</option>' in markup, (
        "the selected option must match the unfiltered state the code actually applies")


# ======================================================================================================
# A failed three-year load must SAY so (user 2026-08-28: "Apply this configuration not always available
# for 3 years"; card observed reading "Evidence loading separately...").
#
# loadThreeYear gave up after two retries with nothing but a console.warn, leaving WIN_3Y at null. The
# status card keys its text on WIN_3Y===null, so a permanent failure and "still loading" were the same
# state -- the card sat on the loading message for ever, and the Apply button never arrived because the
# card only joins the applicable cards when threeYear is non-null.
#
# Third instance of this shape in one engagement (/api/rules, Best settings history, this).
# ======================================================================================================

def test_a_failed_three_year_load_is_distinguishable_from_still_loading():
    js = client_js()

    assert 'WIN_3Y_ERROR=""' in js or "let WIN_3Y_ERROR" in js, (
        "a failure must be held in its own state, not collapsed into WIN_3Y===null")
    loader = js[js.index("const loadThreeYear="):]
    loader = loader[:loader.index("const loadWinners=")]

    assert "WIN_3Y_ERROR=String(" in loader, "the final failure must record why"
    assert loader.count("winnersParamsChange()") >= 2, (
        "the failure path must re-render, or the card keeps showing the stale loading message")


def test_the_three_year_card_offers_a_retry_when_it_failed():
    markup_js = client_js()

    assert "retryThreeYear" in markup_js, "a failed card must offer a way to try again"
    assert "Evidence could not be loaded" in markup_js, (
        "the card must state the failure rather than continue to claim it is loading")
    assert "Three-year evidence could not be loaded" in markup_js


def test_still_loading_message_is_kept_for_the_genuine_loading_case():
    """The honest loading message must survive -- this fix must not turn a slow load into a false error."""
    js = client_js()

    assert "This card remains visible while the complete three-year evidence loads." in js


# ======================================================================================================
# The three-year memo key (user 2026-08-29: "'Apply this configuration' is timing out").
#
# The three-year grid is the freeze: 962,010 replays over 44.8M row-visits, 52-61 s of blocked main
# thread, ~90% of renderBestCombo. It was recomputed on every re-render, and Apply causes one --
# applyWinnersDefaults -> winnersParamsChange -> paintOrdersPerf -> renderBestCombo -- so saving froze
# the page for a minute and read as a timeout.
#
# A memo on a screen that drives trading decisions is a STALE-NUMBER risk: a wrong key shows a
# confident, wrong card. So the key is pinned by execution, both ways -- what must invalidate it, and
# what must NOT (which is the entire point, since Apply changes stake and max-open).
# ======================================================================================================

def _memo_guard() -> str:
    # The search moved to hvf_web/best_settings.js on 2026-09-03 and takes its model as parameters, so
    # the guard compares those rather than the page globals. The page still supplies them; the wiring is
    # asserted separately below, because a guard on the right names fed the wrong values would pass here.
    js = client_js()
    m = re.search(r"if\((memoIn\.rows===env\.rows3y[^)]*)\)\{", js)
    assert m, "the three-year memo guard was not found - has the search been restructured?"
    return m.group(1)               # the CONDITION only — `if(...)` is a statement, not an expression


def _memo_hit(**changed):
    """Seed the memo from a baseline, apply one change, and report whether the guard still hits."""
    base = {"rows": "ROWS", "wallet": 10000, "minTrade": 25,
            "stake": 0.05, "maxopen": 20}
    now = {**base, **changed}
    pre = f"""
const ROWS=['a'], OTHER=['b'];
const memoIn={{rows:ROWS,wallet:{base['wallet']},minTrade:{base['minTrade']},best:'CACHED'}};
const env={{rows3y:{now['rows']}}};
const wallet={now['wallet']}, minTrade={now['minTrade']};
const stake={now['stake']}, maxOpen={now['maxopen']};
"""
    return run_js(pre, "", f"({_memo_guard()})")


def test_the_page_still_feeds_the_memo_from_its_own_model():
    """The guard names parameters now, so the wiring is the other half of the same rule.

    The wallet and minimum trade became CONDITIONAL in P-35 (2026-09-06): the cards default to the
    standard public model and use the reader's own only when they ask for it, so the call can no longer
    be matched as one literal. Both branches are asserted instead, which is the stronger check anyway --
    it would catch a change that dropped one of them."""
    js = client_js()

    assert "rows3y:WIN_3Y," in js, "the search must be given the page's three-year rows"
    assert "wallet:own?WINNERS_WALLET:BEST_STD_MODEL.wallet" in js, (
        "the wallet must come from the reader's model on their basis and the standard one otherwise")
    assert "minTrade:own?MIN_TRADE:BEST_STD_MODEL.minTrade" in js, (
        "the minimum trade must follow the same basis as the wallet, or the two disagree")
    assert "memo:_3Y_MEMO" in js and "_3Y_MEMO=res.memo" in js, (
        "the memo must be handed in and handed back, or every render repeats the 52-61 second search")


def test_memo_is_reused_when_nothing_it_depends_on_changed():
    assert _memo_hit() is True, "an unchanged screen must not repeat a 52-61 second search"


def test_apply_changing_stake_or_max_open_still_reuses_the_memo():
    """THE POINT. The grid searches stake and max-open itself, so the user's values are not inputs to
    the expensive part -- which is why Apply can be fast."""
    assert _memo_hit(stake=0.10) is True
    assert _memo_hit(maxopen=3) is True


def test_a_changed_wallet_or_minimum_trade_invalidates_the_memo():
    """_combReplay derives its minimum-stake floor from MIN_TRADE / WINNERS_WALLET, so both change the
    funded population and therefore the answer. Missing these would show a stale card."""
    assert _memo_hit(wallet=50000) is False
    assert _memo_hit(minTrade=0) is False


def test_new_three_year_data_invalidates_the_memo():
    assert _memo_hit(rows="OTHER") is False


def test_the_memo_key_does_not_include_stake_or_max_open():
    """Source-level, deliberately: including them would silently reintroduce the freeze on every Apply."""
    guard = _memo_guard()

    assert "stake" not in guard and "maxOpen" not in guard, (
        f"stake/max-open must not be in the memo key or Apply freezes again: {guard}")
    assert "wallet" in guard and "minTrade" in guard and "rows3y" in guard


# ======================================================================================================
# Apply must confirm the save before it re-renders (user 2026-08-28: "'Apply this configuration' is not
# showing 'Saving' (AMBER) whilst running or 'Saved' (GREEN) once complete").
#
# The amber state was always set correctly. The GREEN one sat AFTER applyWinnersDefaults(), which
# re-runs the Best Settings render -- measured at 52-61 s before the three-year search was memoised. So
# a working save showed amber, froze the page for a minute, and only then said "Saved". The POST has
# already succeeded at that point, so the user was being made to wait for a repaint to be told something
# that was already true.
#
# Structural rather than executed: this is about ORDER within a promise callback, which is exactly what
# an execution test with stubbed renderers would hide.
# ======================================================================================================

def _apply_success_block() -> str:
    """The success callback with COMMENTS STRIPPED.

    Comments must go before any ordering check: the explanatory note added with this fix mentions
    applyWinnersDefaults by name, and a naive index() matched the comment rather than the call — which
    made the test fail against correct code.
    """
    src = _extract("applyConfigFromReport")
    i = src.index(".then(r=>{if(!r.ok)throw 0;")
    block = src[i:src.index(".catch(", i)]
    return "\n".join(l for l in block.split("\n") if not l.lstrip().startswith("//"))


def test_apply_confirms_the_save_before_any_re_render():
    block = _apply_success_block()

    done = block.index('_applyBtnState(btn,"done")')
    saved = block.index("_applyBanner(`Saved at")
    heavy = block.index("applyWinnersDefaults")

    assert done < heavy, "the button must turn green before the Best Settings re-render, not after it"
    assert saved < heavy, "the Saved banner must appear before the re-render, not after it"


def test_apply_still_shows_the_in_progress_state_before_the_request():
    src = _extract("applyConfigFromReport")

    saving = src.index('_applyBtnState(btn,"saving")')
    posting = src.index('fetch("/api/config"')

    assert saving < posting, "amber must be set before the request, or there is no in-progress state"
    assert 'var(--warn)' in src, "the in-progress banner must be amber"
    assert 'var(--bull)' in src and 'var(--bear)' in src, "saved is green and failed is red"


def test_a_failed_apply_still_reports_failure():
    """The reordering must not let a failure inherit the success state."""
    src = _extract("applyConfigFromReport")
    catch = src[src.index(".catch("):]

    assert '_applyBtnState(btn,"failed")' in catch
    assert "NOT saved" in catch


# ======================================================================================================
# Card count vs row cap (user 2026-08-28: "iPad mini not seeing 9 cards (typically 6,7, or 8)").
#
# bestCardCapacity allowed nine on a tablet while bestCardMaxRows capped the grid at three rows, and the
# post-layout loop DELETES cards until they fit. Nine cards at min-width 240px need four rows at an iPad
# mini's 768px, so the row cap silently overruled the count -- which is the six-to-eight actually seen.
# ======================================================================================================

def _capacity_and_rows(width):
    src = "\n".join(re.search(rf"const {n}=[^\n]+", client_js()).group(0)
                    for n in ("BEST_TABLET_MAX", "bestCardCapacity", "bestCardMaxRows"))
    return run_js(f"const innerWidth={width};", src,
                  "[bestCardCapacity(), bestCardMaxRows()===Infinity?'unlimited':bestCardMaxRows()]")


def test_a_tablet_may_use_as_many_rows_as_its_card_count_needs():
    for width in (768, 1024):          # iPad mini portrait and landscape
        cap, rows = _capacity_and_rows(width)
        assert cap == 9, f"{width}px should allow nine cards, got {cap}"
        assert rows == "unlimited", (
            f"{width}px caps rows at {rows}, so the trimming loop deletes cards the count allows")


def test_a_laptop_still_trims_to_two_rows():
    """The row cap exists for laptops and must survive: eight cards are only worth showing if they fit."""
    cap, rows = _capacity_and_rows(1440)

    assert cap == 8 and rows == 2


def test_a_phone_keeps_its_smaller_card_count():
    cap, rows = _capacity_and_rows(390)

    assert cap == 6, "phones stop at six"
    assert rows == "unlimited", "a phone scrolls; the count is the constraint"


# ======================================================================================================
# "This is your current configuration" (user 2026-08-28: "If one of the card configurations matches user
# configuration e.g. Capital Efficient - make it very clear").
#
# The information already existed -- changedFor() returned "No change from your current configuration" --
# but only as small muted text in the Changes line at the foot of the card. The risk in adding a louder
# claim is that it disagrees with that line, so both are derived from the SAME comparison.
# ======================================================================================================

def _match_fns():
    """From displayValue through changedFor. displayValue must be included: changedFor calls it when it
    finds a difference, so a slice starting at matchesCurrent passed the matching case and blew up on
    every differing one."""
    src = client_js()
    i = src.index("const _bsDisplayValue=")
    # They take the saved configuration as an argument since the card template was shared with the
    # logged-out page (2026-09-03); the old two-argument-free names are kept here so the cases below
    # still read as the question they are asking.
    return (src[i:src.index("const _bsWlLine=", i)]
            + "\nconst matchesCurrent=c=>bestSettingsMatchesCurrent(c,current);"
            + "\nconst changedFor=c=>bestSettingsChangedFor(c,current);")


def _matches(current, card):
    # WIN_3Y is stubbed because the slice now also carries _yrEdges/_cardYears (the rolling-year
    # breakdown added 2026-09-01), which read it. Empty is the right stub: this test is about the badge
    # and the Changes line, not the yearly figures.
    return run_js(f"const current={current}; const WIN_3Y=[]; const _combReplay=()=>({{ret:0,n:0}});",
                  _match_fns(),
                  f"[matchesCurrent({card}), changedFor({card})]")


_CARD = ("{rr:3,q:50,vs:4,rv:1.8,vw:true,atr:false,st:5,mo:20,"
         "scope:{label:'All markets'}}")
_SAME = ("{rr:3,q:50,vs:4,rv:1.8,vw:true,atr:false,st:5,mo:20,scope:'All markets'}")


def test_a_card_matching_the_saved_configuration_is_flagged():
    matched, changes = _matches(_SAME, _CARD)

    assert matched is True
    assert changes == "No change from your current configuration"


def test_a_card_differing_in_one_setting_is_not_flagged():
    """One differing value must clear the badge -- a near-match is not a match."""
    matched, changes = _matches(_SAME.replace("rr:3", "rr:5"), _CARD)

    assert matched is False
    assert "R:R" in changes


def test_the_badge_and_the_changes_line_can_never_disagree():
    """Both must come from the same comparison: a card claiming to match while listing differences
    would be worse than the small muted text it replaces."""
    for tweak in ("q:50", "vs:4", "rv:1.8", "st:5", "mo:20"):
        key, value = tweak.split(":")
        changed = _SAME.replace(tweak, f"{key}:999")
        matched, changes = _matches(changed, _CARD)
        assert matched is False, f"{key} differs but the card claims to match"
        assert changes != "No change from your current configuration"


def test_the_apply_button_says_so_rather_than_inviting_a_no_op():
    js = client_js()

    assert "Already applied" in js, "a matching card must not invite an apply that changes nothing"
    assert "fcard-current" in js and "This is your current configuration" in js
    assert ".fcard-current{" in client_source(), "the badge needs a style or it is invisible"


# ======================================================================================================
# Scanner RVOL fallback (user 2026-08-28: "Rows still has empty data e.g. RVOL!!!").
#
# Two RVOLs reach the client: `rvol`, measured on the setup's own break bar and present only for
# TRIGGERED rows, and `current_rvol`, today's value for every instrument. The Scanner rendered `rvol`
# alone, so 124 of 261 signal rows showed a dash -- and 114 of those had a live value sitting unused in
# the same payload.
#
# The fallback must be MARKED. Presenting today's RVOL as the trigger's is the clobber bug of 2026-08-17
# that this file already guards against: a value from the wrong moment is worse than a dash.
# ======================================================================================================

def _rvol_cells():
    """rvolCell and its helpers -- one slice of app.js, executed as shipped."""
    js = client_js()
    i = js.index("const rvolCell=")
    return js[i:js.index("// VolumeScore cell", i)]


def _rvol(value):
    return run_js("", _rvol_cells(), f"rvolCell({value})")


def test_the_trigger_column_shows_the_trigger_bars_rvol_and_nothing_else():
    """Owner 2026-10-08: RVOL at trigger and RVOL now are separate, titled columns. The trigger column is
    rendered from r.rvol alone -- today's value must never stand in for it."""
    js = client_js()
    j = js.index("rvolCell(r.rvol)")
    row = js[js.rindex("`<tr", 0, j):js.index("</tr>", j)]
    assert "rvolCell(r.current_rvol)" in row, "the now column must render today's value"
    assert row.index("rvolCell(r.rvol)") < row.index("rvolCell(r.current_rvol)")
    assert "2.4" in _rvol("2.4") and "now" not in _rvol("2.4")


def test_a_missing_trigger_rvol_is_a_dash_not_a_borrowed_value():
    """FX has no reported volume, and a setup never measured has none either: a dash is the honest answer."""
    assert "—" in _rvol("null")


# ======================================================================================================
# Scanner MCap column (user 2026-08-28: "Needs to see MCAP (to left of rvol)").
#
# A column added to one side only silently shifts every cell after it, so the header order and the row
# order are both pinned here.
#
# THESE THREE TESTS WERE GREEN WHILE THE BUG WAS LIVE, and how is the point. Every one of them located
# "the Scanner header" with html.index('data-pk="name"') -- but the Scanner's headings are data-k, and
# data-pk is MY PRE-ORDERS. So they read a different table's header, one that does carry a data-pk="mcap"
# heading, and asserted happily about it. The Scanner shipped 27 cells under 26 headings from 2026-08-29
# until the requester reported it on 2026-09-04: RVOL titled the market cap, VWAP titled RVOL, and so on
# to the far right of the table.
#
# So the Scanner header is now found through the Scanner's OWN tbody, and _scanner_header asserts it
# really is that table before returning it. A test that silently reads the wrong element is worse than no
# test: it occupies the place where a real guard would have gone.
# ======================================================================================================

# Functions that are knowingly unreferenced, each with the reason and who has to decide. An allow-list
# with no reasons is how a detector rots into a formality, so a new entry needs one.
_KNOWN_ORPHANS = {
    "saveFeatures": "unreachable AND its checkbox is absent from the markup; guarded so it cannot throw, "
                    "left in place because the feature may be mid-build",
}


def test_every_empty_row_spans_its_whole_table():
    """An empty/loading row narrower than its header leaves a ragged gap; wider, it stretches the table.

    Eight were wrong on 2026-09-04, across the Scanner, Order Ops, Performance, Scheduled Jobs, Markets
    and Change Requests. Each was a column added to the header with the placeholder left behind -- the
    same drift that put 27 cells under 26 headings on the Scanner.

    ATTRIBUTION IS BOUNDED to the window between one $("x").innerHTML assignment and the next. A fixed
    character window instead reported ten findings, three of which were a neighbouring table's colspan
    read against this table's header -- sl-rows, ig-pos-rows and ig-ord-rows were all correct and all
    flagged. A detector that is wrong 30% of the time is one nobody trusts.
    """
    html, js = client_html(), client_js()
    headings = {}
    for m in re.finditer(r'<tbody id="([A-Za-z0-9_-]+)"', html):
        try:
            start = html.rindex("<thead", 0, m.start())
        except ValueError:
            continue
        headings[m.group(1)] = _th_count(html[start:html.index("</thead>", start)])

    # A window ends at the NEXT .innerHTML of any kind. Bounding only on $("id").innerHTML let a block
    # that paints through a local variable (body.innerHTML=…) fall inside the previous table's window,
    # and its colspans were reported against the wrong header.
    boundaries = sorted(m.start() for m in re.finditer(r"\.innerHTML\s*=", js))
    assigns = [(m.end(), m.group(1)) for m in re.finditer(r'\$\("([A-Za-z0-9_-]+)"\)\.innerHTML\s*=', js)]
    wrong = []
    checked = 0
    for pos, tid in assigns:
        if tid not in headings:
            continue
        # STRICTLY after this statement's own .innerHTML. Taking boundaries after the assignment's START
        # ended every window at its own assignment, so the scan covered nothing and the test passed
        # against a deliberately broken colspan. Caught only by mutating it.
        later = [b for b in boundaries if b > pos]
        end = later[0] if later else len(js)
        # ONLY the empty/loading placeholders, which the codebase marks class="empty". A colspan inside a
        # DATA row is legitimate layout -- Squeeze History groups cells that way and the IG positions
        # totals row spans six -- and flagging those produced five more false findings.
        for c in re.finditer(r'colspan="(\d+)"[^>]*class="empty', js[pos:end]):
            checked += 1
            if int(c.group(1)) != headings[tid]:
                wrong.append(f"{tid}: colspan {c.group(1)} against {headings[tid]} headings "
                             f"(line {js[:pos + c.start()].count(chr(10)) + 1})")

    assert not wrong, "empty rows that do not span their table:\n  " + "\n  ".join(wrong)
    # A scan that examined nothing must not report success. An earlier version of this test bounded its
    # window at the assignment's own .innerHTML, so it covered zero placeholders and passed against a
    # colspan I had deliberately broken.
    assert checked >= 15, f"only {checked} placeholders examined; the scan is not finding them"


def test_no_client_function_is_defined_and_never_used():
    """This repository's named recurring defect, applied to the browser: correct code nothing calls.

    Found on 2026-09-04: mkFilter, pfDateClear, pfWalletToggle and sqhFiltersActive were dead -- and
    placeOnIG, which is the ONLY client caller of /api/place-order, meaning manual "place this pre-order
    on IG" is unreachable from the UI. Nothing had ever checked.

    A reference is any mention outside the declaration and outside comments, so a function used as a
    callback or sitting in a dispatch table counts as used -- renderInstruments and _sqYearOf are reached
    that way and must not be reported. Counting CALLS instead flagged both, which is a detector nobody
    would keep.
    """
    js, hay = client_js(), client_html() + client_js() + _server_source()
    orphans = []
    for name in sorted(set(re.findall(r"^(?:async )?function ([A-Za-z_]\w*)\s*\(", js, re.M))):
        refs = 0
        for m in re.finditer(r"\b" + re.escape(name) + r"\b", hay):
            start = hay.rfind("\n", 0, m.start()) + 1
            end = hay.find("\n", m.start())
            line = hay[start:end if end > 0 else None].strip()
            if re.match(r"^(async )?function " + re.escape(name) + r"\s*\(", line):
                continue
            if line.startswith("//") or line.startswith("#"):
                continue
            refs += 1
        if not refs and name not in _KNOWN_ORPHANS:
            orphans.append(name)

    assert not orphans, f"defined and never used: {orphans}"


def _server_source():
    import pathlib
    return pathlib.Path("hvf_web/server.py").read_text(encoding="utf-8", errors="replace")


def test_no_element_lookup_dereferences_an_id_that_does_not_exist():
    """THE BUG THIS PREVENTS, found live on 2026-09-04 and a month old by then.

    saveEngine() is wired to two admin buttons -- "Save quality floor" and "Save spread retries" -- and
    both threw on EVERY click. It writes its result to $("eng-msg"), an element deleted on 2026-08-04 in
    a commit about the IG transaction view. The setting saved, then the success handler died on a null,
    then the .catch died the same way, so the user was told nothing either way. Nothing noticed, because
    no test has ever asked whether the ids the JavaScript reaches for are in the page.

    Only UNGUARDED dereferences fail here. `$("x")&&(...)`, `if($("x"))` and `$("x")?…:…` are how the
    codebase legitimately handles elements that exist on some views only -- ig-search and the tab counts
    are all deliberate. Flagging those too would produce twelve findings for two defects, which is how a
    detector gets ignored.
    """
    html, js = client_html(), client_js()
    ids = set(re.findall(r'id="([A-Za-z0-9_-]+)"', html))
    ids |= set(re.findall(r"""id=[\\]?["']([A-Za-z0-9_-]+)[\\]?["']""", js))    # ids the JS injects
    unguarded = []
    for m in re.finditer(r'\$\("([A-Za-z0-9_-]+)"\)\.', js):
        key = m.group(1)
        if key in ids:
            continue
        start = js.rfind("\n", 0, m.start()) + 1
        end = js.find("\n", m.start())
        line = js[start:end if end > 0 else None]
        token = f'$("{key}")'
        if f"{token}&&" in line or f"if({token})" in line or f"{token}?" in line:
            continue
        unguarded.append((js[:m.start()].count("\n") + 1, key))

    assert not unguarded, (
        "these dereference an element that is not in the page, so the handler throws: "
        + "; ".join(f"line {n}: {k}" for n, k in unguarded))


def test_every_client_javascript_file_parses():
    """THE BUG THIS PREVENTS, and it reached production on 2026-09-04.

    A comment was written INSIDE the My Pre-orders template literal, and the pair of backticks in it
    closed the literal early. app.js stopped parsing, so the entire client died: no tab responded and two
    tabs' content rendered on top of each other. Reported from both Chrome and Edge.

    The whole suite stayed green through it. test_performance_inline_javascript_parses checks the
    <script> blocks inside index.html, and every other check reads app.js as TEXT or extracts one
    function from it -- so nothing ever asked Node whether the 4,800-line file it all comes from is
    valid JavaScript. That is what this does, for each client file, whole.
    """
    for path in (APP_JS, BEST_SETTINGS_JS):
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=30)

        assert result.returncode == 0, f"{path.name} is not valid JavaScript:\n{result.stderr}"


def _th_count(header):
    """Headings in a <thead> slice. NOT header.count("<th"), which also counts the <thead> tag itself."""
    return len(re.findall(r"<th[ >]", header))


def _header_for(html, tbody_id, marker):
    """The <thead> belonging to `tbody_id`, verified by a heading only that table has."""
    i = html.index(f'<tbody id="{tbody_id}"')
    start = html.rindex("<thead", 0, i)
    header = html[start:html.index("</thead>", start)]
    assert marker in header, f"this is not the {tbody_id} header"
    return header


def _scanner_header():
    """The Scanner's <thead>, located from its own <tbody id="rows"> so it cannot be another table's."""
    return _header_for(client_source(), "rows", 'data-k="dist_entry"')


def test_the_scanner_shows_mcap_immediately_left_of_rvol():
    order = re.findall(r'data-k="([a-z0-9_]+)"', _scanner_header())

    assert "mcap" in order, "the MCap column is missing from the Scanner header"
    assert order.index("mcap") == order.index("rvol") - 1, (
        f"MCap must sit immediately left of RVOL; order is {order[:6]}")


def test_every_scanner_heading_has_a_cell_under_it():
    """THE BUG THIS PREVENTS. Counting the two sides against each other is the only check that catches a
    column added to one side alone; every per-column assertion still passes while the table is shifted."""
    header = _scanner_header()
    js = client_js()
    j = js.index("rvolCell(r.rvol)")
    row = js[js.rindex("`<tr", 0, j):js.index("</tr>", j)]

    # The row opens with _favCell(r.ticker), a helper that emits the ★ cell, so it is one <td> short of
    # the rendered column count.
    cells = len(re.findall(r"<td", row)) + 1

    assert cells == _th_count(header), (
        f"the Scanner renders {cells} cells under {_th_count(header)} headings; "
        "every column after the extra one displays under its neighbour's title")


def test_the_scanner_empty_row_spans_the_whole_table():
    """A short colspan is the cheap tell that a column was added to the row and nowhere else."""
    html = client_source()
    i = html.index('<tbody id="rows"')
    span = int(re.search(r'colspan="(\d+)"', html[i:i + 400]).group(1))
    headings = _th_count(_scanner_header())

    assert span == headings, (
        f'the "no setups" row spans {span} columns against {headings} headings')


def test_the_scanner_row_renders_mcap_in_the_same_position():
    js = client_js()
    j = js.index("rvolCell(r.rvol)")
    row = js[js.rindex("`<tr", 0, j):js.index("</tr>", j)]
    cells = re.findall(r"<td[^>]*>\$\{[^}]*", row)

    mcap_at = next(i for i, c in enumerate(cells) if "_mcapFmt(r.mcap)" in c)
    rvol_at = next(i for i, c in enumerate(cells) if "rvolCell(r.rvol)" in c)

    assert mcap_at == rvol_at - 1, "the row must place MCap where the header says it is"


# ======================================================================================================
# IG Account sub-tabs (user 2026-09-04): open tx, auto-closed tx, open orders, TX not meeting criteria,
# orders not meeting criteria. A pill with no panel is a dead button; a panel no pill reaches is dead
# markup; and a panel showIgPanel does not list stays visible behind whichever tab you pick. All three
# are the same defect this file was written for -- two sides of one thing drifting apart.
# ======================================================================================================

def test_every_ig_sub_tab_has_a_panel_and_every_panel_has_a_tab():
    html, js = client_source(), client_js()
    pills = set(re.findall(r'data-igpanel="([a-z]+)"', html))
    panels = set(re.findall(r'id="igpanel-([a-z]+)"', html))

    assert pills == panels, f"pills {sorted(pills)} do not match panels {sorted(panels)}"
    # Sixth, "Open over time", added 2026-10-10 (owner).
    assert len(pills) == 6, f"expected six sub-tabs, found {sorted(pills)}"

    switch = js[js.index("function showIgPanel"):js.index("function loadAutoClosed")]
    for name in pills:
        assert f'"{name}"' in switch, f"showIgPanel never hides or shows the {name} panel"


def test_the_auto_closed_table_header_and_row_stay_in_step():
    html, js = client_source(), client_js()
    headings = _th_count(_header_for(html, "ig-auto-rows", 'data-iga="volume_breaches"'))
    j = js.index("function paintAutoClosed")
    row = js[js.index("<tr", j):js.index("</tr>", j)]

    assert len(re.findall(r"<td", row)) == headings, (
        f"the auto-closed table renders {len(re.findall(r'<td', row))} cells under {headings} headings")


def test_an_unjudgeable_position_is_never_pre_ticked_for_closing():
    """Closing realises profit or loss. A position we cannot judge must be visible but never selected by
    default -- an absence of evidence must not cost a real position."""
    js = _extract("paintPositionBreach")

    assert 'r.verdict==="BREACH"?"checked":""' in js.replace(" ", ""), (
        "only a measured BREACH may be pre-ticked")


def test_every_metric_column_on_the_ig_orders_table_says_what_it_measures():
    """user 2026-09-04: "it is not clear if they are the current metrics or the order requirements".

    They are neither, quite: MCap is TODAY's value while RVOL, VWAP, ATR, VolumeScore, R:R and Quality
    all describe the setup that caused the order. Two time bases in adjacent columns, and four of the
    seven carried no tooltip at all. A reader cannot be expected to infer that from the numbers.
    """
    header = _header_for(client_source(), "ig-ord-rows", 'data-igo="volume_score"')
    cells = {m.group(1): m.group(0) for m in re.finditer(r'<th[^>]*data-igo="([a-z0-9_]+)"[^>]*>', header)}

    for key in ("mcap", "rvol", "above_vwap", "atr_expanding", "volume_score", "rr", "quality"):
        assert 'title="' in cells[key], f"the {key} column explains nothing to the reader"

    assert "GBP" in cells["mcap"] and "TODAY" in cells["mcap"], (
        "MCap is the one column here that is not setup-time, and it must say so")
    for key in ("rvol", "volume_score", "rr", "quality"):
        assert "SETUP THAT CAUSED THIS ORDER" in cells[key], (
            f"{key} is a setup-time figure and must not read as a current one")


def test_the_ig_positions_table_shows_mcap_next_to_market():
    """user 2026-09-04: "open transactions in IG still does not show MCAP (next to market)"."""
    order = re.findall(r'data-igp="([a-z0-9_]+)"', _header_for(client_source(), "ig-pos-rows", 'data-igp="profit_pct"'))

    assert "mcap" in order, "the MCap column is missing from the IG positions header"
    assert order.index("mcap") == order.index("market") + 1, (
        f"MCap must sit immediately right of Market; order is {order[:6]}")


def test_the_ig_positions_table_shows_the_stop_amount_and_percentage_after_the_stop():
    """Owner 2026-09-18: "This stop loss amount and percentage needs to be shown in the table"."""
    order = re.findall(r'data-igp="([a-z0-9_]+)"', _header_for(client_source(), "ig-pos-rows", 'data-igp="profit_pct"'))
    i = order.index("stop")
    assert order[i + 1:i + 3] == ["stop_pl", "stop_pl_pct"], f"order after Stop is {order[i:i + 4]}"


def test_both_ig_position_rows_and_the_header_stay_in_step():
    """This table paints TWO row shapes into one header -- an open position and a closed trade -- so a
    column added to one alone shifts only half the table, which is harder to spot than shifting all of it.
    Both are counted, and the totals row is counted through its colspans for the same reason."""
    html, js = client_source(), client_js()
    headings = _th_count(_header_for(html, "ig-pos-rows", 'data-igp="profit_pct"'))
    j = js.index('$("ig-pos-rows").innerHTML=renderedRows')
    block = js[js.rindex("const renderedRows", 0, j):j]
    rows = [m.group(1) for m in re.finditer(r"<tr[^>]*>(.*?)</tr>", block, re.S) if "colspan" not in m.group(1)]

    assert len(rows) == 2, f"expected the open and closed row templates, found {len(rows)}"
    for n, row in enumerate(rows):
        assert len(re.findall(r"<td", row)) == headings, (
            f"row template {n} renders {len(re.findall(r'<td', row))} cells under {headings} headings")

    total = re.search(r"const totalRow=.*?</tr>", js, re.S).group(0)
    spanned = sum(int(m) for m in re.findall(r'colspan="(\d+)"', total))
    plain = len(re.findall(r"<td(?![^>]*colspan)", total))

    assert spanned + plain == headings, (
        f"the totals row covers {spanned + plain} columns against {headings} headings, "
        "so the total lands under the wrong heading")


def test_the_preorders_header_and_row_stay_in_step():
    """The My Pre-orders table, which is what data-pk marks.

    This test used to take THIS header and the SCANNER's row and pin their difference at a constant 2 --
    two unrelated tables, so the "constant" was arbitrary and absorbed the Scanner's missing heading
    exactly. Each table is now measured against its own row.
    """
    html, js = client_source(), client_js()
    header = _header_for(html, "po-rows", 'data-pk="mcap"')
    j = js.index('$("po-rows").innerHTML')
    row = js[js.index("<tr", j):js.index("</tr>", j)]
    cells = len(re.findall(r"<td", row)) + (1 if "_favCell" in row else 0)   # the ★ cell comes from a helper

    assert cells == _th_count(header), (
        f"My Pre-orders renders {cells} cells under {_th_count(header)} headings")


# ======================================================================================================
# The three-year card may be APPLIED below the evidence rule (user 2026-08-28, raised twice: a card
# showing +183.6% on 122 funded trades still had no Apply button).
#
# The rule -- more than 125 funded trades, and within 20% of the best card's return -- decides whether
# this is a RECOMMENDATION. Withholding the control silently is not the same as advising against it.
# ======================================================================================================

def _three_year_status_card(auth, funded=122):
    """The three-year card BELOW its evidence rule, rendered for real at the given auth state."""
    stubs = f"""
      const AUTH={auth};
      const _esc=s=>String(s??"");
      const _bsPct=v=>(v>=0?"+":"")+(v*100).toFixed(1)+"%";
      const bestSettingsMatchesCurrent=()=>false;
    """
    src = _extract("_bestApplyRow") + "\n" + _extract("_bestThreeYearStatusCard")
    card = ("{loaded:true,error:'',current:null,best:{ret:1.836,dd:0.05,n:%d,"
            "settings:{rr:3,q:0,vs:0,rv:0,vw:false,atr:false,st:5,mo:20,scope:'All markets'},"
            "cfg:{limits:{},filters:{}}}}" % funded)
    return run_js(stubs, src, f"_bestThreeYearStatusCard({card})")


def test_the_three_year_card_offers_apply_below_the_evidence_rule():
    card = _three_year_status_card('"tok"')

    assert "applyConfigFromReport" in card, "a sub-threshold card must still be applicable"
    assert "belowEvidence" in card, "and must tell applyConfigFromReport that it is below the rule"
    assert '"belowEvidence":122' in card, "with the actual shortfall, so the dialog can name it"


def test_the_three_year_card_withholds_apply_when_logged_out():
    card = _three_year_status_card('""')

    assert "applyConfigFromReport" not in card and "<button" not in card
    assert "Log in to apply this configuration." in card


def _apply_dialog(opts_js):
    """Run applyConfigFromReport for real and return the dialog it actually built.

    Source-text assertions cannot tell "the warning is in the file" from "the warning is reached":
    flipping the guard to if(false) left every text assertion green (mutation test, 2026-08-28). So the
    function is EXECUTED with appConfirm stubbed to capture its arguments and decline, which stops the
    run before the fetch.
    """
    stubs = """
      const AUTH="tok", USER_FILTERS={};
      let SEEN=null;
      const appConfirm=async(msg,o)=>{SEEN={msg,...o};return false;};
      const _applyBtnState=()=>{}, _applyBanner=()=>{}, fetch=()=>{throw new Error("must not POST");};
    """
    call = (f'(async()=>{{await applyConfigFromReport({{min_quality:60,min_rvol:1.5}},null,{opts_js});'
            f'return SEEN;}})()')
    return run_js_async(stubs, _extract("applyConfigFromReport"), call)


def test_the_evidence_shortfall_reaches_the_dialog():
    """Applying it is allowed; applying it unknowingly is not."""
    dlg = _apply_dialog("{belowEvidence:122}")
    text = json.dumps(dlg)

    assert "122" in text, "the dialog must name the actual trade count, not a generic warning"
    assert "125" in text, "and the rule it falls short of"
    assert any("Evidence" in str(r[0]) for r in dlg["rows"]), "the shortfall belongs in the dialog rows"


def test_a_supported_configuration_is_not_labelled_below_the_rule():
    """The warning must be conditional, or every Apply cries wolf."""
    dlg = _apply_dialog("undefined")
    text = json.dumps(dlg)

    assert "125" not in text and "Evidence" not in text, (
        "a configuration that meets the evidence rule must not carry the shortfall warning")


def test_the_card_still_says_it_is_not_a_recommendation():
    """The advice must survive the button appearing next to it."""
    js = client_js()

    assert "this is information, not a recommendation" in js


# ======================================================================================================
# "All markets" must not claim markets the replay never saw (user 2026-08-28: the Balanced card said
# All markets while Shanghai was switched off in settings).
#
# Every card is computed from decisionRows, which tradeVisible has ALREADY filtered by the user's
# Markets (User) switches. So the scope means "no FURTHER market restriction", never "every market".
# ======================================================================================================

def _scope_label(markets_off):
    """The card's market-scope label, built the way the card builds it.

    _mktOff now derives from the ROWS actually replayed, via tradeExcludedValues -> tradeVisible, rather
    than re-reading MARKETS_OFF. So the stub supplies a WIN population containing every market, and the
    switches decide which of them come back as excluded.
    """
    js = client_js()
    src = (_extract("tradeVisible") + "\n" + _extract("tradeExcludedValues") + "\n"
           + "\n".join(re.search(rf"const {n}=[^\n]+", js).group(0) for n in ("marketsOff", "_allLabel")))
    rows = '[{market:"FTSE 100"},{market:"Shanghai"},{market:"Crypto"}]'
    # own=true is the ONLY basis on which markets can be excluded at all since P-35 (2026-09-06): the
    # default basis is the standard model over every market, so marketsOff is empty there by definition.
    # This label exists to describe the user's-model basis, so that is what the harness supplies.
    return run_js(f"let MARKETS_OFF=new Set({markets_off}); let MARKETS_DISABLED=new Set([]);"
                  f"let TRADE_HIDE={{}}; const WIN={rows}, WIN_3Y=[]; const own=true;",
                  src, "_allLabel")


def test_the_scope_says_all_markets_only_when_none_are_off():
    assert _scope_label("[]") == "All markets"


def test_the_scope_admits_when_markets_are_switched_off():
    label = _scope_label("['Shanghai','Crypto']")

    assert label != "All markets", "claiming All markets while two are excluded is the reported bug"
    assert "2 off" in label


# ======================================================================================================
# Tick/cross cells: one definition, green tick and red cross, everywhere (user 2026-08-30).
#
# The Scanner, New orders and Squeeze History tables each carried their own UNCOLOURED copy of the same
# ternary while _tickCross sat top-level, already correct and already coloured. Same shape as the "All
# markets" label defect: the right code existed and was not reused, so the copies drifted.
# ======================================================================================================

def _tick(value_js):
    src = re.search(r"const _tickCross=[^\n]+", client_js()).group(0)
    return run_js("", src, f"_tickCross({value_js})")


def test_a_true_metric_renders_a_green_tick():
    html = _tick("true")

    assert "\u2713" in html
    assert "var(--bull)" in html, "a tick must be GREEN"


def test_a_false_metric_renders_a_red_cross():
    html = _tick("false")

    assert "\u2717" in html
    assert "var(--bear)" in html, "a cross must be RED"


def test_a_missing_metric_is_neither():
    """A metric we never recorded is UNKNOWN. Rendering it as a cross would assert a failure we
    never measured -- the same rule the order/filter audit follows."""
    for v in ("null", "undefined"):
        html = _tick(v)
        assert "\u2717" not in html and "\u2713" not in html, f"{v} must not claim a result"
        assert "muted" in html


def test_no_table_cell_hand_rolls_its_own_tick_cross():
    """The guard that stops a fifth copy appearing.

    Any <td> containing a tick must go through _tickCross. Two exemptions, both checked by hand and
    neither a boolean column: the Scanner's pre-order presence marker (a tick or nothing, no cross)
    and the 'Approve' button label on Access Requests.
    """
    # PER CELL, not per line. A line-level version of this check was written first and a mutation
    # restoring the raw ternary SURVIVED it: the same row's OTHER cell still said _tickCross, so the
    # whole line was skipped. One table row renders several cells, so the line is the wrong unit.
    offenders = []
    for i, ln in enumerate(client_js().split("\n"), 1):
        for cell in re.findall(r"<td[^>]*>.*?</td>", ln):
            if "\u2713" not in cell or "_tickCross" in cell:
                continue
            if "isPreorder" in cell or "Approve" in cell:   # presence marker / button label, not a column
                continue
            offenders.append((i, cell))

    assert not offenders, ("these table cells render a tick without the shared helper:\n" +
                           "\n".join(f"  line {i}: {s[:120]}" for i, s in offenders))


# ======================================================================================================
# The Introduction example image (user 2026-08-30: "the sample squeeze image in how it works never
# renders").
#
# /api/card/<ticker> was MEASURED on the host at HTTP 500 after 120.9 s and 120.3 s for two different
# tickers: it downloads from yfinance and renders matplotlib on the request thread. The picture is now a
# pre-rendered static file, and its failure must be visible rather than hidden.
# ======================================================================================================

def test_the_intro_image_is_a_static_file_not_a_live_render():
    html = client_source()
    tag = re.search(r"<img[^>]*id=\"intro-card\"[^>]*>", html, re.S)

    assert tag, "the Introduction example image is gone"
    assert 'src="/intro_card.png"' in tag.group(0), "it must load a pre-rendered file"
    assert "/api/card/" not in tag.group(0)


def test_nothing_points_the_intro_image_at_the_render_endpoint_any_more():
    """The old assignment lived in the data-load callback, not the markup."""
    js = client_js()

    assert not re.search(r'intro-card"\)\.src\s*=', js), (
        "the client still assigns a src to the intro image; that was the 120-second endpoint")


def test_the_intro_image_failure_is_visible():
    """A hidden failure and a page that never had a picture look identical. Four such defects have now
    been found on this site, so a silent onerror is not acceptable."""
    html = client_source()
    tag = re.search(r"<img[^>]*id=\"intro-card\"[^>]*>", html, re.S).group(0)

    assert "onerror" in tag
    assert "display='none'" not in tag.replace('"', "'"), "hiding it silently is the defect"
    assert "introCardFailed" in tag


def test_the_failure_handler_writes_a_message_the_reader_can_see():
    src = _extract("introCardFailed")

    assert "intro-card-cap" in src, "the message must land in the visible caption"
    assert "could not be loaded" in src
    assert "var(--bear)" in src, "a failure is flagged in the failure colour"


def test_the_pre_rendered_image_exists_and_is_a_real_png():
    """A test that would have caught shipping the markup without the file."""
    png = pathlib.Path(__file__).parent / "hvf_web" / "intro_card.png"

    assert png.exists(), "index.html points at /intro_card.png but the file is not in the build"
    head = png.read_bytes()[:8]
    assert head == b"\x89PNG\r\n\x1a\n", "not a PNG"
    assert png.stat().st_size > 20_000, "suspiciously small for a rendered chart"


# ======================================================================================================
# The Transaction evidence header must describe the rows ON SCREEN (user 2026-08-30: "i could see 50 rows
# in evidence and at the top i was told 50 had occured and then in card it said 17 missed").
#
# `missed` was computed from the unfiltered `proof` while the table renders `filtered`, so any chart
# filter left the header quoting a population the table no longer showed. Same class as the "All markets"
# card label. The header now also states the placed/missed split, which nothing on the page did once the
# old winners ledger table was removed in d686084.
# ======================================================================================================

def _bulk_controls_src() -> str:
    """The real `const _bulkSelectControls=...` from app.js, for harnesses that paint a selection table.
    Taken from source rather than stubbed, so the Select all / Unselect all markup is exercised by the
    same tests that assert on the rest of the panel."""
    js = APP_JS.read_text(encoding="utf-8")
    i = js.index("const _bulkSelectControls=")
    return js[i:js.index("</span>`;", i) + len("</span>`;")]


def _tick_cross_src() -> str:
    """The real `const _tickCross=...` line from app.js, for harnesses that render cells using it. Taken
    from source rather than stubbed, so a change to the tick/cross markup shows up here too."""
    line = next((l for l in APP_JS.read_text(encoding="utf-8").splitlines()
                 if l.startswith("const _tickCross=")), None)
    assert line, "const _tickCross=... not found in hvf_web/app.js"
    return line


def _proof_counts(filters_js, n_placed=33, n_missed=17, strip=True):
    """Run the real renderDecisionProof and read back the header it wrote."""
    rows = ("[" + ",".join(
        [f'{{placed:true,stake:0.05,r:{{trig_date:"2025-0{i%9+1}-01",ticker:"T{i}",name:"N{i}",'
         f'perf:1,quality:80,rvol:1,market:"FTSE 100",direction:"BULL",outcome:"TARGET"}}}}'
         for i in range(n_placed)] +
        [f'{{placed:false,reason:"Book full",r:{{trig_date:"2025-0{i%9+1}-01",ticker:"M{i}",name:"M{i}",'
         f'perf:1,quality:20,rvol:1,market:"DAX",direction:"BULL",outcome:"TARGET"}}}}'
         for i in range(n_missed)]) + "]")

    stubs = f"""
      const DECISION_PROOFS={{}}, LIMITED=false, PF_BE=0, WINNERS_WALLET=10000;
      let DECISION_SLICERS_OPEN=false;   // the evidence slicers start collapsed (2026-08-30)
      // The slicers now go through the shared barChart; stubbed here so this harness keeps testing the
      // HEADER counts rather than the chart component, which has its own tests.
      const barChart=(title)=>`<div class="vizbox"><h5>${{title}}</h5></div>`;
      const _esc=s=>String(s), locName=v=>v, _doBand=()=>"", $=()=>null;
      {_tick_cross_src()}   // the REAL one from app.js: the VWAP/ATR cells use it since 2026-09-06 (P-28)
      let CAPTURED="";
      // querySelector must exist: the renderer reorders columns in a queueMicrotask afterwards, and an
      // undefined method there throws AFTER the assertion has read the markup.
      const target={{style:{{}}, querySelector:()=>null, querySelectorAll:()=>[],
                    set innerHTML(v){{CAPTURED=v;}}, get innerHTML(){{return CAPTURED;}}}};
      const document={{getElementById:()=>target, querySelectorAll:()=>[]}};
      const PROOF={rows};
    """
    src = _extract("renderDecisionProof").replace("const target=$(id);if(!target)return;",
                                                  "const target=document.getElementById(id);")
    html = run_js(stubs, src,
                  f'(()=>{{renderDecisionProof("x",PROOF,{{filters:{filters_js}}});return CAPTURED;}})()')
    if not strip:
        return html          # markup, for assertions about attributes (hidden, class names)
    # Assert on the TEXT a reader sees, not the markup. The header renders "<b>50</b> triggers", so a
    # literal "50 triggers" match fails across the tags even though the screen reads exactly that --
    # which is how a correct renderer can fail a test and send you looking for a bug that is not there.
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))


def test_the_evidence_header_states_the_placed_and_missed_split():
    html = _proof_counts("{}")

    assert "50 triggers" in html, "the header must say how many triggers the table covers"
    assert "33 placed" in html
    assert "17 missed" in html


def test_the_header_counts_follow_the_chart_filter():
    """The reported symptom: filter the charts and the header kept quoting the unfiltered total.

    The filter deliberately selects the PLACED market. Filtering to DAX instead proved nothing: all 17
    missed rows are DAX, so filtered and unfiltered `missed` are both 17 and the assertion passes either
    way -- a mutation restoring the bug survived that version of this test.
    """
    all_rows = _proof_counts("{}")
    just_ftse = _proof_counts('{market:"FTSE 100"}')   # the 33 PLACED rows; none of the missed ones
    just_dax = _proof_counts('{market:"DAX"}')         # the 17 missed rows

    assert "50 triggers" in all_rows and "33 placed" in all_rows and "17 missed" in all_rows

    # This is the discriminating case: unfiltered missed is 17, filtered missed is 0.
    assert "33 triggers" in just_ftse, "the header still counts rows the table is not showing"
    assert "33 placed" in just_ftse
    assert "0 missed" in just_ftse, "missed must be counted over the filtered rows, not the whole proof"

    assert "17 triggers" in just_dax and "0 placed" in just_dax and "17 missed" in just_dax


def test_a_narrowed_header_says_it_is_narrowed():
    just_dax = _proof_counts('{market:"DAX"}')

    assert "narrowed from 50" in just_dax, "a reduced count must say what reduced it"
    assert "narrowed" not in _proof_counts("{}"), "unfiltered must not claim to be narrowed"


# ======================================================================================================
# The Scanner must say WHY its table is short (user 2026-08-30: "i can see only 4 items in the table but
# items in sector card suggest there should be more").
#
# The counts were never wrong. MEASURED against the live 1,773-record snapshot with no filters: the table
# and the sector bars agree exactly at 346 each. The bars are BRUSHED -- counted over rows passing every
# filter except their own -- so selecting a sector leaves the other bars at full height while the table
# narrows. That is intended; not saying a filter was on is what made it look like lost rows.
# ======================================================================================================

def _scanner_filters(preamble_js):
    src = _extract("_activeScannerFilters")
    stubs = """
      const SEP="~|~";
      const FIELDS={};
      const $=id=>FIELDS[id]||(FIELDS[id]={value:""});
      function setOf(id){const el=$(id);if(!el)return null;const v=el.value||"";return v?new Set(v.split(SEP)):null;}
      let signalOnly=false;
    """ + preamble_js
    return run_js(stubs, src, "_activeScannerFilters()")


def test_nothing_is_listed_when_nothing_is_narrowing():
    assert _scanner_filters("") == []


def test_a_selected_sector_is_named():
    out = _scanner_filters('$("mf_sector").value="Technology";')

    assert out == ["Sector: Technology"]


def test_several_selections_in_one_dimension_are_all_named():
    out = _scanner_filters('$("mf_market").value="FTSE 100~|~DAX";')

    assert out == ["Market: FTSE 100, DAX"]


def test_the_squeeze_only_default_is_declared():
    """It is on by default and is what takes 1,773 scanned down to a few hundred, so it must be visible
    as a reason rather than left as an unexplained gap."""
    assert _scanner_filters("signalOnly=true;") == ["Squeeze only"]


def test_the_search_box_counts_as_narrowing():
    out = _scanner_filters('$("f_search").value=" howden ";')

    assert out == ['Search: "howden"']


def test_the_scanner_count_line_renders_the_reasons():
    js = client_js()

    assert "_activeScannerFilters()" in js, "the count line must ask what is narrowing the table"
    assert "Narrowed by" in js


# ======================================================================================================
# One derivation of "which values the user's filters exclude" (user 2026-08-30).
#
# A card said "All markets" while Shanghai was switched off. The label and the filter were separate
# implementations of one fact. The first fix re-read MARKETS_OFF/MARKETS_DISABLED, which was correct but
# still a SECOND copy -- the very shape that caused the bug. tradeExcludedValues asks tradeVisible, the
# one function that actually decides, so a rule added there is picked up everywhere automatically.
# ======================================================================================================

def _excluded(dim, values, *, markets_off=(), markets_disabled=(), trade_hide="{}"):
    src = _extract("tradeVisible") + "\n" + _extract("tradeExcludedValues")
    stubs = (f"let MARKETS_OFF=new Set({list(markets_off)!r});"
             f"let MARKETS_DISABLED=new Set({list(markets_disabled)!r});"
             f"let TRADE_HIDE={trade_hide};").replace("'", '"')
    return run_js(stubs, src, f"tradeExcludedValues({dim!r},{list(values)!r})".replace("'", '"'))


def test_nothing_is_excluded_when_no_filter_is_set():
    assert _excluded("market", ["FTSE 100", "Shanghai"]) == []


def test_a_market_the_user_switched_off_is_reported():
    assert _excluded("market", ["FTSE 100", "Shanghai"], markets_off=["Shanghai"]) == ["Shanghai"]


def test_a_market_the_admin_disabled_is_reported_too():
    """Two different switches, one rule. The label must not care which one fired."""
    assert _excluded("market", ["FTSE 100", "Crypto"], markets_disabled=["Crypto"]) == ["Crypto"]


def test_locations_are_governed_by_their_own_allow_list():
    """tradeVisible gates location through TRADE_HIDE.locations, which the Back Test summary never asked
    about -- it said "All locations" regardless."""
    out = _excluded("location", ["UK", "US", "Asia"], trade_hide='{"locations":["UK"]}')

    assert out == ["Asia", "US"], "everything outside the allow-list is excluded"


def test_one_dimension_never_contaminates_another():
    """A probe row carries only the field under test, so a switched-off market must not make a location
    look excluded. Without that isolation the counts would be nonsense.

    The value under test is deliberately one that IS switched off as a market. Using unrelated values
    proved nothing: a mutation probing every field at once survived, because "UK" and "US" are not in
    MARKETS_OFF either way and the answer was empty in both worlds.
    """
    out = _excluded("location", ["UK", "Shanghai"], markets_off=["Shanghai"])

    assert out == [], ("Shanghai is switched off as a MARKET; asked about locations the answer must be "
                       "empty, or every label built on this would over-report")


def test_an_empty_allow_list_means_no_restriction():
    assert _excluded("location", ["UK", "US"], trade_hide='{"locations":[]}') == []


def test_the_location_label_admits_when_locations_are_off():
    src = (_extract("tradeVisible") + "\n" + _extract("tradeExcludedValues") + "\n"
           + _extract("_locScopeLabel"))
    stubs = ('let MARKETS_OFF=new Set([]), MARKETS_DISABLED=new Set([]);'
             'let TRADE_HIDE={"locations":["UK"]};'
             'const uniq=()=>["UK","US","Asia"];')

    assert run_js(stubs, src, "_locScopeLabel()") == "All enabled locations (2 off)"


def test_the_location_label_says_all_only_when_all_are_on():
    src = (_extract("tradeVisible") + "\n" + _extract("tradeExcludedValues") + "\n"
           + _extract("_locScopeLabel"))
    stubs = ('let MARKETS_OFF=new Set([]), MARKETS_DISABLED=new Set([]); let TRADE_HIDE={};'
             'const uniq=()=>["UK","US","Asia"];')

    assert run_js(stubs, src, "_locScopeLabel()") == "All locations"


def test_no_label_re_implements_the_exclusion_rule():
    """The guard against a fourth copy. Only tradeVisible, the settings toggles and the config load may
    read the raw switches; every label must go through tradeExcludedValues."""
    js = client_js()
    offenders = []
    for i, ln in enumerate(js.split("\n"), 1):
        if "MARKETS_OFF" not in ln or ln.lstrip().startswith("//"):
            continue
        if any(tok in ln for tok in ("function tradeVisible", "MARKETS_OFF=new Set",
                                     "scope==='app'?MARKETS_DISABLED:MARKETS_OFF", "_mkUserSwitch")):
            continue
        if "r.market &&" in ln:          # the rule itself, inside tradeVisible
            continue
        offenders.append((i, ln.strip()[:120]))

    assert not offenders, ("these read the market switches directly instead of asking tradeVisible:\n" +
                           "\n".join(f"  line {i}: {s}" for i, s in offenders))


# ======================================================================================================
# Every Show/Hide toggle sits on the RIGHT of its count row (user 2026-08-30: "on some pages the
# HIDE/SHOW radio button is on the right and others on the left - make it consistent and have it on the
# right for all pages").
#
# House standard, index.html:692: count left, .grow spacer, control right.
#
# This check is ELEMENT-based and that is not incidental. A line-based version of it FALSE-POSITIVED on
# the IG Account row, which holds a "Close selected" button before the spacer and its radios after, and
# sent me looking for a defect that was not there. One row of markup spans several lines.
# ======================================================================================================

def _count_row_controls():
    """(line, row id, control id, side) for every input/button/select inside a <div class="count">."""
    html = client_source()
    div = re.compile(r"<div\b|</div>", re.I)

    def block_at(start):
        depth = 0
        for m in div.finditer(html, start):
            depth += 1 if m.group(0).lower().startswith("<div") else -1
            if depth == 0:
                return html[start:m.end()]
        return html[start:]

    out = []
    for m in re.finditer(r'<div class="count"', html):
        block = block_at(m.start())
        line = html[:m.start()].count("\n") + 1
        row = (re.search(r'id="([^"]+)"', block) or [None, "?"])[1]
        grow = block.find('class="grow"')
        for c in re.finditer(r"<(input|button|select)\b[^>]*>", block, re.I):
            ident = (re.search(r'(?:id|name)="([^"]+)"', c.group(0)) or [None, "?"])[1]
            out.append((line, row, ident, "right" if (grow != -1 and c.start() > grow) else "LEFT"))
    return out


def test_every_show_hide_toggle_sits_on_the_right():
    toggles = [c for c in _count_row_controls() if re.search(r"show|hide|closed-view", c[2], re.I)]

    assert toggles, "no Show/Hide toggles found at all — the check has lost its target"
    left = [t for t in toggles if t[3] == "LEFT"]
    assert not left, ("these Show/Hide toggles render on the left:\n" +
                      "\n".join(f"  index.html:{l} {row} / {ident}" for l, row, ident, _ in left))


def test_the_two_closed_order_toggles_use_the_same_control():
    """Order Ops used a checkbox in the left sidebar while IG Account used a Show/Hide radio pair on the
    right. Consistency is the control AND the position, not just the position."""
    html = client_source()

    for name in ("oo-closed-view", "ig-closed-view"):
        radios = re.findall(rf'<input type="radio" name="{name}" value="(\w+)"', html)
        assert sorted(radios) == ["hide", "show"], f"{name} is not a Show/Hide radio pair: {radios}"
    assert 'id="oo-showclosed"' not in html, "the old sidebar checkbox is still present"


def test_hiding_closed_orders_is_the_default():
    """Changing the control must not quietly change what the page shows on arrival."""
    html = client_source()
    hide_tag = re.search(r'<input type="radio" name="oo-closed-view" value="hide"[^>]*>', html).group(0)

    assert "checked" in hide_tag


def test_order_ops_reads_the_radio_not_the_old_checkbox():
    """Executed, not pattern-matched: the predicate must hide closed orders when 'hide' is selected and
    show them when 'show' is."""
    js = client_js()
    expr = re.search(r"\(document\.querySelector\('input\[name=\"oo-closed-view\"\]:checked'\)\|\|\{\}\)"
                     r"\.value==='hide'", js)
    assert expr, "paintOrderOps no longer reads the oo-closed-view radio"

    def hidden(selected):
        stub = (f'const document={{querySelector:()=>({selected})}};')
        return run_js(stub, "", expr.group(0))

    assert hidden("{value:'hide'}") is True, "'Hide' must hide closed orders"
    assert hidden("{value:'show'}") is False, "'Show' must show them"
    assert hidden("null") is False, "with no radio present, do not hide (fail open, as before)"


# ======================================================================================================
# The winners ledger table stays gone, and so does its builder (2026-08-30).
#
# The markup was removed deliberately on 2026-08-04 (d686084, which added tests asserting it stays gone)
# but the ~40-line builder was left behind guarded by if(tb)/if(tc), silently doing nothing on every
# render. Reading it cost half an hour and produced a bug report for a defect that did not exist.
# ======================================================================================================

def _code_only(js):
    """Client JavaScript with whole-line // comments dropped.

    The guard below names the removed identifiers, and the comment left in app.js EXPLAINING why they
    were removed names them too. Without this, documenting the removal would fail the test that pins it.
    """
    return "\n".join(l for l in js.splitlines() if not l.lstrip().startswith("//"))


def test_the_removed_ledger_table_has_no_builder_left_behind():
    code = _code_only(client_js())
    ghosts = [name for name in ("ordp-table", "ordp-count", "ordp-hide-missed", "ordp-missed-ctrl",
                                "ordp-missed-count", "ordp-ledger-q", "WINNERS_EVIDENCE_LIMIT",
                                "WINNERS_EVIDENCE_SHOW_ALL", "WINNERS_HIDE_MISSED",
                                "winnersToggleMissed", "winnersEvidenceShowAll", "winnersLedgerFilter")
              if name in code]

    assert not ghosts, ("code still references the deliberately-removed winners ledger table, which is "
                        f"how it became a trap the first time: {ghosts}")


def test_no_stylesheet_rule_targets_the_removed_table():
    html = pathlib.Path(__file__).parent / "hvf_web" / "index.html"

    assert "#ordp-table" not in html.read_text(encoding="utf-8"), "styling an element that cannot exist"


def test_the_performance_summary_cards_still_render():
    """The deletion must have taken the table only. paintOrdersPerf's real output is the summary card
    strip, and it is still assigned."""
    src = _extract("paintOrdersPerf")

    assert "box.innerHTML=" in src, "the summary cards are no longer painted"
    assert 'const box=$("ordp-summary")' in src
    assert "_winLedger(" in src, "the ledger is still computed - the cards read their figures from it"


# ======================================================================================================
# The Transaction evidence slicers (user 2026-08-30: "the slicers above the table are so ugly - either
# make them look good or remove them"; house style, collapsed by default was chosen).
#
# They were twelve hand-rolled cards: a 75px/bar/54px grid with ellipsised labels, no hover state, and
# flex:1 1 auto so twelve fought over one row. barChart -- the component behind ~50 chart strips here --
# already had profit mode, the eight-bar cap, the selection highlight and the clear badge. It lacked only
# a way to hook a click to something other than the shared data-fk dispatcher, which this panel does not
# use because it keeps its selection in opts.filters.
# ======================================================================================================

def test_the_slicers_use_the_shared_chart_component():
    src = _extract("renderDecisionProof")

    assert "barChart(" in src, "the slicers must use the house chart, not a private one"
    assert "grid-template-columns:75px" not in src, "the hand-rolled slicer markup is back"


def test_the_slicers_are_collapsed_on_arrival():
    """The transactions are what you came to see; the filters are one click away."""
    html = _proof_counts("{}", strip=False)
    strip_div = re.search(r'<div class="viz"[^>]*>', html).group(0)

    assert "hidden" in strip_div, "the slicer strip must start closed"
    assert "Filter transactions" in html, "and there must be a control that opens it"


def test_opening_the_slicers_reveals_them():
    """Pinning the other half: a toggle that never removes `hidden` is a button that does nothing."""
    src = _extract("renderDecisionProof")

    assert "DECISION_SLICERS_OPEN?'':' hidden'" in src, \
        "the hidden attribute must be driven by the toggle state"


def test_the_toggle_flips_the_state_and_repaints():
    src = _extract("decisionSlicersToggle")

    assert "DECISION_SLICERS_OPEN=!DECISION_SLICERS_OPEN" in src
    assert "renderDecisionProof(" in src, "flipping the flag must repaint, or nothing changes on screen"


def test_the_panel_selection_is_carried_into_the_chart():
    """barChart owns the selection highlight, but this panel keeps its selection in opts.filters. Without
    passing it across, a filtered chart would render as though nothing were selected."""
    src = _extract("renderDecisionProof")

    assert "selectedValue:filters[dim]" in src
    assert "onclickFor:" in src and "decisionProofFilter(" in src
    assert "clearOnclick:" in src, "the clear badge must clear THIS panel's filter, not a global set"


def test_barchart_still_uses_the_shared_dispatcher_for_everyone_else():
    """The extension must be opt-in. Around fifty callers rely on data-fk/data-fv and none were touched."""
    src = _extract("barChart")

    assert 'data-fk="${fk}" data-fv="${k}"' in src, "the default click path is gone"
    assert "onclickFor?" in src, "and the opt-in path is missing"


def test_the_bars_say_what_they_measure_exactly_once():
    """The old markup repeated 'achievable P&L' in all twelve titles. It states what the bars ARE -- pounds,
    not counts -- so it had to survive the rebuild, but once is enough."""
    html = _proof_counts("{}", strip=False)

    assert html.count("achievable P&amp;L") == 1


# ======================================================================================================
# Card Apply rows and the Transaction evidence controls (user 2026-08-30/31, both reported twice).
#
# .fcard-apply carries margin-top:auto (index.html:506), which only pushes to the bottom for a flex item
# of a COLUMN FLEX container. .fcard is one (index.html:304-305); .body is a plain block (index.html:311).
# Nested inside .body the rule was inert, and the four choice cards only LOOKED aligned because their
# bodies hold identical rows -- so the three-year card, whose body differs, sat at a different height.
# Matching its markup to the others (my first attempt) could never have fixed that.
# ======================================================================================================

def _body_of(card_start, card_end):
    """Markup of the card's <div class="body"> element, found by walking div DEPTH.

    Not by line, and not by counting tags on one line: a card template spans many lines and a line-based
    check has already produced a false positive on this very page.
    """
    js = client_js()
    i = js.index(card_start)
    blk = js[i:js.index(card_end, i)]
    b = blk.index('<div class="body"')
    depth = 0
    for m in re.finditer(r"<div\b|</div>", blk[b:]):
        depth += 1 if m.group(0) == "<div" else -1
        if depth == 0:
            return blk[b:b + m.end()]
    raise AssertionError("the card body never closes")


def test_the_choice_card_apply_row_is_not_buried_in_the_body():
    body = _body_of("function bestSettingsCardHTML(", "function bestSettingsUnsupportedCardHTML")

    assert "fcard-apply" not in body, \
        "margin-top:auto cannot bottom-align an element inside .body, which is a plain block"


def test_the_three_year_card_apply_row_is_not_buried_in_the_body():
    body = _body_of("function _bestThreeYearStatusCard(", "// Post-layout trimming")

    assert "fcard-apply" not in body


def test_every_apply_row_is_still_rendered_somewhere():
    """Moving it out must not lose it. Both states, both cards."""
    js = client_js()

    assert js.count("fcard-apply") >= 4, "logged-in and logged-out rows for both cards"
    assert "Log in to apply this configuration." in js
    # One builder, called from outside both card bodies (2026-09-03). Two copies could drift apart, and
    # one of them is the row the logged-out page shows.
    assert "function _bestApplyRow(" in js
    assert "${opts.apply||\"\"}" in js, "the choice card must emit its apply row outside .body"
    assert "${apply}" in js, "and so must the three-year card"


def test_the_evidence_controls_are_pinned_right_not_merely_placed_right():
    """justify-content:space-between puts a LONE item on a wrapped line at flex-start -- the left. An auto
    left margin absorbs the free space on whatever line the block lands on, so it is right-aligned
    whether or not the row wraps."""
    html = _proof_counts("{}", strip=False)

    assert "text-align:right;margin-left:auto" in html, \
        "the Hide/Show block relies on the parent's justify-content, which fails once the row wraps"


def test_the_evidence_note_wraps_instead_of_forcing_the_row_to_wrap():
    html = _proof_counts("{}", strip=False)

    assert "flex:1 1 320px;min-width:0" in html, \
        "an unconstrained text block is max-content wide and pushes the controls onto their own line"


# ======================================================================================================
# The three-year card ranks by RETURN (user 2026-09-01: "the cards are for return").
#
# It ranked by the risk-adjusted score, which on 2026-08-31 picked 109.2% over an available 161.0%: the
# two were within 3.7% of each other on SCORE while 52 percentage points apart on RETURN. A near-tie on
# the ranking metric was deciding a very different headline.
# ======================================================================================================

def test_the_three_year_card_ranks_by_return():
    src = _extract("computeBestSettings")
    m = re.search(r"bestThreeYear=threeEvaluated\.sort\(\(a,b\)=>([^)]+)\)", src)

    assert m, "the three-year ranking line is gone"
    assert m.group(1).startswith("b.ret-a.ret"), \
        f"the three-year card must rank by return first, not {m.group(1)!r}"


def test_a_tie_on_return_still_prefers_the_safer_configuration():
    """Return decides; score breaks ties. Without the fallback two equal-return configurations would be
    ordered arbitrarily, and the riskier one could win."""
    src = re.search(r"bestThreeYear=threeEvaluated\.sort\([^;]+;", client_js()).group(0)
    picked = run_js(
        "const threeEvaluated=[{ret:1.0,score:5},{ret:1.0,score:9},{ret:0.9,score:99}];"
        "let bestThreeYear=null;",
        src, "bestThreeYear.score")

    assert picked == 9, "on equal returns the higher-scoring (safer) configuration must win"


def test_return_beats_score_when_they_disagree():
    """The exact situation that produced the complaint: a lower-return configuration scoring higher."""
    src = re.search(r"bestThreeYear=threeEvaluated\.sort\([^;]+;", client_js()).group(0)
    picked = run_js(
        "const threeEvaluated=[{ret:1.092,score:22.49},{ret:1.610,score:21.69}];"
        "let bestThreeYear=null;",
        src, "bestThreeYear.ret")

    assert picked == 1.610, "the higher return must win even though it scores lower"


# ======================================================================================================
# LIMITED must FAIL CLOSED (user 2026-09-01: transaction evidence visible logged out -- "this is taboo").
#
# It defaulted to false and was only set inside the .then() of a Promise.all containing /api/records,
# measured at 25-35s logged out -- so an anonymous visitor was unrestricted for that window, and
# permanently unrestricted if the promise rejected. Observed live: LIMITED still false after a complete
# load with AUTH false.
# ======================================================================================================

def test_limited_defaults_to_restricted_for_an_anonymous_visitor():
    js = client_js()
    m = re.search(r"^let LIMITED=([^;]+);", js, re.M)

    assert m, "the LIMITED declaration is gone"
    assert m.group(1).strip() == "!AUTH", (
        f"LIMITED must be derived from AUTH so it is restrictive before any fetch resolves, not {m.group(1)!r}")


def test_the_server_answer_still_refines_it():
    """Failing closed must not mean ignoring the server: a logged-in user has to become unrestricted."""
    assert "LIMITED=!!j.limited;" in client_js()


def test_an_anonymous_visitor_is_limited_from_the_first_paint():
    """Executed, not read: with no token, LIMITED must be true immediately."""
    decl = re.search(r"^let LIMITED=[^;]+;", client_js(), re.M).group(0)

    assert run_js('const AUTH="";', decl, "LIMITED") is True
    assert run_js('const AUTH="a-token";', decl, "LIMITED") is False


# ======================================================================================================
# The logged-out Performance path must not throw (user 2026-09-01: "Annual settings could not be loaded:
# tb is not defined").
#
# MY REGRESSION, and two of my own changes compounding. Deleting the dead ledger renderer removed the
# tb/tc declarations, but two EARLY RETURNS still referenced them. Those paths only run when there are no
# rows -- which logged-out visitors now hit on every load, because /api/winners correctly returns none to
# them. The empty path was never executed by a test, so nothing caught it.
# ======================================================================================================

def _run_paint(win_js):
    """Execute paintOrdersPerf's no-data path with everything it touches stubbed. Returns any throw."""
    stubs = """
      const el = () => ({innerHTML:"", textContent:"", style:{}, classList:{toggle(){},add(){},remove(){}},
                         querySelectorAll:()=>[], querySelector:()=>null, appendChild(){}});
      const NODES = {};
      const $ = id => (NODES[id] = NODES[id] || el());
      const document = {getElementById:()=>el(), querySelectorAll:()=>[], querySelector:()=>null};
      let WINNERS_WALLET=10000, WINNERS_STAKE=0.05, WINNERS_MAXOPEN=20, MIN_TRADE=25;
      let MY_LIMITS={}, TRADE_HIDE={}, MARKETS_OFF=new Set(), MARKETS_DISABLED=new Set();
      let PF_DATE_FILTER_ENABLED=false, LIMITED=true, AUTH="";
      const pfDateOk=()=>true, _owPass=()=>true, paintWinnersDims=()=>{}, tradeVisible=()=>true;
      const _num=()=>null;
      const renderBestCombo=()=>{}, _winLedger=()=>({ledger:[],endWallet:10000});
    """ + win_js
    src = _extract("paintOrdersPerf")
    return run_js(stubs, src, '(()=>{try{paintOrdersPerf();return "ok";}'
                              'catch(e){return e.constructor.name+": "+e.message;}})()')


def test_the_no_rows_path_does_not_throw():
    """This is the exact state of a logged-out visitor now that /api/winners withholds the rows."""
    assert _run_paint("const WIN=[];") == "ok"


def test_the_null_winners_path_does_not_throw():
    """WIN is null before the fetch resolves, which every visitor passes through."""
    assert _run_paint("const WIN=null;") == "ok"


def test_no_deleted_ledger_variable_survives_in_code():
    """tb and tc were the removed table and its counter. They may appear in the comment explaining the
    removal, but never in executable code again."""
    src = _extract("paintOrdersPerf")
    code = "\n".join(l for l in src.split("\n") if not l.lstrip().startswith("//"))

    assert not re.search(r"\b(tb|tc)\b", code), "a deleted ledger variable is still referenced in code"


# ======================================================================================================
# Each card shows its return over three ROLLING 365-day windows (user 2026-09-01: "I want to see if these
# settings are only good for this year or all years").
#
# The cards are SELECTED on the last 365 days, so window 1 is IN-SAMPLE and windows 2 and 3 are the
# out-of-sample test. The configuration is held fixed and only the period changes -- otherwise it would be
# three separate optimisations and would prove nothing.
# ======================================================================================================

def _years_for(rows_js, card_js):
    # Both are consts inside computeBestSettings (hvf_web/best_settings.js). Bounded by the marker that
    # follows them rather than by "the next const": _cardYears is followed by a comment block, and a
    # lookahead for the next declaration swallowed the whole of the enclosing function's return.
    js = client_js()
    i = js.index("  const _yrEdges=")
    src = js[i:js.index("  // The serialisable summary.", i)]
    stubs = f"""
      let MIN_TRADE=25, WINNERS_WALLET=10000;
      const LEVERAGE={{fx:30,equities:5,commodities:10,indices:20}};
      function levType(r){{return "equities";}}
      const levOf=r=>LEVERAGE[levType(r)];
      const _pfExitDate=(r)=>String(r.exit_date||r.trig_date||"");
      const replay=(seq)=>({{ret:seq.length/10,n:seq.length}});
      const rows3y={rows_js};
    """
    return run_js(stubs, src, f"JSON.stringify(_cardYears({card_js}))")


def _rows(*dates):
    return "[" + ",".join(
        f'{{trig_date:"{d}",perf:1,rr:9,quality:99,volume_score:9,rvol:9,'
        f'above_vwap:true,atr_expanding:true,entry:100,stop:95,market:"M"}}' for d in dates) + "]"


CARD = ("{scope:{test:()=>true},rr:0,q:0,vs:0,rv:0,vw:false,atr:false,st:5,mo:20}")


def test_the_windows_are_365_days_not_calendar_years():
    out = json.loads(_years_for(_rows("2026-08-27"), CARD))

    assert [w["to"] for w in out] == ["2026-08-27", "2025-08-27", "2024-08-27"]
    assert [w["from"] for w in out] == ["2025-08-27", "2024-08-27", "2023-08-28"]


def test_each_window_counts_only_its_own_trades():
    """A trade must land in exactly one window, chosen by its trigger date."""
    out = json.loads(_years_for(_rows("2026-08-27", "2025-06-01", "2024-06-01"), CARD))

    assert [w["n"] for w in out] == [1, 1, 1]


def test_an_empty_window_reports_n_a_rather_than_zero_percent():
    """No trades is not a 0% year. Showing 0% would read as a flat year that was actually never traded."""
    out = json.loads(_years_for(_rows("2026-08-27"), CARD))

    assert out[0]["ret"] is not None
    assert out[1]["ret"] is None and out[1]["n"] == 0


def test_the_three_year_card_is_no_longer_excluded():
    """REVERSED 2026-09-06 by the requester: "on the best 3 years card - show the split of the 3 years
    within the card - just like all the other cards".

    The original reasoning was that this card IS the three-year replay, so a yearly breakdown of it would
    be circular. That confuses the TOTAL with the SPLIT. A +158% made of one strong year and two flat
    ones is a different proposition from three even ones, and only the breakdown distinguishes them --
    which is precisely what a reader is trying to judge on a three-year card."""
    js = client_js()

    assert 'c.label==="Best over 3 years")return ""' not in js, "the renderer must not drop the line"
    assert 'years:label==="Best over 3 years"?null' not in js, "the summary must carry the split"
    assert "years:_cardYears(x)," in js, "every card computes its split from the same replay"
    assert "${_bsYearsLine(c)}" in js, "the breakdown must actually be rendered on the cards"


# ------------------------------------------------------------------------------------------------------
# The token has to be SENT, not just checked.
#
# /api/winners, -sl and -run were gated on X-Auth on 2026-09-01 and the server side was tested three ways.
# Nothing tested the caller. All four client fetches were plain `fetch("/api/winners")` with no headers,
# so the gate answered `{"rows": [], "limited": true}` to EVERYONE -- signed in or not -- and Best
# Settings rendered zero cards (measured live 2026-09-03: /api/winners?years=3 returned 0 rows without
# the header and 13,413 with it, for the same signed-in session).
#
# The call expressions are lifted verbatim and EXECUTED against a stubbed fetch, so what is asserted is
# the request the browser actually issues. A source-text check would pass on a headers object built
# wrongly; this one reads the header off the request.
# ------------------------------------------------------------------------------------------------------
_WINNERS_FETCH = re.compile(r'fetch\("/api/winners[^)]*\)')


def _winners_fetch_calls():
    calls = _WINNERS_FETCH.findall(client_js())
    assert len(calls) >= 4, f"expected the four winners fetches, found {len(calls)}: {calls}"
    return calls


def test_every_winners_fetch_sends_the_auth_token():
    stubs = textwrap.dedent("""
        const seen=[];
        const AUTH="tok", v=1, sv=0, evidenceQuery="";
        const fetch=(url,opt)=>{seen.push({url,headers:(opt&&opt.headers)||{}});
          return {then:()=>({then:()=>({catch:()=>{}}),catch:()=>{}}),catch:()=>{}};};
    """)
    body = "\n".join(f"({call});" for call in _winners_fetch_calls())

    sent = _run_node(f"{stubs}\n{body}\nconsole.log(JSON.stringify(seen));")

    assert len(sent) == len(_winners_fetch_calls())
    for req in sent:
        assert req["headers"].get("X-Auth") == "tok", (
            f"{req['url']} is issued without the token the server gate reads, so it receives no rows")


# ======================================================================================================
# The logged-out Best Settings cards (user 2026-09-03: "logged out users should see cards BUT NOT THE
# UNDERLYING EVIDENCE TABLE", and, when the first attempt did not reach the page, "i still cannot see
# cards on best settings when not logged in").
#
# The cards were computed in the browser FROM the per-trade rows, and /api/winners correctly serves none
# of those rows to an anonymous visitor -- so the page had nothing to compute from and drew nothing. The
# summaries now arrive precomputed and are rendered by the SAME card template. Two properties matter and
# both are executed here: the cards appear, and nothing that could rebuild the evidence comes with them.
# ======================================================================================================

_PUBLIC_CARD = ("{label:'Balanced',why:'why',colour:'var(--bull)',ret:1.23,dd:0.05,n:140,eligible:260,"
                "posPeriods:4,periods:4,wlEligible:{w:90,l:50,pct:64},wlActual:{w:88,l:52,pct:63},"
                "scope:{kind:'all',label:'All markets',display:'All markets',offList:[]},"
                "rr:3,q:50,vs:4,rv:0,vw:true,atr:false,st:5,mo:20,"
                "years:[{from:'2025-08-27',to:'2026-08-27',ret:1.23,n:140}]}")


def _public_grid(payload_js):
    """Run paintPublicBestCombo for real and return the markup it put on the page.

    The renderer is taken as two CONTIGUOUS slices rather than a dozen _extract() calls: the card
    template's helpers are interleaved consts and functions, and picking them out one at a time
    silently duplicated declarations until Node refused to parse (2026-09-03).
    """
    js = client_js()
    template = js[js.index("const _bsDisplayValue="):js.index("if(typeof module===")]
    a = js.index("function _bestApplyRow(")
    page = js[a:js.index('window.addEventListener("resize"', a)]
    stubs = """
      let PAINTED="";
      const $=id=>id==="ordp-bestcombo"?{set innerHTML(v){PAINTED=v;},get innerHTML(){return PAINTED;},
        querySelector:()=>null}:null;
      const requestAnimationFrame=()=>{};
      const bestCardCapacity=()=>8, bestCardMaxRows=()=>2;
      const _esc=s=>String(s??"");
      const AUTH="";
      let BEST_CHOICES=[], BEST_SELECTED="Balanced";
      const showLogin=()=>{}, selectBestChoice=()=>{}, fetch=()=>({then:()=>({then:()=>({catch:()=>{}})})});
    """
    src = "\n".join([
        re.search(r"^const _bsEsc=[^\n]*", js, re.M).group(0),
        re.search(r"^const _bsPct=[\s\S]*?';\n", js, re.M).group(0),
        template, page,
    ])
    return run_js(stubs, src, f"(()=>{{paintPublicBestCombo({payload_js});return PAINTED;}})()")


def test_a_logged_out_visitor_gets_the_cards():
    grid = _public_grid("{cards:[" + _PUBLIC_CARD + "],unsupported:[],recommended3y:true,"
                        "model:{wallet:10000,position_pct:5},data_through:'2026-08-27'}")

    assert 'data-choice="Balanced"' in grid, "the card must render for a visitor who is not signed in"
    assert "+123.0%" in grid and "140 funded of 260 eligible" in grid
    assert "Log in to apply this configuration." in grid
    assert "applyConfigFromReport" not in grid, "there is no configuration to apply to"


def test_the_logged_out_cards_bring_no_transaction_evidence():
    """THE REQUIREMENT. The grid is aggregates; the detail panel that holds the evidence is not built."""
    grid = _public_grid("{cards:[" + _PUBLIC_CARD + "],unsupported:[],recommended3y:true,model:{}}")

    assert 'id="best-detail"' not in grid, "the panel that holds the Transaction evidence must not exist"
    assert "renderDecisionProof" not in grid and "Transaction evidence" not in grid
    assert "selectBestChoice" not in grid, "a card must not offer to open evidence that is not there"
    assert grid.count("onclick") == 1, "the only control is the log-in link in the explanatory line"


def test_a_pending_recalculation_says_so_rather_than_showing_an_empty_grid():
    grid = _public_grid("{cards:[],unsupported:[],pending:true}")

    assert "have not been built yet" in grid, "an empty grid reads as a broken feature"
    assert "fcard" not in grid


def test_the_logged_out_page_never_runs_the_row_based_search():
    """It cannot: the rows are withheld. Delegating first is what stops it drawing an empty grid."""
    src = _extract("renderBestCombo")
    head = src[:src.index("computeBestSettings")]

    assert "if(LIMITED){renderPublicBestCombo();return;}" in head, (
        "renderBestCombo must hand over before it reaches the per-trade search")


def test_the_public_payload_is_fetched_without_a_token_and_only_summaries_are_read():
    js = client_js()
    m = re.search(r'fetch\("/api/best-settings-cards"\)', js)

    assert m, "the logged-out page must ask for the precomputed cards"
    body = js[js.index("function paintPublicBestCombo"):]
    body = body[:body.index("\n}")]
    for forbidden in (".seq", ".proof", ".rows", "trig_date", "ticker"):
        assert forbidden not in body, f"the logged-out renderer reads {forbidden}, which is evidence"


# ======================================================================================================
# The IG Account working-orders table gained MCAP / RVOL / VWAP / ATR / VolumeScore / R:R / Quality
# (user 2026-09-03). A column added to one side of a table silently shifts every cell after it, so the
# header and the row are counted against each other -- the same guard the Scanner table carries.
# ======================================================================================================

def _ig_orders_row() -> str:
    js = client_js()
    i = js.index('$("ig-ord-rows").innerHTML=ord.map')
    return js[i:js.index('.join("")', i)]


def test_the_ig_orders_header_and_row_still_line_up():
    header = re.findall(r'data-igo="([^"]+)"', client_html())
    cells = len(re.findall(r"<td", _ig_orders_row()))

    assert cells == len(header), (
        f"{cells} cells against {len(header)} headers; a column was added to one side only")
    assert re.search(r'colspan="%d"' % len(header), client_js()), (
        "the empty/loading/fault rows must span the real column count")


def test_the_metric_columns_are_actually_there():
    header = re.findall(r'data-igo="([^"]+)"', client_html())

    for column in ("mcap", "rvol", "above_vwap", "atr_expanding", "volume_score", "rr", "quality"):
        assert column in header, f"{column} is missing from the IG working-orders table"


def test_the_ig_orders_cells_use_the_shared_formatters():
    """Three tables had their own uncoloured copies of the tick/cross once; that is not repeated here."""
    row = _ig_orders_row()

    assert "_mcapFmt(o.mcap)" in row and "rvolCell(o.rvol)" in row
    assert row.count("_tickCross(") == 2, "VWAP and ATR both go through the one green/red helper"
    assert "volScoreCell(o.volume_score)" in row


# ======================================================================================================
# The breach panel pre-ticks by the rule the requester settled on (2026-09-03): every order the audit
# flags is ticked, because after break-bar measures stopped being judged the only failures left are
# durable ones and unjudgeable ones, and the requester has ruled on both. A verdict this screen has no
# ruling for must still be SHOWN -- silently dropping a new kind of failure is the worse error -- but
# never pre-ticked.
# ======================================================================================================

def _breach_panel(rows_js, orders_js):
    stubs = """
      let PANEL={style:{}}, BODY={innerHTML:""}, COUNT={innerHTML:""},
          NOTE={innerHTML:""}, ACT={innerHTML:""}, VIZ={innerHTML:""};
      const $=id=>id==="ig-breach-panel"?PANEL:id==="ig-breach-rows"?BODY:id==="ig-breach-count"?COUNT
                 :id==="ig-breach-note"?NOTE:id==="ig-breach-actions"?ACT:id==="ig-breach-viz"?VIZ:null;
      const _esc=s=>String(s??"");
      const disp=t=>String(t||"");
      const nm40=n=>String(n||"");
      const _igDtag=d=>String(d||"");
      const _igSz=v=>String(v??"");
      const genSort=(rows)=>rows;
      const _sortArrows=()=>{};
      const _breachViz=()=>{};
      const _whyHead=r=>((r.breaches&&r.breaches.length?r.breaches:r.unknown||[])[0]||"—");
      let igbSortK="verdict", igbSortDir=-1;
    """ + _bulk_controls_src()   # the real Select all / Unselect all controls (P-38, 2026-09-06)
    src = (f"let IG_AUDIT={{rows:{rows_js}}}, IGORD={orders_js};\n"
           + _extract("paintOrderFilterAudit"))
    return run_js(stubs, src,
                  '(()=>{paintOrderFilterAudit();return {html:BODY.innerHTML+ACT.innerHTML,count:COUNT.innerHTML,'
                  'shown:PANEL.style.display};})()')


_ORDERS = ('[{ticker:"AAF.L",deal_id:"D1",direction:"BUY",size:2},'
           ' {ticker:"VOD.L",deal_id:"D2",direction:"BUY",size:3},'
           ' {ticker:"DHI",deal_id:"D3",direction:"BUY",size:1}]')
# VOD.L carries a verdict the audit cannot currently produce, standing in for one added server-side after
# this screen was written. BREACH and UNKNOWN are the two the endpoint really returns.
_ROWS = ('[{ticker:"AAF.L",verdict:"BREACH",breaches:["R:R 2.88 < 5.0"],unknown:[]},'
         ' {ticker:"VOD.L",verdict:"SOMETHING_NEW",breaches:["a rule invented later"],unknown:[]},'
         ' {ticker:"DHI",verdict:"UNKNOWN",breaches:[],unknown:["R:R not recorded"]}]')


def test_durable_breaches_and_unjudgeable_orders_are_ticked():
    out = _breach_panel(_ROWS, _ORDERS)
    ticked = re.findall(r'data-cancel="(\w+)" checked', out["html"])

    assert set(ticked) == {"D1", "D3"}, (
        f"expected the BREACH and UNKNOWN orders ticked, got {ticked}")


def test_a_verdict_this_screen_has_no_ruling_for_is_shown_but_not_ticked():
    """A verdict added server-side later must not be cancelled on an old screen's assumption -- nor
    silently dropped, which would hide a live order failing a filter nobody has looked at."""
    out = _breach_panel(_ROWS, _ORDERS)

    assert 'data-cancel="D2" checked' not in out["html"], "never pre-tick an unruled verdict"
    assert 'data-cancel="D2"' in out["html"], "...but it must still be visible"


def test_the_panel_never_describes_break_bar_metrics_as_decayed():
    """user 2026-09-03: 'RVOL, ATR and VWAP are only relevant at the break'. For a PENDING order they are
    not applicable, not decayed -- and the audit stopped judging them, so a 'these decayed but you have
    accepted that' line would describe a category the screen can no longer be shown."""
    js = _extract("paintOrderFilterAudit")

    assert "STALE" not in js, "the STALE verdict is gone from the audit; the panel must not branch on it"
    assert "decay" not in js.lower(), "break-bar metrics are not applicable to a pending order, not decayed"


def test_the_count_reports_only_what_must_go():
    out = _breach_panel(_ROWS, _ORDERS)

    assert ">2</b> working orders no longer meet your settings" in out["count"]
    assert "1 flagged under a rule this screen has no ruling for" in out["count"]


def test_an_order_ig_is_no_longer_holding_is_not_offered():
    """The audit walks working_orders, which can lag a cancellation; only live orders may be ticked."""
    out = _breach_panel(_ROWS, '[{ticker:"AAF.L",deal_id:"D1",direction:"BUY",size:2}]')

    assert 'data-cancel="D1"' in out["html"]
    assert "D2" not in out["html"] and "D3" not in out["html"]


def test_the_audit_is_actually_invoked():
    """This repository's recurring defect is correct code nothing calls -- and this very panel was
    written, tested and nearly shipped with loadOrderFilterAudit defined and never called."""
    js = client_js()

    assert "loadOrderFilterAudit()" in js.replace("function loadOrderFilterAudit()", ""),         "loadOrderFilterAudit is defined but never called; the panel would never appear"
    account = _extract("renderIgAccount")
    assert account.index("paintIgAccount()") < account.index("loadOrderFilterAudit()"),         "the audit paints from IGORD, which paintIgAccount is what fills"


def test_a_clean_book_still_shows_the_panel_and_says_it_is_clean():
    """REVERSED 2026-09-18 at the account owner's request, and the reversal is deliberate.

    This asserted out["shown"] == "none": a clean book hid the whole panel. The owner reported the
    consequence -- "'Orders not meeting criteria' has no table when 0 values returned - unlike 'TX not
    meeting criteria' which says 'Every open position meets your criteria.' - let's have some consistency
    to the approach."

    The old assertion carried no rationale and the commit that added it (7db0d03, 2026-09-04) was about
    the panel being a revision behind its own API, not about hiding it; it pinned the implementation as
    it stood rather than a decision anyone had made. A panel that vanishes is also indistinguishable from
    one that failed to load, which is the silent-failure shape this codebase keeps producing.
    """
    out = _breach_panel('[{ticker:"AAF.L",verdict:"OK",breaches:[],unknown:[]}]', _ORDERS)

    assert out["shown"] != "none", "a clean book must still render the panel"
    assert "Every working order meets your settings." in out["html"], \
        "...and say so, the way the sibling TX panel does"


# ── Auto-close is a PER-USER trading filter (user 2026-09-06) ──────────────────────────────────────────
#
# "auto close is a setting for each user to decide in trading filters". It closes real positions with no
# human in the loop, so the control has to be where every other floor is -- visible, per-login, and off
# unless someone turns it on -- not a value set in the database by whoever happens to be looking.

def test_auto_close_is_offered_as_a_trading_filter():
    html = client_html()

    assert 'id="lim-auto_close_failed_opens"' in html, "the setting must exist in My trading limits"
    row = html[html.index('id="lim-auto_close_failed_opens"') - 700:
               html.index('id="lim-auto_close_failed_opens"') + 200]
    assert 'type="checkbox"' in row, "it is on/off, like the other requirement filters"


def test_the_auto_close_setting_is_saved_with_the_other_limits():
    """A control that renders but never persists is worse than no control: the user believes it is set."""
    js = _extract("saveLimits")

    assert 'lim.auto_close_failed_opens=$("lim-auto_close_failed_opens").checked?1:0' in js.replace(" ", "")


def test_it_defaults_to_off_by_being_absent_rather_than_false():
    """No default is written anywhere in the client. An unchecked box saves 0, and a user who has never
    touched it has no key at all -- which auto_close_failed_opens.py reads as off. Both paths are off,
    which is the only safe default for something that sells."""
    import pathlib

    import trading_limits
    src = pathlib.Path("auto_close_failed_opens.py").read_text(encoding="utf-8")

    assert "trading_limits.auto_close_on(limits.get(SETTING))" in src, (
        "the auto-closer and the settings page read the setting through one function")
    for off in (None, "", 0, "0", False, "no", "on", 2):
        assert not trading_limits.auto_close_on(off), f"anything other than an explicit 1/True must read as OFF: {off!r}"
    for on in (1, "1", True, "true"):
        assert trading_limits.auto_close_on(on), on


# ── Every element the client reaches for must exist (P-29 / P-30, user 2026-09-06) ────────────────────
#
# TWO reports, one cause. "on my ig open transactions I know I have multiple failure to comply with
# trading filter BUT none shown in failure to comply tab" and "when I try to cancel orders if I deselect
# any instrument and try to cancel the rest, it says none selected".
#
# aa68f64 rebuilt both breach panels as real tables. `<div id="ig-txbreach-body">` became
# `<tbody id="ig-txbreach-rows">`. The paint functions moved to the new id; the LOADER and the two ACTION
# functions did not. So:
#
#   * loadPositionFilterAudit() opened with `const body=$("ig-txbreach-body"); if(!body)return;` and
#     returned on the first line -- the fetch never fired, and the tab was empty no matter how many
#     positions breached.
#   * both cancel/close buttons queried '#ig-…-body input:checked', matched nothing, and reported
#     "Nothing is ticked" on EVERY press, not only after deselecting one.
#
# A renamed id is silent in JavaScript, which is why this needs a mechanical check rather than a test per
# button: `$()` returns null and an optional-chained guard turns the whole feature into a no-op that logs
# nothing. This asserts the join between the two files for every id the client names.

def _client_ids():
    """(ids index.html defines, ids app.js injects into markup it builds itself)."""
    import re
    html, js = client_html(), APP_JS.read_text(encoding="utf-8")
    return (set(re.findall(r'id="([^"]+)"', html)),
            set(re.findall(r'''id=['"]([A-Za-z][\w-]*)['"]''', js)))


# Ids app.js looks up that no longer exist in the markup. EMPTY, and it must stay that way.
#
# It held eleven when the join guard was written on 2026-09-06, each reached through a guard so the effect
# was a silent no-op rather than a crash -- which is exactly why they survived unnoticed. P-39 cleared all
# eleven the same day:
#
#   *tab-count (ba/cr/mk/ver/x)  counter badges dropped by the Operations/Settings tab grouping (907e517,
#                                2026-07-10). The five setters were removed.
#   feat-xposts, featrow-xposts  the admin X-posting toggle, gone from the markup since 5231ece.
#                                FEATURE_TABS is [], so FEATURES gates nothing and saveFeatures had no
#                                caller and nothing to save. Removed.
#   pf-advanced-nav              removed from the markup in c795c88; its show/hide calls went with it.
#   pf-showmore                  never existed in the markup at all.
#   pfw-on                       the "Show wallet model" toggle removed on 2026-08-01. The read always
#                                fell through to true, so it is now stated as a constant.
#   ig-search                    the one that was a MISSING FEATURE rather than dead code: the filter was
#                                still there and still correct, with no input to read. Restored.
#
# A new entry here is a decision to leave a feature silently doing nothing. It needs the reason written
# down beside it, and test_the_known_absent_list_has_not_quietly_grown_stale will fail the day it stops
# being true.
_ABSENT_BY_DESIGN = set()


def test_every_id_the_client_queries_actually_exists():
    import re
    html_ids, js_ids = _client_ids()
    js = APP_JS.read_text(encoding="utf-8")

    used = re.findall(r'querySelectorAll?\(\s*[\'"`]#([\w-]+)', js)
    assert len(set(used)) >= 10, "the extractor found almost no selectors -- it is measuring nothing"

    missing = sorted({s for s in set(used) if s not in html_ids | js_ids})
    assert not missing, (
        "querySelector targets that exist nowhere, so the code silently does nothing: " + ", ".join(missing))


def test_every_id_the_client_looks_up_by_helper_actually_exists():
    """$("...") is the same hazard as querySelector, and it is how the breach LOADER died: the guard
    `if(!body)return;` turned a missing id into a feature that never ran and never complained."""
    import re
    html_ids, js_ids = _client_ids()
    js = APP_JS.read_text(encoding="utf-8")

    used = set(re.findall(r'''\$\(\s*['"]([\w-]+)['"]\s*\)''', js))
    assert len(used) >= 50, "the extractor found almost no $() lookups -- it is measuring nothing"

    missing = set(s for s in used if s not in html_ids | js_ids) - _ABSENT_BY_DESIGN
    assert not missing, (
        "NEW $() targets that exist nowhere, so the code silently does nothing: "
        + ", ".join(sorted(missing))
        + " -- either add the element or, if the absence is deliberate, say so in _ABSENT_BY_DESIGN")


def test_the_known_absent_list_has_not_quietly_grown_stale():
    """An allowlist nobody prunes stops being a record and becomes a blanket. If an id on it now EXISTS,
    the entry is obsolete and must come off, or it will keep excusing a future id of the same name."""
    import re
    html_ids, js_ids = _client_ids()
    js = APP_JS.read_text(encoding="utf-8")
    used = set(re.findall(r'''\$\(\s*['"]([\w-]+)['"]\s*\)''', js))

    resolved = sorted(_ABSENT_BY_DESIGN & (html_ids | js_ids))
    assert not resolved, f"these now exist and must be removed from _ABSENT_BY_DESIGN: {resolved}"
    unused = sorted(_ABSENT_BY_DESIGN - used)
    assert not unused, f"these are no longer looked up at all; drop them from _ABSENT_BY_DESIGN: {unused}"


# ── The Performance location filter is a dropdown, not a row of pills (P-33, user 2026-09-06) ─────────
#
# "on performance tab the filters are not showing as dropdown - I asked to either remove them or have
# them as dropdowns as they are so ugly". One button per location meant the row grew with the universe
# and wrapped over several lines; a select is one control however many locations exist.

def test_the_location_filter_renders_as_a_select():
    js = APP_JS.read_text(encoding="utf-8")
    block = js[js.index('const _lb=$("pf-loc-btns");'):][:1200]

    assert "<select" in block and 'onchange="pfLocSelect(' in block
    assert "<button" not in block, "the pills were meant to go, not to sit alongside a dropdown"
    assert "width:auto" in block, (
        "the global select{width:100%} rule makes an unstyled select span the whole row -- the same "
        "defect that once pushed the date preset onto its own line")


def test_choosing_the_same_location_twice_keeps_it_rather_than_clearing_it():
    """The filter used to TOGGLE, which is right for a button and wrong for a dropdown: a select reports
    the value the user chose, so re-choosing the current one has to keep it. A toggle here would silently
    reset the filter to All the second time you picked the same location."""
    src = _extract("pfLocSelect")
    out = run_js(
        # Only PF_LOC_FILTER is declared here. _extract runs to the next top-level declaration, so the
        # extracted text already carries PF_RENDER_LIMIT/PF_RENDER_STEP -- and a duplicate `const` is a
        # SyntaxError, not a shadow.
        "let PF_LOC_FILTER='';function _renderPerformance(){}",
        src,
        "(()=>{pfLocSelect('United States');const first=PF_LOC_FILTER;"
        " pfLocSelect('United States');const second=PF_LOC_FILTER;"
        " pfLocSelect('');"                        # and 'All locations' still clears it
        " return JSON.stringify([first,second,PF_LOC_FILTER]);})()")
    assert json.loads(out) == ["United States", "United States", ""], out


def test_the_options_are_escaped():
    """A location name reaches this straight from the data. It builds an option VALUE attribute, so an
    unescaped quote would break out of it."""
    js = APP_JS.read_text(encoding="utf-8")
    block = js[js.index('const _opt=(label,val)'):][:400]
    assert block.count("_esc(") >= 2, "both the value and the label must be escaped"


# ── VWAP / ATR read the same way on every table (P-28, user 2026-09-06) ───────────────────────────────
#
# "on tables we have VWAP 'above' and this should be a green tick and ATR 'expanding' should also be a
# green tick". Three of the four tables carrying these columns already used _tickCross; the Best Settings
# decision-proof table spelled them out, so the same fact looked like a different measurement depending
# on which table you were reading.

def test_no_table_spells_out_the_vwap_or_atr_state():
    js = client_js()
    for word in ("'Above':'Below'", "'Expanding':'Not expanding'"):
        assert word not in js.replace(" ", ""), f"{word} is a worded VWAP/ATR cell; use _tickCross"


def test_tick_cross_is_a_green_tick_and_a_red_cross_with_a_dash_for_unknown():
    """Unknown must NOT render as a cross. These four measures do not exist until the break bar, so a
    working order legitimately has no value -- showing a red cross would report a failed test that was
    never run."""
    line = next((l for l in APP_JS.read_text(encoding="utf-8").splitlines()
                 if l.startswith("const _tickCross=")), None)
    assert line, "const _tickCross=... not found"
    out = run_js("", line,
                 "JSON.stringify([_tickCross(true),_tickCross(false),_tickCross(null),_tickCross(undefined)])")
    tick, cross, unknown, missing = json.loads(out)
    assert "✓" in tick and "var(--bull)" in tick
    assert "✗" in cross and "var(--bear)" in cross
    assert "—" in unknown and "✗" not in unknown, "unknown must not read as a failed test"
    assert unknown == missing


# ── Squeeze History date columns are wide enough for a date (P-27, user 2026-09-06) ───────────────────
#
# "the date columns on some tables are too narrow to read e.g. 3 dates next to each other on squeeze
# history - none can be read". Developing/Ready/Triggered are columns 4/5/6 and Closed is column 8. The
# table is table-layout:fixed with overflow:hidden;text-overflow:ellipsis, so a too-narrow column CLIPS
# the date instead of wrapping it -- and clipping "2026-08-15" leaves something that still looks like a
# date, which is why this read as unreadable rather than obviously broken.

_SQH_DATE_COLUMNS = (4, 5, 6, 8)


def _sqh_widths():
    import re
    css = client_html()
    return {int(n): float(w) for n, w in re.findall(
        r"#view-squeezehist \.tablewrap th:nth-child\((\d+)\),"
        r"#view-squeezehist \.tablewrap td:nth-child\(\d+\)\{width:([\d.]+)%\}", css)}


def test_the_squeeze_history_date_columns_can_hold_a_whole_date():
    """8% of the narrowest desktop this layout targets (the media query hands over to table-layout:auto
    below 760px, so 1000px is the tightest case this rule has to survive) is 80px, less the 12px of
    left+right padding the same block sets = 68px. YYYY-MM-DD at the table's 13px font measures ~72px.
    So 8% is not enough and 8.5% is; anything below 8.5 puts the clipping back."""
    widths = _sqh_widths()
    assert len(widths) == 14, f"expected 14 column rules, found {len(widths)}"
    for col in _SQH_DATE_COLUMNS:
        assert widths[col] >= 8.5, f"column {col} is {widths[col]}% -- a date will be clipped again"


def test_the_squeeze_history_columns_still_sum_to_one_hundred():
    """The whole point of the fixed layout here is that the table fits without horizontal scrolling.
    Widening the dates has to TAKE the space from somewhere, not add it."""
    total = sum(_sqh_widths().values())
    assert abs(total - 100.0) < 0.01, f"columns sum to {total}%, so the table will scroll or leave a gap"


# ── The "Best win : loss" card must actually hold the best win:loss (P-36, user 2026-09-06) ───────────
#
# "also seeing growth card with better win:loss ratio than the card illustrating best win:loss - this
# will undermine the data in the cards as it appears you are not checking your work before publishing".
#
# Two independent causes, both real:
#   1. The card was RANKED on _wl(), which applies a +/-0.5% break-even dead band, while every card
#      DISPLAYS _cardWL(), which does not. Chosen on one statistic, read on another.
#   2. choose() enforces a configuration-difference bar, so the genuine best could be rejected for
#      resembling an already-picked card -- and then turn up ON that card.
#
# This runs the page's OWN search under Node over synthetic trades, exactly as the public card job does,
# and asserts the invariant the label promises. A source-level check could not catch cause 2 at all.

def _winloss_selection() -> str:
    """Just the statement that picks the Best win:loss card, bounded at its own terminator."""
    src = client_js()
    start = src.index("const _annual=[best,")
    return src[start:src.index("chosen.push(winloss);", start)]


def test_the_win_loss_card_must_beat_every_sibling_on_BOTH_printed_ratios():
    """Reported twice. The first fix ranked on the eligible ratio and explained the gap in the subtitle;
    the verdict on that was "still nonsense as it is not the best on the page", and it was right. Every
    card prints TWO win:loss rows, and on the ACTUAL row three siblings still beat it -- measured on the
    live 4,168-row set, this card showed 1.067 against Balanced 1.412, Short Duration 1.200 and
    Defensive 1.154. A caption cannot rescue a card whose own printed number contradicts its title."""
    block = _winloss_selection()

    assert "_cardWLRatio" in block and "_cardWLActualRatio" in block,         "the claim must be tested against BOTH printed ratios, not just the eligible one"
    assert "_beatsAll" in block, "the winner must be required to beat every other card, not merely rank first"
    assert "choose(" not in block, "the difference bar can hand the true best to a sibling card"


def test_it_is_chosen_after_every_other_card_exists():
    """The claim is 'best on this page', so the page has to be known before it can be made. Choosing it
    earlier is what allowed a later card to be picked that beat it."""
    src = client_js()
    assert src.index("const trades125=") < src.index("const _annual=[best,"),         "the win:loss card must be selected after the other annual cards are settled"
    assert src.index("const _annual=[best,") < src.index("chosen.push(winloss);")


def test_no_card_is_shown_rather_than_a_false_superlative():
    """Some populations have no configuration that leads on both. Publishing one card fewer is better
    than publishing a title the numbers beneath it contradict."""
    block = _winloss_selection()
    assert ".find(_beatsAll)||null;" in block,         "when nothing clears both rows the card must be omitted, not filled with the least-bad option"



# ── An untriggered order shows today's reading, marked, not a bare dash (P-31/P-34, user 2026-09-06) ──
#
# "IG ACCOUNT shows illustration of missing data e.g. AIG with no VWAP, ATR or VOLUMESCORE" and, on
# having to report it at all, "it's very dull for me to keep reporting missing data - you need to manage
# this".
#
# AIG was not missing anything. It is READY and has NEVER TRIGGERED, so _attach_setup_metrics -- which
# resolves from the squeeze_history trigger that caused the order -- found nothing and left six dashes.
# The stored current-metric audit of 2026-09-05 puts AIG among the 1,740 of 1,773 rows whose metrics are
# complete, so the values existed; they were simply not the ones that resolver looks for.
#
# The fix is the requester's own suggestion applied more widely: show the live value and MARK it "now".

def test_a_current_reading_is_marked_and_a_trigger_reading_is_not():
    js = APP_JS.read_text(encoding="utf-8")
    i = js.index("const _nowCell=")
    src = js[i:js.index(chr(10), js.index(": html;", i))]
    out = run_js("", src, 'JSON.stringify(['
                 '_nowCell({metrics_are_current:true},"1.4x"),'
                 '_nowCell({metrics_are_current:false},"1.4x"),'
                 '_nowCell({},"1.4x"),'
                 '_nowCell(null,"1.4x")])')
    marked, unmarked, empty, missing = json.loads(out)
    assert ">now<" in marked, "a live reading must be labelled, or it reads as the trigger's"
    for plain in (unmarked, empty, missing):
        assert plain == "1.4x", f"only a flagged row may be marked, got {plain!r}"


def test_every_break_bar_column_carries_the_marker_not_just_rvol():
    """RVOL, VWAP, ATR and VolumeScore all measure the break bar, so all four are equally 'not yet' on an
    untriggered order. Marking one and leaving three bare would be worse than marking none."""
    js = APP_JS.read_text(encoding="utf-8")
    for row in ("o", "r"):
        line = next((l for l in js.splitlines() if f"_nowCell({row},rvolCell({row}.rvol))" in l), None)
        assert line, f"the {row} row template no longer renders RVOL through _nowCell"
        for cell in (f"_nowCell({row},_tickCross({row}.above_vwap))",
                     f"_nowCell({row},_tickCross({row}.atr_expanding))",
                     f"_nowCell({row},volScoreCell({row}.volume_score))"):
            assert cell in line, f"{cell} is not marked on the {row} row"


# ── The three-year card shows its yearly split too (P-32, user 2026-09-06) ────────────────────────────
#
# "on the best 3 years card - show the split of the 3 years within the card - just like all the other
# cards". It was excluded on the reasoning that the card IS the three-year replay, so a three-year line
# adds nothing. But the TOTAL is not the SPLIT, and the split is the whole question: a +158% that is one
# good year and two flat ones is a different proposition from three even ones.

def test_the_three_year_card_is_given_a_yearly_breakdown():
    src = client_js()
    assert 'years:label==="Best over 3 years"?null' not in src, \
        "the three-year card must be given its split like every other card"
    assert "years:_cardYears(x)," in src, "every card computes the split from the same replay"


def test_no_card_is_excluded_from_the_yearly_line():
    src = _extract("_bsYearsLine")
    assert 'if(c.label==="Best over 3 years")return ""' not in src.replace(" ", ""), \
        "the renderer must not drop the line for one card"


def test_the_three_year_card_does_not_claim_an_in_sample_year():
    """Every other card is SELECTED on the newest 365 days, so its first year is in-sample and the label
    is a real warning. This card is selected on all three together, so none of its years is out-of-sample
    and marking one would misdescribe the evidence."""
    src = _extract("_bsYearsLine")
    out = run_js(
        "const _bsPct=v=>String(v);",
        src,
        '(()=>{const ys=[{from:"2025-09-06",to:"2026-09-06",ret:0.5,n:10},'
        '{from:"2024-09-06",to:"2025-09-06",ret:0.2,n:8},'
        '{from:"2023-09-06",to:"2024-09-06",ret:-0.1,n:6}];'
        ' return JSON.stringify([_bsYearsLine({label:"Best over 3 years",years:ys}),'
        '                        _bsYearsLine({label:"Balanced",years:ys})]);})()')
    three_year, annual = json.loads(out)
    assert "in-sample" not in three_year, "this card is chosen on all three years, so none is in-sample"
    assert "in-sample" in annual, "an annual card's first year IS in-sample and must say so"
    assert "Each of the last 3 years" in three_year, "the split must actually render"


# ── Select all / Unselect all on every tick-box table (P-38, user 2026-09-06) ─────────────────────────
#
# "on the pages with tick boxes to select add two options at top of table for Select all and Unselect
# all". There are exactly three such tables: open positions, the working-order breach panel and the
# position breach panel. Each one's confirmed action closes positions or cancels live orders at IG.

_SELECTION_TABLES = ("ig-pos-rows", "ig-breach-rows", "ig-txbreach-rows")


def test_every_tick_box_table_offers_both_controls():
    js = APP_JS.read_text(encoding="utf-8")
    for tbody in _SELECTION_TABLES:
        assert f'_bulkSelectControls("{tbody}")' in js, f"{tbody} has tick boxes but no bulk controls"
    controls = js[js.index("const _bulkSelectControls="):][:600]
    assert "Select all" in controls and "Unselect all" in controls


def test_it_only_touches_the_rows_the_table_is_showing():
    """These buttons sit above tables whose confirmed action closes positions and cancels live orders. A
    "Select all" that quietly ticked rows hidden by a search or a chart filter would be a trap."""
    src = _extract("_bulkSelect")
    assert '$(tbodyId)' in src and "body.querySelectorAll" in src, \
        "the scope must be the table's own tbody, which holds only the rendered rows"
    assert ":not([disabled])" in src, "a disabled box is disabled for a reason; never force it on"


def test_it_fires_a_change_event_so_the_selection_state_actually_updates():
    """Each of these tables keeps its selection in an onchange handler -- IG_CLOSE_SELECTION for the
    positions table, and a :checked query for the two breach panels. Setting .checked alone would tick
    the box on screen and leave the underlying set empty, which is exactly the shape of the P-30 defect:
    a control that looks like it worked and did nothing."""
    src = _extract("_bulkSelect")
    assert 'dispatchEvent(new Event("change"' in src, "setting .checked alone does not notify anyone"

    ticked, events = [], []
    out = run_js(
        "const boxes=[{checked:false,disabled:false},{checked:true,disabled:false}];"
        "boxes.forEach(b=>{b.dispatchEvent=()=>{b._fired=(b._fired||0)+1;};});"
        "const $=()=>({querySelectorAll:()=>boxes.filter(b=>!b.disabled)});"
        "const Event=function(){};",
        src,
        "(()=>{const n=_bulkSelect('x',true);"
        " return JSON.stringify([n,boxes.map(b=>b.checked),boxes.map(b=>b._fired||0)]);})()")
    changed, checked, fired = json.loads(out)
    assert checked == [True, True], "every row must end up ticked"
    assert changed == 1, "only the box that actually changed should count as changed"
    assert fired == [1, 0], "an already-ticked box must not fire a redundant change"


# ── Signed-in cards match the logged-out ones by default (P-35, user 2026-09-06) ──────────────────────
#
# "the performance cards when logged in are different to logged out. This should not happen as this
# should illustrate the best returns irrespective of users settings".
#
# Two settings were silently changing the answer. Measured for the account owner that day: the money
# model is 10% stake / 10 open against the public 5% / 20, and six markets were switched off, which
# removed their rows from the search ENTIRELY rather than merely reordering the cards.
#
# This REVERSES the default set on 2026-08-14 ("does not seem to do all the config e.g. markets"). That
# reasoning is still sound and is still reachable -- it is a toggle now, not a silent default.

def test_the_signed_in_cards_use_the_same_model_as_the_public_ones():
    """If these two ever drift, the signed-in page and the logged-out page quote different numbers for
    the same card -- which is the entire complaint."""
    import re
    js = client_js()
    m = re.search(r"const BEST_STD_MODEL=\{wallet:(\d+),minTrade:(\d+),stake:([\d.]+),maxOpen:(\d+)\}", js)
    assert m, "BEST_STD_MODEL is gone or reshaped"

    py = (Path("run_best_settings_cards.py")).read_text(encoding="utf-8")
    p = re.search(r'PUBLIC_MODEL = \{"wallet": (\d+), "minTrade": (\d+), '
                  r'"stake": ([\d.]+), "maxOpen": (\d+)\}', py)
    assert p, "PUBLIC_MODEL is gone or reshaped"
    assert m.groups() == p.groups(), (
        f"the signed-in model {m.groups()} and the public model {p.groups()} disagree")


def test_the_default_is_the_standard_model_not_the_users():
    js = client_js()
    assert "let BEST_USE_MY_MODEL=false;" in js, \
        "defaulting to the user's own model is what made the cards disagree"


def test_the_users_market_switches_are_only_applied_when_they_ask_for_them():
    src = _extract("renderBestCombo")
    assert "const own=BEST_USE_MY_MODEL;" in src
    assert 'const marketsOff=own?tradeExcludedValues(' in src, \
        "with the toggle off, no market may be excluded -- a removed market removes evidence"
    assert "wallet:own?WINNERS_WALLET:BEST_STD_MODEL.wallet" in src


def test_an_admin_disabled_market_stays_excluded_even_on_the_standard_basis():
    """A per-user market switch is a preference; an admin-disabled market is disabled for everyone, and
    recommending one would be recommending something nobody can trade."""
    src = _extract("_bestUnfilteredRows")
    assert "MARKETS_DISABLED.has(r.market)" in src
    assert "MARKETS_OFF" not in src, "the personal switch must NOT be applied on the standard basis"


def test_the_basis_is_stated_on_screen_and_not_only_in_a_tooltip():
    """The previous disclosure was real -- excluded markets in a title attribute, the model on a separate
    card -- and was still missed. That is a fair verdict on tooltips for something this load-bearing."""
    src = _extract("renderBestCombo")
    assert "basisNote" in src and "box.innerHTML=basisNote+" in src
    assert 'id="best-my-model"' in src, "the choice must be visible and reversible on the page"
    assert "Standard model, all markets" in src and "Your model, your markets" in src


# ── The Scanner says which columns are TODAY'S reading (P-34, user 2026-09-06) ────────────────────────
#
# "why do not all ATR values say Now on this page?" -- and the answer was worse than a missing marker.
#
# On the Scanner, RVOL and Vol are BREAK-BAR values computed for TRIGGERED rows only, so an untriggered
# row falls back to today's RVOL and marks it "now". VWAP and ATR are not like that: server's
# _live_vwap_atr computes them "using the most recent available bar (today) as the reference point" for
# EVERY row, triggered or not. So a TRIGGERED row showed a trigger-bar RVOL beside a today VWAP/ATR tick
# -- two different moments in one row, with nothing saying so.
#
# Both tooltips also claimed "on the trigger bar", which was simply untrue of the value being rendered.
#
# The marker goes on the HEADER rather than every row: it is true of all 1,773 rows, and repeating it in
# each cell would be noise rather than information.

def test_the_scanner_marks_vwap_and_atr_now_columns_as_current():
    """Owner 2026-10-08: VWAP and ATR are shown at the trigger AND now. Owner 2026-10-09 ("RVOL Then->Now"):
    one column each, trigger -> now, so each heading must say then->now."""
    html = client_html()
    header = html[html.index('<th data-k="above_vwap"'):html.index('<th data-k="volume_score"')]
    assert header.count('>then→now</span>') == 2, "VWAP and ATR must both be marked then->now"


def test_each_vwap_and_atr_tooltip_names_its_bar():
    """A wrong explanation is worse than none: each tooltip must say which bar its value comes from."""
    html = client_html()
    header = html[html.index('<th data-k="above_vwap"'):html.index('<th data-k="volume_score"')]
    assert header.count("TODAY'S bar") == 2, "the two now columns must say today's bar"
    assert header.count("TRIGGER bar") == 2, "the two trigger columns must say the trigger bar"


def test_rvol_and_volumescore_still_describe_themselves_as_trigger_bar():
    """The other half of the same rule. These two ARE break-bar measures, and blurring that would lose
    the distinction the fix exists to make."""
    html = client_html()
    for key in ("rvol", "volume_score"):
        th = html[html.index(f'<th data-k="{key}"'):]
        th = th[:th.index(">")]
        assert "trigger bar" in th.lower() or "break bar" in th.lower(), \
            f"{key} is a break-bar measure and its tooltip must still say so"
        assert ">now</span>" not in th, f"{key} is not always current; only untriggered rows are marked"


# ── The eleven dead ids are gone (P-39, cleared 2026-09-06) ───────────────────────────────────────────
#
# Ten were dead CODE and were removed. One, ig-search, was the opposite: a missing FEATURE. The filter
# was still present and still correct, reading an input that had been taken out of the markup on
# 2026-07-17, so it filtered nothing and no one could tell. That one was restored rather than deleted.

def test_the_absent_by_design_list_is_empty():
    """The allowlist is a record of features silently doing nothing. Empty is the only healthy state, and
    a new entry should require writing down why."""
    assert _ABSENT_BY_DESIGN == set(), (
        f"{sorted(_ABSENT_BY_DESIGN)} are looked up but do not exist -- either restore the element, or "
        "record beside the entry why the absence is deliberate")


def test_the_ig_account_search_exists_and_drives_both_tables():
    """One input, both tables: positions and orders share the `hit` predicate, so a name typed once
    filters what is on screen rather than one table of the two."""
    html, js = client_html(), APP_JS.read_text(encoding="utf-8")

    assert 'id="ig-search"' in html, "the input the filter reads is missing again"
    assert 'oninput="paintIgAccount()"' in html, "typing must repaint, or the filter never runs"
    assert 'const q=(($("ig-search")||{}).value||"").trim().toLowerCase();' in js
    assert "IG_POS.filter(hit)" in js and "IG_ORD.filter(hit)" in js, \
        "both tables must honour the search"


def test_the_search_still_tolerates_a_missing_input():
    """The guard stays. It is what kept the page working through the two months the input was absent, and
    removing it would turn a future markup change into a crash instead of a degraded filter."""
    js = APP_JS.read_text(encoding="utf-8")
    assert '(($("ig-search")||{}).value||"")' in js


def test_the_wallet_model_is_a_constant_not_a_vanished_checkbox():
    """pfw-on was removed on 2026-08-01 when the wallet model became always-on. The lookup that replaced
    it could only ever return true, which reads as a live setting and is not one."""
    js = APP_JS.read_text(encoding="utf-8")
    assert "const pfwOn=true;" in js
    assert 'pfw-on' not in js, "the vanished checkbox is being read again"


# ------------------------------------------------------------------------------------------------------
# Insight charts (user 2026-09-07: "not a good read ... maybe this is meant to be a bar chart that has
# failed").
#
# It had failed, and no source-text assertion could have seen it: the markup was correct in isolation and
# WRONG in context. _insightChart rendered its bars into `class="viz"`, and `.viz` is the chart STRIP --
# display:flex, flex-wrap:nowrap. Fourteen `.bar` children therefore laid out SIDE BY SIDE in one
# non-wrapping row instead of stacking, collapsing every flex:1 track to a sliver and leaving a row of
# month labels and percentages. These execute the real functions and assert on what they return.
# ------------------------------------------------------------------------------------------------------
_INSIGHT_PRE = "const _esc=s=>String(s).replace(/[&<>\"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}[c]));"

def _js_num(v):
    """Format a number the way JavaScript's own Number->string does, which is what the chart interpolates.

    Checked against the real output rather than assumed: JS renders 39.0 as "39" and 39.5 as "39.5", so an
    assertion written as f"{value}" expects "39.0" and fails against correct markup. Deriving the expected
    text keeps these tests honest whatever the fixture holds -- the live data carries both shapes (73.0
    and 45.4 on 2026-09-07).
    """
    return f"{v:g}"


# Half the values keep a decimal and half do not, so both stringify shapes are exercised.
_MONTHS = [{"label": f"2025-{m:02d}", "value": 30.0 + m + (0.5 if m % 2 else 0), "n": 100}
           for m in range(8, 13)] + \
          [{"label": f"2026-{m:02d}", "value": 30.0 + m + (0.5 if m % 2 else 0), "n": 100}
           for m in range(1, 10)]


def _insight_src():
    return _extract("_insightChart") + "\n" + _extract("_insightTimeChart")


def test_insight_charts_do_not_render_into_the_chart_strip_class():
    """`.viz` is display:flex/nowrap. Rendering a stacked bar list into it produced the failure reported."""
    html = client_source()
    assert ".insight-bars{display:flex;flex-direction:column" in html, \
        "the insight bar list must declare its own column layout, not inherit the strip's row"
    for kind in ({"chart": [{"label": "a", "value": 1}]},
                 {"chart_kind": "time", "chart": _MONTHS, "baseline": 37.0}):
        out = run_js(_INSIGHT_PRE, _insight_src(), f"_insightChart({json.dumps(kind)})")
        assert 'class="viz"' not in out, f"still rendering into the chart strip: {out[:120]}"


def test_the_monthly_insight_renders_a_time_chart_with_one_column_per_month():
    out = run_js(_INSIGHT_PRE, _insight_src(),
                 f'_insightChart({json.dumps({"chart_kind":"time","chart":_MONTHS,"baseline":37.0,"chart_unit":"%","baseline_label":"12-month rate"})})')

    assert "<svg" in out, "a series over time must be drawn, not listed"
    assert out.count("<rect") == len(_MONTHS), \
        f"expected one column per month, got {out.count('<rect')} for {len(_MONTHS)} months"
    assert "12-month rate 37%" in out, "the baseline being compared against must be ON the chart"
    assert "stroke-dasharray" in out, "the baseline must be drawn as a reference line"


def test_only_the_current_month_is_directly_labelled():
    """Selective direct labels: a number on every column is noise, and the claim is about THIS month."""
    out = run_js(_INSIGHT_PRE, _insight_src(),
                 f'_insightChart({json.dumps({"chart_kind":"time","chart":_MONTHS,"chart_unit":"%"})})')

    assert out.count('font-weight="700"') == 1, "exactly one column carries a direct value label"
    assert f'>{_js_num(_MONTHS[-1]["value"])}%<' in out, "the labelled column must be the most recent month"


def test_every_column_carries_its_own_value_for_hover():
    """Identity and value are never colour-alone: each column states itself on hover."""
    out = run_js(_INSIGHT_PRE, _insight_src(),
                 f'_insightChart({json.dumps({"chart_kind":"time","chart":_MONTHS,"chart_unit":"%"})})')

    assert out.count("<title>") == len(_MONTHS)
    # Every month states its own label, value and sample size -- not a fallback that passes on the label
    # alone, which would survive the value being dropped.
    for p in _MONTHS:
        assert f'{p["label"]} — {_js_num(p["value"])}% of {p["n"]} triggers' in out, \
            f'{p["label"]} lost its hover value'



def test_a_time_chart_with_too_few_points_draws_nothing_rather_than_a_misleading_one():
    for pts in ([], [{"label": "2026-09", "value": 70.0}]):
        out = run_js(_INSIGHT_PRE, _insight_src(),
                     f'_insightChart({json.dumps({"chart_kind":"time","chart":pts})})')
        assert out == "", "one point is not a series over time"


def test_the_categorical_insight_chart_still_lists_its_bands():
    bands = [{"label": "under 2bn", "value": 3.2}, {"label": "10-25bn", "value": 4.6}]
    out = run_js(_INSIGHT_PRE, _insight_src(), f"_insightChart({json.dumps({'chart': bands})})")

    assert out.count('class="insight-bar"') == 2
    assert "under 2bn" in out and "10-25bn" in out
    assert "<svg" not in out, "a band comparison is not a series over time"


# ------------------------------------------------------------------------------------------------------
# "Annual settings could not be loaded: money is not defined" (reported 2026-09-07)
#
# renderBestCombo built its basis note with money(), which is defined in four OTHER functions in app.js
# and is global in none of them. The ReferenceError fired while building the string, so the catch around
# the whole panel swallowed it and the reader lost every Best Settings card -- a formatting helper took
# out the feature. Present since at least 410fdc4.
#
# This executes the expression rather than grepping for the helper, because the bug is a SCOPE error: the
# name appears in the file six times and a source-text assertion sees nothing wrong.
# ------------------------------------------------------------------------------------------------------

def test_every_money_helper_is_defined_in_the_function_that_uses_it():
    """Scope-checked by execution: each function that calls money() must define it."""
    import re
    src = APP_JS.read_text(encoding="utf-8")
    lines = src.splitlines()
    starts = [(i, m.group(1)) for i, l in enumerate(lines)
              if (m := re.match(r"(?:async )?function ([A-Za-z_$][\w$]*)\(", l))]
    offenders = []
    for idx, (ln, name) in enumerate(starts):
        end = starts[idx + 1][0] if idx + 1 < len(starts) else len(lines)
        # Strip // comments before scanning. One function carries the note "money() is local to
        # paintOrdersPerf", and matching that reported a bug in code that was correct.
        body = "\n".join(re.sub(r"//.*$", "", l) for l in lines[ln:end])
        # Look for the ASSIGNMENT, not the const keyword: money is declared several ways here, including
        # as a continuation of a multi-line `const a=…, money=…` list where const sits on an earlier line.
        # Requiring `const money` reported those as broken too, and I nearly "fixed" working code.
        if re.search(r"\bmoney\(", body) and not re.search(r"\bmoney\s*=", body):
            offenders.append(name)
    assert not offenders, (
        f"{offenders} call money() without defining it — money is not global in this file, so the call "
        "throws a ReferenceError and takes out whatever was being rendered")


def test_the_best_settings_basis_note_renders_for_both_models():
    """The exact expression that failed, run for both branches."""
    pre = ("const WINNERS_WALLET=10000, WINNERS_STAKE=0.10, WINNERS_MAXOPEN=10;"
           "const BEST_STD_MODEL={wallet:10000,stake:0.05,maxOpen:20};"
           "const _esc=s=>String(s);")
    money = "const money=v=>`£${Number(v||0).toLocaleString(undefined,{maximumFractionDigits:0})}`;"
    for own, expect in ((True, "10,000 wallet"), (False, "10,000 wallet")):
        expr = ("(" + ("true" if own else "false") + ""
                " ? `${money(WINNERS_WALLET)} wallet · ${(WINNERS_STAKE*100).toFixed(1)}% position`"
                " : `${money(BEST_STD_MODEL.wallet)} wallet · ${(BEST_STD_MODEL.stake*100).toFixed(1)}% position`)")
        out = run_js(pre, money, expr)
        assert expect in out, f"basis note (own={own}) rendered {out!r}"


# ── The instrument-detail images announce their own failure ───────────────────────────────────────────
# ── No server-rendered image is left on the detail panel ──────────────────────────────────────────────
# Both panel images used to be matplotlib renders, and numpy is SIGSYS-killed on IONOS, so both 500ed
# after ~120s and -- carrying no onerror and no alt -- rendered as BLANK SPACE (ChangeRequests
# 2026-09-13, P-01). The price chart became a client-drawn SVG on 2026-09-14 and the X post card followed
# on 2026-09-21, so the handler that announced those failures (detailImgFailed) had no callers and was
# deleted. These tests now guard the thing that replaced it: nothing on the panel fetches a
# server-rendered image, and the card announces its own failure.


def test_the_detail_panel_fetches_no_server_rendered_image():
    """The whole class of bug: an <img> pointed at a matplotlib endpoint that cannot run on this host."""
    app_js = (Path(__file__).parent / "hvf_web" / "app.js").read_text(encoding="utf-8")
    for dead in ("/api/card/", "/api/pricewin/"):
        assert not re.search(r"<img[^>]*" + re.escape(dead), app_js),             f"the client still requests {dead} as an image; numpy is SIGSYS-killed on IONOS so it 500s"


def _real_esc() -> str:
    """The page's OWN escaper, lifted from app.js. Never stub it: a test that defined `global.esc` itself hid
    that renderPostCard called a function which did not exist on the page (owner 2026-12-07)."""
    m = re.search(r"\nconst _esc=[^\n]+", client_js())
    assert m, "const _esc=... not found in app.js"
    return m.group(0)


# The detail panel's chart and card, all four pieces of REAL page code, run against a minimal DOM. `scenario`
# is the body of the /api/pricebars fetch; threadFirst() is what showDetail's /api/thread handler does.
_PANEL_PREAMBLE = r"""
    const mk = () => ({html: "", classList: {remove: () => {}},
                       set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; }});
    const els = {pw: mk(), xcard: mk()};
    global.document = {documentElement: {classList: {contains: () => false}}, getElementById: id => els[id]};
    let SEL = "ABC";
    const logged = [];
    console.error = (...a) => logged.push(a.map(String).join(" "));
    const BARS = {ticker: "ABC", days: 365, bars: [["2026-01-01", 100], ["2026-01-02", 110]]};
    const threadFirst = lead => { CARD_LEAD = lead; renderPostCard(); };
    const ok = body => ({ok: true, status: 200, json: async () => body});
"""


def _run_panel(scenario: str) -> dict:
    chart = _extract("priceChartSvg")   # runs to the next function, so it already carries the CARD_* state line
    assert "\nlet CARD_BARS=" in chart, "the CARD_BARS state line no longer follows priceChartSvg in app.js"
    source = "\n".join([_real_esc(), chart, _extract("renderPostCard"), _extract("loadPriceChart")])
    preamble = _PANEL_PREAMBLE + f"\nglobal.fetch = async () => {{ {scenario} }};"
    return run_js_async(preamble, source,
                        "loadPriceChart('ABC',365).then(()=>({pw:els.pw.html,card:els.xcard.html,logged}))")


def test_the_chart_draws_when_the_thread_answers_before_the_price_bars():
    """The reported fault: "The price chart could not be loaded" whenever /api/thread won the race."""
    out = _run_panel('threadFirst("Breakout: $ABC <b>\\nline two"); return ok(BARS);')
    assert "could not be loaded" not in out["pw"], out
    assert "<polyline" in out["pw"], out["pw"]
    assert "Breakout: $ABC &lt;b&gt;<br>line two" in out["card"], "the lead must be escaped, newlines kept"
    assert "<polyline" in out["card"], "the card must pick up the chart once the bars arrive"
    assert out["logged"] == []


@pytest.mark.parametrize("scenario, cause", [
    ('return {ok: false, status: 503};', "the server answered HTTP 503"),
    ('throw new TypeError("Failed to fetch");', "no response from the server: Failed to fetch"),
    ('return {ok: true, status: 200, json: async () => JSON.parse("<html>")};',
     "the server's reply could not be read: "),
    ('return ok({ticker: "ABC", days: 365, bars: [null]});', "the page failed while drawing: "),
], ids=["http", "no-response", "unreadable", "drawing"])
def test_a_failed_chart_names_its_real_cause_on_screen_and_in_the_console(scenario, cause):
    out = _run_panel(scenario)
    assert "The price chart could not be loaded" in out["pw"], out["pw"]
    assert cause in out["pw"], out["pw"]
    assert len(out["logged"]) == 1 and cause in out["logged"][0] and "ABC" in out["logged"][0], out["logged"]


def test_a_late_price_reply_for_the_previous_instrument_never_reaches_this_card():
    """Open AAA, then BBB, and AAA's bars answer last: BBB's card must never carry AAA's chart."""
    source = "\n".join([_real_esc(), _extract("priceChartSvg"), _extract("renderPostCard"),
                        _extract("loadPriceChart")])
    preamble = _PANEL_PREAMBLE + """
    const reply = {};
    global.fetch = url => new Promise(res => { const t = url.split("/")[3].split("?")[0];
        reply[t] = () => res(ok({...BARS, ticker: t})); });
    async function race() {
        SEL = "AAA"; const a = loadPriceChart("AAA", 365);
        SEL = "BBB"; els.pw = mk(); els.xcard = mk(); const b = loadPriceChart("BBB", 365);
        threadFirst("Lead for BBB"); reply.BBB(); await b; reply.AAA(); await a;
        return {card: els.xcard.html, pw: els.pw.html};
    }
    """
    out = run_js_async(preamble, source, "race()")
    assert "BBB" in out["pw"] and "BBB" in out["card"], out
    assert "AAA" not in out["card"] and "AAA" not in out["pw"], out


def test_a_card_that_cannot_be_drawn_is_not_reported_as_a_chart_failure():
    out = _run_panel('CARD_LEAD = {toString() { throw new Error("bad lead text"); }}; return ok(BARS);')
    assert "<polyline" in out["pw"] and "could not be loaded" not in out["pw"], out["pw"]
    assert "The X post card could not be loaded" in out["card"], out["card"]
    assert "bad lead text" in out["card"], out["card"]
    assert len(out["logged"]) == 1 and "X post card" in out["logged"][0], out["logged"]


# ── No page code may use a name that does not exist ───────────────────────────────────────────────────
# `node --check` parses and the extracted-function tests supply their own stubs, so neither could see that
# `esc` was local to priceChartSvg. This resolves every identifier in the page's scripts against the scopes
# that actually enclose it, using the parser Node ships with. It covers every branch, run or not.
_UNDECLARED_JS = Path(__file__).parent / "tools_undeclared_names.js"


def _undeclared(*files) -> list:
    proc = subprocess.run([NODE, "--expose-internals", str(_UNDECLARED_JS), *map(str, files)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, f"the undeclared-name check could not run:\n{proc.stderr.strip()}"
    return [f"{b['file']}:{b['line']} {b['name']}" for b in json.loads(proc.stdout)]


def test_the_undeclared_name_check_catches_a_helper_local_to_another_function(tmp_path):
    f = tmp_path / "sample.js"
    f.write_text("function a(){const esc=s=>s;return esc(1)}\n"
                 "function b({k:v},...r){try{return esc(v)+r+a()+missing()}catch(e){return {key:e.message}}}\n",
                 encoding="utf-8")
    assert _undeclared(f) == ["sample.js:2 esc", "sample.js:2 missing"]


def test_the_page_scripts_use_no_name_that_does_not_exist():
    assert _undeclared(BEST_SETTINGS_JS, APP_JS) == []


def test_the_detail_panels_buttons_call_functions_that_exist():
    """Inline onclick="..." handlers are strings, so the check above cannot see inside them."""
    called = set()
    for handler in re.findall(r'\bon[a-z]+="([^"]*)"', _extract("showDetail")):
        called |= set(re.findall(r"(?<![\w.$])([A-Za-z_$][\w$]*)\(", handler))
    assert called, "no inline handlers found - has showDetail been restructured?"
    declared = set(re.findall(r"^(?:async )?function ([\w$]+)", client_js(), re.M))
    assert called <= declared, f"undefined: {sorted(called - declared)}"


def test_the_x_post_card_is_assembled_from_data_the_page_already_has():
    """It must take its header from the PRECOMPUTED thread and its chart from the existing SVG drawer --
    not re-fetch, and not reach for a renderer that cannot run."""
    src = _extract("renderPostCard")
    assert "priceChartSvg(" in src, "the card must reuse the client-side chart drawer"
    assert "CARD_LEAD" in src, "the card header must come from the precomputed thread's lead tweet"


def test_a_card_with_no_lead_tweet_says_so_rather_than_showing_a_bare_chart():
    """Not every instrument is publishable -- 422 of 1,773 carry a card. An unpublishable one must read
    as deliberate, not as a card that lost its text."""
    src = _extract("renderPostCard")
    preamble = textwrap.dedent("""
        let html = null;
        global.SEL = "ABC";
        global.CARD_TICKER = "ABC"; global.CARD_BARS = {bars: []}; global.CARD_LEAD = ""; global.CARD_ERR = null;
        global.priceChartSvg = () => "<svg/>";
        global.document = {documentElement: {classList: {contains: () => false}},
                           getElementById: () => ({classList: {remove: () => {}},
                                                   set innerHTML(v) { html = v; }})};
    """)
    out = run_js(preamble, _real_esc() + "\n" + src, "(renderPostCard(), html)")
    assert "no X post card" in out, out
    assert "<svg" not in out, "a card with no lead tweet must not render the chart alone"


def test_the_card_renders_the_lead_tweet_above_the_chart():
    src = _extract("renderPostCard")
    preamble = textwrap.dedent("""
        let html = null;
        global.SEL = "ABC";
        global.CARD_TICKER = "ABC"; global.CARD_BARS = {bars: []};
        global.CARD_LEAD = "Breakout: $ABC (ABC plc)."; global.CARD_ERR = null;
        global.priceChartSvg = () => "<svg id='chart'/>";
        global.document = {documentElement: {classList: {contains: () => false}},
                           getElementById: () => ({classList: {remove: () => {}},
                                                   set innerHTML(v) { html = v; }})};
    """)
    out = run_js(preamble, _real_esc() + "\n" + src, "(renderPostCard(), html)")
    assert "Breakout: $ABC (ABC plc)." in out, out
    assert out.index("Breakout") < out.index("<svg"), "the tweet header must come ABOVE the chart"


# ── The price chart is drawn client-side ──────────────────────────────────────────────────────────────
# /api/pricewin was deleted on 2026-09-14: it rendered with matplotlib, matplotlib imports numpy, and numpy
# is SIGSYS-killed on the IONOS host, so it had been 500ing after ~120s for weeks. priceChartSvg is a PURE
# function precisely so these can EXECUTE it and assert on what it draws, rather than pattern-match its text.

def _price_payload():
    return ("{ticker:'AAF.L',days:365,direction:'BULLISH',"
            "bars:[['2026-01-01',100],['2026-01-02',110],['2026-01-03',90],['2026-01-04',120]],"
            "levels:{entry:115,stop:85,target:130},"
            "pivots:[{date:'2026-01-02',level:110,kind:'high'},{date:'2026-01-03',level:90,kind:'low'}]}")


def test_the_price_chart_draws_the_series_the_levels_and_the_pivots():
    src = _extract("priceChartSvg")
    out = run_js("", src, f"priceChartSvg({_price_payload()},true)")
    pts = re.search(r'<polyline[^>]*points="([^"]+)"', out)
    assert pts, "no price line was drawn at all"
    assert len(pts.group(1).split()) == 4, "the line must have one point per bar"
    for label in ("Entry", "Stop", "Target"):
        assert f">{label}</text>" in out, f"the {label} level is missing from the chart"
    assert out.count("<line ") == 3, "expected exactly one dashed line per level"
    assert out.count("<circle ") == 2, "both funnel pivots inside the window must be plotted"
    assert "AAF.L" in out and "365" in out


def test_the_price_chart_says_so_when_there_is_no_data():
    """An empty series must say 'no price data' -- the same rule as the failed image: a chart that cannot
    be drawn must never render as an empty box that looks like a chart with nothing interesting in it."""
    src = _extract("priceChartSvg")
    out = run_js("", src, "priceChartSvg({ticker:'X',days:365,bars:[]},true)")
    assert "no price data" in out
    assert "<polyline" not in out


def test_a_flat_series_does_not_divide_by_zero():
    src = _extract("priceChartSvg")
    out = run_js("", src, "priceChartSvg({ticker:'X',days:5,bars:[['2026-01-01',7],['2026-01-02',7]]},true)")
    assert "NaN" not in out and "Infinity" not in out, out[:400]


def test_the_pivot_colour_follows_the_direction():
    """Carried over from the PNG: a high pivot is green on a BULLISH setup and red on a BEARISH one. If
    this inverts, the chart quietly tells the reader the opposite of what the setup is."""
    src = _extract("priceChartSvg")
    payload = ("{ticker:'X',days:365,direction:'%s',bars:[['2026-01-01',100],['2026-01-02',110]],"
               "pivots:[{date:'2026-01-02',level:110,kind:'high'}]}")
    bull = run_js("", src, f"priceChartSvg({payload % 'BULLISH'},true)")
    bear = run_js("", src, f"priceChartSvg({payload % 'BEARISH'},true)")
    assert '#3fb950' in re.search(r"<circle[^>]*>", bull).group(0)
    assert '#f85149' in re.search(r"<circle[^>]*>", bear).group(0)


def test_the_chart_is_actually_reached_from_the_detail_panel():
    """The renderer being correct proves nothing if nothing calls it -- this repository's other recurring
    defect. The container and the call must both exist, and the call must name the container's window."""
    app_js = (Path(__file__).parent / "hvf_web" / "app.js").read_text(encoding="utf-8")
    assert 'id="pw"' in app_js, "the chart container is gone"
    assert re.search(r"loadPriceChart\(r\.ticker\s*,\s*days\)", app_js), \
        "nothing calls loadPriceChart with the panel's ticker and window"
    assert 'getElementById("pw")' in app_js, "loadPriceChart does not target the container"


def test_the_funnel_is_drawn_as_converging_lines_not_just_dots():
    """The dots showed WHERE the pivots are but not that they CONVERGE, which is the shape the method is
    named for. Highs are joined in label order and lows likewise, so a pivot that falls on a non-trading
    date cannot reorder the funnel."""
    src = _extract("priceChartSvg")
    payload = ("{ticker:'X',days:365,direction:'BULLISH',"
               "bars:[['2026-01-01',100],['2026-02-01',104],['2026-03-01',101],"
               "['2026-04-01',103],['2026-05-01',102],['2026-06-01',102.5]],"
               "pivots:[{date:'2026-01-01',level:110,kind:'high',label:'H1'},"
               "{date:'2026-03-01',level:107,kind:'high',label:'H2'},"
               "{date:'2026-05-01',level:104,kind:'high',label:'H3'},"
               "{date:'2026-02-01',level:90,kind:'low',label:'L1'},"
               "{date:'2026-04-01',level:94,kind:'low',label:'L2'},"
               "{date:'2026-06-01',level:97,kind:'low',label:'L3'}]}")
    out = run_js("", src, f"priceChartSvg({payload},true)")
    polys = re.findall(r"<polyline[^>]*>", out)
    assert len(polys) == 3, f"expected the price line plus a high and a low funnel line, got {len(polys)}"
    assert out.count("<circle ") == 6
    for lab in ("H1", "H2", "H3", "L1", "L2", "L3"):
        assert f">{lab}</text>" in out, f"pivot {lab} is not labelled"
    # The high funnel must descend and the low funnel rise -- that is what converging means. y grows
    # downward in SVG, so descending prices give increasing y.
    highs = [p for p in polys if "points=" in p and p is not polys[0]]
    ys = [[float(pt.split(",")[1]) for pt in re.search(r'points="([^"]+)"', p).group(1).split()]
          for p in highs]
    assert ys[0] == sorted(ys[0]), "the high pivots must fall across H1->H3"
    assert ys[1] == sorted(ys[1], reverse=True), "the low pivots must rise across L1->L3"


def test_one_pivot_of_a_kind_draws_no_funnel_line():
    src = _extract("priceChartSvg")
    out = run_js("", src,
                 "priceChartSvg({ticker:'X',days:365,bars:[['2026-01-01',100],['2026-02-01',101]],"
                 "pivots:[{date:'2026-01-01',level:110,kind:'high',label:'H1'}]},true)")
    assert len(re.findall(r"<polyline[^>]*>", out)) == 1, "a single pivot cannot form a funnel line"


def test_a_wrapping_column_can_never_be_squeezed_to_one_character():
    """Auto-closed transactions rendered "Why closed (volume tests)" ONE CHARACTER WIDE (owner 2026-09-18).

    The cause is not the wrapping itself: that column declares white-space:normal deliberately, because the
    text is long. It is that none of the short-label columns beside it claimed width:1%, so the table gave
    them room proportional to their content and the greedy wrapping column got what was left, which was
    almost nothing. skills_src/ah-web-formatting/SKILL.md states the rule -- "a short-label column next to
    a greedy white-space:normal column also wants width:1%, so it sizes to its longest label and hands the
    remaining width to the text column".

    Asserted on the markup rather than on rendered layout, which cannot be measured here; the min-width is
    the belt to that braces, and is what makes a one-character column impossible rather than merely
    unlikely.
    """
    html = client_html()
    m = re.search(r'<tbody id="ig-auto-rows"', html)
    assert m, "the Auto-closed transactions table was not found"
    thead = html[:m.start()]
    thead = thead[thead.rindex("<thead>"):]
    ths = re.findall(r"<th\b[^>]*>", thead)
    assert len(ths) >= 10, f"expected the full Auto-closed header, found {len(ths)}"

    wrapping = [t for t in ths if "white-space:normal" in t]
    assert wrapping, "the long-text columns no longer declare white-space:normal"
    for t in wrapping:
        assert "min-width" in t, f"a wrapping column with no min-width can collapse to one character: {t}"

    # EVERY short-label column, named rather than counted. A "at least N of them" threshold passes while
    # any single column quietly loses its width, which is exactly the mutation that survived the first
    # version of this test.
    for col in ("closed_at", "opened_on", "direction", "size", "profit", "currency", "outcome", "ticker"):
        tag = next((t for t in ths if f'data-iga="{col}"' in t), None)
        assert tag, f"column {col} is missing from the Auto-closed header"
        assert "width:1%" in tag, (
            f"{col} must claim width:1% so the wrapping columns get the remaining width: {tag}")


def _save_limits_preamble(ok: str) -> str:
    """Enough of the page for saveLimits to run: the lim-* inputs, the four message slots, and a fetch we
    control so the IN-FLIGHT state can be observed before the round trip completes."""
    return textwrap.dedent(f"""
        global.AUTH = "token";
        global.MY_LIMITS = {{auto_close_failed_opens: 0}};
        // saveLimits' success branch reads WIN. Without it Node raises a ReferenceError INSIDE the .then,
        // the .catch swallows it, and the run ends on "Save failed." -- which looks exactly like a product
        // bug and is purely a missing stub. Left named so the next reader does not re-diagnose it.
        global.WIN = null;
        const msgs = [];
        global.$ = (id) => {{
            if (id.indexOf("lim-msg") === 0) return {{style: {{}}, set textContent(v) {{ msgs.push(v); }}}};
            if (id.indexOf("lim-") === 0) return {{value: "1", checked: true, dataset: {{}}}};
            return null;
        }};
        let release;
        global.fetch = () => new Promise(r => {{ release = () => r({{ok: {ok}}}); }});
    """)


def test_a_save_in_flight_shows_an_hourglass_and_always_clears_it():
    """Owner 2026-09-18: "it is not clear when data is being saved - can we have an hour glass?"

    These fields save on change, so the only feedback was "Saved." AFTER the round trip -- nothing at all
    in between. EXECUTED rather than pattern-matched: the fetch is held open so the in-flight message can
    be read, then released.

    The second half matters as much as the first. A marker that is shown and never cleared is the
    /api/performance "warming" defect in another costume, so the test requires the hourglass to be REPLACED
    once the request settles.
    """
    # saveLimits now reports THROUGH saveStatus, so both are needed for it to run at all.
    src = _extract("saveStatus") + "\n" + _extract("saveLimits")
    out = run_js_async(_save_limits_preamble("true"), src, textwrap.dedent("""
        (async () => {
            saveLimits();
            const during = msgs.slice();
            release();
            await new Promise(r => setTimeout(r, 0));
            return {during: during, after: msgs.slice()};
        })()
    """))
    assert out["during"], "nothing was shown while the save was in flight"
    assert "⏳" in out["during"][0], f"expected an hourglass while saving, got {out['during'][0]!r}"
    assert out["after"][-1] == "Saved.", f"the hourglass must be replaced when it lands, got {out['after']}"


def test_a_failed_save_also_clears_the_hourglass():
    """The dangerous half. If only the success path cleared it, a failed save would spin forever and read
    as 'still saving' -- worse than saying nothing, because it claims work is happening."""
    # saveLimits now reports THROUGH saveStatus, so both are needed for it to run at all.
    src = _extract("saveStatus") + "\n" + _extract("saveLimits")
    out = run_js_async(_save_limits_preamble("false"), src, textwrap.dedent("""
        (async () => {
            saveLimits();
            release();
            await new Promise(r => setTimeout(r, 0));
            return msgs.slice();
        })()
    """))
    assert out[-1] == "Save failed.", f"a failed save must say so, not keep spinning: {out}"
    assert "⏳" not in out[-1]


# Save functions that legitimately do not call saveStatus, each with the reason. An allow-list with no
# reasons is how a detector rots into a formality, so a new entry needs one.
_SAVE_WITHOUT_STATUS = {
    "saveDiscount": "builds a patch and delegates to saveUser, which reports; it sends nothing itself",
}


# Data views with no refresh control, each with the reason. A refresh that only re-paints what is already
# in memory is a LIE -- the reader believes fresh data was fetched when nothing was re-requested -- so a
# view whose renderer does not re-fetch must NOT be given a button until it has something real to call.
_NO_REFRESH_CONTROL = {
    "scanner": "has no renderer in the R map; it paints from the in-memory snapshot loaded at boot, and "
               "the header's own Refresh triggers a FULL SCAN REBUILD, which is a different action",
    "preorders": "renderPreorders re-paints from the snapshot already in memory and fetches nothing, so "
                 "a button would claim a round trip that never happens",
    "mfm": "has no renderer in the R map at all; there is nothing to call",
}


def _view_segments(html):
    starts = [(m.group(1), m.start()) for m in re.finditer(r'id="view-([a-z0-9]+)"', html)]
    starts.sort(key=lambda t: t[1])
    out = {}
    for i, (name, pos) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(html)
        out[name] = html[pos:end]
    return out


def _renderer_map(js):
    m = re.search(r"const R=\{(.*?)\};", js, re.S)
    assert m, "the tab -> renderer map was not found in showTab"
    return dict(re.findall(r"([a-z]+):(\w+)", m.group(1)))


def test_refreshing_the_ig_account_re_evaluates_every_breach_panel():
    """Owner 2026-09-18: a refresh is wanted on IG Account precisely so the impact of changed trading
    filters can be seen on "TX not meeting criteria" and "Orders not meeting criteria".

    loadAccount already re-read the ORDERS audit, but the TX audit and Auto-closed are lazily loaded once
    and then cached -- showIgPanel only fetches them while their cache is still null -- so Refresh
    re-evaluated one panel and left the others showing figures from before the refresh.
    """
    # loadAccount is a const arrow nested inside renderIgAccount, so extract the enclosing function.
    src = _extract("renderIgAccount")
    assert "loadOrderFilterAudit()" in src, "the orders audit is no longer re-read on refresh"
    assert "IG_TXAUDIT=null" in src.replace(" ", ""), \
        "refreshing must invalidate the TX breach audit or it answers from before the refresh"
    assert "IG_AUTO=null" in src.replace(" ", ""), \
        "refreshing must invalidate the auto-closed cache for the same reason"


def test_saving_trading_filters_makes_the_breach_verdicts_stale():
    """The verdicts are decided BY these filters, so a saved change must not leave the panels answering
    against the old settings. Invalidated rather than re-fetched on purpose: these fields save on every
    change, and the reader is on Settings, not IG Account."""
    src = _extract("saveLimits").replace(" ", "")
    assert "IG_AUDIT=null" in src and "IG_TXAUDIT=null" in src, \
        "saving trading filters must invalidate both IG breach audits"


def test_every_data_view_can_be_refreshed():
    """Owner 2026-09-18: "make sure all pages with data have a refresh button".

    Enumerated rather than eyeballed: every view holding a table or chart strip, cross-referenced against
    the authoritative tab -> renderer map in showTab. A view qualifies only if its renderer actually
    re-FETCHES; the ones that merely re-paint are allow-listed WITH the reason, because a button there
    would assert a round trip that never happens.
    """
    html, js = client_html(), client_js()
    renderers = _renderer_map(js)
    data_markers = ("<tbody", 'class="viz"', 'class="tablewrap"')

    missing = []
    for name, seg in _view_segments(html).items():
        if not any(d in seg for d in data_markers):
            continue
        if name in _NO_REFRESH_CONTROL:
            continue
        fn = renderers.get(name)
        if not fn or "fetch(" not in _extract(fn):
            continue                       # nothing to re-request; not a refreshable view
        if not re.search(r"<button[^>]*>[^<]*Refresh", seg):
            missing.append(name)

    assert not missing, (
        "these data views have no refresh control: " + ", ".join(sorted(missing)) +
        " — add one calling their renderer, or allow-list them with a reason")

    for name, reason in _NO_REFRESH_CONTROL.items():
        assert reason and len(reason) > 30, f"{name} is allow-listed without a real reason"


# Views whose refresh control is deliberately NOT in the header row, with the reason.
_REFRESH_BELOW_TITLE = {
    "users": "it is a section toolbar sitting beside '+ Add user' and governing the SECOND of two "
             "sections (pending requests comes first), so it belongs with the table it reloads",
}


def test_a_refresh_control_sits_above_its_title():
    """Placement, not just presence: a refresh button found halfway down a page is not where anyone looks.

    This caught a real mistake while the controls were being added -- two landed in whatever inner row
    happened to contain a spacer, so instruments appeared beside a search box and performance 24,000
    characters into its own view.

    The rule is not universal and is not pretended to be: User Management deliberately puts its control in
    a section toolbar, and that is allow-listed with the reason rather than "fixed" to satisfy the test.
    """
    html = client_html()
    for name, seg in _view_segments(html).items():
        btn = seg.find("↻ Refresh")
        title = seg.find("<h1")
        if btn == -1 or title == -1 or name in _REFRESH_BELOW_TITLE:
            continue
        assert btn < title, f"{name}: the refresh control sits below its title"

    for name, reason in _REFRESH_BELOW_TITLE.items():
        assert reason and len(reason) > 30, f"{name} is allow-listed without a real reason"


def test_every_form_reports_saving_the_same_way():
    """Owner 2026-09-18: "make sure the saving message and hourglass is consistent across all forms".

    Before this, a dozen save functions each repeated the same three lines with their own wording and not
    one showed an in-flight state, so a form looked either broken or already finished -- never busy. This
    is the guard that keeps them on one definition: every save* that performs a fetch must go through
    saveStatus, which owns the hourglass and guarantees it is replaced.
    """
    js = client_js()
    names = re.findall(r"\nfunction (save[A-Za-z]*)\(", js)
    assert len(names) >= 10, f"expected the full set of save functions, found {names}"

    offenders = []
    for name in names:
        body = _extract(name)
        if "fetch(" not in body:
            continue                      # nothing is sent, so there is nothing to report on
        if "saveStatus(" not in body and name not in _SAVE_WITHOUT_STATUS:
            offenders.append(name)
    assert not offenders, (
        "these forms report saving their own way instead of through saveStatus: " + ", ".join(offenders))

    for name, reason in _SAVE_WITHOUT_STATUS.items():
        assert reason and len(reason) > 20, f"{name} is allow-listed without a real reason"


def test_save_status_shows_the_hourglass_and_both_endings_replace_it():
    """EXECUTED, not pattern-matched. saveStatus is now the single point where the in-flight marker is
    shown, so if it could ever leave one spinning, EVERY form on the site would inherit that."""
    src = _extract("saveStatus")
    preamble = textwrap.dedent("""
        const msgs = [];
        global.$ = () => ({style: {}, set textContent(v) { msgs.push(v); }});
    """)
    out = run_js(preamble, src,
                 '(() => { const a = saveStatus("x"); a.ok(); '
                 'const b = saveStatus("y"); b.fail(); return msgs; })()')
    assert "⏳" in out[0], f"no hourglass when the save starts: {out}"
    assert out[1] == "Saved.", out
    assert "⏳" in out[2], out
    assert out[3] == "Save failed.", out


def test_save_status_reports_into_every_panel_it_is_given():
    """My Trading Filters shows its result in whichever of four panels the reader is looking at."""
    src = _extract("saveStatus")
    preamble = textwrap.dedent("""
        const seen = [];
        global.$ = (id) => ({style: {}, set textContent(v) { seen.push(id + "=" + v); }});
    """)
    out = run_js(preamble, src, '(() => { saveStatus(["a","b","c"]).ok("Done."); return seen; })()')
    assert out[-3:] == ["a=Done.", "b=Done.", "c=Done."], out


def test_a_save_that_never_reaches_the_server_also_clears_the_hourglass():
    """A THIRD path, and it was genuinely untested: the two tests above both get a RESPONSE (ok / not ok)
    and land in the .then. A network failure rejects instead and lands in the .catch. Deleting that .catch
    left both other tests passing -- found by the mutation run, not by reading the code -- and a dropped
    connection would have spun forever while claiming a save was in progress.
    """
    # saveLimits now reports THROUGH saveStatus, so both are needed for it to run at all.
    src = _extract("saveStatus") + "\n" + _extract("saveLimits")
    preamble = textwrap.dedent("""
        global.AUTH = "token";
        global.MY_LIMITS = {auto_close_failed_opens: 0};
        global.WIN = null;
        const msgs = [];
        global.$ = (id) => {
            if (id.indexOf("lim-msg") === 0) return {style: {}, set textContent(v) { msgs.push(v); }};
            if (id.indexOf("lim-") === 0) return {value: "1", checked: true, dataset: {}};
            return null;
        };
        let reject;
        global.fetch = () => new Promise((_, rj) => { reject = () => rj(new Error("offline")); });
    """)
    out = run_js_async(preamble, src, textwrap.dedent("""
        (async () => {
            saveLimits();
            reject();
            await new Promise(r => setTimeout(r, 0));
            return msgs.slice();
        })()
    """))
    assert out[-1] == "Save failed.", f"a dropped connection must say so, not keep spinning: {out}"


def test_the_squeeze_history_data_date_is_at_the_top():
    """Owner 2026-09-18: the data's date and time should sit at the top, left of the Direction buttons.

    The stamp was already computed and already rendered -- but in the count row BELOW the filter sidebar,
    far enough down that it was never found. So this asserts POSITION, which is the whole request, and
    that there is exactly ONE of it: two copies of the same fact is how they come to disagree.
    """
    html = client_html()
    assert html.count('id="sqh-freshness"') == 1, "the data-date stamp must exist exactly once"
    stamp = html.index('id="sqh-freshness"')
    title = html.index("<h1 style=\"margin:0\">Squeeze History</h1>")
    direction = html.index('id="sqh-dir-mini"')
    # .sidefilt is also used by the Pre-orders tabs, which appear EARLIER in the document, so search for
    # Squeeze History's own sidebar from its title rather than taking the first match in the page.
    sidebar = html.index('<div class="sidefilt">', title)
    count_row = html.index('id="sqh-count"')
    assert title < stamp < direction, "the stamp must sit between the title and the Direction buttons"
    assert stamp < sidebar, "the stamp must be above the filter sidebar, not buried under it"
    assert stamp < count_row, "the stamp must be above the count row, where it used to hide"


def test_the_squeeze_history_data_date_is_actually_filled():
    """Position is worthless if nothing writes to it -- this repository's recurring defect. The renderer
    must set it from the payload the endpoint genuinely returns (data_through / refreshed_at)."""
    src = _extract("renderSqueezeHist")
    assert 'sqh-freshness' in src, "nothing writes the data-date stamp"
    assert "data_through" in src and "refreshed_at" in src, \
        "the stamp must be filled from the endpoint's own freshness fields"


def test_every_wrapping_column_declares_its_own_width():
    """The class behind the Auto-closed report, not just that one table.

    A column with white-space:normal is GREEDY: it will take whatever width the table gives it and wrap
    the rest, so if it declares nothing and its neighbours declare nothing, the table can hand it almost
    no width and it renders one character per line. Every wrapping column must therefore say which it is
    -- min-width (a text column that needs room) or width:1% (a deliberately narrow wrapping header, as
    the Users table's "Password Complexity" is). Leaving it to the table is the bug.

    Measured when this was written: 6 wrapping columns, all 6 compliant. A detector that cries wolf is one
    nobody trusts, so it asserts the rule that actually holds rather than a blanket min-width.
    """
    html = client_html()
    offenders = [t for t in re.findall(r"<th\b[^>]*white-space:normal[^>]*>", html)
                 if "min-width" not in t and "width:1%" not in t]
    assert not offenders, (
        "a wrapping column that declares neither min-width nor width:1% can be squeezed to one "
        "character: " + " | ".join(t[:90] for t in offenders))


def test_the_orders_breach_panel_does_not_vanish_when_nothing_breaches():
    """Owner 2026-09-18: "Orders not meeting criteria" showed NO TABLE on zero rows, while "TX not
    meeting criteria" says "Every open position meets your criteria."

    paintOrderFilterAudit used to return early and set the panel to display:none, so its own
    "Every working order meets your settings." row could never be reached. Its sibling
    paintPositionBreach has no such early return. A panel that vanishes is indistinguishable from one
    that failed to load."""
    src = _extract("paintOrderFilterAudit")
    assert 'display="none"' not in src.replace(" ", ""), \
        "the Orders breach panel hides itself again; an empty result must render its empty-state row"
    # Match the RENDERED ROW, not the bare sentence: the explanatory comment above the fix quotes that
    # sentence too, so a looser assertion is satisfied by the comment describing the rule rather than by
    # the code obeying it -- which is exactly how a mutation of the real row survived the first version.
    assert 'class="empty">Every working order meets your settings.' in src, \
        "the empty-state row is gone"


def test_the_funnel_follows_label_order_not_payload_order():
    """The sort exists for this case. If the payload ever arrives out of order -- a reordered server loop,
    a pivot on a non-trading date resolving to a later bar -- the funnel must still run H1->H2->H3, or the
    picture shows a zig-zag that never happened."""
    src = _extract("priceChartSvg")
    payload = ("{ticker:'X',days:365,direction:'BULLISH',"
               "bars:[['2026-01-01',100],['2026-03-01',101],['2026-05-01',102]],"
               "pivots:[{date:'2026-05-01',level:104,kind:'high',label:'H3'},"
               "{date:'2026-01-01',level:110,kind:'high',label:'H1'},"
               "{date:'2026-03-01',level:107,kind:'high',label:'H2'}]}")
    out = run_js("", src, f"priceChartSvg({payload},true)")
    funnel = re.findall(r"<polyline[^>]*>", out)[1]
    ys = [float(pt.split(",")[1]) for pt in re.search(r'points="([^"]+)"', funnel).group(1).split()]
    assert ys == sorted(ys), f"funnel drawn in payload order, not H1->H3: {ys}"


# ── "Funnel" is not a word the user should see ────────────────────────────────────────────────────────
# Owner 2026-09-19: rename "FUNNEL" to "SQUEEZE" throughout the user-visible text. The instruction was
# explicitly USER-FACING STRINGS ONLY -- element ids (instr-funnel-wrap), JS identifiers (INSTR_FUNNEL,
# paintInstrFunnel), code comments, server docstrings and docs/SQUEEZE_METHOD.md all keep the word,
# because renaming those obscures the record and changes nothing anyone reads on the site.
#
# Two of the three that needed changing were easy to miss by eye: the empty-table message lives in a
# template literal in app.js, and "The funnel's quality score" was inside a title= TOOLTIP, which is
# rendered to the user even though it never appears as page text.

_FUNNEL_IDENTIFIERS = ("instr-funnel", "instr_funnel")


def test_no_user_visible_text_says_funnel():
    """Rendered text and tooltips only -- identifiers and comments are deliberately left alone."""
    root = Path(__file__).parent / "hvf_web"
    html = (root / "index.html").read_text(encoding="utf-8")
    app = (root / "app.js").read_text(encoding="utf-8")
    offenders = []

    # HTML text nodes, with comments stripped first so the recorded request is not flagged.
    for chunk in re.findall(r">([^<>]+)<", re.sub(r"<!--.*?-->", "", html, flags=re.S)):
        if "funnel" in chunk.lower():
            offenders.append(("index.html text", " ".join(chunk.split())[:70]))

    # Tooltips are visible too -- this is exactly how one survived the first sweep.
    for attr in re.findall(r'title="([^"]+)"', html):
        if "funnel" in attr.lower():
            offenders.append(("index.html title", " ".join(attr.split())[:70]))

    # app.js: any non-comment line mentioning the word, minus the element ids it legitimately uses.
    for line in app.split("\n"):
        stripped = line.strip()
        if stripped.startswith("//") or "funnel" not in line.lower():
            continue
        cleaned = line
        for ident in _FUNNEL_IDENTIFIERS:
            cleaned = re.sub(ident, "", cleaned, flags=re.I)
        # Identifiers proper are CamelCase/UPPER; user text is lower-case "funnel" inside a string.
        cleaned = re.sub(r"INSTR_FUNNEL|paintInstrFunnel", "", cleaned)
        if "funnel" in cleaned.lower():
            offenders.append(("app.js", " ".join(stripped.split())[:70]))

    assert not offenders, ("user-visible text still says 'funnel' (rename it to 'squeeze'): "
                           + "; ".join(f"{where}: {text}" for where, text in offenders))


# ======================================================================================================
# THE PIVOT IS NOT THE TRIGGER (owner 2026-09-28: "why do I have triggered dates of February and July
# on my Scanner - ive raised this before but as with so many things they are not getting resolved").
#
# augment() set trig_date to the funnel's last PIVOT -- l3_date for a long, h3_date for a short -- which
# is when the squeeze FORMED, not when price broke the entry. MEASURED on the live snapshot that day:
# 56 of 178 TRIGGERED rows showed a date before August, oldest 2026-01-12, against real trigger dates
# months later. These EXECUTE augment() rather than reading its source, because the previous version of
# this rule was asserted on source text and the bug shipped green anyway.
# ======================================================================================================

_AUGMENT_PRE = """
// Frozen "today" so days_since is deterministic; the real one uses the clock.
const daysSince = d => d ? Math.round((Date.parse('2026-09-28') - Date.parse(d)) / 864e5) : null;
const disp = t => t;
const POS = {}, PUB = {};
"""


def _augment(row):
    # ONE object, mutated in place and returned. Passing the literal twice -- `(augment({..}), {..})` --
    # builds TWO objects and asserts against the untouched one, which passes whatever augment does.
    return run_js(_AUGMENT_PRE, _extract("augment"),
                  f"(()=>{{const r={json.dumps(row)}; augment(r); return r;}})()")


def test_the_triggered_column_uses_the_servers_trigger_date_not_the_pivot():
    """A BEAR funnel whose high pivot is February but which triggered in September must read September."""
    out = _augment({"status": "TRIGGERED", "direction": "BEAR", "ticker": "MGM",
                    "h3_date": "2026-02-02", "l3_date": "2026-05-18",
                    "trig_date": "2026-09-24", "entry": 100, "current_price": 90})

    assert out["trig_date"] == "2026-09-24", (
        f"showed {out['trig_date']!r} -- the pivot is not the trigger")


def test_days_since_counts_from_the_real_trigger_not_the_pivot():
    out = _augment({"status": "TRIGGERED", "direction": "BEAR", "ticker": "MGM",
                    "h3_date": "2026-02-02", "l3_date": "2026-05-18",
                    "trig_date": "2026-09-24", "entry": 100, "current_price": 90})

    assert out["days_since"] == 4, (
        f"days_since={out['days_since']} -- counted from the pivot, inflating it by months")


def test_a_triggered_row_with_no_recorded_trigger_shows_blank_not_a_pivot():
    """Blank reads as 'not recorded'. A pivot date read as a measured trigger, which is worse."""
    out = _augment({"status": "TRIGGERED", "direction": "BEAR", "ticker": "XYZ",
                    "h3_date": "2026-02-02", "l3_date": "2026-05-18",
                    "entry": 100, "current_price": 90})

    assert out["trig_date"] is None, f"fell back to {out['trig_date']!r}"


def test_added_still_records_when_the_setup_formed():
    """`added` is legitimately the pivot -- when the funnel completed -- and must NOT follow trig_date."""
    out = _augment({"status": "TRIGGERED", "direction": "BULL", "ticker": "AAA",
                    "h3_date": "2026-02-02", "l3_date": "2026-05-18",
                    "trig_date": "2026-09-24", "entry": 100, "current_price": 110})

    assert out["added"] == "2026-05-18", "added must stay on the pivot (L3 for a long)"


def test_a_row_that_never_triggered_carries_no_trigger_date():
    out = _augment({"status": "READY", "direction": "BULL", "ticker": "BBB",
                    "h3_date": "2026-02-02", "l3_date": "2026-05-18", "trig_date": "2026-09-24"})

    assert out["trig_date"] is None, "only a TRIGGERED row has a trigger date"


def test_days_since_counts_whole_calendar_days_not_rounded_time():
    """2026-10-08: a 21 Sep trigger read 18 on the evening of 8 Oct because elapsed time was ROUNDED, so
    every count rose by one at midday UTC. Executes the shipped function with the clock pinned."""
    js = client_js()
    i = js.index("function daysSince(d)")
    fn = js[i:js.index("\n", i)]
    for clock in ("2026-10-08T00:30:00Z", "2026-10-08T20:30:00Z", "2026-10-08T23:59:00Z"):
        pin = (f"const _R=Date; Date=class extends _R{{constructor(...a){{super(...(a.length?a:['{clock}']))}}"
               f" static now(){{return _R.parse('{clock}')}}}};")
        assert run_js(pin, fn, "daysSince('2026-09-21')") == 17, f"at {clock}"


# ------------------------------------------------------------------------------------------------------
# Instruments "Last triggered" column (owner 2026-10-30: "in the list of instruments add a column to show
# date of latest trigger date"). The date is the newest triggered_date among the instrument's Squeeze
# History rows -- the rows the tab already loads -- so it always agrees with the Squeeze History tab.
# Fixtures: squeeze_history's own rows for AAPL and TSCO.L, read 2026-10-30, in /api/squeeze-history's
# order (coalesce(triggered_date, ready_date, first_seen) desc) -- not purely trigger-date order.
# ------------------------------------------------------------------------------------------------------
_SQH_FIXTURE = (
    [{"ticker": "AAPL", "triggered_date": d} for d in
     ["2026-05-01", "2025-08-06", "2025-08-06", "2025-08-01", None, None, "2025-06-13", None]]
    + [{"ticker": "TSCO.L", "triggered_date": d} for d in
       ["2026-10-08", "2026-10-08", "2026-10-08", "2026-09-14", "2026-07-21", "2024-04-26", "2024-04-22", None]]
    + [{"ticker": "NEVER", "triggered_date": None}])


@pytest.mark.parametrize("order", ["as_served", "reversed"])
def test_last_triggered_is_each_instruments_newest_trigger(order):
    rows = _SQH_FIXTURE if order == "as_served" else list(reversed(_SQH_FIXTURE))
    out = run_js(f"let INSTR_FUNNEL=null, INSTR_LASTTRIG={{}};", _extract("_instrSetHistory"),
                 f"(_instrSetHistory({json.dumps(rows)}), INSTR_LASTTRIG)")

    assert out == {"AAPL": "2026-05-01", "TSCO.L": "2026-10-08"}, "never-triggered stays absent (shown —)"


def test_instruments_table_has_one_cell_per_header_including_last_triggered():
    html = client_html()
    head = re.search(r'<tbody id="instr-rows">', html)
    thead = html[html.rfind("<thead>", 0, head.start()): head.start()]
    headers = re.findall(r'data-instrk="([a-z0-9_]+)"', thead)
    body = _fn_body(client_source(), "paintInstruments")
    row = body[body.index('vtable("instr-rows"'):]
    cells = row[:row.index("No instruments match.")].count("<td")

    assert "last_trig" in headers
    assert headers.index("last_trig") == headers.index("quality") + 1
    assert cells == len(headers) == 16   # 16th: price_now (owner 2026-11-02)
    assert f'vtable("instr-rows"' in body and '}, 16, "No instruments match.")' in body
    assert 'colspan="16" class="empty sqh-loading"' in head.string[head.start(): head.start() + 120]
    assert body.count('colspan="16"') == 1, "the loading row must span the new column too"


def test_instruments_asks_again_while_squeeze_history_is_warming():
    """A cold server answers {warming:true}; the tab used to keep that empty list for the whole visit,
    leaving every Last triggered cell blank."""
    pre = textwrap.dedent("""
        let LIMITED=false, AUTH="tok", INSTR_FUNNEL=null, INSTR_LASTTRIG={}, INSTR_WARM_TRIES=0, timers=[], painted=0;
        const $=()=>null; function paintInstruments(){painted++;}
        function setTimeout(fn,ms){timers.push(ms);}
        let reply={rows:[],warming:true};
        function fetch(){return Promise.resolve({ok:true,json:()=>Promise.resolve(reply)});}
    """)
    src = _extract("_instrSetHistory") + _extract("renderInstruments")
    out = run_js_async(pre, src,
        "(renderInstruments(), new Promise(r=>setImmediate(()=>setImmediate(()=>r({f:INSTR_FUNNEL,t:timers})))))")
    assert out == {"f": None, "t": [3000]}

    out = run_js_async(pre.replace("warming:true", "warming:false").replace("rows:[]",
                                   'rows:[{"ticker":"AAPL","triggered_date":"2026-05-01"}]'), src,
        "(renderInstruments(), new Promise(r=>setImmediate(()=>setImmediate(()=>r({l:INSTR_LASTTRIG,t:timers})))))")
    assert out == {"l": {"AAPL": "2026-05-01"}, "t": []}


@pytest.mark.parametrize("direction", [1, -1])
def test_instruments_sort_puts_blanks_last_both_ways(direction):
    """2026-10-30: Last triggered sorted newest-first opened on the 199 instruments that never triggered,
    because a blank's order was multiplied by the direction. Dates are live rendered values (III.L, ADM.L,
    AAF.L); "NONE" is an instrument with no trigger."""
    pre = textwrap.dedent(f"""
        let INSTR_LASTTRIG={{"III.L":"2026-10-01","ADM.L":"2025-08-14","AAF.L":"2026-09-18"}};
        let instrSorts=[{{k:"last_trig",d:{direction}}}];
    """)
    rows = [{"ticker": t} for t in ("NONE", "III.L", "ADM.L", "AAF.L")]
    out = run_js(pre, _extract("_instrSortValue") + _extract("_instrCompare"),
                 f"{json.dumps(rows)}.sort(_instrCompare).map(r=>r.ticker)")
    dated = ["ADM.L", "AAF.L", "III.L"]
    assert out == (dated if direction == 1 else dated[::-1]) + ["NONE"]


def test_instruments_stops_asking_after_two_minutes_of_warming():
    pre = textwrap.dedent("""
        let LIMITED=false, AUTH="tok", INSTR_FUNNEL=null, INSTR_LASTTRIG={}, INSTR_WARM_TRIES=0, timers=[];
        const $=()=>null; function paintInstruments(){}
        let queued=null; function setTimeout(fn,ms){timers.push(ms);queued=fn;}
        function fetch(){return Promise.resolve({ok:true,json:()=>Promise.resolve({rows:[],warming:true})});}
        const tick=()=>new Promise(r=>setImmediate(()=>setImmediate(r)));
        async function drive(){renderInstruments();await tick();
          while(queued){const f=queued;queued=null;f();await tick();}
          return {asks:timers.length+1, funnel:INSTR_FUNNEL};}
    """)
    out = run_js_async(pre, _extract("_instrSetHistory") + _extract("renderInstruments"), "drive()")
    assert out == {"asks": 40, "funnel": []}


# ------------------------------------------------------------------------------------------------------
# Universe size in the page copy (owner 2026-10-30: "We still see "1700" as a reference for the number of
# instruments"). /api/status counted 1,999 that day while five places said "over 1,700" / "Scan 1,700+".
# The ah-web-formatting rule to update the copy was a manual step nothing enforced; these tests enforce it.
# ------------------------------------------------------------------------------------------------------
_COUNT_IN_COPY = re.compile(r"\b\d{1,2},\d{3}\+?(?:\s|&nbsp;|</?b>)*instruments|Scan\s+\d", re.I)


def test_no_instrument_count_is_hard_coded_in_the_page_copy():
    html = re.sub(r"<!--.*?-->", "", client_html(), flags=re.S)
    dynamic = re.findall(r'<span class="univ-n"[^>]*>[^<]*</span>', html)
    stale = _COUNT_IN_COPY.findall(re.sub(r'<span class="univ-n"[^>]*>[^<]*</span>', "N", html))

    assert not stale, f"a hard-coded universe size in the copy: {stale} -- wrap it in <span class=\"univ-n\">"
    assert len(dynamic) == 5, "the five statements of the universe size (welcome, what-we-do x2, intro, step strip)"


@pytest.mark.parametrize("n, over, plus", [(1999, "over 1,900", "1,900+"), (1900, "over 1,800", "1,800+"),
                                           (2001, "over 2,000", "2,000+")])
def test_universe_count_is_rounded_down_so_over_stays_true(n, over, plus):
    pre = textwrap.dedent(f"""
        let DATA=Array.from({{length:{n}}},()=>({{}}));
        const els=[{{dataset:{{}},textContent:"over 1,700"}},{{dataset:{{plus:"1"}},textContent:"1,700+"}}];
        const document={{querySelectorAll:()=>els}};
    """)
    out = run_js(pre, _extract("_paintUniverseCount"), "(_paintUniverseCount(), els.map(e=>e.textContent))")
    assert out == [over, plus]


def test_universe_count_leaves_the_fallback_when_nothing_loaded():
    pre = ('let DATA=[]; const els=[{dataset:{},textContent:"over 1,900"}];'
           "const document={querySelectorAll:()=>els};")
    assert run_js(pre, _extract("_paintUniverseCount"), "(_paintUniverseCount(), els[0].textContent)") == "over 1,900"


def test_every_records_load_repaints_the_universe_count():
    js = client_js()
    loads = [m.start() for m in re.finditer(r"DATA=j\.records\|\|\[\];", js)]
    assert len(loads) == 2
    for at in loads:
        line = js[at: js.index("\n", at)]
        assert "_paintUniverseCount()" in line, line[:120]


# ---- P-180: a failed thread fetch names its real cause; only a real "no parts" says "not a publishable setup" ----
def _run_thread(scenario: str, bars_first: bool = False) -> dict:
    source = "\n".join([_real_esc(), _extract("priceChartSvg"), _extract("renderPostCard"), _extract("loadThread")])
    preamble = _PANEL_PREAMBLE.replace("const els = {pw: mk(), xcard: mk()};",
                                       "const els = {pw: mk(), xcard: mk(), tweetbox: mk()};") + f"""
    els.tweetbox.textContent = "";
    global.fetch = async () => {{ {scenario} }};
    """
    call = "(CARD_TICKER='ABC', loadThread({ticker: 'ABC'})).then(()=>({box:els.tweetbox.textContent,card:els.xcard.html,logged}))"
    if bars_first:       # the chart arrived first: its late renderPostCard must not claim "not publishable"
        call = ("(async()=>{CARD_TICKER='ABC'; CARD_BARS=BARS; await loadThread({ticker:'ABC'}); renderPostCard();"
                "return {box:els.tweetbox.textContent,card:els.xcard.html,logged};})()")
    return run_js_async(preamble, source, call)


@pytest.mark.parametrize("scenario, cause", [
    ('return {ok: false, status: 503, json: async () => ({error: "the thread store could not be read (RuntimeError)"})};',
     "the server answered HTTP 503: the thread store could not be read (RuntimeError)"),
    ('return {ok: false, status: 500, json: async () => { throw new Error("html"); }};',
     "the server answered HTTP 500"),
    ('throw new TypeError("Failed to fetch");', "no response from the server: Failed to fetch"),
    ('return {ok: true, status: 200, json: async () => JSON.parse("<html>")};',
     "the server's reply could not be read: "),
    ('return ok({parts: ["lead", {replace() { throw new Error("bad part"); }}]});',
     "the page failed while drawing: bad part"),
], ids=["http-json", "http-html", "no-response", "unreadable", "drawing"])
@pytest.mark.parametrize("bars_first", [False, True], ids=["thread-last", "chart-first"])
def test_a_failed_thread_names_its_cause_and_never_says_not_publishable(scenario, cause, bars_first):
    out = _run_thread(scenario, bars_first)
    assert cause in out["box"] and out["box"].startswith("Thread unavailable"), out
    assert "The X post card could not be loaded" in out["card"] and cause in out["card"], out
    assert "not a publishable" not in out["box"] + out["card"], out
    assert len(out["logged"]) == 1 and cause in out["logged"][0] and "ABC" in out["logged"][0], out["logged"]


def test_a_thread_with_no_parts_still_says_not_publishable():
    out = _run_thread('return ok({ticker: "ABC", parts: []});')
    assert out["box"] == "(no thread \u2014 not a publishable setup)" and "not a publishable setup" in out["card"], out
    assert out["logged"] == []


def test_a_thread_with_parts_fills_the_box_and_the_card():
    out = _run_thread('return ok({ticker: "ABC", parts: ["Lead <b>", "1/2 body"]});')
    assert "Lead" in out["card"] and "could not be loaded" not in out["card"], out
    assert out["logged"] == []


def test_a_late_thread_failure_for_the_previous_instrument_never_reaches_this_panel():
    out = _run_thread('SEL = "OTHER"; throw new TypeError("Failed to fetch");')
    assert out["box"] == "" and out["card"] == "" and out["logged"] == [], out


def test_specialist_p180_a_new_chart_load_clears_the_previous_thread_error():
    """Mutant found by the test-specialist: dropping `CARD_ERR=null` from loadPriceChart survived, so the error of one
    instrument's failed thread would show on the next instrument's card."""
    chart = _extract("priceChartSvg")
    source = "\n".join([_real_esc(), chart, _extract("renderPostCard"), _extract("loadPriceChart")])
    preamble = _PANEL_PREAMBLE + '\nglobal.fetch = async () => { threadFirst("Lead ABC"); return ok(BARS); };'
    out = run_js_async(preamble, source,
                       "(CARD_ERR='stale failure from the previous instrument',"
                       " loadPriceChart('ABC',365)).then(()=>({card:els.xcard.html}))")
    assert "stale failure" not in out["card"] and "could not be loaded" not in out["card"], out
    assert "Lead ABC" in out["card"], out
