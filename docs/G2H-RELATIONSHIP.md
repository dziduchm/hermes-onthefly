# Relationship to the G2H sender repositories

hermes-onthefly shares its ledger contract with the chat-side sender
repositories (the "G2H" family: grokbot2hermes v0.1.0 and its successors).
The sender POSTs ledger alerts to a messaging platform; this plugin produces
the ledger. In ledger mode the split is deliberate: the plugin only writes
the ledger, with no network and no credentials on its side, and the sender
never touches Hermes hooks. Standalone ntfy delivery (README) is the one
exception: there the plugin itself makes a single POST per record with the
configured token.

## The shared contract (single source of truth)

The v1 alert ledger record, fixed contract items (as implemented by the
G2H v0.1.0 sender's payload re-check, runalerts/sender.py):

- One JSON object per line; record version v at least 1.
- Field allowlist union: v, key, profile, kind, run_id, prompt_id,
session_id, execution_generation, actionable, first_seen_iso_utc,
expires_london, label, reason, command, question, link, binding_refusal,
note; plus bookkeeping fields: status, attempts, outcome, closed_iso_utc,
closed_sent_iso_utc, closed_gave_up_iso_utc, suppressed_count. The plugin
emits only these; anything else a future sender must add stays sender-side.
- Kinds: approval, clarify, suppression. Statuses: pending, sent, given_up,
closed, superseded.
- Display caps: label 80, reason 300, command 400, question 400; suppression
  labels cap at 300. The per-serialized-record cap has two distinct values:
  this plugin caps its own records at 2048 bytes (PLUGIN_MAX_RECORD_BYTES in
  tests/test_contract.py), while the sender's hard cap is 3072 bytes; every
  record the plugin emits satisfies the sender cap by construction, and the
  two constants stay distinguishable so the plugin cap cannot drift up to the
  sender cap unnoticed.
- Dedupe keys: profile + "|" + 20 hex characters (approval and clarify);
profile + "|" + window start + "|suppressed" for suppression notices.
- Prune rules the plugin preserves on its rewrites: records older than 14
days (first_seen for open records, closed time for closed records, unparseable
stamps never pruned), at most 5000 records total, oldest dropped first.
- Cross-process ledger gate: advisory LOCK on the sidecar file (outbox path
plus .lock, 0600 inside the 0700 ledger dir). The sender holds the same gate
bounded for its whole load and mutate tick; the plugin takes it NON-BLOCKING
(callbacks must never wait). Contention fails the event closed with one log
line, never queues.
- Corruption reaper: malformed non-object lines quarantine once to
alerts.bad.jsonl next to the ledger (the same derivation on both sides);
the sender reaps the same file the same way.
- File hardening: ledger dir 0700, ledger file 0600, mode preserved across
rewrites. On Windows both sides rely on the user profile directory ACL; the
plugin performs no ACL subprocess escalation (SECURITY.md).

## What the plugin deliberately does NOT emit

By design (the emitter that used to ship inside the private webapp layer
carried more; this hooks-only plugin keeps a leaner, private-data-freer
contract; a sender that supports those fields simply never sees them):

- expires_london - the London-time expiry stamp (no tz dependency here);
- link - the dashboard link (public_url is reserved, empty, and not emitted);
- run_id, prompt_id, session_id, execution_generation, binding_refusal,
note - work context identity fields, whose absence is the redaction win:
nothing that could correlate to a private session id leaves the machine
beyond the opaque 20 hex digest of the dedupe key;
- minted secrets of any kind, and raw payload fields beyond the allowlist.

## Where this repo sits in the fleet

- grokbot2hermes (public, v0.2.0) - the chat-side sender: reads this ledger,
takes the gate, POSTs, marks statuses. Its payload re-check REJECTS unknown
fields, which is why the allowlists above must stay value-for-value equal.
- hermes-onthefly (this repo) - the hooks-only producer: v0.23.3 and v1.0.0
hook contracts in (the same shapes, re-verified on both), allowlisted
ledger lines out.
- A private webapp layer carries the shipped run-controls dashboard and
gates; if its emitter is later ported, this repo's record builder is the
contract to extend (not to fork).

Pin honesty: the constants in tests/test_contract.py and the shapes in
record.py were written against grokbot2hermes v0.1.0 at commit afbe0c2 and
Hermes at commits caafe538 (v0.23.3 API) and d67bb61 (the emitter that was
ported). If either moves, docs/COMPATIBILITY.md is the file to re-check
first, then the fixtures, then the code - in that order, deliberately.

Re-check log: on 2026-12-11 the host surface was re-verified unchanged on
Hermes v1.0.0 (tag v1.0.0, commit 2e0157d): the four hook names, the payload
shapes from the moved construction sites (approval/gateway_wait.py,
approval/context.py, approval/human_input_hooks.py), the dispatch injection
and the registration surface, plus the sender-side constants, with no value
changed. Both hosts carry four further approval sites with the same field
set: on v0.23.3 at tools/approval_prompt.py, tools/approval.py,
tools/approval_smart.py and tools/file_tools_write_guards.py, on v1.0.0 at
approval/prompt.py, approval/gate.py, approval/smart.py and
tools/file_tools_write_guards.py (the first three relocated under approval/
by v0.23.6), and the manifest pin was widened to >=0.23.3,<1.1 for v1.0.0.
