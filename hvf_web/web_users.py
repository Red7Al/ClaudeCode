# ======================================================================================================================
# File:         hvf_web/web_users.py
# Author:       Alex Hind
# Created:      2026-06-30
#
# Description:
# ----------------------------------------------------------------------------------------------------------------------
# Secure user store for the Squeeze web app (user 2026-06-30: "user specific settings are private as we will add IG
# credentials - they must be securely stored").
#
#   - User state is Supabase-primary (`web_json_store:web_users`) with data/web_users.json retained as a
#     compatibility/cold-backup copy. No credentials in source or git.
#   - Passwords are NEVER stored: PBKDF2-HMAC-SHA256 (200k iterations, per-user random salt) hashes only.
#   - Future per-user secrets (IG API key/username/password) go through set_secret/get_secret, encrypted with a
#     Fernet key at data/.web_users.key (auto-created 0-byte-safe, gitignored). Lose the key = secrets unrecoverable.
#   - Password reset requires the email REGISTERED to the account (reset_password checks it, case-insensitive).
#   - Login tokens = sha256(name : pwd_hash : salt), so a password change invalidates old tokens automatically.
#
# A fresh store seeds the two named accounts LOCKED (no password anywhere in git); each owner sets
# their password through the email-gated reset. To add a user later (run locally, never commit creds):
#   python -c "from hvf_web.web_users import add_user; add_user('Name','pwd','email@x.com')"
#
# Version History:
# ----------------------------------------------------------------------------------------------------------------------
# 1.4.0   2026-07-06  Alex Hind   (user 2026-07-06) pwd_strength recorded at set-time (Weak/Fair/Strong) and shown in
#                                 User Management; seeded-but-never-set accounts show 'Locked'. Never derived from the hash.
# 1.3.0   2026-07-03  Alex Hind   (user 2026-07-03) get_settings/set_settings — per-user plain preferences (filter
#                                 defaults for the Config tab); secrets remain in the encrypted store.
# 1.2.0   2026-06-30  Alex Hind   (user 2026-06-30) Per-user operational log (log_event/get_log, capped 100, shown in
#                                 the web app's Activity tab); password-change email to the registered address with a
#                                 not-you warning (trade_email.send_simple_email); name_for_token for per-user APIs.
# 1.1.0   2026-06-30  Alex Hind   (user 2026-06-30 "Passwords must NOT be in GIT") Seed carries names+emails only;
#                                 fresh accounts start LOCKED and are activated via the email-gated reset flow.
# 1.0.0   2026-06-30  Alex Hind   Initial build — PBKDF2 password store, Fernet secret store, email-gated reset.
# ======================================================================================================================

import base64
import copy
import datetime as _dt
import hashlib
import json
import logging
import os
import re
import secrets as _secrets
import threading
import time

log = logging.getLogger("web_users")

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
_DEFAULT_USERS_FILE = os.path.join(_DATA_DIR, "web_users.json")
_USERS_FILE = _DEFAULT_USERS_FILE
_FERNET_KEY_FILE = os.path.join(_DATA_DIR, ".web_users.key")
_PBKDF2_ITERS = 200_000
_LOCK = threading.Lock()
_STATE_CACHE = {"at": 0.0, "source": None, "users": None, "remote_available": None, "revision": None}
_STATE_TTL = 15.0       # share changes across IONOS workers without a database read on every auth check

# First-run seed — NAMES + EMAILS ONLY. Passwords are NEVER in source/git (user 2026-06-30): a fresh
# store seeds each account LOCKED (random unusable password); the owner sets a real password via the
# email-gated "Forgot password?" flow. An existing data/web_users.json is left untouched.
# Rich's address is private and this repository is public, so it comes from the environment (2026-12-22). Unset
# means a fresh store seeds Rich with no email, so no password reset can reach that account: set it before first run.
_SEED = [
    ("Alex", "eahind@yahoo.co.uk"),
    ("Rich", os.environ.get("WEB_USERS_SEED_RICH_EMAIL", "")),
]

# Access model (user 2026-07-03): two independent axes, plus a narrow third flag added 2026-08-07.
#   admin (bool)   — full access: user maintenance, admin tabs, shared config, data refresh.
#   support (bool) — read-only operational visibility ONLY: System Logs, Batch Activity, Scheduled Jobs.
#                    Does not grant User Management, Configuration (Admin), or any write/admin action —
#                    those all still gate on `admin` alone. Independent of `admin` (an admin does not need
#                    `support` set; it is for a lesser role that can monitor without full access).
#   subscription   — gold: read/write incl. pre-orders + monitor exec · silver: read/write incl.
#                    pre-orders · guest: read-only (incl. configuration), no pre-orders.
SUBSCRIPTIONS = ["gold", "silver", "guest"]
_SEED_ADMINS = {"Alex", "Rich"}


def _default_admin(name: str) -> bool:
    return name in _SEED_ADMINS


