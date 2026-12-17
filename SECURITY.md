# Security model (hermes-onthefly v0.2)

## Trust boundary

The plugin consumes hook payloads from the Hermes host and delivers records
to sinks it does not own. That is its whole surface. The only network I/O is
one bounded JSON POST per record to the configured ntfy origin: HTTPS is
enforced outside loopback (plain http only to 127.0.0.1 or ::1), redirects
are refused, proxies are pinned out, attempts are bounded, and the request
carries only topic, title and message. It spawns no process and never writes
inside its own repository directory - the ledger path and the ntfy origin
are explicitly configured and may point anywhere else.

## Data minimization

- Records carry only allowlisted fields (record.py is the single authority;
the contract test freezes them): no tokens, no digests of prompts, no
session ids, no expiry stamps, no links, no request or run identifiers.
- The dedupe key is the derived profile label plus a 20 hex character sha256
prefix over the identity one answer covers (session key string, redacted
command, sorted pattern keys). It is opaque, non-invertible in practice, and
never embeds the raw command, the prompt or the session key verbatim.
- The closed record deliberately drops the alert display text (label,
reason, command, question): settlements are identity plus outcome only.
- The suppressed waiter never produces a closed record at all.

## File permissions and privacy

- POSIX: the ledger directory is chmod 0700 and every ledger file (including
the gate sidecar and the quarantine file) chmod 0600, best effort but on
every write path, mode preserved across atomic rewrites. The mkstemp rewrite
stays inside the same 0700 directory, so no temp file ever appears with
world-readable permissions.
- Windows: this build performs NO ACL escalation (no icacls subprocess) and
no directory-mode call; file privacy there rests on the owning user's
profile directory ACL, as documented in docs/G2H-RELATIONSHIP.md and in the
code's comments. Reviewers should not assume chmod semantics on Windows.
- The gate sidecar lock file never contains data: it is an empty advisory
lock anchor shared with the sender process.

## Cross-process safety

- The advisory gate is NON-BLOCKING on the plugin side on purpose: hook
callbacks must never block the agent loop. A contended tick fails closed
(no write, no in-memory state update, one log line), instead of waiting.
- The single in-place rewrite (the suppression increment) reloads fresh disk
state inside the gate, so the sender's status marks survive untouched; a
sent suppression notice is never resurrected or re-POSTed with a higher
count.
- The plugin never rewrites alert or closed records at all: new records are
appended as new lines under O_APPEND with fsync, so concurrent readers see
consistent complete lines even mid-append.

## Failure containment

- Every callback wraps its whole body; nothing raises into the dispatcher.
- Malformed non-sink settings keep the plugin inert (no hooks registered).
  A malformed single sink is dropped with one warning, and the other sink
  still arms the plugin.
- Malformed ledger lines quarantine exactly once to alerts.bad.jsonl and
never poison loading.
- An unreadable or missing ledger degrades to empty memory with one warning;
the feature keeps alerting (the dedupe best effort is empty), never crashes.

## What this plugin will never do

- Install, enable, restart, or reconfigure Hermes, its hooks, its launchd
services or its gateway (out of scope by design: it is a passive observer).
- Read or write Hermes configuration, secrets or credential stores.
- Talk to the network anywhere except the configured ntfy origin: no other
  endpoints, no redirect following, no proxying, no telemetry, no callbacks,
  no listener.

## Static analysis (for reviewers)

CI runs bandit with a medium severity gate over production code, plus
semgrep community rules. Accepted findings, all documented deliberately:

- bandit: four low-severity notices; the two subprocess notices (B404,
B603) in the dash scanner (a fixed-argv git ls-files invocation with no
shell and no input interpolation), and the two B105 hardcoded password
string notices on the config.py constants ENV_NTFY_TOKEN_ENV and
ENV_NTFY_TOKEN_FILE, which hold the env var NAMES of the ntfy token
settings, not secret values;
- semgrep: exactly one nosemgrep, on the ledger directory chmod call, where
0700 is the tightest sane owner-only directory mode and the rule assumes a
file (it suggests 0o644). That is a false positive, not a suppressed real
finding; any new nosemgrep marker in the tree must carry the same kind of
written justification and reviewer discussion.

There is no other bandit or semgrep finding on the production code beyond
the accepted ones above; tests are out of scope by documented choice
(their only bandit notices are invented token literals and token-named
keyword arguments: B105 and B106).

## Threat model notes for reviewers

- A malicious ledger path (settings control) could point into a sensitive
  directory: the plugin creates 0700 dirs and never deletes, but reviewers
  should treat outbox as a privileged setting (only writable by the operator).
- The same applies to ntfy_server, ntfy_topic and the token source settings:
  a malicious origin would receive alert payloads in full. Only the
  operator's config may write these settings; the token is never stored by
  the plugin, only referenced.
- The quarantine file mirrors the sender's reaper; both sides derive the
same .bad.jsonl name, so a corrupted line cannot escape the dir.
- The suppression label includes the profile name and the count only - it is
built from the derived profile label, never from payload content.
