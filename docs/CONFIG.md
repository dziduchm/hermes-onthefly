# Configuration reference (hermes-onthefly v0.1)

Settings resolve once at plugin load, fail closed, and are type-checked
against the manifest's config_schema. Anything malformed keeps the feature
inert; values are never printed in log output (the start banner logs the
derived profile list, the budget shape and the ledger path).

## The settings block

plugins.entries.hermes-onthefly.settings in the Hermes config:

| key | type | default | behavior |
| --- | --- | --- | --- |
| outbox | str | "" (inert) | Absolute path of the JSONL alert ledger. Relative paths fail closed: the plugin would otherwise depend on the gateway process's working directory. |
| profiles | list or str | [] (inert) | Allowed profile names. A yaml list of strings or one comma string; entries are stripped and deduped in order; the single entry "*" enables every profile. |
| max_alerts_per_profile | int | 3 | Alert budget per profile per window. Values below 1 fail closed. |
| alert_window_seconds | int | 600 | Budget window in seconds. Values below 1 fail closed. |
| public_url | str | "" | Reserved for a future link field. Empty is the honest default (alerts render without any link). A value must start with http:// or https://; anything else keeps the plugin inert on the settings path. |
| closed_label_suffix | str | "" | Optional constant appended to alert labels in parentheses (for example a settle hint). Caps apply after the append. |
| interval | - | - | Accepted and ignored by design. It is NOT in the manifest schema: a typo'd interval cannot silently change alerting. |

## The fail-closed matrix

The plugin registers hooks and writes the ledger only when BOTH of these
hold, after type checks:

- outbox is a non-empty absolute path string;
- profiles parses to a non-empty list of bare ids.

Everything else in this table also turns the plugin inert (no hooks, no
ledger writes, one warning line at load):

- outbox missing, empty, relative, or not a string;
- profiles missing, empty, or holding non-string entries;
- max_alerts_per_profile not an int (a string or bool fails), below 1;
- alert_window_seconds not an int, below 1;
- public_url set but not http(s);
- closed_label_suffix not a string.

## Environment mirrors (isolated trials only)

The env mirrors carry the shipped run-controls gate's keys and win entirely
over the settings block when ANY one of them is present - they never merge:

- HERMES_WEBAPP_RUN_ALERTS_OUTBOX (required with profiles) - ledger path;
- HERMES_WEBAPP_RUN_ALERTS_PROFILES (required with outbox) - comma string;
- HERMES_WEBAPP_RUN_ALERTS_INTERVAL - accepted and ignored;
- HERMES_WEBAPP_RUN_ALERTS_PUBLIC_URL - optional; dropped when malformed,
  and the trial STAYS enabled (alerts render without a link), matching the
  shipped gate's trial semantics.

Trial budgets stay at defaults (3 per 600 seconds). They exist for isolated
trials because a managed service can regenerate its environment: the
settings block is the durable path.

## Profile derivation

Every alert and closed record carries a profile label, derived per event:

1. The active profile name from the plugin context, read on the firing
thread (hook callbacks inherit the firing thread's context).
2. Otherwise the bare head of the payload's session key before the first
":" or "|" when it looks like a bare id (non-empty, no slash, no
whitespace, so a directory-ish string never masquerades as a profile).
3. Otherwise the literal "unknown" - which alerts only when "*" is
configured, or when "unknown" is explicitly listed.

## Label rules

The label is the alert headline (80 characters max, truncated, real
truncations marked): the record builds it from the description (approvals)
or the question text (clarify), falling back to the command. The optional
closed_label_suffix is appended in parentheses before the cap. The
suppression label (300 max) is a fixed summary sentence naming the profile
and the count.

## Load-time behavior

- Resolved settings are read once; later config edits need a plugin reload.
- On load: either one info banner (profiles, budget, ledger path) or one
inert warning line. Nothing is registered when inert.
- The first event seeds the dedupe memory from the ledger (already alerted
keys never re-alert; already closed keys never close again). A seed failure
logs one warning and uses empty memory, retrying on the next event.
- on_unload releases all in-memory memory; a reload reseeds from disk.
