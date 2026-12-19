"""Change-request triage (owner-approved method, 2026-12-05). READ-ONLY.

Counts the active items of ChangeRequests/*.txt, groups duplicates, classifies each distinct item
(a done-word, b completed twin, c stale by date, d genuinely open) and tabulates them by category.

Rule (project-manager triage of 2026-12-04):
  * parse every file with hvf_web/server.py's _cr_parse (the owner's one definition of an item and its status);
  * active = In Progress or Not Started;
  * norm(t) = lowercase, strip \\bp-\\d+[a-z]?\\b, non-alphanumerics -> space; items with the same norm text are
    duplicates, the earliest in file order is the keeper; distinct = groups;
  * class a: text or delivery note has done|completed|shipped|live|verified|fixed|resolved|superseded|withdrawn;
    class b: else starts with P-nn and a Completed item in ANOTHER file has the same P-nn and the same first 40
    chars of norm text; class c: else last ISO date (<= 2026-12-04) before 2026-10-05 (no date: the file's
    creation date from its name); class d: genuinely open;
  * category = first-match keyword regex in CATEGORY_RULES order, else Unclear (matched on the first 110
    characters of the item, as the 2026-12-04 run did).

hvf_web/server.py is NEVER imported: importing it can reach the real database and IG. Its parser is lifted by
name out of the source text (ast.parse does not execute anything) and run in an isolated namespace. No IG, no
database, no writes. Usage: ./.venv/Scripts/python.exe cr_triage.py [--dir ChangeRequests] [--server hvf_web/server.py]
       cr_triage.py --verify-closures [--list PATH]   (exit 1 naming each failed check; PATH = dry-run TSV, outside ChangeRequests)
"""
import argparse
import ast
import collections
import glob
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# Top-level names of server.py that _cr_parse needs (constants, then functions), taken by name.
PARSER_NAMES = ["_CR_TAIL", "_CR_LEAD", "_CR_BLOCK", "_CR_FIELD", "_CR_MD_HEAD", "_CR_WORD_STATUS",
                "_CR_PRIO_TAG", "_CR_CATEGORY", "_CR_PNUM", "_cr_word_status", "_cr_prioritised",
                "_cr_scope", "_cr_prange", "_cr_status", "_cr_flush_block", "_cr_parse"]
ACTIVE = ("In Progress", "Not Started")
CUTOFF = "2026-10-05"        # class c: last dated activity before this
LAST_DATE = "2026-12-04"     # dates after this are ignored (future / typo)
DONE_WORDS = re.compile(r"\b(done|completed|shipped|live|verified|fixed|resolved|superseded|withdrawn)\b", re.I)
ISO_DATE = re.compile(r"20\d\d-\d\d-\d\d")
P_TAG = re.compile(r"\bP-(\d+[A-Za-z]?)\b")
CATEGORY_RULES = [("Security",r"secret|security|auth|password|token|login|permission|csrf|xss|inject|encrypt|api key"),
("Trading/Orders",r"order|trigger|stop|sizing|bridge|\bIG\b|position|trade|entry|take-profit|risk|replay|\bR\b|wallet|deal"),
("Data quality",r"epic|identity|market cap|market-cap|sector|instrument|ticker|bars?\b|price data|count|duplicate|wrong|name|data quality|backfill|universe|FTSE|currency|unit"),
("Performance",r"egress|speed|slow|faster|performance|db size|database size|latency|timeout|cache|MB\b|quota"),
("Reliability/Ops",r"alert|schedul|cron|job|workflow|deploy|watchdog|fail|backup|outage|monitor|runbook|retry|restart|health"),
("Reporting",r"email|report|digest|publication|tweet|\bX\b|slack|newsletter|insight|summary|dossier"),
("UI/UX",r"page|layout|column|tab\b|button|screen|display|show|colour|color|font|wording|table|menu|chart|mobile|click|link|admin"),
("Process/Docs/Tests",r"test|doc|\.md|skill|process|SME|rule|complaint|change request|status|claude|CLAUDE"),
("Functionality",r"add|new|allow|feature|option|setting|user|build|support|enable|should|want")]


def load_parser(server_path):
    """Return the _cr_parse function lifted from server.py's source text, without importing server.py."""
    try:
        with open(server_path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), server_path)
    except (OSError, SyntaxError) as ex:
        raise RuntimeError(f"cannot read the change-request parser from {server_path}: {type(ex).__name__}: {ex}")
    found = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        else:
            continue
        for n in names:
            if n in PARSER_NAMES:
                found[n] = node
    missing = [n for n in PARSER_NAMES if n not in found]
    if missing:
        raise RuntimeError(f"{server_path} no longer defines {', '.join(missing)}; update PARSER_NAMES in cr_triage.py")
    module = ast.Module(body=[found[n] for n in PARSER_NAMES], type_ignores=[])
    ns = {"os": os, "_re": re, "_time": time, "_REPO_ROOT": os.path.dirname(os.path.dirname(os.path.abspath(server_path)))}
    exec(compile(module, server_path, "exec"), ns)      # only the parser definitions, nothing else of server.py
    return ns["_cr_parse"]