def _default_subscription(name: str) -> str:
    return "gold" if name in _SEED_ADMINS else "guest"   # new accounts default to guest, no admin


def _hash_pwd(pwd: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pwd.encode(), bytes.fromhex(salt), _PBKDF2_ITERS).hex()


def _pwd_strength(pwd: str) -> str:
    """Rate a plaintext password's complexity at set-time (user 2026-07-06). We can NEVER derive this
    from the stored PBKDF2 hash, so it is computed here (the only place the plaintext exists) and saved
    alongside the hash. Buckets: Weak / Fair / Strong, by length + character-class variety."""
    import re
    pwd = pwd or ""
    classes = sum(bool(re.search(p, pwd)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    n = len(pwd)
    if n >= 12 and classes >= 3:
        return "Strong"
    if n >= 8 and classes >= 2:
        return "Fair"
    return "Weak"


def _remote_state_enabled() -> bool:
    """Tests/temp stores and the explicit file escape hatch retain the original file-only behaviour."""
    return (_USERS_FILE == _DEFAULT_USERS_FILE
            and os.environ.get("WEB_USERS_STORE", "supabase").strip().lower() != "file")


def _load_local() -> dict:
    try:
        with open(_USERS_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _load() -> dict:
    source = (_USERS_FILE, _remote_state_enabled())
    now = time.monotonic()
    if (_STATE_CACHE["users"] is not None and _STATE_CACHE["source"] == source
            and now - _STATE_CACHE["at"] < _STATE_TTL):
        return copy.deepcopy(_STATE_CACHE["users"])
    users = None
    remote_available = None
    revision = None
    if source[1]:
        try:
            import web_store
            remote_available, remote, revision = web_store.read_json_store_versioned("web_users")
            if isinstance(remote, dict):
                users = remote
        except Exception as e:
            remote_available = False
            log.warning(f"Supabase user-state read failed; using local compatibility copy: {e}")
    if users is None:
        users = _load_local()
    _STATE_CACHE.update(at=now, source=source, users=copy.deepcopy(users),
                        remote_available=remote_available, revision=revision)
    return users


def _save(users: dict):
    """Dual-write Supabase primary + atomic local compatibility copy; succeed if either durable write does."""
    remote_ok = False
    next_revision = None
    if _remote_state_enabled():
        # Never overwrite Supabase from a possibly stale local fallback after a database read outage.
        # Reads may fail open; state mutations fail closed until the authoritative store is reachable.
        if _STATE_CACHE.get("remote_available") is False:
            raise OSError("Supabase user state is unavailable; refusing a potentially stale overwrite")
        try:
            import web_store
            next_revision = web_store.save_json_store_versioned(
                "web_users", users, expected_revision=_STATE_CACHE.get("revision"))
            remote_ok = next_revision is not None
        except Exception as e:
            log.warning(f"Supabase user-state write failed: {e}")
        if not remote_ok:
            raise OSError("Supabase user state changed concurrently or could not be saved")
    local_ok = False
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        tmp = _USERS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(users, fh, indent=2)
        os.replace(tmp, _USERS_FILE)
        local_ok = True
    except OSError as e:
        log.warning(f"local user-state compatibility write failed: {e}")
    if not (remote_ok or local_ok):
        raise OSError("user state could not be saved to Supabase or the local compatibility file")
    _STATE_CACHE.update(at=time.monotonic(), source=(_USERS_FILE, _remote_state_enabled()),
                        users=copy.deepcopy(users), remote_available=(True if _remote_state_enabled() else None),
                        revision=next_revision)


def _ensure_seeded() -> dict:
    with _LOCK:
        users = _load()
        changed = False
        for name, email in _SEED:
            if name not in users:
                salt = _secrets.token_hex(16)
                users[name] = {"salt": salt, "pwd_hash": _hash_pwd(_secrets.token_hex(24), salt),
                               "email": email, "secrets": {}, "admin": _default_admin(name),
                               "subscription": _default_subscription(name), "enabled": True,
                               "created": _now_stamp(),
                               "locked": True}   # no real password yet -> shows "Locked" until reset
                changed = True
                log.info(f"web_users: '{name}' seeded LOCKED - set a password via the reset (email) flow")
        # Backfill admin/subscription/enabled; migrate the old single 'role' field if present.
        for n, u in users.items():
            if isinstance(u, dict) and "pwd_hash" in u:
                old = u.pop("role", None)     # legacy: role held admin OR a subscription level
                if "admin" not in u:
                    u["admin"] = (old == "admin") or _default_admin(n); changed = True
                if "subscription" not in u:
                    u["subscription"] = old if old in SUBSCRIPTIONS else _default_subscription(n); changed = True
                if "enabled" not in u:
                    u["enabled"] = True; changed = True
                if old is not None:
                    changed = True
        if changed:
            # This runs on READ paths (token checks, login, every scheduled job that asks who owns what).
            # When the Supabase read has just failed, _save correctly refuses to overwrite the authoritative
            # store from a possibly stale copy -- but that refusal must not turn a read into a failure.
            # Measured 2026-10-08: Closing Window run 37752518494 died on exactly this after a read timeout,
            # because a GitHub runner has no local user file and so "seeded" Alex and Rich in memory.
            # Serve the in-memory view; the seed is written on the next read that reaches Supabase.
            if _remote_state_enabled() and _STATE_CACHE.get("remote_available") is False:
                log.warning("web_users: Supabase unreachable -- serving users without persisting the seed")
                return users
            _save(users)
            log.info(f"web_users seeded ({_USERS_FILE})")
        return users


def verify(name: str, pwd: str) -> bool:
    u = _ensure_seeded().get(name)
    if not u or not u.get("enabled", True):     # disabled accounts cannot log in (user 2026-07-03)
        return False
    return _secrets.compare_digest(u["pwd_hash"], _hash_pwd(pwd or "", u["salt"]))


# ── Admin flag, subscription & account status (user 2026-07-03) ───────────────────────────────────────
def is_admin(name: str) -> bool:
    u = _ensure_seeded().get(name)
    return bool((u or {}).get("admin", _default_admin(name)))


def is_support(name: str) -> bool:
    """Read-only operational tier (2026-08-07): System Logs / Batch Activity / Scheduled Jobs only.
    Independent of `admin` — an admin does not need this set, and it grants nothing admin-only."""
    u = _ensure_seeded().get(name)
    return bool((u or {}).get("support", False))


def get_subscription(name: str) -> str:
    u = _ensure_seeded().get(name)
    return (u or {}).get("subscription", _default_subscription(name))


def _now_stamp() -> str:
    """When an account was created, stamped by EVERY path that makes one (user 2026-09-06, P-43: "sort
    the users by creation data or user id (not name) if you have it").

    Neither existed when that was asked. The store is keyed by LOGIN, so there is no user id, and not one
    of the five accounts carried a created date -- two had no log at all, and the earliest log entry on
    the others was a login rather than a creation, so no honest date could be derived for them. They
    order by `seq` instead (position in the store, which is insertion order and survives the JSON
    round-trip) and show no date rather than a guessed one.

    There are FOUR creation paths -- seeding, request approval, direct admin create, and add_user -- and
    stamping only one would leave accounts silently undated depending on how they were made.
    """
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def list_users() -> list:
    """[{name, seq, created, email, admin, support, subscription, enabled}] for the user-maintenance area
    (admin only). `seq` is store insertion order; `created` is empty for accounts made before it was
    stamped (2026-09-06)."""
    # `seq` is the account's position in the store. Python dicts preserve insertion order and the JSON
    # round-trip keeps it, so this IS the order accounts were added -- the only creation ordering that
    # exists for accounts predating the "created" stamp. It is a sort key, not an identifier.
    return [{"name": n, "seq": i, "created": u.get("created", ""),
             "email": u.get("email", ""), "admin": bool(u.get("admin", _default_admin(n))),
             "support": bool(u.get("support", False)),
             "subscription": u.get("subscription", _default_subscription(n)),
             "enabled": bool(u.get("enabled", True)),
             "pwd_strength": (u.get("pwd_strength") or ("Locked" if u.get("locked") else "unknown")),
             "fee_discount": get_fee_discount(n)}   # current + history (P-20/P-40, user 2026-08-02)
            for i, (n, u) in enumerate(_ensure_seeded().items())
            if isinstance(u, dict) and "pwd_hash" in u]


def email_for(name: str) -> str:
    """The registered email for a login (empty if unknown). Used to route trade-open emails to the
    account holder (user 2026-08-01, P-12)."""
    u = _ensure_seeded().get(name)
    return (u or {}).get("email", "") if isinstance(u, dict) else ""


def _set_field(name: str, field: str, value) -> bool:
    with _LOCK:
        users = _load()
        u = users.get(name)
        if not u or "pwd_hash" not in u:
            return False
        u[field] = value
        _save(users)
    return True


def set_admin(name: str, admin: bool) -> bool:
    return _set_field(name, "admin", bool(admin))


def set_support(name: str, support: bool) -> bool:
    return _set_field(name, "support", bool(support))


def set_subscription(name: str, sub: str) -> bool:
    return sub in SUBSCRIPTIONS and _set_field(name, "subscription", sub)


# ── Per-user fee discounts (user 2026-08-02, P-20 / P-40) ──────────────────────────────────────────────
# Admins can grant a user a management-fee and/or performance-fee discount (both default 0), each with an
# optional start/end date (default none = open-ended). Every change snapshots the previous discount into an
# append-only history so the full record is retained and admin-visible (P-40).
def _now_iso() -> str:
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def get_fee_discount(name: str) -> dict:
    """The user's CURRENT fee-discount record + history. Zeros/None when unset."""
    u = _ensure_seeded().get(name)
    fd = (u.get("fee_discounts") or {}) if isinstance(u, dict) else {}
    return {"mgmt_pct": float(fd.get("mgmt_pct") or 0), "perf_pct": float(fd.get("perf_pct") or 0),
            "start": fd.get("start"), "end": fd.get("end"),
            "set_by": fd.get("set_by"), "set_at": fd.get("set_at"),
            "history": list(fd.get("history") or [])}


def active_fee_discount(name: str, on: str = None) -> dict:
    """The discount IN EFFECT on date `on` (default today), honouring the start/end window. Outside the
    window (or when unset) the effective discount is zero. `active` is True only when a non-zero discount
    applies today."""
    import datetime as _dt
    fd = get_fee_discount(name)
    d = on or _dt.date.today().isoformat()
    in_window = True
    if fd["start"] and d < fd["start"]:
        in_window = False
    if fd["end"] and d > fd["end"]:
        in_window = False
    mgmt = fd["mgmt_pct"] if in_window else 0.0
    perf = fd["perf_pct"] if in_window else 0.0
    return {"mgmt_pct": mgmt, "perf_pct": perf, "start": fd["start"], "end": fd["end"],
            "in_window": in_window, "active": bool(in_window and (mgmt > 0 or perf > 0))}


def set_fee_discount(name: str, mgmt_pct, perf_pct, start=None, end=None, by: str = "") -> bool:
    """Set the user's current fee discount, snapshotting the previous one into history (P-40). Percentages
    are clamped to 0–100; blank dates become None (open-ended). Returns False for an unknown login."""
    def _clamp(v):
        try:
            return max(0.0, min(100.0, float(v or 0)))
        except (TypeError, ValueError):
            return 0.0
    start = (start or None) or None
    end = (end or None) or None
    with _LOCK:
        users = _load()
        u = users.get(name)
        if not u or "pwd_hash" not in u:
            return False
        fd = dict(u.get("fee_discounts") or {})
        hist = list(fd.get("history") or [])
        # Retire the previous CURRENT discount into history if it carried any values.
        if fd.get("mgmt_pct") or fd.get("perf_pct") or fd.get("start") or fd.get("end"):
            hist.append({"mgmt_pct": float(fd.get("mgmt_pct") or 0), "perf_pct": float(fd.get("perf_pct") or 0),
                         "start": fd.get("start"), "end": fd.get("end"),
                         "set_by": fd.get("set_by"), "set_at": fd.get("set_at"),
                         "retired_by": by, "retired_at": _now_iso()})
        u["fee_discounts"] = {"mgmt_pct": _clamp(mgmt_pct), "perf_pct": _clamp(perf_pct),
                              "start": start, "end": end, "set_by": by, "set_at": _now_iso(),
                              "history": hist}
        _save(users)
    return True


def set_enabled(name: str, enabled: bool) -> bool:
    return _set_field(name, "enabled", bool(enabled))


def token_for(name: str) -> str:
    """Session token — derived from the pwd hash, so changing the password rotates it."""
    u = _ensure_seeded().get(name)
    if not u or "pwd_hash" not in u:          # e.g. the "__app__" secrets record — not a login
        return ""
    return hashlib.sha256(f"{name}:{u['pwd_hash']}:{u['salt']}".encode()).hexdigest()


def _login_names(users: dict = None) -> list:
    """Real login accounts (excludes the "__app__" shared-secrets record)."""
    return [n for n, u in (users or _ensure_seeded()).items()
            if isinstance(u, dict) and "pwd_hash" in u]


def valid_tokens() -> set:
    """Tokens belonging to accounts that are currently enabled.

    Re-evaluating the flag on every request makes disabling an account an immediate
    server-side revocation even though the deterministic token itself has not changed.
    """
    users = _ensure_seeded()
    return {token_for(n) for n in _login_names(users) if users[n].get("enabled", True)}


def log_event(name: str, event: str):
    """Append to the user's operational log (user 2026-06-30) — shown to THAT user only in the
    Activity tab. Writes to Supabase (user 2026-07-03: data rows -> DB), falling back to the local
    JSON store if the DB is unavailable. Never raises."""
    try:
        import web_store
        if web_store.append_activity(name, event):
            return
    except Exception as e:
        log.warning(f"activity DB write failed for {name} ({e}); using local store")
    from datetime import datetime, timezone
    try:
        with _LOCK:
            users = _load()
            u = users.get(name)
            if not u:
                return
            u.setdefault("log", []).append(
                {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"), "event": event})
            u["log"] = u["log"][-100:]
            _save(users)
    except Exception as e:
        log.warning(f"log_event failed for {name}: {e}")


# ── IG account audit trail (user 2026-08-03, P-25) ──────────────────────────────────────────────────────
# For AUDIT, keep an append-only history of each user's IG account IDENTITY — account NAME + NUMBER — in
# SUPABASE (via web_store), ENCRYPTED at rest with the same per-user Fernet key (the key stays local; only
# ciphertext reaches Supabase). A cleartext last-3 of the number is kept for masked display. A new row is
# written ONLY when the identity changes (deduped against the latest row) so repeat reads don't spam it.
def _enc(value: str) -> str:
    return base64.b64encode(_fernet().encrypt((value or "").encode())).decode()


def _dec(token: str) -> str:
    try:
        return _fernet().decrypt(base64.b64decode(token)).decode() if token else ""
    except Exception:
        return ""


def record_ig_account_audit(user_name: str, account_name: str, account_number: str,
                            source: str = "", by: str = "") -> bool:
    """Append an encrypted IG-account-identity audit row IF it differs from the latest one. Best-effort —
    never raises (audit must not break the caller). Returns True only when a new row was written."""
    account_name = (account_name or "").strip()
    account_number = (account_number or "").strip()
    if not account_name and not account_number:
        return False
    try:
        import web_store
        latest = web_store.list_ig_audit(user_name, limit=1)
        if latest and _dec(latest[0].get("name_enc")) == account_name \
                and _dec(latest[0].get("number_enc")) == account_number:
            return False   # unchanged — no new audit row
        return web_store.append_ig_audit(
            user_name,
            _enc(account_name) if account_name else None,
            _enc(account_number) if account_number else None,
            (account_number[-3:] if account_number else None),
            source, by or user_name)
    except Exception as e:
        log.warning(f"record_ig_account_audit failed for {user_name}: {e}")
        return False


def get_ig_account_audit(user_name: str, limit: int = 100) -> list:
    """Admin view of a user's IG-account audit history: decrypted account NAME + MASKED number (last-3 only
    — the full number never leaves the server) + source/by/timestamp, newest first."""
    try:
        import web_store
        rows = web_store.list_ig_audit(user_name, limit=limit)
    except Exception as e:
        log.warning(f"get_ig_account_audit failed for {user_name}: {e}")
        return []
    return [{"account_name": _dec(r.get("name_enc")),
             "account_masked": ("••••" + r["last3"]) if r.get("last3") else "",
             "source": r.get("source") or "", "by": r.get("by") or "", "at": r.get("ts") or ""}
            for r in rows]


def get_log(name: str) -> list:
    try:
        import web_store
        rows = web_store.list_activity(name)
        if rows:
            return rows                                  # already newest-first
    except Exception as e:
        log.warning(f"activity DB read failed for {name} ({e}); using local store")
    u = _ensure_seeded().get(name)
    return list(reversed((u or {}).get("log") or []))   # newest first (local fallback)


def name_for_token(token: str) -> str:
    # An EMPTY token cannot match any user, so resolve it without touching the store at all.
    #
    # WHY THIS MATTERS (CI has been red since before 2026-09-01, found 2026-09-06). _ensure_seeded() can
    # WRITE -- it seeds missing logins and saves -- and _save() deliberately fails closed when the
    # Supabase user state is unreachable, raising OSError rather than risk a stale overwrite. In CI the
    # env vars are placeholders, so every UNAUTHENTICATED request raised that OSError and returned 500
    # where the test, and a real anonymous visitor, expect 401.
    #
    # The authorisation boundary is exactly what those tests exist to prove, so excluding them from CI
    # would have removed the check instead of fixing it. An anonymous request has no business writing to
    # the user store in the first place.
    if not token:
        return ""
    users = _ensure_seeded()
    for n in _login_names(users):
        if not users[n].get("enabled", True):
            continue
        if token and token == token_for(n):
            return n
    return ""


def _send_pwd_change_email(name: str, email: str):
    """Notify the registered address that the password changed, with a NOT-YOU warning
    (user 2026-06-30). Best-effort — an email failure never blocks the reset."""
    from datetime import datetime, timezone
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    subject = "Squeeze Scanner - your password was changed"
    text = (f"Hello {name},\n\n"
            f"The password on your Squeeze Scanner account was changed at {ts}.\n\n"
            f"If YOU made this change, no action is needed.\n\n"
            f"IF YOU DID NOT CHANGE IT, your account may be compromised - act now:\n"
            f"  1. Open the Squeeze Scanner login page and click 'Forgot password?'.\n"
            f"  2. Enter your account name and THIS registered email address, and set a new password\n"
            f"     immediately (this locks out whoever changed it).\n"
            f"  3. Tell the operator (Alex) so the activity log can be reviewed.\n\n"
            f"This notification is sent to the registered address on every password change.\n")
    try:
        from trade_email import send_simple_email
        if send_simple_email(subject, text, recipients=[email], kind="password_changed"):
            log.info(f"password-change email sent to {email}")
            return
        log.info("Resend/Yahoo not configured - trying the local Gmail fallback")
    except Exception as e:
        log.warning(f"send_simple_email failed for {name}: {e}")
    # Local fallback: the _TVW_EMAIL Gmail creds present on this machine (Actions uses Resend/Yahoo).
    try:
        import trade_email
        if not trade_email.email_allowed(subject):      # P-24: the same gate as every other email
            return
        import smtplib
        from email.message import EmailMessage
        user = os.environ.get("_TVW_EMAIL_USERNAME", "").strip()
        pw = os.environ.get("_TVW_EMAIL_PASSWORD", "").replace(" ", "").strip()
        if not (user and pw):
            log.warning(f"password-change email NOT sent to {email} (no provider configured)")
            return
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, user, email
        msg.set_content(text)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
            s.login(user, pw)
            s.send_message(msg)
        log.info(f"password-change email sent to {email} (Gmail fallback)")
    except Exception as e:
        log.warning(f"password-change email failed for {name}: {e}")


def _send_reset_code_email(name: str, email: str, code: str) -> bool:
    """Email a one-time reset code to the registered address (user 2026-07-03). Best-effort."""
    subject = "Squeeze Scanner - your password reset code"
    text = (f"Hello {name},\n\n"
            f"Your password reset code is:  {code}\n\n"
            f"Enter it in the app within 10 minutes to set a new password. It can be used once.\n\n"
            f"If you did NOT request this, ignore this email — your password is unchanged.\n")
    try:
        from trade_email import send_simple_email
        if send_simple_email(subject, text, recipients=[email], kind="reset_code"):
            return True
    except Exception as e:
        log.warning(f"reset-code email via provider failed: {e}")
    try:    # local Gmail fallback (same as the change-notification email)
        import trade_email
        if not trade_email.email_allowed(subject):      # P-24: the same gate as every other email
            return False
        import smtplib
        from email.message import EmailMessage
        user = os.environ.get("_TVW_EMAIL_USERNAME", "").strip()
        pw = os.environ.get("_TVW_EMAIL_PASSWORD", "").replace(" ", "").strip()
        if not (user and pw):
            return False
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, user, email
        msg.set_content(text)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
            s.login(user, pw)
            s.send_message(msg)
        return True
    except Exception as e:
        log.warning(f"reset-code email failed for {name}: {e}")
        return False


def request_reset_code(name: str, email: str) -> bool:
    """Generate a 6-digit reset code, store its hash with a 10-minute expiry, and email it to the
    REGISTERED address (user 2026-07-03). Returns True only when the email was actually sent (name +
    registered email matched and delivery succeeded). Callers should show a generic message either way
    to avoid account enumeration."""
    import time as _t
    with _LOCK:
        users = _load()
        u = users.get((name or "").strip())
        if not u or (email or "").strip().lower() != (u.get("email") or "").lower():
            return False
        code = f"{_secrets.randbelow(1000000):06d}"
        u["reset"] = {"code_hash": _hash_pwd(code, u["salt"]), "expires": _t.time() + 600, "attempts": 0}
        _save(users)
    ok = _send_reset_code_email(name, u.get("email") or email, code)
    if ok:
        log.info(f"reset code emailed to {name}")
        log_event(name, "Password reset code requested (emailed)")
    return ok


def reset_password(name: str, email: str, new_pwd: str, ip: str = "") -> bool:
    """Reset gated on the REGISTERED email (user 2026-06-30). False when the account is unknown,
    the email doesn't match, or the new password is too short. On success: logs the event to the
    user's operational log and emails the registered address with a not-you warning."""
    if not new_pwd or len(new_pwd) < 4:
        return False
    name = (name or "").strip()
    with _LOCK:
        users = _load()
        u = users.get(name)
        if not u or (email or "").strip().lower() != (u.get("email") or "").lower():
            return False
        u["salt"] = _secrets.token_hex(16)
        u["pwd_hash"] = _hash_pwd(new_pwd, u["salt"])
        u["pwd_strength"] = _pwd_strength(new_pwd)
        _save(users)
    log.info(f"password reset for {name}")
    log_event(name, f"Password changed (email-verified reset{', from ' + ip if ip else ''})")
    _send_pwd_change_email(name, u.get("email") or email)
    return True


def reset_password_with_code(name: str, code: str, new_pwd: str, ip: str = "") -> tuple:
    """Reset the password using the one-time CODE emailed by request_reset_code (user 2026-07-03).
    Checks the code hash, 10-minute expiry and a 5-attempt limit. Single-use. Returns (ok, error)."""
    import time as _t
    if not new_pwd or len(new_pwd) < 4:
        return False, "new password too short (min 4 characters)"
    name = (name or "").strip()
    with _LOCK:
        users = _load()
        u = users.get(name)
        if not u:
            return False, "invalid name or code"
        rst = u.get("reset") or {}
        if not rst or _t.time() > rst.get("expires", 0):
            u.pop("reset", None); _save(users)
            return False, "no code requested, or it has expired — request a new one"
        if rst.get("attempts", 0) >= 5:
            u.pop("reset", None); _save(users)
            return False, "too many attempts — request a new code"
        if not _secrets.compare_digest(rst.get("code_hash", ""), _hash_pwd((code or "").strip(), u["salt"])):
            rst["attempts"] = rst.get("attempts", 0) + 1
            u["reset"] = rst; _save(users)
            return False, "incorrect code"
        # Valid — set the new password (new salt), invalidate the code and all existing sessions.
        u["salt"] = _secrets.token_hex(16)
        u["pwd_hash"] = _hash_pwd(new_pwd, u["salt"])
        u["pwd_strength"] = _pwd_strength(new_pwd)
        u.pop("reset", None)
        _save(users)
    log.info(f"password reset (code) for {name}")
    log_event(name, f"Password changed (email-code reset{', from ' + ip if ip else ''})")
    _send_pwd_change_email(name, u.get("email") or "")
    return True, ""


# ── Account requests (user 2026-07-03): the public can REQUEST an account; an admin approves. ─────────
_REQ_KEY = "__requests__"


# Pragmatic email validation (user 2026-08-08): reject clearly-invalid addresses rather than accepting
# anything containing "@" — e.g. "c.d.mason@gmail,com" (comma) previously slipped through. This is a
# sanity check (local part, single @, a dotted domain, no spaces/commas), NOT full RFC 5322 parsing.
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def valid_email(email: str) -> bool:
    """True when the address is well-formed enough to accept. Trims first; caps overall length."""
    email = (email or "").strip()
    return bool(email) and len(email) <= 254 and _EMAIL_RE.match(email) is not None


def add_request(name: str, email: str, note: str = "") -> bool:
    """Store a public account request (unauthenticated). Deduped by name; capped. Never creates a login."""
    from datetime import datetime, timezone
    name = (name or "").strip()
    email = (email or "").strip()
    if not name or not valid_email(email):
        return False
    with _LOCK:
        users = _load()
        if name in users:                       # a real login already has this name
            return False
        reqs = users.get(_REQ_KEY)
        if not isinstance(reqs, list):
            reqs = []
        if any(r.get("name") == name for r in reqs) or len(reqs) >= 100:
            return False
        reqs.append({"name": name, "email": email, "note": (note or "")[:200],
                     "ts": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")})
        users[_REQ_KEY] = reqs
        _save(users)
    log.info(f"account request stored: {name}")
    return True


def list_requests() -> list:
    r = _load().get(_REQ_KEY)
    return list(r) if isinstance(r, list) else []


def _remove_request(name: str, users: dict):
    reqs = users.get(_REQ_KEY)
    if isinstance(reqs, list):
        users[_REQ_KEY] = [r for r in reqs if r.get("name") != name]


def approve_request(name: str) -> bool:
    """Approve a request → create a LOCKED (no usable password), enabled, guest, non-admin account.
    The new user sets their password via the email-gated 'Forgot password?' flow."""
    with _LOCK:
        users = _load()
        reqs = users.get(_REQ_KEY) or []
        req = next((r for r in reqs if r.get("name") == name), None)
        if not req or name in users:
            return False
        salt = _secrets.token_hex(16)
        users[name] = {"salt": salt, "pwd_hash": _hash_pwd(_secrets.token_hex(24), salt),
                       "email": req.get("email", ""), "secrets": {}, "admin": False,
                       "subscription": "guest", "enabled": True, "created": _now_stamp()}
        _remove_request(name, users)
        _save(users)
    log.info(f"account request approved: {name}")
    return True


def reject_request(name: str) -> bool:
    with _LOCK:
        users = _load()
        _remove_request(name, users)
        _save(users)
    return True


def admin_create_user(name: str, email: str, subscription: str = "guest", admin: bool = False,
                      support: bool = False) -> bool:
    """Admin-initiated account creation (user 2026-08-07, User Management "Add user"): create a LOCKED
    (no usable password), enabled account directly — no pending self-service request needed. The new
    user sets their password via the email-gated 'Forgot password?' flow, same as an approved request.
    Clears any pending request with the same name so the two paths never collide. `support` (user
    2026-08-08) lets the Support tier be set at creation, matching the Admin checkbox."""
    name = (name or "").strip()
    email = (email or "").strip()
    if not name or not valid_email(email):
        return False
    with _LOCK:
        users = _load()
        if name in users:
            return False
        salt = _secrets.token_hex(16)
        users[name] = {"salt": salt, "pwd_hash": _hash_pwd(_secrets.token_hex(24), salt),
                       "email": email, "secrets": {}, "admin": bool(admin), "support": bool(support),
                       "subscription": subscription if subscription in SUBSCRIPTIONS else "guest",
                       "created": _now_stamp(),
                       "enabled": True}
        _remove_request(name, users)
        _save(users)
    log.info(f"account created directly by admin: {name}")
    return True


def add_user(name: str, pwd: str, email: str, admin: bool = False, subscription: str = "guest"):
    """Create a login. New accounts default to NO admin, guest subscription (user 2026-07-03)."""
    with _LOCK:
        users = _load()
        salt = _secrets.token_hex(16)
        users[name] = {"salt": salt, "pwd_hash": _hash_pwd(pwd, salt), "pwd_strength": _pwd_strength(pwd), "email": email, "secrets": {},
                       "admin": bool(admin),
                       "subscription": subscription if subscription in SUBSCRIPTIONS else "guest",
                       "enabled": True, "created": _now_stamp()}
        _save(users)


# ── Per-user application settings (Config tab, user 2026-07-03) — plain (non-secret) preferences ──────
def get_settings(name: str) -> dict:
    u = _ensure_seeded().get(name)
    return dict((u or {}).get("settings") or {})


def set_settings(name: str, settings: dict) -> bool:
    with _LOCK:
        users = _load()
        u = users.get(name)
        if not u:
            return False
        u["settings"] = settings or {}
        _save(users)
    return True


# ── Per-user encrypted secrets (for the coming IG credentials) ────────────────────────────────────────
def _fernet():
    from cryptography.fernet import Fernet, MultiFernet
    # IONOS should receive the EXISTING local key through an environment secret, keeping the decryption key
    # outside Supabase. Comma-separated keys allow safe rotation (newest first). Local deployments retain
    # the original file fallback, so no existing ciphertext is rewritten or invalidated.
    env_keys = os.environ.get("WEB_USERS_FERNET_KEY", "").strip()
    if env_keys:
        return MultiFernet([Fernet(k.strip().encode()) for k in env_keys.split(",") if k.strip()])
    if not os.path.exists(_FERNET_KEY_FILE) or os.path.getsize(_FERNET_KEY_FILE) == 0:
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(_FERNET_KEY_FILE, "wb") as fh:
            fh.write(Fernet.generate_key())
        log.info(f"web_users Fernet key created ({_FERNET_KEY_FILE}) — back it up; without it secrets are lost")
    with open(_FERNET_KEY_FILE, "rb") as fh:
        return Fernet(fh.read())


def set_secret(name: str, key: str, value: str) -> bool:
    """Store an encrypted per-user secret (e.g. 'ig_api_key'). Fernet-encrypted at rest."""
    f = _fernet()
    with _LOCK:
        users = _load()
        u = users.get(name)
        if not u:
            return False
        u.setdefault("secrets", {})[key] = base64.b64encode(f.encrypt(value.encode())).decode()
        _save(users)
    log_event(name, f"Secure setting '{key}' updated")
    return True


def get_secret(name: str, key: str) -> str:
    u = _ensure_seeded().get(name)
    if not u or key not in (u.get("secrets") or {}):
        return ""
    try:
        return _fernet().decrypt(base64.b64decode(u["secrets"][key])).decode()
    except Exception as e:
        log.warning(f"secret decrypt failed for {name}/{key}: {e}")
        return ""


# ── Application-level (shared) secrets — Supabase / X / Slack / Other (user 2026-07-03) ────────────────
# One trading system, so these are shared: stored ONCE (under the "__app__" record), Fernet-encrypted.
# The owner (Alex) may edit them; everyone else sees them masked, read-only.
_APP_KEY = "__app__"


def _appsec():
    """The Supabase-backed encrypted secret store (task #53), lazily imported to avoid a circular import."""
    import sys, os as _os
    sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    import app_secrets
    return app_secrets


def set_app_secret(key: str, value: str) -> bool:
    # DUAL-WRITE (task #53): write the authoritative Supabase app_secrets row (keyed by the ENV name, i.e.
    # KEY.upper()) AND keep the local Fernet file as a cold backup, so admin edits reach both. Best-effort on
    # Supabase — the local write always succeeds so nothing is lost if the DB is briefly unreachable.
    try:
        _appsec().set_secret(key.upper(), value, updated_by="admin")
        os.environ[key.upper()] = value   # take effect live for env-reading code (next read), not just next boot
    except Exception as e:
        log.warning(f"app secret Supabase write failed for {key}: {e}")
    f = _fernet()
    with _LOCK:
        users = _load()
        rec = users.setdefault(_APP_KEY, {"secrets": {}})
        rec.setdefault("secrets", {})[key] = base64.b64encode(f.encrypt(value.encode())).decode()
        _save(users)
    return True


def get_app_secret(key: str) -> str:
    # Prefer the authoritative Supabase store (task #53); fall back to the local Fernet file.
    try:
        v = _appsec().get_secret(key.upper())
        if v:
            return v
    except Exception as e:
        log.warning(f"app secret Supabase read failed for {key}: {e}")
    rec = _load().get(_APP_KEY) or {}
    if key not in (rec.get("secrets") or {}):
        return ""
    try:
        return _fernet().decrypt(base64.b64decode(rec["secrets"][key])).decode()
    except Exception as e:
        log.warning(f"app secret decrypt failed for {key}: {e}")
        return ""
