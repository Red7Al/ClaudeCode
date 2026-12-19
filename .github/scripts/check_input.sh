#!/usr/bin/env bash
# Validate one workflow_dispatch / workflow_call input before it reaches a command (P-200, 2026-12-19).
#   bash .github/scripts/check_input.sh FIELD KIND "$VALUE"
# Workflows pass the input through env: and call this with the quoted shell variable, never with a
# ${{ inputs.* }} expression inside run: (that text is pasted into the script and runs as shell).
# Rejects a value outside the KIND's safe characters. The error names FIELD and KIND and never the value.
#   list    tickers, ids, flags: letters, digits and . _ ^ = & , space -   (& is in a real ticker; safe once quoted)
#   markets market names: list plus ( )   (real names: 'S&P 500', 'NSE (India)')
#   number  digits with an optional decimal part
#   token   letters, digits and . _ -
#   date    YYYY-MM-DD
# Empty is always accepted (the inputs are optional).
set -u
field="${1:-}"; kind="${2:-}"; value="${3-}"
case "$kind" in
  list)   re='^[A-Za-z0-9._^=&, -]*$' ;;
  markets) re='^[A-Za-z0-9._&(), -]*$' ;;
  number) re='^([0-9]+(\.[0-9]+)?)?$' ;;
  token)  re='^[A-Za-z0-9._-]*$' ;;
  date)   re='^([0-9]{4}-[0-9]{2}-[0-9]{2})?$' ;;
  *) echo "check_input.sh: unknown kind '$kind' for input '$field'" >&2; exit 2 ;;
esac
if ! [[ "$value" =~ $re ]]; then
  echo "::error::Input '$field' rejected: it has characters outside the allowed set for a $kind (value not shown)." >&2
  exit 1
fi