def norm(t):
    t = re.sub(r"\bp-\d+[a-z]?\b", "", t.lower())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def collect(cr_dir, parse):
    """(items, per_file). item = dict(f, ln, st, text, note, created, upd). per_file = [(name, rows, lines)]."""
    items, per_file = [], []
    for p in sorted(glob.glob(os.path.join(cr_dir, "*.txt"))):
        d = parse(p)
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        pos = 0
        for r in d["requirements"]:
            for i in range(pos, len(lines)):                 # line of the item: first line at/after the last one
                if r["text"][:50] in lines[i]:
                    pos = i
                    break
            items.append(dict(f=d["file"], ln=pos + 1, st=r["status"], text=r["text"],
                              note=r.get("delivery_notes") or "", created=d["created"], upd=d["updated"]))
            pos += 1
        per_file.append((d["file"], len(d["requirements"]), len(lines)))
    return items, per_file


def distinct_items(items):
    """(active, distinct): distinct keeps the earliest of each norm-text group."""
    active = [i for i in items if i["st"] in ACTIVE]
    groups = collections.OrderedDict()
    for i in active:
        groups.setdefault(norm(i["text"]), i)
    return active, list(groups.values())


def classify(i, completed_by_p):
    """Return (class letter, reason) for one distinct active item."""
    t = i["text"] + " " + i["note"]
    m = DONE_WORDS.search(t)
    if m:
        return "a", f'word "{m.group(1)}"'
    m = P_TAG.search(i["text"][:30])
    if m:
        twins = [c for c in completed_by_p.get(m.group(1), [])
                 if c["f"] != i["f"] and norm(c["text"])[:40] == norm(i["text"])[:40]]
        if twins:
            return "b", f'twin {twins[0]["f"]}:{twins[0]["ln"]}'
    dates = [d for d in ISO_DATE.findall(t) if d <= LAST_DATE]
    if dates:
        last, src = max(dates), "item text"
    else:
        last, src = i["created"] or i["upd"], "file created" if i["created"] else "file mtime"
    return ("c" if last < CUTOFF else "d"), f"last date {last} ({src})"


def completed_index(items):
    idx = collections.defaultdict(list)
    for i in items:
        if i["st"] == "Completed":
            m = P_TAG.match(i["text"].strip().lstrip("*# "))
            if m:
                idx[m.group(1)].append(i)
    return idx


def category(text):
    for name, pattern in CATEGORY_RULES:
        if re.search(pattern, text[:110], re.I):
            return name
    return "Unclear"


def triage(cr_dir, server_path):
    items, per_file = collect(cr_dir, load_parser(server_path))
    active, distinct = distinct_items(items)
    idx = completed_index(items)
    rows = []
    for i in distinct:
        c, why = classify(i, idx)
        rows.append(dict(i, cls=c, why=why, cat=category(i["text"])))
    return dict(per_file=per_file, total=len(items), active=len(active), distinct=len(distinct),
                duplicates=len(active) - len(distinct), rows=rows,
                classes=collections.Counter(r["cls"] for r in rows))


def category_table(rows):
    """[(category, Not Started, In Progress, open, stale a/b/c, all distinct)] biggest open first, plus TOTAL."""
    t = collections.defaultdict(collections.Counter)
    for r in rows:
        t[r["cat"]][("d" if r["cls"] == "d" else "stale", r["st"])] += 1
    out = []
    for c, v in t.items():
        ns, ip = v[("d", "Not Started")], v[("d", "In Progress")]
        stale = sum(k for (g, _s), k in v.items() if g == "stale")
        out.append((c, ns, ip, ns + ip, stale, sum(v.values())))
    out.sort(key=lambda x: -x[3])
    out.append(("TOTAL",) + tuple(sum(x[k] for x in out) for k in range(1, 6)))
    return out


def report(res):
    lines = ["rows parsed of total lines, per file:"]
    lines += [f"  {n}: {r} of {l}" for n, r, l in res["per_file"]]
    cl = res["classes"]
    lines.append(f"items {res['total']}; active {res['active']}; distinct {res['distinct']}; "
                 f"duplicates {res['duplicates']}; classes " + " ".join(f"{k}{cl[k]}" for k in "abcd"))
    lines.append("category | open Not Started | open In Progress | open total | stale-looking (a,b,c) | all distinct")
    lines += ["  " + " | ".join(str(x) for x in row) for row in category_table(res["rows"])]
    return "\n".join(lines)


# --- closure verifier (P-223, owner 2026-12-19): EXACT line numbers, the lifted parser, read-only ---------------
CLOSE_KINDS = {"done by": "Completed", "superseded by": "Cancelled", "duplicate of": "Cancelled"}
CLOSE_MARKER = re.compile(r"\[([^\]]*\b(?:done by|superseded by|duplicate of)\b[^\]]*)\]\s*(?:\([^)]*\)\s*)?$", re.I)
CLOSE_CITE = re.compile(r"(\S+\.txt):(\d+)")
CLOSE_WAS = re.compile(r"\bwas\s+(Not Started|In Progress|Requested|Deferred)\b", re.I)


