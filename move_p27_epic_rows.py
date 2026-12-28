"""One-off (P-27, owner-approved 2026-12-04): move the BEZ.L, SDR.L and SNR.L rows from epic_lookup to
epic_lookup_removed. Run once, by hand; docs/OPS_RUNBOOK.md, "P-27 row move".

    HVF_LIVE=read python move_p27_epic_rows.py          dry run (the default): checks only, writes nothing
    HVF_LIVE=1    python move_p27_epic_rows.py --apply  the same checks, then the move in one transaction

Refused, with nothing moved, unless all of these hold: every trading login's IG working orders and positions could be
read (remove_instruments.ig_checks) and none names the three; every login with a bound profile, read again here and
strictly, is among those asked; no working_orders row for them outside TERMINAL and no
positions row, any user; epic_lookup holds exactly the three rows; epic_lookup_removed holds none. The move itself must
insert exactly three rows and delete exactly three, else it is rolled back. The moved rows keep cleared_at null.

Exit code: 0 clear (dry run) or moved; 2 refused; 1 a step failed (the message names it).
"""
import argparse
import sys

import remove_instruments as ri

TICKERS = ["BEZ.L", "SDR.L", "SNR.L"]                        # the owner-approved list, not an option
FORMS = TICKERS + [t.split(".")[0] for t in TICKERS]         # working_orders and positions may hold the bare form
TERMINAL = ("FILLED", "CANCELLED", "EXPIRED", "DELETED")     # any other status, or none, refuses
COLUMNS = "ticker, epic, description, currency, market_type, last_seen, order_hold"
REASON = ("P-27: owner-approved removal from the universe 2026-12-04 (ChangeRequests 20261201), taken over and "
          "delisted per secondary sources")


class Refused(RuntimeError):
    """The move must not go ahead; the message names why."""


def ig_blocks(ig: dict) -> list:
    """Why IG does not allow the move: an unread login is a block, as is no login at all."""
    if not ig:
        return ["IG: UNKNOWN, no trading login to read"]
    out = []
    for login, res in ig.items():
        if isinstance(res, str):
            out.append(f"{login}: {res}")
        else:
            out += [f"{login}: {t} is at IG or on our book ({' + '.join(res[t])})" for t in FORMS if t in res]
    return out


def unchecked(ig: dict) -> list:
    """Logins with a bound profile that IG was not asked about. ig_checks takes its list from trading_logins(), which
    answers a failed user_profiles read with its built-in floor; this read is strict, so it raises instead."""
    import account_scope
    return sorted({login for login, ids in account_scope._load_bindings(strict=True).items() if ids} - set(ig))


def exactly(what: str, rows) -> None:
    """Raise unless `rows` (first column the ticker) are the three tickers once each."""
    got = sorted(r[0] for r in rows or [])
    if got != sorted(TICKERS):
        raise Refused(f"{what}: expected exactly {', '.join(TICKERS)}, got {len(got)} ({', '.join(got) or 'none'})")


def check_database(db) -> None:
    cached = db.run("select ticker, epic from epic_lookup where ticker = any(:ts)", ts=TICKERS)
    exactly("epic_lookup rows", cached)
    moved = db.run("select ticker from epic_lookup_removed where ticker = any(:ts)", ts=TICKERS)
    if moved is None or moved:
        raise Refused("epic_lookup_removed already holds: "
                      + (", ".join(sorted(r[0] for r in moved)) if moved else "UNKNOWN, the read returned no result"))
    epics = [e for _, e in cached]
    done = ", ".join(f"'{s}'" for s in TERMINAL)
    orders = db.run(f"select id, ticker, status from working_orders where (ticker = any(:ts) or epic = any(:es)) "
                    f"and coalesce(status, '') not in ({done})", ts=FORMS, es=epics)
    positions = db.run("select ticker, epic from positions where ticker = any(:ts) or epic = any(:es)",
                       ts=FORMS, es=epics)
    if orders is None or positions is None:
        raise Refused("working_orders or positions: UNKNOWN, a read returned no result")
    live = [f"working_orders id {i} {t} {s}" for i, t, s in orders] + [f"position {t} {e}" for t, e in positions]
    if live:
        raise Refused("live in the database: " + "; ".join(live))


def move(db) -> None:
    """Checks, insert and delete in one transaction. Raises with nothing moved, except when COMMIT itself fails."""
    db.run("begin")
    try:
        check_database(db)
        exactly("inserted into epic_lookup_removed", db.run(
            f"insert into epic_lookup_removed ({COLUMNS}, removed_at, reason) "
            f"select {COLUMNS}, now(), :why from epic_lookup where ticker = any(:ts) returning ticker",
            why=REASON, ts=TICKERS))
        exactly("deleted from epic_lookup", db.run(
            "delete from epic_lookup where ticker = any(:ts) returning ticker", ts=TICKERS))
    except Exception as e:
        try:
            db.run("rollback")
        except Exception as back:
            raise RuntimeError(f"{ri.cause(e)}; the ROLLBACK also failed ({ri.cause(back)}): SELECT both tables "
                               "before doing anything else") from e
        raise
    try:
        db.run("commit")
    except Exception as e:
        raise RuntimeError(f"COMMIT failed ({ri.cause(e)}): whether the rows moved is UNKNOWN, SELECT both tables "
                           "before doing anything else") from e


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="move the rows; without it nothing is written")
    apply = ap.parse_args(argv).apply
    step = "reading IG"
    try:
        ig = ri.ig_checks()
        blocks = ig_blocks(ig)
        if blocks:
            raise Refused("; ".join(blocks))
        from db_pool import get_db
        step = "connecting to the database"
        db = get_db()
        try:
            step = "reading the login bindings"
            missing = unchecked(ig)
            if missing:
                raise Refused(f"IG was not checked for {', '.join(missing)} (checked: {', '.join(sorted(ig))})")
            checked = f"IG checked for: {', '.join(sorted(ig))}"
            if not apply:
                step = "checking the database"
                check_database(db)
                print(f"DRY RUN CLEAR: {', '.join(TICKERS)} would move to epic_lookup_removed; "
                      f"nothing written. {checked}")
                return 0
            step = "moving the rows"
            move(db)
            print(f"MOVED: {', '.join(TICKERS)} to epic_lookup_removed (3 inserted, 3 deleted). {checked}")
        finally:
            db.close()
    except Refused as e:
        print(f"REFUSED, nothing moved: {e}")
        return 2
    except Exception as e:
        print(f"FAILED while {step}: {ri.cause(e)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
