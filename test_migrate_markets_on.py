"""migrate_markets_on.py (P-21 step 1): every user gets a stored markets_on equal to what they see today.

FIXTURE PROVENANCE (CLAUDE.md rule 3, NOT yet met): the user documents below are SYNTHETIC and REDACTED. Their key
structure is shaped from reading hvf_web/web_users.py (salt, pwd_hash, email, secrets, admin, subscription, enabled,
created, locked, pwd_strength, settings.markets_off, `__requests__`, `__app__`), NOT copied from the live store: the
developer has no database access and the repository is public, so no real hash, salt, email or secret is here.
data-quality's dry run on the live store must confirm the shape before this migration is trusted.

Isolation: web_store.read/save_json_store_versioned are replaced by an in-memory versioned store, web_users._USERS_FILE
and _DATA_DIR point into tmp_path, and the real data/web_users.json must not change (checked by every test).
"""
import copy
import json
import os
import re

import pytest

import config
import db_pool
import migrate_markets_on as mm
import web_store
from hvf_web import web_users

_REAL_LIVE_ACCESS = getattr(db_pool, "live_access", None)    # bound at import, before conftest opens the gate for a test
REAL_USERS_FILE = web_users._DEFAULT_USERS_FILE
ALL = list(config.MARKET_ORDER)


def _login(**settings):
    u = {"salt": "REDACTED", "pwd_hash": "REDACTED", "pwd_strength": "Fair", "email": "user@example.invalid",
         "secrets": {}, "admin": False, "subscription": "guest", "enabled": True, "created": "2026-01-01 00:00",
         "locked": False}
    u["settings"] = settings
    return u


def _users():
    return {
        "Alex": _login(markets_off=["Commodities", "FX"], limits={"min_quality": 50}, hidden_tabs=["Results"]),
        "Casey": _login(markets_off=["Commodities", "Old Market"], pinned_preorders=["AAA"]),
        "Dana": _login(limits={}),                                          # settings without markets_off
        "Rich": _login(markets_off=["FX"], markets_on=["FTSE 100", "DAX"]),   # already migrated
        "Sam": {k: v for k, v in _login().items() if k != "settings"},       # no settings key at all
        "__requests__": [{"name": "Eve", "email": "eve@example.invalid", "note": ""}],   # a list, not a login
        "__app__": {"secrets": {}},                                         # a dict with no pwd_hash, not a login
    }


