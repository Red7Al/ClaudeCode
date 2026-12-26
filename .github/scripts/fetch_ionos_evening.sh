#!/usr/bin/env bash
# fetch_ionos_evening.sh FILE DEST_DIR
#
# Copy /home/www/data/evening/FILE from IONOS into DEST_DIR over SSH. Scanner Snapshot Publish keeps the
# evening snapshot and its summary there, outside the web root (owner 2026-10-21: the repository is PUBLIC
# and is for code, not reports -- no GitHub artifact). Only a .json name is accepted, it lands under a
# temporary name and must parse before it replaces DEST_DIR/FILE.
# A read that ssh could not make (exit 255) is tried 3 times (P-348); nothing else is retried.
# Exits: 2 file name refused, 3 the host has no such file, 4 SSH failed, 5 the file could not be read,
# 6 what arrived is not valid JSON. For 3 to 6 the cause is FIXED text, printed and written to GITHUB_OUTPUT as
# fetch_cause: the repository and its logs are PUBLIC, so ssh's own words, the host, the user and the path are
# never printed. IONOS_FETCH_LEVEL (error) is the annotation level, for a caller that carries on without the file.
# Needs IONOS_HOST, IONOS_USER, IONOS_SSH_KEY; IONOS_PORT defaults to 22. IONOS_SRC_DIR overrides the source
# directory (default /home/www/data/evening); the Order Bridge reads the site's own pair, the newest of morning
# and evening (2026-10-31). IONOS_RETRY_SLEEP: seconds between attempts.
set -euo pipefail
file="$1"; dest="$2"
[[ "$file" =~ ^[a-z_]+\.json$ ]] || { echo "refusing file name '$file'" >&2; exit 2; }
key="${RUNNER_TEMP:-/tmp}/ionos_evening_key"
err="$key.err"
part="${dest:?}/${file:?}.new"
cleanup() {  # this script's own three files, on every exit: the key above all
  rm -f -- "${key:?}" "${err:?}" "${part:?}"
}
trap cleanup EXIT
(umask 077; printf '%s\n' "$IONOS_SSH_KEY" > "$key"); chmod 600 "$key"
src="${IONOS_SRC_DIR:-/home/www/data/evening}/$file"

fail() {  # fail EXIT_CODE FIXED_CAUSE
  echo "::${IONOS_FETCH_LEVEL:-error}::$2"
  if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "fetch_cause=$2" >> "$GITHUB_OUTPUT"; fi
  exit "$1"
}

ssh_cause() {  # a fixed phrase for what ssh wrote, never its words
  if grep -qi "network is unreachable\|no route to host" "$err"; then echo "network unreachable"
  elif grep -qi "timed out" "$err"; then echo "connection timed out"
  elif grep -qi "connection refused" "$err"; then echo "connection refused"
  elif grep -qi "could not resolve" "$err"; then echo "host name did not resolve"
  elif grep -qi "host key verification failed\|identification has changed" "$err"; then echo "host key check failed"
  elif grep -qi "permission denied\|libcrypto\|invalid format" "$err"; then echo "login or key refused"
  elif grep -qi "connection reset\|connection closed\|closed by" "$err"; then echo "connection closed by the server"
  else echo "cause not recognised"; fi
}

for attempt in 1 2 3; do
  rc=0
  ssh -i "$key" -p "${IONOS_PORT:-22}" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 \
      "${IONOS_USER}@${IONOS_HOST}" "test -f $src || exit 44; cat $src" > "$part" 2> "$err" || rc=$?
  [ "$rc" -eq 255 ] || break
  echo "$file: SSH to IONOS failed ($(ssh_cause)), attempt $attempt of 3"
  if [ "$attempt" -lt 3 ]; then sleep "${IONOS_RETRY_SLEEP:-15}"; fi
done
case "$rc" in
  0)   ;;
  44)  fail 3 "$file is not on IONOS. Run Scanner Snapshot Publish." ;;
  255) fail 4 "SSH to IONOS failed after 3 attempts ($(ssh_cause)): $file was not fetched, and may well be there" ;;
  *)   fail 5 "$file could not be read on IONOS (remote exit $rc)" ;;
esac
python -c "import json,sys; json.load(open(sys.argv[1], encoding='utf-8'))" "$part" 2>/dev/null \
  || fail 6 "$file from IONOS is not valid JSON"
mv -f "$part" "$dest/$file"
echo "$file from IONOS: $(stat -c %s "$dest/$file") bytes"
