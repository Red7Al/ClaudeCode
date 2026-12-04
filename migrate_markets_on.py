"""One-off: give every user a stored `markets_on` list equal to what they see today (P-21 step 1, owner 2026-12-02).

    python migrate_markets_on.py                          # dry run: prints the table, writes NOTHING
    HVF_LIVE=1 python migrate_markets_on.py --confirm <fingerprint>

Rule: markets_on = [m for m in config.MARKET_ORDER if m not in markets_off]. markets_off is never changed. A user who
already has `markets_on` is SKIPPED (so a second run changes nothing). Names in markets_off that are not in MARKET_ORDER
are printed and kept. Only the web_users document in web_json_store is read or written; no IG call, no other table.
The write refuses unless the fingerprint of a FRESH read equals --confirm (the store revision is part of it), saves once
through web_users._save (a revision-checked write), then reads back and compares. There is no automatic rollback.
Exit 0 = done or dry run, 1 = refused (cause printed), 2 = the read-back differs from what was written.
Manual, never scheduled (not in setup_cronjobs.JOBS).
"""
import argparse
import copy
import datetime
import hashlib
import json
import sys
import time

import config
from hvf_web import web_users

NOT_SHOWN = "markets_disabled: not shown (needs the strict read, built with the gate)"


class MigrationError(RuntimeError):
    """A migration that must not go ahead; the message names the real cause."""


def cause(e: Exception) -> str:
    return f"{type(e).__name__}: {e}"


def is_user(entry) -> bool:
    """The test web_users itself applies: a login has a pwd_hash; `__requests__` and `__app__` are not logins."""
    return isinstance(entry, dict) and "pwd_hash" in entry


# ---------------------------------------------------------------------------------------------------- the plan
def plan(users: dict, market_order: list) -> list:
    """One row per login: {user, action, off, unknown, on, before, after}. Pure; raises MigrationError naming a user."""
    rows = []
    for name in sorted(n for n, u in users.items() if is_user(u)):
        settings = users[name].get("settings")
        if settings is None:
            settings = {}
        if not isinstance(settings, dict):
            raise MigrationError(f"{name}: settings is a {type(settings).__name__}, not a dict; nothing planned")
        off = settings.get("markets_off")
        if off is None:
            off = []
        if not isinstance(off, list):
            raise MigrationError(f"{name}: markets_off is a {type(off).__name__}, not a list; nothing planned")
        before = [m for m in market_order if m not in off]
        unknown = [m for m in off if m not in market_order]
        if "markets_on" in settings:
            if settings["markets_on"] is not None and not isinstance(settings["markets_on"], list):
                raise MigrationError(f"{name}: markets_on is a {type(settings['markets_on']).__name__}, not a list; "
                                     "nothing planned")
            on, action = list(settings["markets_on"] or []), "SKIP"
        else:
            on, action = list(before), "MIGRATE"
            after = [m for m in market_order if m in on]
            if after != before or set(on) & set(off):
                raise MigrationError(f"{name}: effective markets before {before} != after {after}; nothing planned")
        rows.append({"user": name, "action": action, "off": list(off), "unknown": unknown, "on": on,
                     "before": before, "after": [m for m in market_order if m in on]})
    return rows


def fingerprint(revision: int, rows: list) -> str:
    """First 12 hex of sha256 over the revision and each user's planned markets_on, users sorted."""
    text = f"{revision}|" + "|".join(f"{r['user']}={','.join(r['on'])}" for r in sorted(rows, key=lambda r: r["user"]))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def render(rows: list, revision: int, read_utc: str, fp: str, total: int) -> str:
    out = [f"MARKETS_ON MIGRATION (dry run) | store web_users revision {revision} | read {read_utc} UTC",
           "user | action | markets_off | unknown names (kept) | markets_on | effective before == after"]
    for r in rows:
        same = "yes" if r["before"] == r["after"] else "NO"
        out.append(f"{r['user']} | {r['action']} | {', '.join(r['off']) or '-'} | {', '.join(r['unknown']) or '-'} | "
                   f"{len(r['on'])} of {total}: {', '.join(r['on']) or '-'} | {same}")
    mig = sum(1 for r in rows if r["action"] == "MIGRATE")
    out += [f"Totals: {len(rows)} users, {mig} MIGRATE, {len(rows) - mig} SKIP",
            NOT_SHOWN,
            f"fingerprint: {fp}",
            f"CONFIRM: HVF_LIVE=1 python migrate_markets_on.py --confirm {fp}" if mig else
            "NOTHING TO MIGRATE: every user already has markets_on; no --confirm line is offered."]
    return "\n".join(out)