class Store:
    """web_json_store's web_users document in memory: revision-checked writes, a switch for an outage."""

    def __init__(self, payload, rev=7):
        self.payload, self.rev, self.up, self.saves, self.after_save, self.reject = payload, rev, True, 0, None, False

    def read(self, key):
        assert key == "web_users"
        return (True, copy.deepcopy(self.payload), self.rev) if self.up else (False, None, None)

    def save(self, key, payload, expected_revision=None):
        assert key == "web_users"
        if self.reject or expected_revision != self.rev:
            return None
        self.payload, self.rev, self.saves = copy.deepcopy(payload), self.rev + 1, self.saves + 1
        if self.after_save:
            self.after_save(self.payload)
        return self.rev


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    real_before = (os.path.exists(REAL_USERS_FILE), os.path.getmtime(REAL_USERS_FILE) if os.path.exists(REAL_USERS_FILE) else None)
    st = Store(_users())
    monkeypatch.setattr(web_store, "read_json_store_versioned", st.read)
    monkeypatch.setattr(web_store, "save_json_store_versioned", st.save)
    monkeypatch.setattr(web_users, "_USERS_FILE", str(tmp_path / "web_users.json"))
    monkeypatch.setattr(web_users, "_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(web_users, "_remote_state_enabled", lambda: True)
    monkeypatch.delenv("HVF_LIVE", raising=False)
    web_users._STATE_CACHE.update(at=0.0, source=None, users=None, remote_available=None, revision=None)
    yield st
    web_users._STATE_CACHE.update(at=0.0, source=None, users=None, remote_available=None, revision=None)
    assert real_before == (os.path.exists(REAL_USERS_FILE),
                           os.path.getmtime(REAL_USERS_FILE) if os.path.exists(REAL_USERS_FILE) else None), \
        "the real data/web_users.json was touched"


def _dry(capsys):
    assert mm.main([]) == 0
    return capsys.readouterr().out


def _fp(out):
    return re.search(r"^fingerprint: (\w{12})$", out, re.M).group(1)


# 1 ------------------------------------------------------------------------------------------------------------
def test_a_commodities_off_user_keeps_exactly_what_they_see(store, capsys):
    out = _dry(capsys)
    alex = next(r for r in mm.plan(store.payload, ALL) if r["user"] == "Alex")
    assert alex["action"] == "MIGRATE" and len(alex["on"]) == 17
    assert "Commodities" not in alex["on"] and "FX" not in alex["on"] and alex["before"] == alex["after"]
    assert "Alex | MIGRATE | Commodities, FX | - | 17 of 19:" in out
    assert mm.main(["--confirm", _fp(out)]) == 0
    saved = store.payload["Alex"]["settings"]
    assert saved["markets_on"] == [m for m in ALL if m not in ("Commodities", "FX")]
    assert saved["markets_off"] == ["Commodities", "FX"] and saved["limits"] == {"min_quality": 50}


# 2 ------------------------------------------------------------------------------------------------------------
def test_a_user_with_no_settings_gets_all_markets(store, capsys):
    assert mm.main(["--confirm", _fp(_dry(capsys))]) == 0
    assert store.payload["Sam"]["settings"] == {"markets_on": ALL}
    assert store.payload["Dana"]["settings"]["markets_on"] == ALL and store.payload["Dana"]["settings"]["limits"] == {}


# 3 ------------------------------------------------------------------------------------------------------------
def test_an_already_migrated_user_is_skipped_and_a_second_confirm_saves_nothing(store, capsys):
    first = _fp(_dry(capsys))
    assert mm.main(["--confirm", first]) == 0 and store.saves == 1
    assert store.payload["Rich"]["settings"]["markets_on"] == ["FTSE 100", "DAX"]        # SKIP: left as it was
    again = _dry(capsys)
    assert "Rich | SKIP |" in again and "MIGRATE |" not in again.replace("0 MIGRATE", "") and "NOTHING TO MIGRATE" in again
    assert mm.main(["--confirm", _fp(again)]) == 0 and store.saves == 1                  # nothing to migrate: no save
    assert mm.main(["--confirm", first]) == 1 and store.saves == 1                       # the old fingerprint is stale


# 4 ------------------------------------------------------------------------------------------------------------
def test_an_old_market_name_is_reported_and_kept(store, capsys):
    out = _dry(capsys)
    assert "Casey | MIGRATE | Commodities, Old Market | Old Market | 18 of 19:" in out
    assert mm.main(["--confirm", _fp(out)]) == 0
    casey = store.payload["Casey"]["settings"]
    assert casey["markets_off"] == ["Commodities", "Old Market"] and "Old Market" not in casey["markets_on"]


# 5 ------------------------------------------------------------------------------------------------------------
def test_requests_and_the_app_record_are_not_users(store, capsys):
    assert [r["user"] for r in mm.plan(store.payload, ALL)] == ["Alex", "Casey", "Dana", "Rich", "Sam"]
    before = copy.deepcopy(store.payload)
    assert mm.main(["--confirm", _fp(_dry(capsys))]) == 0
    assert store.payload["__requests__"] == before["__requests__"] and store.payload["__app__"] == before["__app__"]


# 6 ------------------------------------------------------------------------------------------------------------
def test_a_failed_remote_read_refuses_and_does_not_save(store, capsys):
    store.up = False
    assert mm.main([]) == 1
    assert "REFUSED: the Supabase read of web_users failed (remote_available=False)" in capsys.readouterr().out
    assert mm.main(["--confirm", "000000000000"]) == 1 and store.saves == 0


# 7 ------------------------------------------------------------------------------------------------------------
def test_revision_zero_refuses(store, capsys):
    store.rev = 0
    assert mm.main([]) == 1
    assert "revision 0: no stored document" in capsys.readouterr().out
    assert mm.main(["--confirm", "000000000000"]) == 1 and store.saves == 0


# 8 ------------------------------------------------------------------------------------------------------------
def test_a_disabled_remote_store_refuses(store, monkeypatch, capsys):
    monkeypatch.setattr(web_users, "_remote_state_enabled", lambda: False)
    assert mm.main([]) == 1
    assert "remote user state is disabled" in capsys.readouterr().out
    assert mm.main(["--confirm", "000000000000"]) == 1 and store.saves == 0


# 9 ------------------------------------------------------------------------------------------------------------
def test_a_store_that_moved_since_the_dry_run_is_not_written(store, capsys):
    fp = _fp(_dry(capsys))
    store.rev += 1                                   # another writer saved in between
    assert mm.main(["--confirm", fp]) == 1
    assert "is not the fingerprint" in capsys.readouterr().out
    assert store.saves == 0 and "markets_on" not in store.payload["Alex"]["settings"]


# 10 -----------------------------------------------------------------------------------------------------------
def test_a_save_rejected_as_concurrent_exits_1_and_says_so(store, capsys):
    fp = _fp(_dry(capsys))
    store.reject = True
    assert mm.main(["--confirm", fp]) == 1
    out = capsys.readouterr().out
    assert "REFUSED: the save did not happen (OSError: Supabase user state changed concurrently" in out
    assert store.saves == 0 and "markets_on" not in store.payload["Alex"]["settings"]


# 11 -----------------------------------------------------------------------------------------------------------
def _drop_off(doc):
    del doc["Alex"]["settings"]["markets_off"]


def _edit_off(doc):
    doc["Alex"]["settings"]["markets_off"] = ["FX"]


def _edit_other(doc):
    doc["Casey"]["admin"] = True


def _lose_user(doc):
    del doc["Sam"]


@pytest.mark.parametrize("mutant,named", [(_drop_off, "Alex.settings.markets_off"), (_edit_off, "Alex.settings.markets_off"),
                                          (_edit_other, "Casey.admin"), (_lose_user, "Sam")])
def test_the_read_back_catches_a_write_that_changed_anything_else(store, capsys, mutant, named):
    fp = _fp(_dry(capsys))
    store.after_save = mutant
    assert mm.main(["--confirm", fp]) == 2
    out = capsys.readouterr().out
    assert "READ-BACK DIFFERS" in out and named in out and "No rollback was attempted" in out


# 12 -----------------------------------------------------------------------------------------------------------
def test_confirm_without_live_access_is_refused_before_any_read(store, monkeypatch, capsys):
    monkeypatch.setattr(db_pool, "live_access", _REAL_LIVE_ACCESS, raising=False)
    for name in ("GITHUB_ACTIONS", "HVF_WEB_TIER", "HVF_LIVE"):
        monkeypatch.delenv(name, raising=False)
    fp = _fp(_dry(capsys))
    reads = []
    monkeypatch.setattr(web_store, "read_json_store_versioned", lambda k: reads.append(k) or store.read(k))
    with pytest.raises(db_pool.LiveAccessRefused, match="markets_on migration write refused"):
        mm.main(["--confirm", fp])
    assert reads == [] and store.saves == 0


# 13 -----------------------------------------------------------------------------------------------------------
GOLDEN = """MARKETS_ON MIGRATION (dry run) | store web_users revision 7 | read 2026-12-02 10:00:00 UTC
user | action | markets_off | unknown names (kept) | markets_on | effective before == after
Alex | MIGRATE | Commodities, FX | - | 17 of 19: FTSE 100, FTSE 250, NASDAQ 100, S&P 500, S&P MidCap 400, DAX, Euronext, SSE (Shanghai), Hong Kong, Nikkei 225, ASX, NSE (India), BSE (India), SZSE (Shenzhen), Indices, Crypto, Government Bonds | yes
Casey | MIGRATE | Commodities, Old Market | Old Market | 18 of 19: FTSE 100, FTSE 250, NASDAQ 100, S&P 500, S&P MidCap 400, DAX, Euronext, SSE (Shanghai), Hong Kong, Nikkei 225, ASX, NSE (India), BSE (India), SZSE (Shenzhen), Indices, FX, Crypto, Government Bonds | yes
Dana | MIGRATE | - | - | 19 of 19: FTSE 100, FTSE 250, NASDAQ 100, S&P 500, S&P MidCap 400, DAX, Euronext, SSE (Shanghai), Hong Kong, Nikkei 225, ASX, NSE (India), BSE (India), SZSE (Shenzhen), Commodities, Indices, FX, Crypto, Government Bonds | yes
Rich | SKIP | FX | - | 2 of 19: FTSE 100, DAX | NO
Sam | MIGRATE | - | - | 19 of 19: FTSE 100, FTSE 250, NASDAQ 100, S&P 500, S&P MidCap 400, DAX, Euronext, SSE (Shanghai), Hong Kong, Nikkei 225, ASX, NSE (India), BSE (India), SZSE (Shenzhen), Commodities, Indices, FX, Crypto, Government Bonds | yes
Totals: 5 users, 4 MIGRATE, 1 SKIP
markets_disabled: not shown (needs the strict read, built with the gate)
fingerprint: @FP@
CONFIRM: HVF_LIVE=1 python migrate_markets_on.py --confirm @FP@"""


def test_the_printed_table_equals_the_golden_string(store, capsys):
    out = _dry(capsys).strip()
    out = re.sub(r"read \d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC", "read 2026-12-02 10:00:00 UTC", out)
    assert out == GOLDEN.replace("@FP@", _fp(out))


def test_the_fingerprint_depends_on_the_revision_and_on_each_users_list(store):
    rows = mm.plan(store.payload, ALL)
    base = mm.fingerprint(7, rows)
    assert mm.fingerprint(8, rows) != base
    changed = copy.deepcopy(rows)
    changed[0]["on"] = changed[0]["on"][:-1]
    assert mm.fingerprint(7, changed) != base and mm.fingerprint(7, rows[::-1]) == base


@pytest.mark.parametrize("bad,words", [({"markets_off": "FX"}, "markets_off is a str"), ("x", "settings is a str"),
                                       ({"markets_on": "FX"}, "markets_on is a str")])
def test_a_malformed_user_refuses_naming_the_user(store, bad, words):
    store.payload["Alex"]["settings"] = bad
    with pytest.raises(mm.MigrationError, match=f"Alex: .*{words}"):
        mm.plan(store.payload, ALL)


def test_the_read_ignores_a_fresh_cache_and_the_save_runs_under_the_lock(store, monkeypatch, capsys):
    web_users._load()                                               # warms the 15 s cache with the original document
    store.payload["Sam"]["settings"] = {"markets_off": ["FX"]}      # the store changes behind the warm cache
    out = _dry(capsys)
    assert "Sam | MIGRATE | FX | - | 18 of 19:" in out
    held, real_save = [], web_users._save
    monkeypatch.setattr(web_users, "_save", lambda users: held.append(web_users._LOCK.locked()) or real_save(users))
    assert mm.main(["--confirm", _fp(out)]) == 0 and held == [True]


# ---- test-specialist additions 2026-12-04: each kills a mutant that survived the tests above
# (mutants/markets_on_migration.py; run with mutation_check.py).
def test_a_null_settings_user_is_migrated_and_a_null_markets_on_user_is_left_alone(store, capsys):
    # kills migrate_settings_null_crash, skip_null_not_emptied, migrate_all_rows
    store.payload["Sam"]["settings"] = None
    store.payload["Rich"]["settings"]["markets_on"] = None
    out = _dry(capsys)
    assert "Sam | MIGRATE | - | - | 19 of 19:" in out and "Rich | SKIP | FX | - | 0 of 19: - | NO" in out
    assert mm.main(["--confirm", _fp(out)]) == 0
    assert store.payload["Sam"]["settings"] == {"markets_on": ALL}
    assert store.payload["Rich"]["settings"] == {"markets_off": ["FX"], "markets_on": None}     # SKIP: untouched


def _add_user(doc):
    doc["Zed"] = {"salt": "REDACTED", "pwd_hash": "REDACTED"}


def _edit_requests(doc):
    doc["__requests__"].append({"name": "Mallory", "email": "m@example.invalid", "note": ""})


@pytest.mark.parametrize("mutant,named", [(_add_user, "Zed (user unexpected after the write)"),
                                          (_edit_requests, "__requests__")])
def test_the_read_back_names_an_added_user_and_a_changed_non_login_record(store, capsys, mutant, named):
    # kills diff_added_user_crashes, diff_non_dict_ignored
    fp = _fp(_dry(capsys))
    store.after_save = mutant
    assert mm.main(["--confirm", fp]) == 2
    out = capsys.readouterr().out
    assert "READ-BACK DIFFERS" in out and named in out


def test_a_read_back_that_cannot_read_the_store_exits_2_and_says_the_write_may_have_landed(store, capsys):
    # kills readback_fail_exit_0: the save succeeds, then the database goes away before the read-back
    fp = _fp(_dry(capsys))

    def outage(doc):
        store.up = False
    store.after_save = outage
    assert mm.main(["--confirm", fp]) == 2
    out = capsys.readouterr().out
    assert "READ-BACK FAILED after the write" in out and "remote_available=False" in out
    assert store.saves == 1 and "No rollback was attempted" in out


def test_a_user_with_the_measured_key_set_gets_only_markets_on_added(store, capsys):
    # Key sets READ 2026-12-04 from the local compatibility copy data/web_users.json (mtime 2026-09-06, 5 logins; live
    # Supabase has 8 per the operator 2026-12-02, so the live shape is still owed by data-quality). Values synthetic.
    real = {"salt": "REDACTED", "pwd_hash": "REDACTED", "pwd_strength": "Fair", "email": "u@example.invalid",
            "secrets": {}, "admin": True, "subscription": "gold", "enabled": True, "fee_discounts": {},
            "log": [{"t": "2026-09-01 10:00", "msg": "Saved my hidden markets (Markets)"}],
            "settings": {"limits": {"min_quality": 50}, "filters": {}, "leverage": {"fx": 30.0}, "shown_tabs": [],
                         "hidden_tabs": ["results"], "markets_off": ["DAX", "Euronext", "FX"],
                         "trade_filters": {"directions": [], "locations": []}, "pinned_overrides": {},
                         "pinned_preorders": ["AAA.L"]}}
    no_settings = {"salt": "REDACTED", "pwd_hash": "REDACTED", "pwd_strength": "Weak", "email": "v@example.invalid",
                   "secrets": {}, "admin": False, "subscription": "guest", "enabled": True, "fee_discounts": {},
                   "reset": {}, "support": False}
    store.payload.update(Kim=copy.deepcopy(real), Lee=copy.deepcopy(no_settings))
    assert mm.main(["--confirm", _fp(_dry(capsys))]) == 0
    kim = store.payload["Kim"]
    assert kim["settings"].pop("markets_on") == [m for m in ALL if m not in ("DAX", "Euronext", "FX")]
    assert kim == real                                                         # nothing else changed, log included
    assert store.payload["Lee"] == dict(no_settings, settings={"markets_on": ALL})


@pytest.mark.parametrize("payload", [[], None])
def test_a_stored_payload_that_is_not_a_user_document_refuses_and_never_writes_the_local_copy(store, capsys, payload):
    stale = _users()
    del stale["Casey"]                                            # the local compatibility copy is older than the store
    with open(web_users._USERS_FILE, "w", encoding="utf-8") as fh:
        json.dump(stale, fh)
    store.payload = payload                                       # row exists at revision 7, payload is not a dict
    rc = mm.main([])
    out = capsys.readouterr().out
    fp = re.search(r"^fingerprint: (\w{12})$", out, re.M)
    if fp:
        mm.main(["--confirm", fp.group(1)])
    assert rc == 1 and "REFUSED" in out and store.saves == 0


def test_a_read_that_raises_refuses_naming_the_cause_and_writes_nothing(store, monkeypatch, capsys):
    def boom(key):
        raise ConnectionError("pool exhausted")
    monkeypatch.setattr(web_store, "read_json_store_versioned", boom)
    assert mm.main([]) == 1
    assert "raised (ConnectionError: pool exhausted)" in capsys.readouterr().out
    assert store.saves == 0


@pytest.mark.parametrize("rev", [None, True, "7"])
def test_a_revision_that_is_not_a_positive_integer_refuses(store, capsys, rev):
    store.rev = rev
    assert mm.main([]) == 1
    assert f"web_users has revision {rev!r}: no stored document" in capsys.readouterr().out
