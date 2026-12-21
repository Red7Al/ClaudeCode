#!/bin/sh
# HVF guard (P-72 follow-up, owner 2026-12-21): a commit may reach origin/main only if its message carries
#   Ship-Tree: <40-char tree hash>      and      Ship-By: test-specialist <YYYY-MM-DD>
# and `git rev-parse <commit>^{tree}` equals Ship-Tree, i.e. the tree that was pushed is the tree the
# test-specialist passed. The refusal names the commit and both hashes. Install: copy to .git/hooks/pre-push.
# Limits (not hidden): `git push --no-verify` skips this hook; the register line in ChangeRequests/ is untracked,
# so it stays only a copy of the SHIP; commits already on origin/main before this hook are not checked.
zero=0000000000000000000000000000000000000000
bad=0
while read -r lref lsha rref rsha; do
    [ "$rref" = "refs/heads/main" ] || continue
    [ "$lsha" = "$zero" ] && continue
    if [ "$rsha" = "$zero" ]; then range="$lsha --not --remotes=origin"; else range="$rsha..$lsha"; fi
    if ! commits=$(git rev-list $range 2>&1); then
        echo "PUSH REFUSED: could not list the commits in $range: $commits" >&2
        exit 1
    fi
    for c in $commits; do
        msg=$(git log -1 --format=%B "$c" | tr -d '\r') || { echo "PUSH REFUSED: cannot read commit $c" >&2; exit 1; }
        tree=$(git rev-parse "$c^{tree}") || { echo "PUSH REFUSED: cannot read the tree of $c" >&2; exit 1; }
        ship=$(printf '%s\n' "$msg" | sed -n 's/^Ship-Tree: \([0-9a-f]\{40\}\)$/\1/p')
        by=$(printf '%s\n' "$msg" | grep -cE '^Ship-By: test-specialist [0-9]{4}-[0-9]{2}-[0-9]{2}$')
        if [ -z "$ship" ] || [ "$by" -ne 1 ]; then
            echo "PUSH REFUSED: commit $c has no valid 'Ship-Tree: <40 hex>' plus one 'Ship-By: test-specialist <date>' line." >&2
            bad=1
        elif [ "$ship" != "$tree" ]; then
            echo "PUSH REFUSED: commit $c has tree $tree but Ship-Tree says $ship: it is not the tree the test-specialist passed." >&2
            bad=1
        fi
    done
done
exit $bad
