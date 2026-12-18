# Changelog

All notable changes to hermes-onthefly are listed here. Style follows the
conventions of the companion G2H repositories: user-facing behavior first,
internals after, contract changes called out explicitly.

## [Unreleased]

## [0.2.4] - 2026-12-18

CI and documentation corrections that landed on main in PR #6 and PR #7
after the v0.2.3 tag (f9379d8). No code behaviour changed: no Python source
changed since v0.2.3.

- CI: PR #6 re-pinned the .gitleaksignore fingerprint commit id on both
  lines to the post-rewrite commit 7bce1f6, and updated the stale
  pre-rewrite commit citations in CHANGELOG.md and in the ci.yml gitleaks
  comment to the post-rewrite ids.
- CI: PR #7 extends the bandit scan in sast.yml (both the full report and
  the medium gate) to notifier.py, so the scan covers all seven plugin
  modules, and updates that workflow's scope comment. The accepted
  findings in sast.yml and SECURITY.md now read four low bandit notices:
  the two subprocess notices (B404, B603) in the dash scanner, and the two
  B105 notices on the config.py constants ENV_NTFY_TOKEN_ENV and
  ENV_NTFY_TOKEN_FILE, which hold the env var names of the ntfy token
  settings, not secret values.
- Docs: PR #7 also corrects the tests/ scope wording in SECURITY.md and
  the matching sast.yml comment.

## [0.2.3] - 2026-12-16

Documentation and comment corrections that landed on main in PR #4 after
the v0.2.2 tag (f7df285). No code behaviour changed.

- Docs: the README status line and the CONTRIBUTING opening line now
  name v0.2.3 and no longer describe the build by the repository's
  private state; PR #4 had first aligned them with the tagged v0.2.2
  and also deleted CONTRIBUTING's "(no public PR flow)" note.
- Docs: the trust-boundary wording in docs/G2H-RELATIONSHIP.md and
  docs/demo.md now scopes "no network" to ledger mode and names standalone
  ntfy delivery as the exception.
- Docs: SECURITY.md, the plugin.yaml ntfy_timeout_seconds description and
  docs/CONFIG.md now describe a malformed single sink as dropped with one
  warning, and CONFIG.md documents ntfy_timeout_seconds.
- Docs: the docs/demo.md suppression label matches the current label.
- Docs: the CONTRIBUTING contract-test wording matches
  docs/COMPATIBILITY.md.
- CI: the gitleaks comment in ci.yml no longer claims the history is
  linear. Comment only.

## [0.2.2] - 2026-12-15

Fixes for the first red CI run on the private mirror (run 45444238029,
pushed SHA fb7f704). No tag move: the 0.2.2 bump is the release decision
these were held for.

- Added the repository logo as assets/logo.png (1024x1024, 256-colour
  palette PNG, 0.56 MB down from the 1.69 MB source, visually lossless
  at README size) and displayed it centred at the top of the README.
  The installation file list stays runtime-only: the asset is
  documentation-only and never needed inside a plugin directory.
- Windows: the absolute-path gate (outbox ledger sink, ntfy_token_file)
  now uses pathlib's is_absolute() instead of os.path.isabs(). On Windows
  os.path.isabs() accepted bare-rooted paths like /x/alerts.jsonl until
  CPython 3.13 and rejects them since, so the gate's verdict flipped with
  the interpreter version (Windows 3.11 and 3.14 disagreed in CI);
  is_absolute() gives one answer everywhere and rejects drive-dependent
  paths. On Windows an outbox or token file must now name a drive or a UNC
  share, which the old gate never guaranteed. Recorded in docs/CONFIG.md.

Hermes v1.0.0 support, re-verified on 2026-12-11 on the real v1.0.0 loader,
hooks and a scratch gateway trial (nothing installed, published or
version-bumped): these ride with the same 0.2.2 release.

- The manifest pin widens from ">=0.23.3,<0.25" to ">=0.23.3,<1.1", so
  requires_hermes accepts v0.23.3 and v1.0.0 and rejects 1.1.0. No runtime
  code change: on v1.0.0 the plugin loader, all four hooks, the payload
  shapes and a scratch gateway trial work unchanged.
