# Walkthrough: one morning with hermes-onthefly

A short, concrete trace of what the four hooks do across a real workday, for
review before install (no install happens from this doc; the demo ledger
lives wherever outbox points).

Note for reviewers: this walkthrough intentionally shows the ledger CONTENT
shape only. No tokens, digests or session identifiers are shown, because the
plugin emits none beyond the opaque 20 hex digest.

## 1. A risky command wants approval

A gateway worker hits a shell command; the pre-approval prompt fires. The
plugin's pre_approval_request hook appends:

{"v": 1, "key": "main|e2e0a1b3c4d5e6f70891", "profile": "main",
"kind": "approval", "status": "pending", "actionable": true,
"label": "clear the delivery logs (settle hint)",
"reason": "delete old delivery logs",
"command": "rm /srv/delivery/logs/old/*",
"first_seen_iso_utc": "2026-11-24T09:14:07+00:00"}

The label comes from the description; the command is capped at 400 chars and
truncated marked if longer; the key is opaque (profile + sha256 prefix, the
session id and prompt text are NOT in it). Your chat-side sender picks this
line up and POSTs it from the ledger; the plugin itself did nothing network.

## 2. The user answers on the chat channel

The wait settles with choice=deny; post_approval_response appends a closed
record (a new line - the pending record stays byte-identical so the sender's
bookkeeping is never rewritten under it):

{"v": 1, "key": "main|e2e0a1b3c4d5e6f70891", "profile": "main",
"kind": "approval", "status": "closed", "outcome": "deny",
"closed_iso_utc": "2026-11-24T09:16:02+00:00",
"first_seen_iso_utc": "2026-11-24T09:14:07+00:00"}

No command, no description, no link in the closed record: settlements are
identity plus outcome only.

## 3. Two more risky commands within the budget window

Two more approval prompts land within the 600 second window. They alert.
The fourth one is above budget: instead of a fifth alert-like line, the
plugin writes ONE suppression record:

{"v": 1, "key": "main|2026-11-24T09:10:00+00:00|suppressed",
"profile": "main", "kind": "suppression", "status": "pending",
"first_seen_iso_utc": "2026-11-24T09:10:00+00:00",
"label": "1 further alerts suppressed for profile main, open the run
controls dashboard for the full list", "suppressed_count": 1}

Every further over-budget waiter in the same window bucket increments the
count once per key, and when the sender has already POSTed the notice its
status moves on and the count freezes (a sent notice is never resurrected
nor re-POSTed with a higher count). The suppressed waiter never gets a
closed record later: it was never alerted.

## 4. A clarify question

The agent calls the clarify tool; on_human_input_request fires with kind
clarify (the pair also sees it; the human-input branch records it once with
a clarify key). The question lands as an alert record; when the answer is
chosen, on_human_input_resolved appends the closed record with the real
outcome string, exactly like a deny. A sudo or elicitation prompt stays
silent on this pair by design: this plugin alerts approvals and clarifies only.

## 5. The daily flow, summarized

- Alert exactly once per distinct waiter; never alert a seen key again,
across restarts (the seed reloads the ledger on the first event).
- Close exactly once per alerted waiter, with the real outcome, as a new
line. Never rewrite anything the sender already handled.
- Cap the storm: budget, suppression notices counted once per key.
- Redact: nothing beyond the allowlist, keys are opaque digests, no tokens
or session ids anywhere, and the 0700 dir plus 0600 file fence on disk.

That is the whole product: four hooks, one ledger, no network, no secrets.
