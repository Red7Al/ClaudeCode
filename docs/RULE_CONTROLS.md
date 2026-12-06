# Rule controls (P-48 / A7)

One row per `Rule N` that `CLAUDE.md` names. `audit_rules.py` check A7 fails if CLAUDE.md names a rule with no row here.
Control = a test file that fails when the rule is broken, or `text only` (nothing enforces it).

Basis, measured 2026-12-06: `grep -liE "rule (1|2|3|...|13)\b" test_*.py` finds three test files that mention a rule
number, none of which enforces a CLAUDE.md rule (they cite "rule 3" in a docstring). `grep -w precheck_tests` finds the
tool `precheck_tests.py`, which no test enforces. "text only" below means exactly that grep found nothing; it is not a
claim that no other enforcement exists (UNVERIFIED beyond that grep).

Two numberings exist in CLAUDE.md and collide on 1, 2 and 3: the owner's clearer rules ("Rule 1: Never Assume", "Rule 2",
"Rule 2a", "Rule 3") and the numbered list "Before you write code" (1-13). Each has its own row, marked in Source.

| Rule | Source | Control | Note |
|---|---|---|---|
| Rule 1 | Owner clearer rule: Never Assume | text only | reply-lint (S3) not built |
| Rule 2 | Owner clearer rule: engage SMEs | text only | |
| Rule 2a | Owner clearer rule: Claude relays, does not interpret | text only | |
| Rule 3 | Owner clearer rule: one consolidated final output | text only | |
| Rule 1 | Before you write code: enumerate every use | text only | tool `precheck_tests.py` exists; no test enforces its use |
| Rule 2 | Before you write code: profile the data first | text only | |
| Rule 3 | Before you write code: fixtures from the table | text only | |
| Rule 4 | Before you write code: prove each new test fails on old code | text only | |
| Rule 5 | Before you write code: run it and assert the effect | text only | |
| Rule 6 | Before you write code: destructive changes need confirmation | text only | UNVERIFIED: removal tests exist (`test_ftse250_removals_specialist.py`) but were not read for enforcement of this rule |
| Rule 7 | Before you write code: complete only at the live consumer | text only | |
| Rule 8 | Before you write code: no duplicated code | text only | |
| Rule 9 | Before you write code: test before every deploy | text only | CI workflow runs the suite; not a test file |
| Rule 10 | Before you write code: code and security reviews | text only | |
| Rule 11 | Before you write code: fewer .md files | text only | |
| Rule 12 | Before you write code: separate test specialist | text only | |
| Rule 13 | Before you write code: no deploy without thorough testing | text only | |
