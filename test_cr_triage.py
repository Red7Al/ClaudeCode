"""cr_triage.py: counts, rules, read-only, and it never imports hvf_web/server.py.

Fixture lines are real lines of ChangeRequests/ (file and line in the comment), copied, not invented (rule 3).
The one abbreviated line is marked. Runs without IG, a database or an agent.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import cr_triage

HERE = Path(__file__).resolve().parent
SERVER = str(HERE / "hvf_web" / "server.py")

FILES = {
    # 20260619-ToDo-Claude.txt line 7: untagged, no done-word, no date -> file created 2026-06-19 -> class c
    "20260619-ToDo-Claude.txt": "* 1 Have all publications (X and Slack) complete before 8am Monday - Saturday\n",
    # 20260724-ToDo-Claude.txt line 341 (indented) -> class b: its twin below is Completed in another file
    "20260724-ToDo-Claude.txt":
        "    * P-25 Data - Create a backup of supabase database - this is not scheduled with supabase as this is chargeable\n",
    # 20260805-ToDo-Claude.txt line 287, delivery note ABBREVIATED to "-- Claude 2026-08-02: BUILT"
    "20260805-ToDo-Claude.txt":
        "    * P-25 Data - Create a backup of supabase database - this is not scheduled with supabase as this is chargeable"
        " -- Claude 2026-08-02: BUILT [Completed]\n",
    # 20260828.txt line 60 -> class a (word "resolved")
    "20260828.txt":
        '* Instruments without a sector need to be resolved - e.g. "Alliance Witan" in the FTSE 100 shows a blank sector\n',
    # same text again under another P-number: a duplicate (the P-tag is stripped by norm); keeper is 20260828.txt
    "20261101.txt":
        '* P-07 Instruments without a sector need to be resolved - e.g. "Alliance Witan" in the FTSE 100 shows a blank sector\n',
    # 20261116.txt line 4 -> class d, Not Started
    "20261116.txt": "* P-01 2026-11-16 Owner new requirement: the Squeeze Scanner email report gets a column showing"
                    " whether an order has been placed for that row [Not Started]\n",
    # 20261129.txt line 57 -> class d, In Progress
    "20261129.txt": '* P-01 CONFIDENCE 2026-11-30: owner verbatim: "confidence = proof". Recorded in CLAUDE.md and the SME'
                    " definitions. [In Progress]\n",
}


@pytest.fixture()
def crdir(tmp_path):
    d = tmp_path / "ChangeRequests"
    d.mkdir()
    for name, text in FILES.items():
        (d / name).write_text(text, encoding="utf-8")
    return d


def test_counts(crdir):
    r = cr_triage.triage(str(crdir), SERVER)
    assert (r["total"], r["active"], r["distinct"], r["duplicates"]) == (7, 6, 5, 1)
    assert dict(r["classes"]) == {"a": 1, "b": 1, "c": 1, "d": 2}
    assert sum(1 for x in r["rows"] if x["cls"] == "d" and x["st"] == "Not Started") == 1
    assert sum(1 for x in r["rows"] if x["cls"] == "d" and x["st"] == "In Progress") == 1


def test_rows_parsed_of_total_lines_per_file(crdir):
    r = cr_triage.triage(str(crdir), SERVER)
    assert r["per_file"][0] == ("20260619-ToDo-Claude.txt", 1, 1)
    assert len(r["per_file"]) == len(FILES)
    assert "20260619-ToDo-Claude.txt: 1 of 1" in cr_triage.report(r)


def test_duplicate_keeper_is_earliest_file(crdir):
    r = cr_triage.triage(str(crdir), SERVER)
    sector = [x for x in r["rows"] if "sector" in x["text"]]
    assert [x["f"] for x in sector] == ["20260828.txt"]


def test_class_b_needs_a_completed_twin_in_another_file(crdir):
    (crdir / "20260805-ToDo-Claude.txt").write_text(
        FILES["20260805-ToDo-Claude.txt"].replace("[Completed]", "[In Progress]"), encoding="utf-8")
    r = cr_triage.triage(str(crdir), SERVER)
    assert r["classes"]["b"] == 0          # twin no longer Completed


def test_category_table(crdir):
    r = cr_triage.triage(str(crdir), SERVER)
    cats = {x["f"]: x["cat"] for x in r["rows"]}
    assert cats["20261116.txt"] == "Trading/Orders"      # "order"
    assert cats["20260828.txt"] == "Data quality"        # "instrument"
    table = {row[0]: row[1:] for row in cr_triage.category_table(r["rows"])}
    assert table["Trading/Orders"][:3] == (1, 0, 1)       # open Not Started, In Progress, open total
    assert table["TOTAL"] == (1, 1, 2, 3, 5)              # 2 open; 3 stale-looking (a, b, c); 5 distinct


def test_read_only(crdir):
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in crdir.iterdir()}
    assert cr_triage.main(["--dir", str(crdir), "--server", SERVER]) == 0
    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in crdir.iterdir()}
    assert before == after


def test_never_imports_server(crdir):
    code = ("import sys, cr_triage\n"
            f"rc = cr_triage.main(['--dir', r'{crdir}', '--server', r'{SERVER}'])\n"
            "bad = [m for m in sys.modules if m == 'hvf_web.server']\n"
            "sys.exit(3 if bad else rc)\n")
    env = {k: v for k, v in os.environ.items() if k != "HVF_LIVE"}
    p = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr
    assert "active 6; distinct 5; duplicates 1" in p.stdout
    src = (HERE / "cr_triage.py").read_text(encoding="utf-8")
    assert "import hvf_web" not in src and "from hvf_web" not in src


def test_extracted_parser_matches_servers_own(crdir):
    from hvf_web import server              # the other tests already import it; here only to compare
    for p in sorted(crdir.glob("*.txt")):
        mine = cr_triage.load_parser(SERVER)(str(p))
        theirs = server._cr_parse(str(p))
        assert mine["requirements"] == theirs["requirements"]


def test_missing_parser_name_is_named(tmp_path, capsys):
    fake = tmp_path / "server.py"
    fake.write_text("def other():\n    pass\n", encoding="utf-8")
    assert cr_triage.main(["--dir", str(tmp_path), "--server", str(fake)]) == 2
    assert "_cr_parse" in capsys.readouterr().err


def test_missing_directory_is_named(tmp_path, capsys):
    assert cr_triage.main(["--dir", str(tmp_path / "nope"), "--server", SERVER]) == 2
    assert "nope" in capsys.readouterr().err


def test_same_file_completed_twin_is_not_class_b(crdir):
    # the Completed twin sits in the item's OWN file: not evidence that another file finished it
    only = FILES["20260724-ToDo-Claude.txt"] + FILES["20260805-ToDo-Claude.txt"]
    (crdir / "20260724-ToDo-Claude.txt").write_text(only, encoding="utf-8")
    (crdir / "20260805-ToDo-Claude.txt").unlink()
    r = cr_triage.triage(str(crdir), SERVER)
    assert r["classes"]["b"] == 0


def test_tag_only_difference_is_a_duplicate_but_text_difference_is_not(crdir):
    (crdir / "20261101.txt").write_text(FILES["20261101.txt"].replace("blank sector", "wrong sector"), encoding="utf-8")
    assert cr_triage.triage(str(crdir), SERVER)["duplicates"] == 0


# ---- --verify-closures (P-223). Line SHAPES are those of 20261201.txt P-135 closures; text is neutral. ----
def _cr(tmp_path, a, b=None):
    d = tmp_path / "CR"
    d.mkdir(exist_ok=True)
    (d / "A.txt").write_text(a, encoding="utf-8")
    (d / "B.txt").write_text(b or "", encoding="utf-8")
    return d


def _verify(d):
    return cr_triage.verify_closures(str(d), SERVER)[1]


def _checks(d):
    return sorted({f[2] for f in _verify(d)})


KEEP_OPEN = "* P-01 neutral keeper text [In Progress]\n"
KEEP_DONE = "* P-02 neutral done text [Completed]\n"
DUP = "* P-03 neutral text [Cancelled - duplicate of B.txt:1; was Not Started (no marker)]\n"


def test_good_closures_pass(tmp_path):
    d = _cr(tmp_path, DUP + "* P-04 x [Completed - done by B.txt:2; was In Progress]\n"
                       "* P-05 y [Cancelled - superseded by B.txt:1; was Deferred]\n", KEEP_OPEN + KEEP_DONE)
    rows, fails = cr_triage.verify_closures(str(d), SERVER)
    assert fails == [] and [r["ln"] for r in rows] == [1, 2, 3] and rows[0]["was"] == "Not Started"


def test_a_wrong_status_reading(tmp_path):
    # note after the marker: the real parser reads Not Started, so the closure would not show
    d = _cr(tmp_path, "* P-03 x [Cancelled - duplicate of B.txt:1; was Deferred] trailing words\n"
                      "* P-04 y [Completed - duplicate of B.txt:2; was Deferred]\n", KEEP_OPEN + KEEP_DONE)
    # first line has no end marker so is not a candidate; second reads Completed but 'duplicate of' needs Cancelled
    assert [(f[1], f[2]) for f in _verify(d)] == [(2, "a")]


def test_b_missing_was_token(tmp_path):
    d = _cr(tmp_path, "* P-03 x [Cancelled - duplicate of B.txt:1]\n", KEEP_OPEN)
    assert _checks(d) == ["b"]


def test_c_cited_line_missing_self_or_unknown_file(tmp_path):
    d = _cr(tmp_path, "* P-03 x [Cancelled - duplicate of B.txt:9; was Deferred]\n"
                      "* P-04 y [Cancelled - duplicate of A.txt:2; was Deferred]\n"
                      "* P-05 z [Cancelled - duplicate of Z.txt:1; was Deferred]\n"
                      "* P-06 w [Cancelled - duplicate of; was Deferred]\n", KEEP_OPEN)
    msgs = [f[3] for f in _verify(d)]
    assert [f[2] for f in _verify(d)] == ["c"] * 4
    assert "does not exist" in msgs[0] and "own line" in msgs[1] and "not found" in msgs[2] and "no cited" in msgs[3]


def test_d_chain_and_not_completed(tmp_path):
    d = _cr(tmp_path, "* P-03 x [Completed - done by B.txt:1; was Not Started]\n"
                      "* P-04 y [Cancelled - duplicate of B.txt:2; was Not Started]\n",
            KEEP_OPEN + "* P-09 gone [Cancelled - duplicate of B.txt:1; was Not Started]\n")
    assert [(f[1], f[2]) for f in _verify(d)] == [(1, "d"), (2, "d")]


def test_exact_line_numbers_when_a_note_line_repeats_the_item_text(tmp_path):
    # collect() maps by the first 50 characters, so the 2nd item lands on line 2 (the note); the verifier uses line 3
    item = "* P-0%d " + "x" * 60
    b = (item % 1) + " [Completed]\n    " + (item % 1)[2:] + " (note)\n" + (item % 1) + " [In Progress]\n"
    d = _cr(tmp_path, "* P-03 y [Cancelled - duplicate of B.txt:3; was Deferred]\n", b)
    rows, fails = cr_triage.verify_closures(str(d), SERVER)
    assert fails == [] and rows[0]["cited_status"] == "In Progress" and rows[0]["cited_text"].endswith("[In Progress]")
    items, _ = cr_triage.collect(str(d), cr_triage.load_parser(SERVER))
    assert [i["ln"] for i in items if i["f"] == "B.txt"] == [1, 2]      # the old mapping: 2nd item on the note line


def test_cli_exit_codes_and_list(tmp_path, capsys):
    d = _cr(tmp_path, DUP + "* P-04 y [Cancelled - duplicate of B.txt:7; was Deferred]\n", KEEP_OPEN)
    out = tmp_path / "out" / "list.tsv"
    out.parent.mkdir()
    assert cr_triage.main(["--dir", str(d), "--server", SERVER, "--verify-closures", "--list", str(out)]) == 1
    err = capsys.readouterr().err
    assert "FAIL A.txt:2 check c" in err and "does not exist" in err
    rows = out.read_text(encoding="utf-8").splitlines()
    assert rows[1].split("\t")[:2] == ["A.txt:1", "Not Started"] and "neutral keeper text" in rows[1]
    (d / "A.txt").write_text(DUP, encoding="utf-8")
    assert cr_triage.main(["--dir", str(d), "--server", SERVER, "--verify-closures"]) == 0


def test_list_refuses_the_changerequests_folder_and_changes_no_file(tmp_path, capsys):
    d = _cr(tmp_path, DUP, KEEP_OPEN)
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    assert cr_triage.main(["--dir", str(d), "--server", SERVER, "--verify-closures", "--list", str(d / "x.tsv")]) == 2
    assert "refusing" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in d.iterdir()} == before
    assert cr_triage.main(["--dir", str(d), "--server", SERVER, "--list", str(tmp_path / "y")]) == 2


def test_skill_regex_matches_server_cr_tail():
    tail = cr_triage.load_parser(SERVER).__globals__["_CR_TAIL"].pattern
    assert tail in (HERE / "skills_src" / "ah-change-control" / "SKILL.md").read_text(encoding="utf-8")


def _fails(d):
    return [(f[1], f[2]) for f in cr_triage.verify_closures(str(d), SERVER)[1]]


def test_c_boundaries_last_line_ok_zero_and_one_past_fail(tmp_path):
    d = _cr(tmp_path, "* P-1 x [Cancelled - duplicate of B.txt:2; was Deferred]\n"      # last line: ok
                      "* P-2 x [Cancelled - duplicate of B.txt:3; was Deferred]\n"      # len+1: must fail
                      "* P-3 x [Cancelled - duplicate of B.txt:0; was Deferred]\n",     # 0: must fail (no wrap to -1)
            "* P-9 a [In Progress]\n* P-8 b [In Progress]\n")
    assert _fails(d) == [(2, "c"), (3, "c")]


def test_non_bullet_line_is_not_a_closure_candidate(tmp_path):
    d = _cr(tmp_path, "prose [Cancelled - duplicate of B.txt:1; was Deferred]\n", "* P-9 a [In Progress]\n")
    rows, fails = cr_triage.verify_closures(str(d), SERVER)
    assert rows == [] and fails == []


def _case_insensitive_fs(d):
    """True when this filesystem finds a directory under an upper-cased spelling (Windows, macOS), probed on tmp_path."""
    return os.path.isdir(str(d).upper())


def test_list_refuses_inside_folder_upper_case_path(tmp_path):
    d = _cr(tmp_path, "* P-1 x [Cancelled - duplicate of B.txt:1; was Deferred]\n", "* P-9 a [In Progress]\n")
    if not _case_insensitive_fs(d):
        pytest.skip("case-sensitive filesystem: an upper-cased path is a different, non-existent path (next test)")
    rows = cr_triage.verify_closures(str(d), SERVER)[0]
    with pytest.raises(RuntimeError):
        cr_triage.write_closure_list(rows, str(d / "x.tsv").upper(), str(d))


def test_list_upper_case_path_on_a_case_sensitive_fs_writes_nothing(tmp_path):
    d = _cr(tmp_path, "* P-1 x [Cancelled - duplicate of B.txt:1; was Deferred]\n", "* P-9 a [In Progress]\n")
    if _case_insensitive_fs(d):
        pytest.skip("case-insensitive filesystem: covered by the upper-case refusal test")
    rows = cr_triage.verify_closures(str(d), SERVER)[0]
    with pytest.raises(OSError):                       # the missing folder is named by the OS error; nothing is created
        cr_triage.write_closure_list(rows, str(d / "x.tsv").upper(), str(d))
    assert sorted(p.name for p in d.iterdir()) == ["A.txt", "B.txt"]


def test_list_refuses_through_a_symlink_into_the_folder(tmp_path):
    d = _cr(tmp_path, "* P-1 x [Cancelled - duplicate of B.txt:1; was Deferred]\n", "* P-9 a [In Progress]\n")
    link = tmp_path / "slnk"
    try:
        os.symlink(str(d), str(link), target_is_directory=True)
    except (OSError, NotImplementedError) as ex:
        pytest.skip(f"cannot create a symlink here: {ex}")
    rows = cr_triage.verify_closures(str(d), SERVER)[0]
    with pytest.raises(RuntimeError):
        cr_triage.write_closure_list(rows, str(link / "x.tsv"), str(d))
    assert not (d / "x.tsv").exists()


@pytest.mark.skipif(os.name != "nt", reason="junction")
def test_list_refuses_through_a_junction_into_the_folder(tmp_path):
    d = _cr(tmp_path, "* P-1 x [Cancelled - duplicate of B.txt:1; was Deferred]\n", "* P-9 a [In Progress]\n")
    link = tmp_path / "lnk"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(d)], capture_output=True)
    if made.returncode != 0:
        pytest.skip("cannot create a junction here: " + made.stderr.decode(errors="replace").strip())
    try:
        rows = cr_triage.verify_closures(str(d), SERVER)[0]
        with pytest.raises(RuntimeError):
            cr_triage.write_closure_list(rows, str(link / "x.tsv"), str(d))
        assert not (d / "x.tsv").exists()
    finally:
        os.rmdir(link)
