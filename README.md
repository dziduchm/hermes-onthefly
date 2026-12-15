# hermes-onthefly

<p align="center">
  <img src="assets/logo.png" alt="Hermes-onthefly logo: a girl riding a neon dragonfly, the Elyyppa sigma glowing in its eye" width="360">
</p>

A hooks-only Hermes plugin that alerts your ntfy server when an agent wants
an approval decision or asks a clarify question, and again when it settles -
with budget alerting storm protection, strict redaction, and one bounded
request per alert. An optional JSONL ledger keeps the same records on disk
for a companion sender.

Status: v0.2.2, an unpublished build in a private repository (no release); see
docs/G2H-RELATIONSHIP.md for what it shares with the companion sender
repositories in ledger mode.

## What it does

The plugin registers four standard Hermes hooks and nothing else:

- pre_approval_request - a fresh approval prompt became visible (a coalesced
  follower stays silent; its leader already carries the same prompt);
- post_approval_response - that wait settled (the record gets the real
  choice: approve, deny, timeout, cancelled, ...);
- on_human_input_request - a clarify prompt became visible (the clarify kind
  only; approval double firing, sudo and elicitation stay silent by design);
- on_human_input_resolved - that wait settled (the record gets the real
  outcome string).

Every visible waiter becomes one alert record. With an ntfy destination the
record is delivered as one JSON POST (open alert; later a "Settled: ..."
notice with the real outcome; over-budget waiters become a single suppression
notice per profile and window). With a ledger outbox the same records are
appended as JSONL lines. At least one sink must resolve, or the plugin stays
inert (no hooks registered).

There is a budget: at most 3 alert records per profile per 600 seconds by
default. A waiter above the budget is not alerted; instead, ONE suppression
notice per profile and window bucket is published (counted once per key).
Waiters never get queued; hook callbacks never block the agent loop.

## What it does NOT do

- No subprocess, no shell-outs, no third-party imports. Stdlib only, and the
  plugin never writes inside its own directory.
- One network surface only: one POST per record to the configured ntfy
  origin. HTTPS is enforced for anything non-loopback, plain HTTP only for
  127.0.0.1 or ::1, redirects are refused, proxies are pinned out, attempts
  are bounded. There are no other endpoints, telemetry, or callbacks.
- Tokens are read at send time from an environment variable NAME or an
  absolute file PATH configured in settings - never a raw token in config,
  argv, or a log line. Records never carry tokens, digests, session ids or
  expiry fields; payload fields are copied per the allowlist in record.py.

## Standalone installation (ntfy)

1. Copy the plugin directory (plugin.yaml, __init__.py, config.py, hooks.py,
   record.py, alerts.py, ledger.py, notifier.py) into
   $HERMES_HOME/plugins/hermes-onthefly/.
2. Configure it under plugins.entries.hermes-onthefly.settings:

   ```yaml
   plugins:
     entries:
       hermes-onthefly:
         settings:
           ntfy_server: https://ntfy.example.net   # loopback http allowed
           ntfy_topic: hermes-approval-alerts
           profiles: [main, dev]                   # or the single "*"
           ntfy_token_env: NTFY_TOKEN_VAR          # optional, NAME of an env var
           # ntfy_token_file: /etc/ntfy/token      # optional, absolute PATH
           max_alerts_per_profile: 3
           alert_window_seconds: 600
   ```

3. Enable the plugin: `hermes plugins enable hermes-onthefly` (in the same
   HERMES_HOME), then restart or reload the gateway so the plugin loads.
4. Verify: the start banner logs one line like "hermes-onthefly ready:
   profiles=..., budget=..., delivery: ntfy://<host>/<topic>", and the next
   approval prompt produces a push on the phone.

Each Hermes profile is its own Hermes home: ~/.hermes/profiles/<name> for a
named profile, or ~/.hermes for the default profile. The plugin copy, its
settings block and the plugins enable step are all per HERMES_HOME, so a
profile that should alert needs its own copy of steps 1 to 3; the default
profile's plugin is never shared with any other profile.

Malformed non-sink settings keep the plugin inert (one warning line, no
hooks). A malformed single sink (one delivery path) is dropped with one
warning naming it, and the other sink still arms the plugin. Full matrix:
docs/CONFIG.md.

## Companion mode (ledger plus a sender)

Set outbox to an absolute JSONL ledger path (with or without an ntfy
destination). The ledger contract is shared with the companion G2H sender
repositories: cross-process lock, quarantine, prune, and the sender payload
re-check live in docs/G2H-RELATIONSHIP.md and docs/COMPATIBILITY.md; the
plugin itself never POSTs the ledger onward.

## Configuration

Settings resolve once at load and fail closed on non-sink values; values are
never printed. The full reference (tables, the fail-closed matrix, env
mirrors, profile derivation, label rules) is docs/CONFIG.md. Budget defaults
are 3 alerts per 600 seconds per profile. Environment mirrors (prefix
HERMES_WEBAPP_RUN_ALERTS_, covering outbox, profiles, ntfy server and topic,
token source keys) exist for isolated trials only and win entirely over the
settings block.

## Reading order

- docs/CONFIG.md - every setting, the fail-closed matrix, profile
  derivation, label rules.
- docs/COMPATIBILITY.md - the exact v0.23.3 and v1.0.0 hook payload contracts
  this build is coded and tested against, and what is tolerated on drift.
- docs/G2H-RELATIONSHIP.md - the shared ledger contract with the sender
  repositories, display caps, and the version pin.
- SECURITY.md - the trust and redaction model, file permissions, network
  surface, what the plugin refuses to do.
- tests/test_contract.py and tests/test_notifier.py - the hook-contract and
  ntfy-delivery test suites that freeze all of it.

## Development

```sh
python3 -m unittest discover -s tests -v
```

Python 3.11 to 3.14, standard library only, no venv required for the test
run. Linting uses ruff with the G2H pinned toolchain
(requirements-ruff.txt, hash-locked); CI in .github/workflows runs lint,
the test matrix on ubuntu and windows, the dash scan, history
gitleaks and the sast scans. macOS stays a supported platform; CI no
longer runs on it. See CONTRIBUTING.md; the dash scan is
.github/scripts/dash_scan.py (this project's prose and code never contain
em or en dashes).

## License

MIT (c) 2026 dziduchm - see LICENSE.
