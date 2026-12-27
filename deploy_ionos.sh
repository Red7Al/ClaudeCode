#!/usr/bin/env bash
# =====================================================================================================
# File:         deploy_ionos.sh
# Created:      2026-08-15  (Claude, user: "I'm waiting on you for a sh file to run")
#
# Build and deploy the production package to IONOS (https://www.squeezescanner.cloud/).
#
# Pushing to GitHub updates the Actions automation immediately, but the WEBSITE only changes when this
# runs — see IONOS_DEPLOYMENT.md.
#
# Usage:
#   IONOS_HOST=… IONOS_USER=… IONOS_DIR=… ./deploy_ionos.sh            # build, upload, extract, verify
#   ./deploy_ionos.sh --dry-run                                        # build + checks only, no upload
#   VERIFY_STRING='">125 trades"' ./deploy_ionos.sh                    # also assert the live page contains it
#
# Settings (environment variables):
#   IONOS_HOST     required  SSH/SFTP host for the hosting account
#   IONOS_USER     required  SSH username
#   IONOS_DIR      required  ABSOLUTE path of the domain directory on the server
#                            (don't know it? run: ./deploy_ionos.sh --find-dir)
#   IONOS_PORT     optional  SSH port (default 22)
#   IONOS_KEY      optional  path to a private key; omit to use your default agent/key
#   VERIFY_STRING  optional  literal string that must appear in the deployed page
#   SKIP_BACKUP    optional  set to 1 to skip the server-side backup tarball
#
# Put the three required values in a local, gitignored file and source it, e.g.
#   echo 'export IONOS_HOST=… IONOS_USER=… IONOS_DIR=…' > .ionos.env   # .env* is gitignored
#   source .ionos.env && ./deploy_ionos.sh
#
# SFTP-only accounts (no shell): this script needs SSH. Without it, extract the zip locally and upload
# the contents, then chmod cgi-bin/app.py to 755 by hand — uploading extracted files does not preserve
# the Unix mode the packager sets, and missing it makes every /api/* request return 500.
# =====================================================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Local, gitignored settings (matched by the existing *.env rule) so the host and username never enter
# the repo. Anything already exported wins, so CI or a one-off override still works.
if [ -f "$ROOT/.ionos.env" ]; then
  # shellcheck disable=SC1091
  set -a; . "$ROOT/.ionos.env"; set +a
fi

ZIP="dist/ionos/squeeze-scanner-ionos.zip"
SITE="https://www.squeezescanner.cloud"
DRY_RUN=0
FIND_DIR=0
[ "${1:-}" = "--dry-run" ]  && DRY_RUN=1
[ "${1:-}" = "--find-dir" ] && FIND_DIR=1

