# Configuration reference (hermes-onthefly v0.2)

Settings resolve once at plugin load, fail closed, and are type-checked
against the manifest's config_schema. A malformed NON-SINK value (profiles,
budget, window, public origin, label suffix) keeps the feature inert; a
malformed SINK (one delivery path) drops that sink only, with one warning
naming it, and the other sink still arms the plugin - the feature goes inert
only when both sinks fail or the profile gate fails. Values are never
printed in log output (the start banner logs the derived profile list, the
budget shape, the delivery destinations and, when a sink was dropped, one
warning naming sink and reason - never a value).

## The settings block

plugins.entries.hermes-onthefly.settings in the Hermes config:

| key | type | default | behavior |
| --- | --- | --- | --- |
| profiles | list or str | [] (inert) | Allowed profile names. A yaml list of strings or one comma string; entries are stripped and deduped in order; the single entry "*" enables every profile. |
| ntfy_server | str | "" (no ntfy sink) | Origin of the ntfy server (for example https://ntfy.example.net). Must be a bare origin: scheme, host, optional port, nothing else. HTTPS is required unless the host is 127.0.0.1 or ::1 (plain http allowed there). |
| ntfy_topic | str | "" (no ntfy sink) | Topic name: 1 to 64 characters of letters, digits, underscore or hyphen. |
| ntfy_token_env | str | "" | Optional NAME of an environment variable holding an ntfy token. Must be a valid python identifier, never the token value itself. Wins over ntfy_token_file when both are set. Read at send time, used only on the wire, never logged. |
| ntfy_token_file | str | "" | Optional absolute PATH of a file holding an ntfy token (one line, trailing whitespace stripped). The same platform-absolute rule as outbox applies: a relative or drive-dependent path fails closed. Read at send time, used only on the wire, never logged. |
| ntfy_timeout_seconds | int | 4 | Per-attempt delivery timeout in seconds for each ntfy POST. An int from 1 to 30; a non-int (a string or bool fails) or an out-of-range value drops the ntfy sink with one warning at load, and the ledger sink still arms the plugin. |
| outbox | str | "" (no ledger sink) | Absolute path (for the running platform) of the JSONL alert ledger (companion mode). Relative paths are dropped rather than kept: the plugin would otherwise depend on the gateway process's working directory (and, on Windows, its current drive). |
| max_alerts_per_profile | int | 3 | Alert budget per profile per window. Values below 1 fail closed. |
| alert_window_seconds | int | 600 | Budget window in seconds. Values below 1 fail closed. |
| public_url | str | "" | Reserved for a future link field. Empty is the honest default (alerts render without any link). A value must start with http:// or https://; anything else keeps the plugin inert on the settings path (the trial mirror keeps the trial on: see the mirrors section). |
| closed_label_suffix | str | "" | Optional constant appended to alert labels in parentheses (for example a settle hint). Caps apply after the append. |
| interval | - | - | Accepted and ignored by design. It is NOT in the manifest schema: a typo'd interval cannot silently change alerting. |

## The fail-closed matrix

The plugin registers hooks and delivers only when ALL of these hold, after
type checks:

- profiles parses to a non-empty list of bare ids;
- at least one of the two sinks resolves:
  - ntfy_server and ntfy_topic both well-formed (the ntfy sink), and
  - outbox is a non-empty, platform-absolute path string (the ledger sink;
    see "What absolute path means" below).

With both sinks set, every record takes both paths (one POST plus one
ledger line). Tokens are optional: without one the request is anonymous.

These turn the plugin inert (no hooks, no writes, one warning line at load):

- profiles missing, empty, or holding non-string entries;
- max_alerts_per_profile not an int (a string or bool fails), below 1;
- alert_window_seconds not an int, below 1;
- public_url set but not http(s);
- closed_label_suffix not a string;
- both sinks unset: inert (a sinkless plugin would silently drop events), or
  both sinks set but malformed.

A configured-but-malformed SINGLE sink, with the other sink still valid, does
NOT turn the feature inert: the malformed sink is dropped and load logs one
warning naming the sink and the reason, never the value (the shipped gate's
"arm what resolves" semantics):

- ntfy_server set but not a bare origin, scheme-forbidden, a bad port, or not
  a string;
- ntfy_topic set but outside the topic grammar, or not a string;
- ntfy_token_env set but not a valid identifier, or not a string;
- ntfy_token_file set but relative or not a string;
- ntfy_timeout_seconds not an int (a string or bool fails), or outside 1 to
  30;
- outbox set but relative, or not a string.

Token sources must also resolve at load time in name only: the env NAME is
never sampled at load (the value is read per send), and the file PATH must
be absolute (same rule as outbox) but its unreadability at send time
degrades that send to one warning, not an inert plugin.

### What absolute path means

Absolute means absolute for the platform that resolves the settings, as
decided by pathlib's is_absolute(). On POSIX this is the ordinary
leading-slash shape. On Windows a usable path must name a drive or a UNC
share (for example C:\data\alerts.jsonl or \\server\share\alerts.jsonl); a
bare-rooted path such as /x/alerts.jsonl is dropped: it carries no drive,
so opening it would silently follow the gateway process's current drive,
which is exactly the working-directory dependence the fail-closed rule
exists to prevent. The earlier os.path.isabs() gate was the wrong tool:
CPython accepted bare-rooted paths on Windows through os.path.isabs() until
3.13 and rejects them since, so the sink's verdict would have flipped with
the interpreter version instead of with the setting's quality.
is_absolute() gives one answer on every supported interpreter, and
ntfy_token_file keeps the same predicate.

## Environment mirrors (isolated trials only)

The env mirrors carry the shipped run-controls gate's keys and win entirely
over the settings block when ANY one of them is present - they never merge:

- HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER - ntfy origin (loopback http
  enforced like the settings path); with no topic mirror the default topic
  is "hermes-approval-alerts";
- HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC - topic name;
- HERMES_WEBAPP_RUN_ALERTS_NTFY_TOKEN_ENV - env-var NAME holding the token;
- HERMES_WEBAPP_RUN_ALERTS_NTFY_TOKEN_FILE - absolute file PATH holding the
  token;
- HERMES_WEBAPP_RUN_ALERTS_OUTBOX - ledger path;
- HERMES_WEBAPP_RUN_ALERTS_PROFILES - comma string, required on the mirror
  path (a mirror without a profile list is ignored);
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
   thread (hook callbacks inherit the firing thread's context). Hermes
   derives it from HERMES_HOME: "default" for the standard single home, the
   profile directory name under ~/.hermes/profiles/<name>, "custom" for any
   other home location. Configure the allowlist accordingly.
2. Otherwise the bare head of the payload's session key before the first
   ":" or "|" when it looks like a bare id (non-empty, no slash, no
   whitespace, so a directory-ish string never masquerades as a profile).
3. Otherwise the literal "unknown" - which alerts only when "*" is
   configured, or when "unknown" is explicitly listed.

## Label rules

The label is the alert headline (80 characters max, truncated, real
truncations marked): the record builds it from the description (approvals)
or the question text (clarify), falling back to the command. The optional
closed_label_suffix is appended in parentheses before the cap. Settled
records announce "Settled: <outcome> (profile)" capped at 80 characters and
carry no alert display text. The suppression label (300 max) is a fixed
summary sentence naming the profile and the count.

## Delivery rules (ntfy)

One HTTP request per record, nothing else ever leaves the process:

- POST to the bare ntfy_server origin with a JSON body of topic, title and message;
- no redirects followed (a 3xx is a failed attempt), no proxies (ProxyHandler({}),
  proxy environment variables ignored), bounded attempts with short backoff
  and a configured timeout (default 4 seconds, cap 30);
- the Authorization header carries "Bearer <token>" only when a token source
  resolves and is readable - the token is read at send time from the
  configured env NAME or file PATH;
- a failed send logs one warning line (exception type only, never the body
  or headers) and never blocks the event or the ledger line.

## Load-time behavior

- Resolved settings are read once; later config edits need a plugin reload.
- On load: either one info banner (profiles, budget, destination) or one
  inert warning line. Nothing is registered when inert.
- The first event seeds the dedupe memory from the ledger when configured
  (already alerted keys never re-alert; already closed keys never close
  again); the ntfy-only shape keeps best-effort memory in the process. A
  seed failure logs one warning and uses empty memory, retrying on the next
  event.
- on_unload releases all in-memory memory; a reload reseeds from disk when
  a ledger is configured.
