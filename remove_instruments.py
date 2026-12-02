"""Remove instruments from the scanned universe, safely (P-18, owner 2026-12-02).

    python remove_instruments.py --market "FTSE 250" --tickers AML.L,BSIF.L --reason "<dated ig-integration evidence>"

The default run is read-only: it prints one row per ticker ending CLEAR, BLOCKED or UNKNOWN, and the exact
--confirm line. Only `--confirm "<identical list>"` edits, and only run_hvf_report.py: it deletes the tickers from the
named market and records them in run_hvf_report.REMOVED. No database write, no IG order or amend, and no get_epic or market search. It DOES log in to IG
(login_for_job: a POST to /session, per trading login); a refused login writes the shared ig_login_pause record, and
a live run needs HVF_LIVE=1 (db_pool.live_access). IG is otherwise read through order_bridge._already_working.
Stored rows (price history, epic_lookup) are kept.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
REPORT = os.path.join(ROOT, "run_hvf_report.py")
OUT_DIR = os.path.join(ROOT, "ChangeRequests")         # untracked (.gitignore); never git add the .list file
TARGETS = {"FTSE 100": 100, "FTSE 250": 250}            # owner 2026-11-30
HISTORY = ("trade_log", "auto_closed_positions", "signal_log", "working_orders")


class RemovalError(RuntimeError):
    """A removal that must not go ahead; the message names the real cause."""


def cause(e: Exception) -> str:
    return f"{type(e).__name__}: {e}"


# ---------------------------------------------------------------------------------------------------- (a) markets
def load_universe(path: str = None) -> dict:
    """{market: [tickers]} of the file at `path` (default REPORT), read by importing it in a FRESH process."""
    path = path or REPORT
    code = ("import sys, json; sys.path[:0] = [sys.argv[1], sys.argv[2]]; import run_hvf_report as r; "
            "print(json.dumps(r.UNIVERSE))")
    p = subprocess.run([sys.executable, "-c", code, os.path.dirname(os.path.abspath(path)), ROOT],
                       capture_output=True, text=True, cwd=ROOT)
    if p.returncode != 0:
        raise RemovalError(f"{path} could not be imported in a fresh process: {p.stderr.strip()[-600:]}")
    return json.loads(p.stdout.strip().splitlines()[-1])


def holders(universe: dict, ticker: str) -> tuple:
    """(markets holding `ticker`, markets holding its form without the suffix)."""
    bare = ticker.split(".")[0]
    exact = [m for m, ts in universe.items() if ticker in ts]
    other = [m for m, ts in universe.items() if bare != ticker and bare in ts]
    return exact, other


def distinct(universe: dict, drop: dict = None) -> int:
    drop = drop or {}
    return len({t for m, ts in universe.items() for t in ts if t not in drop.get(m, ())})


def sizes_line(universe: dict, market: str, tickers: list) -> str:
    n = len(universe[market])
    after = n - sum(1 for t in tickers if t in universe[market])
    tgt = TARGETS.get(market)
    return f"{market}: {n} -> {after}" + (f" (target {tgt})" if tgt else "")


# ---------------------------------------------------------------------------------------------------- (b) lineage
def lineage(ticker: str) -> str:
    """Hash and subject of the first commit that put `"ticker"` into run_hvf_report.py."""
    p = subprocess.run(["git", "log", "--reverse", "--format=%h %s", "-S", f'"{ticker}"', "--", "run_hvf_report.py"],
                       capture_output=True, text=True, cwd=ROOT)
    if p.returncode != 0:
        raise RemovalError(f"git log failed: {p.stderr.strip()[:300]}")
    lines = p.stdout.strip().splitlines()
    if not lines:
        raise RemovalError(f"no commit ever added {ticker!r} to run_hvf_report.py")
    return lines[0]


# ---------------------------------------------------------------------------------------------------- (c) database
def db_facts(tickers: list) -> dict:
    """Read-only. {live: set, counts: {ticker: {table: n}}, epic: {ticker: (epic, hold)}, removed: {ticker: text}}."""
    import ig_shim
    from db_pool import get_db
    out = {"live": ig_shim.live_tickers()}
    db = get_db()
    try:
        counts = db.run(" union all ".join(
            f"select '{t}', ticker, count(*) from {t} where ticker = any(:ts) group by ticker" for t in HISTORY),
            ts=tickers) or []
        epics = db.run("select ticker, epic, order_hold from epic_lookup where ticker = any(:ts)", ts=tickers) or []
        removed = db.run("select ticker, removed_at, reason, epic from epic_lookup_removed "
                         "where ticker = any(:ts) and cleared_at is null", ts=tickers) or []
    finally:
        db.close()
    out["counts"] = {t: {h: 0 for h in HISTORY} for t in tickers}
    for table, t, n in counts:
        out["counts"][t][table] = int(n)
    out["epic"] = {t: (e, h) for t, e, h in epics}
    out["removed"] = {t: f"{at} {why} (epic {e})" for t, at, why, e in removed}
    return out


# ---------------------------------------------------------------------------------------------------- (d) IG, read-only
def ig_checks() -> dict:
    """{login: {ticker: [sources]}} or {login: "UNKNOWN text"}. One order_bridge._already_working(strict=True) per login."""
    import account_scope
    import ig_shim
    from hvf_web import order_bridge
    try:
        note = ig_shim.login_for_job("remove_instruments")
        if note:
            return {"IG login": f"UNKNOWN: {note}"}
        logins = account_scope.trading_logins()
    except Exception as e:
        return {"IG login": f"UNKNOWN: {cause(e)}"}
    out = {}
    for login in logins:
        sources = {}
        try:
            with ig_shim.acting_session(login):
                order_bridge._already_working(login, strict=True, sources=sources)
            out[login] = sources
        except Exception as e:
            out[login] = f"UNKNOWN: {cause(e)}"
    return out


# ---------------------------------------------------------------------------------------------------- verdicts
def judge(ticker: str, market: str, universe: dict, entered, db, ig: dict) -> dict:
    """One row: the facts and the verdict. blocks and unknowns each say which source and why."""
    exact, other = holders(universe, ticker)
    blocks, unknowns = [], []
    if market not in exact:
        blocks.append(f"not in {market} (held by: {', '.join(exact) or 'no market'})")
    elif len(exact) > 1:
        blocks.append(f"also in {', '.join(m for m in exact if m != market)}: still scanned there")
    if isinstance(entered, Exception):
        unknowns.append(f"lineage: {cause(entered)}")
    if isinstance(db, Exception):
        unknowns.append(f"database: {cause(db)}")
    elif ticker in db["live"]:
        blocks.append("database: live working order or tracked position")
    per_login = {}
    for login, res in ig.items():
        if isinstance(res, str):
            unknowns.append(f"{login}: {res[len('UNKNOWN: '):]}")
            per_login[login] = res
        elif ticker in res:
            blocks.append(f"{login}: {' + '.join(res[ticker])}")
            per_login[login] = "BLOCKED " + " + ".join(res[ticker])
        else:
            per_login[login] = "none"
    if not ig:
        unknowns.append("IG: no trading login to read")
    verdict = "BLOCKED" if blocks else ("UNKNOWN" if unknowns else "CLEAR")
    return {"ticker": ticker, "verdict": verdict, "blocks": blocks, "unknowns": unknowns, "exact": exact,
            "other": other, "entered": entered, "db": db, "ig": per_login}


def row_text(r: dict) -> str:
    db = r["db"]
    entered = f"entered {cause(r['entered'])}" if isinstance(r["entered"], Exception) else f"entered {r['entered']}"
    if isinstance(db, Exception):
        dbt = f"database UNKNOWN ({cause(db)})"
    else:
        epic, hold = db["epic"].get(r["ticker"], (None, None))
        epict = f"epic {epic}" if epic else "no epic, so IG cannot be matched by epic"
        c = db["counts"][r["ticker"]]
        dbt = (f"{epict}; hold {hold or '-'}; removed row {db['removed'].get(r['ticker'], '-')}; "
               f"live {'YES' if r['ticker'] in db['live'] else 'no'}; "
               + ", ".join(f"{h} {c[h]}" for h in HISTORY))
    other = f" (bare form in {', '.join(r['other'])})" if r["other"] else ""
    ig = "; ".join(f"{k}: {v}" for k, v in r["ig"].items()) or "no login"
    why = "; ".join(r["blocks"] + r["unknowns"])
    return (f"{r['ticker']} | markets {', '.join(r['exact']) or '-'}{other} | {entered} | {dbt} | IG {ig} | "
            f"{r['verdict']}" + (f" ({why})" if why else ""))


def pin_lines(universe: dict, market: str) -> list:
    """Every `git grep -n` line that pins the old distinct total, the summed total or the old market size."""
    n_all = sum(len(ts) for ts in universe.values())
    pats = [f"{distinct(universe)}", f"{n_all}"]
    lines = []
    for n in pats:
        p = subprocess.run(["git", "grep", "-nE", rf"\b{n[:-3]},?{n[-3:]}\b", "--", "*.py", "*.md", "*.html", "*.js"],
                           capture_output=True, text=True, cwd=ROOT)
        if p.returncode > 1:
            raise RemovalError(f"git grep failed: {p.stderr.strip()[:300]}")
        lines += p.stdout.splitlines()
    files = subprocess.run(["git", "grep", "-lF", market], capture_output=True, text=True, cwd=ROOT).stdout.split()
    if files:
        size = len(universe[market])
        p = subprocess.run(["git", "grep", "-nE", rf"\b{size}\b", "--"] + files, capture_output=True, text=True, cwd=ROOT)
        lines += p.stdout.splitlines()
    return [l[:150] for l in dict.fromkeys(lines)]


def screen(market: str, tickers: list, reason: str, universe: dict, rows: list) -> str:
    drop = {market: set(tickers)}
    out = [f"REMOVAL CHECK {datetime.date.today()} | {market} | reason: {reason}"]
    out += [row_text(r) for r in rows]
    out += [sizes_line(universe, market, tickers),
            f"Universe (distinct tickers): {distinct(universe)} -> {distinct(universe, drop)}",
            "Lines pinning the old counts (fix each in the same change):"]
    try:
        out += ["  " + l for l in pin_lines(universe, market)]
    except RemovalError as e:
        out.append(f"  UNKNOWN: {e}")
    ok = all(r["verdict"] == "CLEAR" for r in rows)
    out.append(f'CONFIRM: python remove_instruments.py --market "{market}" --tickers {",".join(tickers)} '
               f'--reason "{reason}" --confirm "{",".join(tickers)}"' if ok else
               "NOT CLEAR: no --confirm line is offered until every ticker is CLEAR.")
    return "\n".join(out)


def gather(market: str, tickers: list) -> list:
    universe = load_universe()
    if market not in universe:
        raise RemovalError(f"unknown market {market!r}; markets: {', '.join(universe)}")
    try:
        db = db_facts(tickers)
    except Exception as e:
        db = e
    ig = ig_checks()
    rows = []
    for t in tickers:
        try:
            entered = lineage(t)
        except RemovalError as e:
            entered = e
        rows.append(judge(t, market, universe, entered, db, ig))
    return universe, rows


# ---------------------------------------------------------------------------------------------------- the edit
def _span(text: str, market: str) -> tuple:
    """(start, end) of the list that UNIVERSE[market] names, and its variable name."""
    m = re.search(rf'"{re.escape(market)}":\s+(\w+)\s*,', text)
    if not m:
        raise RemovalError(f"UNIVERSE has no entry for {market!r} in the file")
    name = m.group(1)
    a = re.search(rf"^{name} = \[\n", text, re.M)
    if not a:
        raise RemovalError(f"no `{name} = [` list in the file")
    b = re.compile(r"^\]", re.M).search(text, a.end())
    return a.end(), b.start(), b.end()


def _drop(line: str, ticker: str) -> str:
    """The line without `"ticker",`; None when nothing else was on it."""
    tok = f'"{ticker}",'
    if line.strip() == tok:
        return None
    if tok + " " in line:
        return line.replace(tok + " ", "", 1)
    if line.rstrip().endswith(" " + tok):
        return line.rstrip()[:-len(" " + tok)] + "\n"
    return line


def edit_source(text: str, market: str, tickers: list, record: dict) -> str:
    """The file text with `tickers` deleted from `market`'s list and `record` {ticker: "date | reason | entered sha"}
    added to REMOVED. Raises when a ticker is not exactly once in that list. Line endings of `text` are kept."""
    crlf = "\r\n" in text
    text = _edit_lf(text.replace("\r\n", "\n"), market, tickers, record)
    return text.replace("\n", "\r\n") if crlf else text


def _edit_lf(text: str, market: str, tickers: list, record: dict) -> str:
    start, end, close = _span(text, market)
    body = text[start:end]
    for t in tickers:
        n = body.count(f'"{t}"')
        if n != 1:
            raise RemovalError(f"{t} is in {market}'s list {n} times, not once; nothing edited")
        kept = (_drop(l, t) if f'"{t}"' in l else l for l in body.splitlines(True))
        body = "".join(l for l in kept if l is not None)
    entries = "".join(f'    "{t}": {json.dumps(record[t])},\n' for t in tickers)
    text = text[:start] + body + text[end:]
    start, end, close = _span(text, market)
    if re.search(r"^REMOVED = \{\n", text, re.M):
        i = text.index("\n}", re.search(r"^REMOVED = \{\n", text, re.M).end()) + 1
        return text[:i] + entries + text[i:]
    block = ("\n\n# Removed from the universe: a record only, UNIVERSE stays the one membership list (owner 2026-12-02).\n"
             "# Stored rows (price history, epic_lookup) are kept. Format: date | reason | commit that added it.\n"
             "REMOVED = {\n" + entries + "}\n")
    return text[:close] + block + text[close:]


def apply_edit(path: str, market: str, tickers: list, record: dict) -> None:
    """Edit the file, re-import it in a fresh process and check UNIVERSE lost exactly `tickers`; else restore it."""
    before = load_universe(path)
    original = open(path, encoding="utf-8", newline="").read()
    new = edit_source(original, market, tickers, record)       # before the file is opened for writing
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    try:
        after = load_universe(path)
        want = {m: [t for t in ts if not (m == market and t in tickers)] for m, ts in before.items()}
        if after != want:
            diff = [m for m in want if after.get(m) != want[m]]
            raise RemovalError(f"UNIVERSE after the edit differs from before-minus-list in {diff}: "
                               f"unexpected {sorted(set(sum(after.values(), [])) ^ set(sum(want.values(), [])))[:20]}")
    except Exception as e:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(original)
        raise RemovalError(f"file restored, nothing removed: {cause(e)}")


# ---------------------------------------------------------------------------------------------------- command line
def parse(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--market", required=True)
    ap.add_argument("--tickers", required=True, help="comma-separated, e.g. AML.L,BSIF.L")
    ap.add_argument("--reason", required=True, help="dated ig-integration evidence")
    ap.add_argument("--confirm", help="the identical --tickers list: the only run that edits")
    return ap.parse_args(argv)


def save(text: str) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"removal-{datetime.date.today():%Y%m%d}.list")
    with open(path, "a", encoding="utf-8") as f:
        f.write(text + "\n\n")
    return path


def main(argv=None) -> int:
    a = parse(argv)
    tickers = [t.strip() for t in a.tickers.split(",") if t.strip()]
    if not tickers or len(set(tickers)) != len(tickers) or not a.reason.strip():
        print("REFUSED: --tickers needs at least one distinct ticker and --reason must not be empty")
        return 1
    if a.confirm is not None and [t.strip() for t in a.confirm.split(",")] != tickers:
        print(f"REFUSED: --confirm {a.confirm!r} is not identical to --tickers {a.tickers!r}; nothing edited")
        return 1
    try:
        universe, rows = gather(a.market, tickers)
    except RemovalError as e:
        print(f"REFUSED: {e}")
        return 1
    text = screen(a.market, tickers, a.reason, universe, rows)
    clear = all(r["verdict"] == "CLEAR" for r in rows)
    code = 0 if clear else 2
    if a.confirm is not None:
        code = 1
        if not clear:
            text += "\nREFUSED: not every ticker is CLEAR; nothing edited"
        else:
            record = {r["ticker"]: f"{datetime.date.today()} | {a.reason} | entered {r['entered'].split()[0]}"
                      for r in rows}
            try:
                apply_edit(REPORT, a.market, tickers, record)
                text += f"\nDONE: removed {','.join(tickers)} from {a.market}; REMOVED records them; no database or IG write"
                code = 0
            except RemovalError as e:
                text += f"\nREFUSED: {e}"
    print(text)
    print("saved:", save(text))
    return code


if __name__ == "__main__":
    sys.exit(main())
