"""The web root answers a browser for four files and /api, and for nothing else.

Apache is not available to the suite (and Docker is banned), so the rules in .htaccess are run by a small
reader of the same file: decoded path, rules in order, a second pass after an internal rewrite. The live
proof is the deploy check; this is the ratchet that stops the rules regressing.
"""
import os
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote

import pytest

HTACCESS = Path(os.environ.get("HTACCESS_UNDER_TEST") or Path(__file__).parent / ".htaccess")


def _rules():
    rules, conds = [], []
    for raw in HTACCESS.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("RewriteCond"):
            m = re.match(r'RewriteCond\s+(\S+)\s+("[^"]*"|\S+)(?:\s+\[([^\]]*)\])?', line)
            conds.append((m.group(1), m.group(2).strip('"'), (m.group(3) or "").split(",")))
        elif line.startswith("RewriteRule"):
            m = re.match(r"RewriteRule\s+(\S+)\s+(\S+)(?:\s+\[([^\]]*)\])?", line)
            rules.append((m.group(1), m.group(2), [f.strip() for f in (m.group(3) or "").split(",")], conds))
            conds = []
    return rules


def _cond_ok(cond, request_line, redirect_status):
    var, pattern, flags = cond
    if var == "%{THE_REQUEST}":
        subject = request_line
    elif var == "%{ENV:REDIRECT_STATUS}":
        subject = redirect_status
    else:
        raise AssertionError(f"the test does not know the variable {var}; teach it before trusting a pass")
    return re.search(pattern, subject, re.I if "NC" in flags else 0) is not None


def answer(target: str) -> str:
    """'403', 'flask' or 'file:<path Apache would serve>' for the request target as the browser sent it."""
    request_line = f"GET {target} HTTP/1.1"
    path = unquote(target.split("?", 1)[0]).lstrip("/")          # what Apache maps to the filesystem
    redirect_status = ""
    for _ in range(3):                                           # an internal rewrite runs the rules again
        rewritten = None
        for pattern, subst, flags, conds in _rules():
            negate, pat = pattern.startswith("!"), pattern.lstrip("!")
            hit = re.search(pat, path, re.I if "NC" in flags else 0) is not None
            if hit == negate or not all(_cond_ok(c, request_line, redirect_status) for c in conds):
                continue
            if "F" in flags:
                return "403"
            if subst != "-":
                rewritten = re.sub(pat, subst.replace("$1", r"\1"), path)
            if "END" in flags:
                return "flask" if (rewritten or path).startswith("cgi-bin/app.py/") else f"file:{rewritten or path}"
            if "L" in flags or rewritten:
                break
        if rewritten is None:
            return "flask" if path.startswith("cgi-bin/app.py/") else f"file:{path}"
        # Apache decodes and normalises the rewritten path again before the second pass.
        path = posixpath.normpath(unquote(rewritten)).lstrip("/")
        redirect_status = "200"
    raise AssertionError(f"{target}: the rules keep rewriting")


PRIVATE = ["requirements.txt", ".env", "hvf_web/snapshot.json", "hvf_web/report_summary.json",
           "ChangeRequests/20261201.txt", "hvf_web/server.py", "run_schema.sql", "IONOS_DEPLOYMENT.md",
           "data/web_users.json", "data/.web_users.key", "cgi-bin/app.py", "cgi-bin/app.py/api/status",
           "hvf_web/__pycache__/server.cpython-311.pyc", "hvf_web/snapshot.json.tmp-123", ".env.bak",
           "backup-20261201-000000.tar.gz", "hvf_web/index.html", "anything-not-listed"]


def _spellings(name):
    last = name[-1]
    first_dot = name.find(".")
    yield "/" + name
    yield "//" + name
    yield "/" + name + "?x=1"
    for up in ("%252e%252e", "%252E%252E", ".%252e", "%252e."):
        yield "/api/" + f"{up}/" * 3 + name
    yield "/" + name[:-1] + f"%{ord(last):02X}"                          # last character
    yield "/" + name[:-1] + f"%{ord(last):02x}"
    yield "/" + f"%{ord(name[0]):02X}" + name[1:]                        # first character
    if first_dot >= 0:
        yield "/" + name[:first_dot] + "%2E" + name[first_dot + 1:]      # the dot
        yield "/" + name[:first_dot] + "%2e" + name[first_dot + 1:]
    yield "/" + "".join(f"%{ord(c):02X}" if c != "/" else c for c in name)   # every character


@pytest.mark.parametrize("name", PRIVATE)
def test_a_private_file_is_refused(name):
    served = {s: answer(s) for s in _spellings(name)}
    leaked = {s: a for s, a in served.items() if a != "403"}
    assert not leaked, f"{name} is reachable from outside as: {leaked}"


@pytest.mark.parametrize("target,expected", [
    ("/", "file:"), ("/index.html", "file:index.html"), ("/app.js?v=abc", "file:app.js"),
    ("/best_settings.js", "file:best_settings.js"), ("/intro_card.png", "file:intro_card.png"),
    ("/api/status", "flask"), ("/api/pricebars/%5EGDAXI", "flask"), ("/api", "flask")])
def test_the_page_and_the_api_still_answer(target, expected):
    assert answer(target) == expected


def test_the_engine_is_on_and_the_data_folders_keep_their_own_rule():
    text = HTACCESS.read_text(encoding="utf-8")
    assert re.search(r"^RewriteEngine[ \t]+On[ \t]*$", text, re.M), "without it no rule below runs"
    data = [f for p, _s, f, c in _rules() if p == r"^(?:data|docs|\.venv_linux)(?:/|$)" and not c]
    assert data and "F" in data[0], "the data folders are refused on every pass, not only by the default"


def test_access_is_decided_on_the_served_path():
    text = HTACCESS.read_text(encoding="utf-8")
    assert "THE_REQUEST" not in text, "decide on the path Apache serves, not on THE_REQUEST"


def test_the_public_files_are_exactly_the_ones_the_package_puts_in_the_web_root():
    """A new root file must be added to the allow-list on purpose; a removed one must leave it."""
    import build_ionos_package as pkg
    src = Path(pkg.__file__).read_text(encoding="utf-8")
    mirrored = set(re.findall(r'"hvf_web/([A-Za-z_]+\.(?:html|js|png))"', src))
    allow = next(p for p, _s, f, _c in _rules() if p.startswith("!") and "F" in f)
    listed = {n.replace("\\", "") for n in re.search(r"\(\?:([^)]*)\)", allow).group(1).split("|")}
    assert listed == mirrored, f"allow-list {sorted(listed)} != files mirrored to the web root {sorted(mirrored)}"