def _read_lines(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


def verify_closures(cr_dir, server_path):
    """(rows, failures). rows: one dict per closing marker with its EXACT 1-based line number; failures: (file, line,
    check, cause) for checks a (status as the real _cr_status reads it), b (was-token), c (cited line exists, not itself),
    d (cited line's status: Completed for done by, not Cancelled for superseded/duplicate: no chains)."""
    status = load_parser(server_path).__globals__["_cr_status"]
    files = {os.path.basename(p): _read_lines(p) for p in sorted(glob.glob(os.path.join(cr_dir, "*.txt")))}
    rows, fails = [], []
    for fn, lines in files.items():
        for n, line in enumerate(lines, 1):
            m = CLOSE_MARKER.search(line) if line.strip().startswith("*") else None
            if not m:
                continue
            marker = m.group(1)
            kind = next(k for k in CLOSE_KINDS if k in marker.lower())
            row = dict(f=fn, ln=n, marker="[" + marker + "]", kind=kind, was="", cited="", cited_status="", cited_text="")
            rows.append(row)
            got, want = status(line), CLOSE_KINDS[kind]
            if got != want:
                fails.append((fn, n, "a", f"'{kind}' marker must read {want} but _cr_status reads {got}"))
            w = CLOSE_WAS.search(marker)
            if w:
                row["was"] = w.group(1)
            else:
                fails.append((fn, n, "b", "no 'was <Not Started|In Progress|Requested|Deferred>' token in the marker"))
            c = CLOSE_CITE.search(marker)
            if not c:
                fails.append((fn, n, "c", "no cited file.txt:line in the marker"))
                continue
            cf, cn = c.group(1), int(c.group(2))
            row["cited"] = f"{cf}:{cn}"
            if cf not in files:
                fails.append((fn, n, "c", f"cited file {cf} not found in {cr_dir}"))
            elif not 1 <= cn <= len(files[cf]):
                fails.append((fn, n, "c", f"cited line {cf}:{cn} does not exist (file has {len(files[cf])} lines)"))
            elif (cf, cn) == (fn, n):
                fails.append((fn, n, "c", "the marker cites its own line"))
            else:
                text = files[cf][cn - 1]
                row["cited_text"], row["cited_status"] = text.strip(), status(text)
                if kind == "done by" and row["cited_status"] != "Completed":
                    fails.append((fn, n, "d", f"cited {row['cited']} is {row['cited_status']}, 'done by' needs Completed"))
                elif kind != "done by" and row["cited_status"] == "Cancelled":
                    fails.append((fn, n, "d", f"cited {row['cited']} is Cancelled: a chain of closures"))
    return rows, fails


def write_closure_list(rows, path, cr_dir):
    """Dry-run listing (TSV). Refuses a path inside the change-request folder: those files are never written."""
    here, root = (os.path.normcase(os.path.realpath(x)) for x in (path, cr_dir))
    try:
        inside = os.path.commonpath([here, root]) == root
    except ValueError:                                   # different drives: cannot be inside
        inside = False
    if inside:
        raise RuntimeError(f"refusing to write the listing inside the change-request folder: {path}")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("file:line\told status\tproposed marker\tcited line\tcited status\tcited text\n")
        for r in rows:
            f.write("\t".join([f"{r['f']}:{r['ln']}", r["was"], r["marker"], r["cited"], r["cited_status"],
                               r["cited_text"].replace("\t", " ")]) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only change-request triage")
    ap.add_argument("--dir", default=os.path.join(HERE, "ChangeRequests"))
    ap.add_argument("--server", default=os.path.join(HERE, "hvf_web", "server.py"))
    ap.add_argument("--verify-closures", action="store_true", help="check every done-by/superseded-by/duplicate-of marker")
    ap.add_argument("--list", metavar="PATH", help="with --verify-closures: write the dry-run listing (TSV) to PATH")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.dir):
        print(f"cr_triage: change-request directory not found: {a.dir}", file=sys.stderr)
        return 2
    if a.list and not a.verify_closures:
        print("cr_triage: --list needs --verify-closures", file=sys.stderr)
        return 2
    try:
        if a.verify_closures:
            rows, fails = verify_closures(a.dir, a.server)
            if a.list:
                write_closure_list(rows, a.list, a.dir)
            for fn, n, chk, why in fails:
                print(f"FAIL {fn}:{n} check {chk}: {why}", file=sys.stderr)
            print(f"closures checked {len(rows)}; failures {len(fails)}")
            return 1 if fails else 0
        print(report(triage(a.dir, a.server)))
    except (RuntimeError, OSError) as ex:
        print(f"cr_triage: {ex}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