PY=python
[ -x ".venv/Scripts/python.exe" ] && PY=".venv/Scripts/python.exe"
[ -x ".venv/bin/python" ]         && PY=".venv/bin/python"

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { printf '\033[31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

# --- 1. build ----------------------------------------------------------------------------------------
say "Building the production package"
BUILD_OUT="$("$PY" build_ionos_package.py)" || die "package build failed"
printf '%s
' "$BUILD_OUT"
BUILD_ID="$(printf '%s
' "$BUILD_OUT" | sed -n 's/^BUILD_ID=//p' | tail -1)"
[ -f "$ZIP" ] || die "expected $ZIP to exist after the build"

# --- 1b. the client JavaScript in the PACKAGE must parse -----------------------------------------------
# A syntax error in hvf_web/app.js takes the whole site down: no tab responds and tab bodies render on top
# of one another. That shipped on 2026-09-04 -- a comment containing backticks inside a template literal --
# with 692 tests green, because nothing in the suite parses app.js as a whole.
#
# Checked against the BUILT ARCHIVE, not the working tree, so what is verified is exactly what would be
# uploaded. This runs before the first byte reaches the host, and it is fatal: a static release that
# cannot parse is worse than no release, because the previous working copy gets overwritten by it.
say "Checking the packaged client JavaScript parses"
if command -v node >/dev/null 2>&1; then
  JSTMP="$(mktemp -d)"
  trap 'rm -rf "$JSTMP"' EXIT
  # Extracted with Python's zipfile, not unzip: a shell without unzip made this step find no JS at all (2026-12-04).
  "$PY" -c 'import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
z.extractall(sys.argv[2], [n for n in z.namelist() if n.startswith("hvf_web/") and n.endswith(".js")])' "$ZIP" "$JSTMP"     || die "could not extract client JavaScript from $ZIP with $PY (see the error above) - NOT deploying"
  jsn=0
  for f in "$JSTMP"/hvf_web/*.js; do
    [ -e "$f" ] || continue
    node --check "$f" || die "$(basename "$f") in the package is not valid JavaScript - NOT deploying"
    jsn=$((jsn + 1))
  done
  [ "$jsn" -gt 0 ] || die "no client JavaScript found in the package - the build is wrong"
  echo "  OK - $jsn client script(s) parse"
else
  die "node is required to verify the client JavaScript before deploying"
fi

# --- 2. safety check ----------------------------------------------------------------------------------
# Extracting over a live release must never touch the host's credentials, runtime state or virtualenv.
# The packager already excludes them; this asserts it rather than trusting it, because `unzip -o`
# overwrites whatever the archive happens to contain.
say "Checking the archive cannot clobber .env / data/ / .venv_linux/"
"$PY" - "$ZIP" <<'PYEOF'
import sys, zipfile
# Two deliberate exceptions under data/ (2026-08-23), both generated by THIS build rather than being host
# runtime state, and both meaningless unless overwritten with the current release's copy:
#   version_history.json - the release manifest the Version history tab falls back to, because the
#                          deployed package has no .git for its usual `git log`.
#   build_id.json        - the fingerprint /api/build reports, which is how the deploy proves the resident
#                          Flask module is running this release and not a previously-loaded one.
# Everything else under data/ stays protected: credentials, the IG close audit trail, runtime caches.
ALLOWED = {"data/version_history.json", "data/build_id.json"}
names = zipfile.ZipFile(sys.argv[1]).namelist()
bad = [n for n in names
       if n not in ALLOWED and (n == ".env" or n.startswith(("data/", ".venv_linux/")))]
if bad:
    sys.exit(f"ERROR: archive would overwrite protected paths: {bad}")
print(f"  OK - {len(names)} entries, none targeting protected paths")
PYEOF

if [ "$DRY_RUN" = "1" ]; then
  say "Dry run - built and checked, nothing uploaded"
  ls -lh "$ZIP"
  exit 0
fi

# --- 3. config ------------------------------------------------------------------------------------------
: "${IONOS_HOST:?set IONOS_HOST (see the header of this script)}"
: "${IONOS_USER:?set IONOS_USER}"
PORT="${IONOS_PORT:-22}"

# -4 forces IPv4. The host resolves to BOTH an AAAA (2001:8d8:1001:9000::2) and an A record
# (217.160.137.2), ssh prefers the IPv6 address, and this machine has no IPv6 route — so it fails with
# "Network is unreachable" while the site itself is perfectly reachable over HTTPS. That is not transient
# and survives a reboot, because it is just how DNS and the local routing table interact (2026-08-16).
SSH_OPTS=(-4 -p "$PORT")
SCP_OPTS=(-4 -P "$PORT")
CTL=""
if [ -n "${IONOS_KEY:-}" ]; then
  # Key auth: every connection is unattended, so multiplexing buys nothing. Skip it — ControlMaster
  # sockets are unreliable under Git Bash on Windows and failed here with "Failed to connect to new
  # control master" AFTER the upload had succeeded, leaving a zip on the server that was never extracted.
  SSH_OPTS+=(-o BatchMode=yes -i "$IONOS_KEY")
  SCP_OPTS+=(-o BatchMode=yes -i "$IONOS_KEY")
else
  # Password auth: reuse ONE authenticated connection so the password is typed once rather than three
  # times. Set SSH_MULTIPLEX=0 to disable if your ssh build cannot hold a control socket.
  if [ "${SSH_MULTIPLEX:-1}" = "1" ]; then
    CTL="${TMPDIR:-/tmp}/ionos-deploy-$$.sock"
    SSH_OPTS+=(-o ControlMaster=auto -o ControlPath="$CTL" -o ControlPersist=120)
    SCP_OPTS+=(-o ControlMaster=auto -o ControlPath="$CTL" -o ControlPersist=120)
  fi
fi
cleanup() {
  [ -n "$CTL" ] && ssh -O exit -o ControlPath="$CTL" "${IONOS_USER}@${IONOS_HOST}" 2>/dev/null || true
}
trap cleanup EXIT

# --find-dir: locate the domain directory instead of deploying. The live release is wherever the existing
# .htaccess and cgi-bin/app.py already sit, so look for that pair rather than guessing at IONOS's layout.
if [ "$FIND_DIR" = "1" ]; then
  say "Looking for the domain directory on ${IONOS_HOST}"
  ssh "${SSH_OPTS[@]}" "${IONOS_USER}@${IONOS_HOST}" bash -s <<'REMOTE'
set -u
echo "  home: $(pwd)"
echo "  --- directories containing BOTH .htaccess and cgi-bin/app.py (this is what IONOS_DIR should be):"
found=0
while IFS= read -r f; do
  d="$(dirname "$f")"
  if [ -f "$d/cgi-bin/app.py" ]; then echo "      $d"; found=1; fi
done < <(find ~ / -maxdepth 4 -name .htaccess -not -path '*/.venv_linux/*' 2>/dev/null)
[ "$found" = "1" ] || echo "      (none found - the site may live outside the searched depth; try: find / -name 'app.py' -path '*cgi-bin*' 2>/dev/null)"
echo "  --- top level of home:"
ls -la ~ 2>/dev/null | head -25
REMOTE
  exit 0
fi

: "${IONOS_DIR:?set IONOS_DIR - the absolute domain directory on the server (run: ./deploy_ionos.sh --find-dir)}"

# Fail fast if SSH is unreachable. Without this the upload sits there until something times out minutes
# later, which on 2026-08-16 produced a "deploy" that was reported as running and had in fact gone nowhere.
# Checked separately from the transfer so the message says WHICH thing is broken: HTTPS to the site can be
# perfectly healthy while port 22 is blocked.
say "Checking ${IONOS_HOST}:${PORT} is reachable"
if ! ssh "${SSH_OPTS[@]}" -o ConnectTimeout=15 "${IONOS_USER}@${IONOS_HOST}" true 2>/dev/null; then
  echo "  cannot open an SSH session on port ${PORT}."
  printf '  the site itself is %s over HTTPS\n' \
    "$(curl -s -o /dev/null --max-time 20 -w '%{http_code}' "$SITE/" || echo unreachable)"
  die "SSH unreachable — nothing uploaded, the live release is untouched. Check the network/VPN and retry."
fi
echo "  reachable"

say "Deploying to ${IONOS_USER}@${IONOS_HOST}:${IONOS_DIR} (port ${PORT})"
if [ "${ASSUME_YES:-0}" = "1" ]; then
  echo "  ASSUME_YES=1 - proceeding without the confirmation prompt"
else
  read -r -p "Overwrite the live release? [y/N] " reply
  case "$reply" in [yY]*) ;; *) die "aborted by user" ;; esac
fi

# --- 4. upload + extract ----------------------------------------------------------------------------------
say "Uploading"
scp "${SCP_OPTS[@]}" "$ZIP" "${IONOS_USER}@${IONOS_HOST}:~/squeeze-scanner-ionos.zip"

say "Extracting on the server"
# `unzip -o` overwrites archive members only; it never deletes files that have since been removed from
# the repo, so stale server-side files persist until cleaned by hand. The chmod is belt-and-braces: the
# packager stamps cgi-bin/app.py 0755 inside the zip and server-side unzip honours it.
ssh "${SSH_OPTS[@]}" "${IONOS_USER}@${IONOS_HOST}" bash -s -- "$IONOS_DIR" "${SKIP_BACKUP:-0}" <<'REMOTE'
set -euo pipefail
DIR="$1"; SKIP_BACKUP="$2"
cd "$DIR" || { echo "ERROR: no such directory: $DIR" >&2; exit 1; }
if [ "$SKIP_BACKUP" != "1" ]; then
  # Into their own folder, newest 10 kept. Until 2026-11-02 every deploy wrote one into the home folder
  # and none was ever removed (over 300 by then). Only files matching this exact pattern, in this folder,
  # are ever removed; older backups still in the home folder are left alone.
  BACKUP_DIR=~/backups/squeeze-scanner
  BACKUP_KEEP=10
  ( umask 077; mkdir -p "$BACKUP_DIR" )
  BACKUP="$BACKUP_DIR/backup-$(date +%Y%m%d-%H%M%S).tar.gz"
  echo "  backing up current release -> $BACKUP"
  # The tarball contains .env and data/, so it must not be group/world readable. umask on this host
  # would otherwise leave it 644 under www-data.
  ( umask 077; tar czf "$BACKUP" --exclude=.venv_linux . 2>/dev/null ) || echo "  (backup reported warnings; continuing)"
  chmod 600 "$BACKUP" 2>/dev/null || true
  # Exactly backup-YYYYMMDD-HHMMSS.tar.gz, nothing looser: "[0-9]*" would also match a hand-named
  # backup-2019-0-pre-migration-KEEP.tar.gz. The names sort by date, so the oldest come first, and
  # everything before the newest BACKUP_KEEP goes. An array, not a word-split string, so a space in a
  # path cannot turn one name into several (both found by the independent tester, 2026-11-02).
  D='[0-9]'
  shopt -s nullglob
  BACKUPS=( "$BACKUP_DIR"/backup-$D$D$D$D$D$D$D$D-$D$D$D$D$D$D.tar.gz )
  shopt -u nullglob
  for (( i = 0; i < ${#BACKUPS[@]} - BACKUP_KEEP; i++ )); do
    rm -f -- "${BACKUPS[$i]}"
    echo "  removed old backup ${BACKUPS[$i]}"
  done
fi
# NEVER overwrite a snapshot the host already has. The package carries hvf_web/snapshot.json as a
# last-known-good BOOT cache for a fresh install; on an upgrade it is actively harmful. It replaces
# current data with whatever the build machine happened to hold (here, 2026-08-12) while the sidecar still
# describes the newer object -- so every subsequent request sees a digest mismatch and re-downloads ~830KB
# from Supabase Storage. Under CGI there is no process memory to damp that, and several deploys in a day
# was enough to exhaust the Storage egress allowance and start getting HTTP 402 on the download, leaving
# the site pinned to five-day-old data (2026-08-17).
if [ -f hvf_web/snapshot.json ]; then
  echo "  keeping the host's existing snapshot cache (not shipping the boot copy over it)"
  unzip -o ~/squeeze-scanner-ionos.zip -x 'hvf_web/snapshot.json' >/dev/null
else
  echo "  no snapshot on the host — installing the packaged boot cache"
  unzip -o ~/squeeze-scanner-ionos.zip >/dev/null
fi
chmod 755 cgi-bin/app.py
# IONOS can retain the imported Flask module behind the CGI/WSGI wrapper.  The archive preserves
# app.py's timestamp when its contents have not changed, so changing only hvf_web/server.py otherwise
# leaves an old handler serving API calls.  Touching the wrapper is the explicit reload signal.
touch cgi-bin/app.py
# The close-attempt audit must remain writable to the web worker even when Supabase is unavailable.
# Keep the directory itself non-writable; this pre-created, group-writable file is the least privilege.
touch data/ig_close_audit.jsonl
chgrp www-data data/ig_close_audit.jsonl 2>/dev/null || true
chmod 664 data/ig_close_audit.jsonl
rm -f ~/squeeze-scanner-ionos.zip
echo "  extracted; cgi-bin/app.py is $(stat -c '%a' cgi-bin/app.py)"
REMOTE

# --- 5. verify ------------------------------------------------------------------------------------------
say "Verifying the live site"
fail=0

# A file that is not public must be refused. requirements.txt ships in every release and holds no secret.
check_private_refused() {
  local path url got
  for path in 'requirements%2Etxt' 'api/%252e%252e/%252e%252e/%252e%252e/requirements.txt'; do
    url="$SITE/$path"
    got=$(curl -s -o /dev/null --path-as-is --max-time 30 -w '%{http_code}' "$url" || true)
    case "$got" in
      403) echo "  private file refused (403): /$path" ;;
      000|"") echo "  private file NOT CHECKED: no HTTP answer from $url - run: curl -sI --path-as-is '$url' (403 expected)"
              fail=1 ;;
      *) echo "  private file NOT REFUSED: $url answered http $got, expected 403 - the .htaccess rules on the"
         echo "               host are not protecting the web root. Restore the backup or fix .htaccess and redeploy."
         fail=1 ;;
    esac
  done
}
check_private_refused

code=$(curl -s -o /tmp/ionos_status.txt -w '%{http_code}' "$SITE/api/status" || true)
if [ "$code" = "200" ] && grep -q 'generated_utc' /tmp/ionos_status.txt; then
  echo "  /api/status  200 OK  $(cat /tmp/ionos_status.txt)"
elif [ "$code" = "403" ]; then
  echo "  /api/status  FAILED (http 403) - .htaccess is refusing the API: its /api rewrite or REDIRECT_STATUS condition"
  echo "               does not behave as expected on this host. The site's data is down; restore the backup."
  fail=1
else
  echo "  /api/status  FAILED (http $code) - the CGI adapter is the usual cause; check cgi-bin/app.py is 755"
  fail=1
fi

# The package ships hvf_web/snapshot.json as a BOOT CACHE, and the local copy is usually older than what
# the nightly Scanner job has published. The first request after extraction therefore serves stale data
# until the web tier verifies the Supabase object and advances its cache. That self-heals in seconds, but
# report it rather than let a deploy look like it rolled the Scanner backwards (observed 2026-08-15).
LOCAL_GEN=$("$PY" -c "import json,io;print(json.load(io.open('hvf_web/snapshot.json',encoding='utf-8')).get('generated_utc') or '')" 2>/dev/null || echo "")
for _ in 1 2 3 4 5; do
  LIVE_GEN=$(sed -n 's/.*"generated_utc":"\([^"]*\)".*/\1/p' /tmp/ionos_status.txt)
  [ -n "$LIVE_GEN" ] && [ "$LIVE_GEN" != "$LOCAL_GEN" ] && break
  echo "  snapshot     serving the shipped boot cache ($LIVE_GEN) - waiting for the Supabase pull..."
  sleep 5
  curl -s -o /tmp/ionos_status.txt "$SITE/api/status" || true
done
if [ -n "$LIVE_GEN" ] && [ "$LIVE_GEN" = "$LOCAL_GEN" ]; then
  echo "  snapshot     WARNING: still serving the shipped boot cache ($LIVE_GEN)."
  echo "               Not fatal - the next hosted refresh advances it - but check SUPABASE_SCANNER_WEB_KEY is set on the host."
else
  echo "  snapshot     live is $LIVE_GEN (shipped boot cache was $LOCAL_GEN)"
fi

size=$(curl -s "$SITE/" -o /tmp/ionos_index.html -w '%{size_download}' || echo 0)
if [ "$size" -gt 100000 ]; then
  echo "  /            served ${size} bytes"
else
  echo "  /            SUSPICIOUS - only ${size} bytes"
  fail=1
fi

# Parse what the SITE IS ACTUALLY SERVING, not what we built (2026-09-04). A byte count cannot tell a
# working client from a dead one, and neither can grepping the file for expected strings -- a
# syntax-broken app.js still contains every string you would search it for. That is precisely how a
# broken release was declared verified this morning. Cache-busted, because a CDN or proxy copy is not
# what the next visitor gets.
for jsf in app.js best_settings.js; do
  if curl -s --max-time 30 "$SITE/${jsf}?deploycheck=$(date +%s)" -o "/tmp/ionos_${jsf}"; then
    if node --check "/tmp/ionos_${jsf}" 2>/tmp/ionos_js_err.txt; then
      echo "  ${jsf}       parses as served"
    else
      echo "  ${jsf}       SERVED FILE DOES NOT PARSE - the site is effectively offline:"
      sed 's/^/               /' /tmp/ionos_js_err.txt
      fail=1
    fi
  else
    echo "  ${jsf}       could not be fetched to verify"
    fail=1
  fi
done

if [ -n "${VERIFY_STRING:-}" ]; then
  if grep -qF "$VERIFY_STRING" /tmp/ionos_index.html; then
    echo "  marker       found: $VERIFY_STRING"
  else
    echo "  marker       NOT FOUND: $VERIFY_STRING - the old build may still be cached or served"
    fail=1
  fi
fi

[ "$fail" = "0" ] || die "deployed, but verification failed - check the output above before trusting the release"
# --- 5b. is the API worker actually running this build? --------------------------------------------------
# The static files always update; the Flask module behind the CGI wrapper often does NOT. IONOS shared
# hosting keeps it resident and offers no restart: no control panel button, and the SSH session is a
# sandbox that cannot see the web worker. Twice on 2026-08-22/23 a deploy reported success while /api/*
# kept answering from an older module -- once discovered only because a new route 404'd, which is not a
# signal a change without new routes would ever give. /api/build reports what the RUNNING process loaded.
say "Checking the API worker is running this build"
if [ -n "$BUILD_ID" ]; then
  LIVE_BUILD="$(curl --silent --max-time 60 "$SITE/api/build"     | "$PY" -c "import json,sys; print((json.load(sys.stdin) or {}).get('fingerprint',''))" 2>/dev/null || echo "")"
  if [ "$LIVE_BUILD" = "$BUILD_ID" ]; then
    echo "  API worker is current ($BUILD_ID)"
  elif [ -z "$LIVE_BUILD" ]; then
    echo "  WARNING: /api/build did not answer. Either the worker predates this endpoint (expected on the"
    echo "           first deploy that introduces it) or the API is down. Static content IS deployed."
    echo "           Re-check: curl -s $SITE/api/build"
  else
    echo "  WARNING: the API worker is serving build '$LIVE_BUILD', not '$BUILD_ID'."
    echo "           Every file on the host is current; the resident Flask module is not, so any"
    echo "           server.py change in this release is NOT live yet. There is no restart available on"
    echo "           shared hosting -- it clears when the worker recycles."
    echo "           Re-check: curl -s $SITE/api/build"
  fi
else
  echo "  (no build id produced; skipping the API freshness check)"
fi

say "Done - $SITE is serving the new build"
