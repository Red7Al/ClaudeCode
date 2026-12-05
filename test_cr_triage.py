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