# ---------------------------------------------------------------------------------------------------- the store
def read_state() -> tuple:
    """(users, revision, read_utc) from a fresh read of Supabase, or MigrationError naming why it is not trustworthy.
    Call with web_users._LOCK held for a read-then-write."""
    if not web_users._remote_state_enabled():
        raise MigrationError("remote user state is disabled (WEB_USERS_STORE=file or a non-default users file); "
                             "this migration only works on the Supabase document")
    import web_store
    try:                                                      # one read of the store itself; never web_users._load,
        available, users, revision = web_store.read_json_store_versioned("web_users")   # which falls back to the local copy
    except Exception as e:
        raise MigrationError(f"the Supabase read of web_users raised ({cause(e)}); the local copy is not used")
    if available is not True:
        raise MigrationError(f"the Supabase read of web_users failed (remote_available={available!r}); "
                             "the local copy is not used")
    if not isinstance(users, dict):
        raise MigrationError(f"the stored web_users payload is a {type(users).__name__}, not a user document "
                             f"(revision {revision!r}); web_users._load would fall back to the local copy, which is not used")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0:
        raise MigrationError(f"web_users has revision {revision!r}: no stored document to migrate")
    web_users._STATE_CACHE.update(at=time.monotonic(), source=(web_users._USERS_FILE, True),
                                  users=copy.deepcopy(users), remote_available=True, revision=revision)
    return users, revision, datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def diff(expected: dict, actual: dict) -> list:
    """['user.key' ...] where two user documents differ; a user or key missing on either side is named too."""
    out = []
    for name in sorted(set(expected) | set(actual)):
        if name not in actual or name not in expected:
            out.append(f"{name} (user {'missing after' if name not in actual else 'unexpected after'} the write)")
            continue
        e, a = expected[name], actual[name]
        if not (isinstance(e, dict) and isinstance(a, dict)):
            if json.dumps(e, sort_keys=True) != json.dumps(a, sort_keys=True):
                out.append(name)
            continue
        for key in sorted(set(e) | set(a)):
            if key == "settings" and isinstance(e.get(key), dict) and isinstance(a.get(key), dict):
                out += [f"{name}.settings.{k}" for k in sorted(set(e[key]) | set(a[key]))
                        if json.dumps(e[key].get(k), sort_keys=True) != json.dumps(a[key].get(k), sort_keys=True)]
            elif json.dumps(e.get(key), sort_keys=True) != json.dumps(a.get(key), sort_keys=True):
                out.append(f"{name}.{key}")
    return out


def readback(expected: dict) -> list:
    """Problems found by reading the store again after the write (empty list = identical to what was written).
    `expected` has markets_on on every MIGRATE user and every markets_off as it was, so one diff covers user count,
    markets_on present, markets_off byte-identical and every other key unchanged."""
    users, _revision, _ = read_state()
    return sorted(set(diff(expected, users)))


def migrate(rows: list, users: dict) -> dict:
    """The document to write: `users` with settings.markets_on added to the MIGRATE users only."""
    out = json.loads(json.dumps(users))
    for r in rows:
        if r["action"] == "MIGRATE":
            out[r["user"]].setdefault("settings", {})
            if out[r["user"]]["settings"] is None:
                out[r["user"]]["settings"] = {}
            out[r["user"]]["settings"]["markets_on"] = list(r["on"])
    return out


# ---------------------------------------------------------------------------------------------------- command line
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--confirm", help="the fingerprint printed by the dry run: the only run that writes")
    a = ap.parse_args(argv)
    if a.confirm is not None:
        import db_pool              # only the writing run needs it: importing db_pool reads app_secrets from the database
        db_pool.live_access("markets_on migration write")      # raises LiveAccessRefused naming why
    try:
        with web_users._LOCK:
            users, revision, read_utc = read_state()
            rows = plan(users, config.MARKET_ORDER)
            fp = fingerprint(revision, rows)
            if a.confirm is None:
                print(render(rows, revision, read_utc, fp, len(config.MARKET_ORDER)))
                return 0
            if a.confirm != fp:
                print(f"REFUSED: --confirm {a.confirm!r} is not the fingerprint {fp!r} of the store as read now "
                      f"(revision {revision}); it changed since the dry run or the wrong value was given. Nothing written.")
                return 1
            if not any(r["action"] == "MIGRATE" for r in rows):
                print(f"NOTHING TO MIGRATE: every user already has markets_on (revision {revision}). Nothing written.")
                return 0
            new_doc = migrate(rows, users)
            try:
                web_users._save(new_doc)
            except OSError as e:
                print(f"REFUSED: the save did not happen ({cause(e)}); the store is unchanged at revision {revision}")
                return 1
            try:
                problems = readback(new_doc)
            except MigrationError as e:
                print(f"READ-BACK FAILED after the write: {e}. The write may have landed; check the store by hand. "
                      "No rollback was attempted.")
                return 2
            if problems:
                print("READ-BACK DIFFERS from what was written at: " + ", ".join(problems)
                      + ". No rollback was attempted.")
                return 2
            migrated = [r["user"] for r in rows if r["action"] == "MIGRATE"]
            print(f"DONE: markets_on added for {len(migrated)} users ({', '.join(migrated)}); read-back identical; "
                  "markets_off untouched")
            return 0
    except MigrationError as e:
        print(f"REFUSED: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
