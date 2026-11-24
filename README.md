# hermes-onthefly

A hooks-only Hermes plugin that alerts your messaging channel when an agent
wants an approval decision or asks a clarify question, and again when it
settles - with a budget alerting storm protection, strict redaction, and no
network I/O inside the plugin itself.

Status: v0.1.0, a local-only build (no release, no install instructions for
strangers); see docs/G2H-RELATIONSHIP.md for what this shares with the
companion sender repositories.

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

For every visible waiter it appends one JSONL line to a local alert ledger
(default name alerts.jsonl) with the fields the alert needs: an opaque dedupe
key (the derived profile label plus a sha256 prefix), the profile, the kind,
status pending, the capped label (which is what a chat message would show),
and the capped reason, command or question. When the wait settles, one extra
closed record is appended with the real outcome - so a chat reader sees the
alert, and later sees it resolved, without a rewrite of anything the sender
may have already POSTed.

There is a budget: at most 3 alert records per profile per 600 seconds by
default. A waiter above the budget is not alerted; instead, ONE suppression
record per profile and window bucket is written (counted once per key), which
a sender can POST as a summary notice. Waiters never get queued: a contended
ledger fails the event closed with one log line.

## What it does NOT do

- No network access, no webhook, no credential, no secret handling of any
kind. The chat-side POSTing belongs to a separate sender process (see
docs/G2H-RELATIONSHIP.md); this plugin only writes the ledger.
- No subprocess, no shell-outs, no third-party imports. Stdlib only, and the
ledger lives outside the repo (the plugin never writes in its own directory).
- No tokens, digests, session ids or expiry fields are copied into records.
Payload fields are copied per the allowlist in record.py only.

## Configuration

Settings are resolved once at plugin load and fail closed. Configure them
under plugins.entries.hermes-onthefly.settings:

```yaml
plugins:
  entries:
    hermes-onthefly:
      settings:
        outbox: /srv/hermes/run-alerts/alerts.jsonl   # absolute path, required
        profiles: [main, dev]                          # or the single "*"
        max_alerts_per_profile: 3
        alert_window_seconds: 600
        public_url: ""                                 # reserved, see docs/CONFIG.md
        closed_label_suffix: "settle hint"             # optional
```

- outbox - absolute path of the JSONL alert ledger; missing or relative keeps
the plugin inert.
- profiles - allowed served profile names (a yaml list or one comma string);
empty keeps it inert; the single entry * allows every profile.
- public_url - reserved for a future link field; empty is the honest default
(alerts simply have no link), a malformed value keeps the plugin inert.
- max_alerts_per_profile - default 3.
- alert_window_seconds - default 600.
- closed_label_suffix - optional constant appended to alert labels.

Environment mirrors (set on a launchd/launchd-adjacent service or in a trial
shell) exist for isolated trials only and win entirely over the settings
block: HERMES_WEBAPP_RUN_ALERTS_OUTBOX and HERMES_WEBAPP_RUN_ALERTS_PROFILES
(mandatory together), HERMES_WEBAPP_RUN_ALERTS_INTERVAL (accepted and
ignored), HERMES_WEBAPP_RUN_ALERTS_PUBLIC_URL (dropped when malformed; the
rest stays enabled in a trial). Full matrix, including what turns the plugin
inert and where the profile label comes from: docs/CONFIG.md.

## Ledger, redaction, budget

Docs read in this order tell the whole story:

- docs/CONFIG.md - every setting, the fail-closed matrix, profile
derivation, label rules.
- docs/COMPATIBILITY.md - the exact v0.23.3 hook payload contracts this
build is coded and tested against, and what is tolerated on drift.
- docs/G2H-RELATIONSHIP.md - the shared ledger contract with the sender
repositories, what is deliberately absent here, and the version pin.
- SECURITY.md - the trust and redaction model, file permissions, what the
plugin refuses to do.
- tests/test_contract.py - the hook-contract test that freezes all of it.

## Development

```sh
python3 -m unittest discover -s tests -v
```

Python 3.11 to 3.14, standard library only, no venv required for the test
run. Linting uses ruff with the G2H pinned toolchain
(requirements-ruff.txt, hash-locked); CI in .github/workflows runs lint,
the test matrix on ubuntu, macos and windows, the dash scan, history
gitleaks and the sast scans. See CONTRIBUTING.md; the dash scan is
.github/scripts/dash_scan.py (this project's prose and code never contain
em or en dashes).

## License

MIT (c) 2026 dziduchm - see LICENSE.
