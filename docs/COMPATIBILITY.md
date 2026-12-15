# Compatibility contract (hermes-onthefly against Hermes v0.23.3 and v1.0.0)

This build is coded and tested against the v0.23.3 hook payload shapes, and
the payload shapes, dispatch injection and registration surface were
re-verified unchanged on v1.0.0 (2026-12-11, on the real v1.0.0 loader). The
contract test (tests/test_contract.py) freezes the construction-site field
sets; when Hermes adds fields, the callbacks tolerate them (kwargs catch-all)
and never copy them into records, so the feature keeps working across minor
payload drift. What this build needs from the host surface fails closed.

## The approval pair

pre_approval_request and post_approval_response, construction sites in
tools/approval_gateway_wait.py (the gateway wait path builds the site payload
from the wait state) and tools/approval_context.py (which dispatches the hook
call and INJECTS the context fields turn_id, tool_call_id and
telemetry_schema_version unconditionally, plus session_id whenever the
session id is set). By v0.23.6 these two sites moved to
approval/gateway_wait.py and approval/context.py, with an unchanged shape
and an unchanged injection; the moved sites are what the v1.0.0
re-verification covered. Both hosts carry four further approval construction
sites with the same field set: on v0.23.3 at tools/approval_prompt.py (the
plugin approval transport and the MCP elicitation path, adding request_id
and request_digest extras that the kwargs catch-all tolerates and the
plugin never stores), tools/approval.py (the CLI gate), tools/approval_smart.py
and tools/file_tools_write_guards.py; on v1.0.0 at approval/prompt.py,
approval/gate.py (the CLI gate), approval/smart.py and
tools/file_tools_write_guards.py. The guards file kept its path across the
versions in this window; the other three relocated under approval/ in
v0.23.6.

Site fields (the exact set the fixtures hold):

- command, description - the redacted prompt shape;
- pattern_key, pattern_keys - the matched rule identity (pattern_keys is a
  sequence; order is normalized inside the dedupe key);
- session_key, surface - the wait's identity;
- post_approval_response additionally: choice - the settled decision string.

Dispatch extras (injected on the call, tolerated, never stored): turn_id,
tool_call_id and telemetry_schema_version are always set on the approval
pair; session_id is set only when the session id is non-empty
(approval/context.py adds it conditionally), so NO ID MAY BE ASSUMED PRESENT
on a stored record - the plugin never stores any of them. The settled post
payload is a union: _finish spreads choice plus optional extras (coalesced,
cancelled), and the aux-LLM smart path adds decided_by, so choice is the
only required settle field and the outcome string is taken from choice alone
(record builders unchanged). A coalesced follower carries coalesced: True
plus the leader's fields, and a coalesced settle may carry coalesced: True
beside choice; the plugin tolerates both and never records the extra, and it
stays silent for coalesced followers (the leader's alert already carries the
same prompt).

## The human-input pair (clarify branch only)

on_human_input_request and on_human_input_resolved, construction sites in
tools/human_input_hooks.py and tools/clarify_tool.py (the clarify tool
supplies the prompt; request_id is minted in the hooks site); by v0.23.6
the hooks site had moved to approval/human_input_hooks.py, unchanged in
shape. This pair has NO approval-context injection: human_input_hooks
calls invoke_hook directly, so turn_id and tool_call_id never exist on it
(v0.1 test fixtures once carried turn_id here by mistake; that was
corrected - only the approval pair receives those context ids). The pair
IS dispatched like every hook call though, so telemetry_schema_version
arrives on it: the clarify frozen sets include it, and the callbacks
tolerate it like any other extra.

Clarify-branch site fields (the exact set the fixtures hold):

- kind: "clarify" - the only handled kind;
- request_id, session_id, session_key, platform - the request identity;
- prompt - the question text;
- on_human_input_resolved additionally: outcome - the settled answer string.

Silence rules on this pair (by design, tested): kind "approval" (each
approval wait double fires on both pairs - the approval pair records it once
with the approval key), kind "sudo", kind "elicitation", and any future kind
stay silent here. This plugin supports the clarify branch only.

## Registration surface (v0.23.3, re-verified on v1.0.0)

- Hooks are registered through ctx.register_hook(name, callback) with the
four exact names listed in the manifest's provides_hooks; unknown names are
only warned about by the host and then never fire, so the names in
plugin.yaml must stay in sync with the code (HOOKS in hooks.py).
- ctx.on_unload(callback) releases in-memory state at unload or force reload.
- ctx.get_config(key, default) reads the resolved settings subtree; the
manifest's config_schema types are the source of truth for the settings
matrix in docs/CONFIG.md (str, int, list are the only types used).
- ctx.profile_name is read at callback time on the firing thread; it may be
empty in contexts without a profile var, and the session-key fallback tier
covers those (docs/CONFIG.md).
- Callbacks must never raise into the dispatcher: every callback wraps its
whole body and logs at most one warning per refused event.

## Version pin

manifest_version: 2 and api_version: 1; requires_hermes ">=0.23.3,<1.1", so
the pin accepts v0.23.3, v0.23.4, v0.23.5, v0.23.6, v1.0.0 and any 1.0.x,
and rejects 1.1.0. Of the in-range released versions, v0.23.4 and v0.23.5
carry byte-identical hook sites to v0.23.3, and v0.23.6 carries the
approval/ layout that v1.0.0 kept (verified against the tagged trees,
2026-12-11); other in-range versions would run unverified. The plugin
calls nothing else from the host API. The v0.23.3 payload shapes above are
re-recorded in tests/fixtures/*.json and frozen in tests/test_contract.py,
and on v1.0.0 they were re-verified the same (same fields, same injection,
same registration surface, same PluginContext API); the frozen sets must
change together with any requires_hermes bump, deliberately, in a reviewed
commit.