- The four ledger increment tests stamp records from the real clock
  (record.now_utc(), the contract test's convention) instead of the fixed
  2026-11-24 stamp: increment_suppression prunes against the wall clock
  (PRUNE_DAYS, 14 days), so the fixed stamp made the fresh suppression
  record arrive already pruned from 2026-12-08T12:00:00Z and two tests
  failed on the calendar, not the code. The suite scans clean of other
  wall-clock rot.
- Docs: COMPATIBILITY, CONTRIBUTING, G2H-RELATIONSHIP, the README and the
  CI header record the v1.0.0 re-check (the construction sites moved under
  approval/ in v0.23.6, same field set and injection, plus the four further
  approval sites both hosts carry and the grokbot2hermes v0.2.0 reference),
  and the README explains
  that each Hermes profile is its own Hermes home, so installs, settings
  and enabling are per profile.
- CI: the secrets job scans the complete history with a checksum-verified
  pinned gitleaks binary instead of gitleaks-action's derived range scan,
  which failed outright when the range started at the root commit and
  scanned zero commits. The full scan's only two findings are invented
  token literals inside the notifier delivery tests; they are pinned as
  exact fingerprint entries in .gitleaksignore with their reasoning, and
  anything new still fails the job.
- CI: the test matrix in .github/workflows/ci.yml drops the two
  `macos-latest` legs (Python 3.11 and 3.14). macOS hosted runners are
  the minute-heavy legs on a private mirror, so the matrix runs on
  Linux and Windows only; the ubuntu legs (3.11 to 3.14) and the
  windows legs (3.11 and 3.14) are unchanged. macOS remains a supported
  platform; CI just no longer exercises it.

## [0.2.1] - 2026-11-24

Follow-up to v0.2.0 after the contract review. The plugin stays a standalone
ntfy (plus optional ledger) installer; this release records the review fixes
and corrects two leftover doc lines.

- Per-sink drop semantics with a named warning when one sink is malformed
  and the other still resolves. Docs no longer promise whole-feature
  fail-closed for that mixed case.
- Dispatch-reality contract freeze for v0.23.3: telemetry_schema_version on
  every hook call, coalesced on the settled post pair, and the clarify
  "no dispatch injection" wording corrected.
- A small Notifier Protocol (describe plus deliver) on the pluggable
  notifier.
- parse_ntfy_origin rejects a syntactically bad port at resolution time.
- The ntfy delivery-rules line now matches the wire: POST to the bare
  ntfy_server origin with a JSON body of topic, title and message.
- 134 unit tests (stdlib only) on Python 3.13 and 3.14.

## [0.2.0] - 2026-11-24

Standalone ntfy delivery: the plugin no longer needs a companion sender to
be useful. The ledger and the companion G2H mode stay optional. Also fixes
the three v0.1 contract-review findings (W1 to W3).

- Pluggable notifier with ntfy first: one JSON POST per record (open alert,
  "Settled: <outcome> (profile)" notice, suppression notice) to the
  configured origin and topic. Transport mirrors the companion sender's
  verified constraints: https outside loopback (plain http only to
  127.0.0.1 or ::1), redirects refused, ProxyHandler({}) with proxy
  environment variables pinned out, bounded attempts (2) with short backoff
  and a timeout default of 4 seconds (cap 30).
- Token handling as a source reference, never a value: ntfy_token_env (a
  valid identifier NAME of an environment variable, wins over the file) or
  ntfy_token_file (an absolute PATH, read per send, one line, whitespace
  stripped). The token is only on the wire in the Authorization header,
  never in config, argv, records, or logs; readable-token failures degrade
  that send to one warning.
- Fail-closed sink gate: profiles plus at least one of (ntfy sink resolved)
  or (outbox absolute path). No sink, no hooks. With both sinks, every
  record takes both paths; the ledger keeps reseed/dedupe/suppression
  counting authority and the ntfy-only shape keeps best-effort memory.
- Suppression notices work standalone: the over-budget waiter counts per
  profile and window bucket in memory, and the notice label stays out of
  dashboard/run-controls vocabulary.
- New manifest settings documented (ntfy_server, ntfy_topic,
  ntfy_token_env, ntfy_token_file) and trial env mirrors extended
  (HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER, _NTFY_TOPIC, _NTFY_TOKEN_ENV,
  _NTFY_TOKEN_FILE) with a default topic "hermes-approval-alerts" on the
  mirror path only.
- Contract fixes: pre and post payloads tolerate dispatcher-injected extras
  (turn_id, tool_call_id, optional session_id) by a kwargs catch-all that
  never copies them; the settled post payload is the union (choice plus
  optional cancelled, coalesced, decided_by) and choice alone stays the
  required settle field; clarify fixtures drop turn_id (that hook fires
  with plain kwargs) and approval fixtures carry session_id. Verified
  against Hermes v0.23.3 sources; fixtures and loader updated to cite the
  sites.
- Tests: 125 tests across the contract, ledger, config and new notifier
  suites; the notifier suite drives a local loopback fake ntfy server only
  (no real network; redirect, proxy, token-source-shape and fail-closed
  matrices included). The hook-contract tests keep their frozen fixture
  sets.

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
