# Changelog

All notable changes to hermes-onthefly are listed here. Style follows the
conventions of the companion G2H repositories: user-facing behavior first,
internals after, contract changes called out explicitly.

## [0.1.0] - 2026-11-24

Initial version. Local-only build: git history only, no remote, no release.

- Hooks-only Hermes plugin: registers pre_approval_request,
post_approval_response, on_human_input_request (clarify branch) and
on_human_input_resolved; coalesced approval followers, non-clarify human
input kinds (approval double firing, sudo, elicitation) stay silent.
- v1 alert ledger records: allowlisted fields only, opaque dedupe keys
(profile label plus a 20 hex sha256 prefix), display caps (label 80, reason
300, command and question 400), hard 2 KB serialized record cap, closed
records appended as new lines with the real outcome and without alert
display text.
- Budget alerting storm protection: max 3 alerts per profile per 600 seconds
by default; over-budget waiters increment ONE suppression record per profile
and window bucket, counted once per key per bucket, frozen when the sender
has already moved the record's status on (never resurrected, never re-POSTed
with a higher count).
- Cross-process ledger gate shared with the sender repositories: advisory
lock on the sidecar file, NON-BLOCKING on the plugin side, contended events
fail closed with one log line (never queued, never blocking the agent loop).
- Ledger hygiene: appends with fsync, atomic rewrites with mode hardening
(0700 dir, 0600 file, POSIX modes, no ACL subprocess on Windows), malformed
lines quarantine exactly once to alerts.bad.jsonl, prune rules (14 days,
5000 records, unparseable stamps kept) applied on the suppression-increment
rewrite.
- Settings resolved once at load, fail closed, two-tier gate (manifest
settings; trial environment mirrors win entirely when present, carry no
budget knobs, and accept an optional public origin that is reserved for a
future link field and never emitted).
- Contract test suite against the v0.23.3 hook payload sets (frozen
fixtures) and the sender-side payload re-check constants (value for value
with grokbot2hermes v0.1.0), 83 tests total, stdlib only.
- CI: lint (ruff, hash-locked pins), unittest matrix (3.11 to 3.14 on
ubuntu and macos, 3.11 and 3.14 on windows), dash scan (no em or en dashes
in any tracked file), full-history gitleaks, bandit and semgrep sast, and
pip-audit against the hash-locked dev dependency set.
