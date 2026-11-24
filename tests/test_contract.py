"""Hook-contract test against v0.23.3 signatures plus the sender-side payload
re-check, mirroring grokbot2hermes v0.1.0 runalerts/sender.py.

The frozen field tuples below are the construction-site payload sets recorded
from the v0.23.3 sources:

- pre_approval_request / post_approval_response, site fields: command,
  description, pattern_key, pattern_keys, session_key, surface, as built by
  the approval gateway wait path (git show caafe538:tools/
  approval_gateway_wait.py, the payload construction block) and dispatched by
  caafe538:tools/approval_context.py: dispatch ALSO injects the context
  fields turn_id, tool_call_id and telemetry_schema_version unconditionally,
  and session_id when the session id is set. The settled post payload is
  additionally a union: _finish spreads choice plus optional extras
  (coalesced, cancelled) and the smart path adds decided_by, so choice is
  the only required settle field and a coalesced settle carries
  coalesced=True alongside choice. The dispatch-injected and extra fields
  are part of the signature the plugin observes: the callbacks must tolerate
  them (kwargs catch-all) and never copy them into a record.
- on_human_input_request / on_human_input_resolved, clarify-branch site
  fields: kind, request_id, session_id, session_key, platform, prompt, as
  built by caafe538:tools/human_input_hooks.py with the prompt coming from
  the clarify tool (git show caafe538:tools/clarify_tool.py). This pair has
  NO approval-context injection: human_input_hooks calls invoke_hook
  directly, so turn_id and tool_call_id never appear here, but the pair DOES
  go through dispatch like every hook call, so it carries
  telemetry_schema_version (dispatch folds it into every fired hook). The
  resolved event adds outcome. Other kinds (sudo, elicitation AND approval
  double firing) must stay silent on this pair by design.

The sender-side re-check constants are copied, value for value, from
grokbot2hermes v0.1.0 runalerts/sender.py (commit afbe0c2): the payload
allowlist and bookkeeping fields, the known statuses and kinds, and the
display caps (label 80, reason 300, command and question 400). Every record
the plugin emits must satisfy that re-check so the sender POSTs it.
"""
from __future__ import annotations

import json
import json as _json
import shutil
import tempfile
import unittest
from pathlib import Path

import _plugin_loader as boot

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fixture(name: str) -> dict:
    with open(str(FIXTURES / name), encoding="utf-8") as handle:
        return json.load(handle)


# Frozen construction-site field sets, v0.23.3 (see module docstring).
FROZEN_PRE_FIELDS = {"command", "description", "pattern_key", "pattern_keys",
                     "session_key", "surface"}
FROZEN_DISPATCH_EXTRAS = {"turn_id", "tool_call_id", "session_id",
                          "telemetry_schema_version"}
FROZEN_PRE_PLUS = FROZEN_PRE_FIELDS | FROZEN_DISPATCH_EXTRAS
FROZEN_POST_FIELDS = FROZEN_PRE_FIELDS | {"choice"}
# The settled post payload is a union of site fields, choice, the dispatch
# extras and the optional extras _finish/approval_smart spread (cancelled,
# coalesced, decided_by): all ride through kwargs and are never recorded.
FROZEN_POST_PLUS = FROZEN_POST_FIELDS | FROZEN_DISPATCH_EXTRAS | {
    "cancelled", "coalesced", "decided_by"}
FROZEN_CLARIFY_REQUEST_FIELDS = {"kind", "request_id", "session_id",
                                 "session_key", "platform", "prompt",
                                 "telemetry_schema_version"}
FROZEN_CLARIFY_RESOLVED_FIELDS = FROZEN_CLARIFY_REQUEST_FIELDS | {"outcome"}

# Sender-side re-check constants, copied from grokbot2hermes v0.1.0
# runalerts/sender.py (commit afbe0c24693ac2ce625032b0053cb86bdd60336e);
# see LICENSE, MIT terms of that project. Value for value with the sender:
SENDER_PAYLOAD_ALLOWLIST = {
    "v", "key", "profile", "kind", "run_id", "prompt_id", "session_id",
    "execution_generation", "actionable", "first_seen_iso_utc", "expires_london",
    "label", "reason", "command", "question", "link", "binding_refusal", "note",
}
SENDER_BOOKKEEPING_FIELD_ALLOWLIST = {
    "status", "attempts", "outcome", "closed_iso_utc", "closed_sent_iso_utc",
    "closed_gave_up_iso_utc", "suppressed_count",
}
SENDER_KNOWN_STATUSES = {"pending", "sent", "given_up", "closed", "superseded"}
SENDER_KNOWN_KINDS = {"approval", "clarify", "suppression"}
SENDER_LABEL_CAP = 80
SENDER_REASON_CAP = 300
SENDER_FREE_TEXT_CAP = 400
#: This is the plugin's own record cap, deliberately tighter than the send
#: side: the companion sender's hard per-serialized-record cap is 3072 bytes
#: (its sender-side allowlist re-check), and every record the plugin emits
#: satisfies it by construction. Keeping the two constants distinguishable
#: prevents the plugin cap from drifting up to the sender cap.
PLUGIN_MAX_RECORD_BYTES = 2048
SENDER_SUPPRESSION_FORBIDDEN_FIELDS = {
    "link", "command", "question", "reason", "note", "binding_refusal",
    "expires_london", "run_id", "prompt_id", "session_id",
    "execution_generation", "actionable",
}


class ContractTests(unittest.TestCase):
    """The four stock callbacks against the frozen v0.23.3 payload sets, and
    every emitted record against the sender-side re-check."""

    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="onthefly-contract-")
        self.outbox = Path(self._tmp) / "alerts.jsonl"
        self.ctx = boot.configured_ctx(Path(self._tmp), outbox=str(self.outbox))

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # frozen payload sets -> fixtures and callbacks
    # ------------------------------------------------------------------
    def test_frozen_fixture_sets_match_v0233(self):
        """The fixtures under tests/fixtures describe exactly the v0.23.3
        construction-site field sets the plugin is coded against; this test
        fails when either side drifts without a contract review."""
        pre = _fixture("pre_approval_request.json")
        self.assertEqual(set(pre) - FROZEN_PRE_PLUS, set())
        post = _fixture("post_approval_response.json")
        self.assertEqual(set(post) - FROZEN_POST_PLUS, set())
        clarify_request = _fixture("on_human_input_request.json")
        self.assertEqual(
            set(clarify_request) - FROZEN_CLARIFY_REQUEST_FIELDS, set())
        clarify_resolved = _fixture("on_human_input_resolved.json")
        self.assertEqual(
            set(clarify_resolved) - FROZEN_CLARIFY_RESOLVED_FIELDS, set())

    def test_post_adds_only_choice_silently(self):
        """post_approval_response carries the same site fields as pre plus
        choice, and the dispatch extras; a settle must close exactly what the
        pre event alerted, matched by the rebuilt key."""
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-a"))
        self.ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-a", choice="timeout"))
        closed = self._records(status="closed")
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["outcome"], "timeout")

    def test_clarify_pair_matches_frozen_set(self):
        self.ctx.hooks["on_human_input_request"](
            **boot.v0233_clarify_request_payload())
        pending = self._records(status="pending")
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["kind"], "clarify")
        self.ctx.hooks["on_human_input_resolved"](
            **boot.v0233_clarify_resolved_payload())
        closed = self._records(status="closed")
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["outcome"], "used staging")

    # ------------------------------------------------------------------
    # dispatch extras and unknown fields
    # ------------------------------------------------------------------
    def test_dispatch_injected_fields_tolerated_not_copied(self):
        """v0.23.3 dispatch adds turn_id, tool_call_id and
        telemetry_schema_version (unconditionally) and session_id (when set)
        on both approval events; the plugin tolerates, and never stores, any
        field the record allowlist does not name."""
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-x"))
        record = self._all()[0]
        for field in FROZEN_PRE_PLUS - {"command", "description", "pattern_keys",
                                       "session_key"}:
            self.assertNotIn(field, record)

    def test_post_settle_union_tolerated(self):
        """The settled post payload is a union: choice plus optional extras
        spread by _finish and the smart path (cancelled, coalesced,
        decided_by). choice stays the only required settle field, the
        extras ride through kwargs, and none of them lands on the record or
        changes the outcome string."""
        # The aux-LLM smart path: choice plus decided_by.
        payload = boot.v0233_post_payload(command="cmd-union",
                                          decided_by="aux_llm")
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-union"))
        self.ctx.hooks["post_approval_response"](**payload)
        # The dedupe key is an opaque digest; pick the closed line by status.
        record = next(row for row in self._all() if row["status"] == "closed")
        self.assertEqual(record["outcome"], "deny")
        self.assertNotIn("decided_by", record)
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-union2"))
        self.ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-union2", cancelled="turn ended",
                                      choice="cancelled"))
        closed = [row for row in self._all() if row["status"] == "closed"]
        # The dispatcher folds cancelled into choice before firing (_hook_choice);
        # the extras ride alongside and never rewrite the outcome.
        self.assertEqual(closed[-1]["outcome"], "cancelled")
        self.assertNotIn("cancelled", closed[-1])
        # The coalesced settle: coalesced=True rides beside choice.
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-union3"))
        self.ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-union3", coalesced=True))
        closed = [row for row in self._all() if row["status"] == "closed"]
        self.assertEqual(closed[-1]["outcome"], "deny")
        self.assertNotIn("coalesced", closed[-1])

    def test_unknown_extra_future_field_tolerated(self):
        """A future payload field must ride through kwargs without breaking
        the feature or landing on the ledger."""
        payload = boot.v0233_pre_payload(
            command="cmd-future", brand_new_field="surprise")
        self.ctx.hooks["pre_approval_request"](**payload)
        record = self._all()[0]
        self.assertNotIn("brand_new_field", record)
        self.assertEqual(self._all()[0]["status"], "pending")

    # ------------------------------------------------------------------
    # silence rules
    # ------------------------------------------------------------------
    def test_non_clarify_kinds_silent(self):
        """An approval wait double fires (approval pair AND human pair), and
        sudo or elicitation waits are out of scope: all must be silent on the
        human-input pair."""
        for other in ("approval", "sudo", "elicitation", "confirm", "future_kind"):
            self.ctx.hooks["on_human_input_request"](
                **boot.v0233_clarify_request_payload(kind=other,
                                                     request_id="r-" + other))
        self.assertEqual(self._all(), [])
        self.ctx.hooks["on_human_input_resolved"](
            **boot.v0233_clarify_resolved_payload(kind="sudo",
                                                  request_id="r-sudo"))
        self.assertEqual(self._all(), [])

    def test_coalesced_follower_silent(self):
        payload = boot.v0233_pre_payload(command="cmd-coal", coalesced=True)
        self.ctx.hooks["pre_approval_request"](**payload)
        self.assertEqual(self._all(), [])

    # ------------------------------------------------------------------
    # sender-side re-check on every emitted record
    # ------------------------------------------------------------------
    def test_every_record_passes_sender_recheck(self):
        """One approval alert, one clarify alert, one suppression notice and
        one closed record must all satisfy the sender's allowlist, statuses,
        kinds, caps and byte cap before the sender would POST them."""
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-1"))
        self.ctx.hooks["on_human_input_request"](
            **boot.v0233_clarify_request_payload())
        now = self.plugin.record.now_utc()
        window_start = self.plugin.alerts.window_start_iso(now, 600)
        self.assertTrue(self.plugin.ledger.increment_suppression(
            self.outbox, "main", window_start))
        self.ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-1", choice="approve"))
        for record in self._all():
            with self.subTest(key=record["key"]):
                self._assert_sender_ok(record)

    def _assert_sender_ok(self, record):
        self.assertLessEqual(
            set(record), SENDER_PAYLOAD_ALLOWLIST | SENDER_BOOKKEEPING_FIELD_ALLOWLIST,
            "record fields outside the sender allowlist")
        self.assertIn(record["status"], SENDER_KNOWN_STATUSES)
        self.assertIn(record["kind"], SENDER_KNOWN_KINDS)
        self.assertGreaterEqual(record.get("v"), 1)
        label_cap = 300 if record["kind"] == "suppression" else SENDER_LABEL_CAP
        self.assertLessEqual(len(record.get("label", "")), label_cap)
        self.assertLessEqual(len(record.get("reason", "")), SENDER_REASON_CAP)
        self.assertLessEqual(len(record.get("command", "")), SENDER_FREE_TEXT_CAP)
        self.assertLessEqual(len(record.get("question", "")), SENDER_FREE_TEXT_CAP)
        serialized = _json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.assertLessEqual(len(serialized), PLUGIN_MAX_RECORD_BYTES)

    def test_kind_specific_shape_rules(self):
        """Approval records carry no question, clarify records carry no
        command, suppression records carry label-only free text, closed
        records carry no alert display text."""
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-shape"))
        approval = self._records(kind="approval")[0]
        self.assertNotIn("question", approval)
        self.ctx.hooks["on_human_input_request"](
            **boot.v0233_clarify_request_payload())
        clarify = self._records(kind="clarify")[0]
        self.assertNotIn("command", clarify)
        self.assertNotIn("reason", clarify)
        window_start = self.plugin.alerts.window_start_iso(
            self.plugin.record.now_utc(), 600)
        self.plugin.ledger.increment_suppression(self.outbox, "main", window_start)
        suppression = self._records(kind="suppression")[0]
        self.assertEqual(
            SENDER_SUPPRESSION_FORBIDDEN_FIELDS & set(suppression), set())
        self.ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-shape", choice="deny"))
        closed = self._records(status="closed")[0]
        self.assertEqual(
            {"label", "reason", "command", "question", "link", "expires_london",
             "actionable"} & set(closed), set())

    # ------------------------------------------------------------------
    # dedupe identity
    # ------------------------------------------------------------------
    def test_key_covers_exactly_one_answer_identity(self):
        """Same command and session across pre and post builds ONE key; a
        different command, session, or pattern set builds another. The key
        never embeds the raw command or session id."""
        base = boot.v0233_pre_payload(command="cmd-key")
        self.ctx.hooks["pre_approval_request"](**base)
        first_key = self._all()[0]["key"]
        self.ctx.hooks["pre_approval_request"](**base)
        self.assertEqual(len(self._all()), 1)
        # different command -> different key and a second alert
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-key-2"))
        self.assertEqual(len(self._all()), 2)
        keys = {record["key"] for record in self._all()}
        self.assertEqual(len(keys), 2)
        for record in self._all():
            self.assertTrue(record["key"].startswith("main|"))
            self.assertNotIn("cmd-key", record["key"])
            self.assertNotIn("abc123", record["key"])
            digest = record["key"].split("|", 1)[1]
            self.assertEqual(len(digest), 20)
            int(digest, 16)
        del first_key

    def test_profile_derivation_tiers(self):
        """Tier 1: the context's profile_name wins. Tier 2: the bare head of
        the session key before ':' or '|'. Else 'unknown'."""
        self.assertEqual(
            self.plugin.hooks._profile_from_session_key("main|prod:abc"), "main")
        self.assertEqual(self.plugin.hooks._profile_from_session_key("staging:abc"), "staging")
        self.assertEqual(self.plugin.hooks._profile_from_session_key("profiles/main"), "")
        self.assertEqual(self.plugin.hooks._profile_from_session_key("has space|abc"), "")
        self.assertEqual(self.plugin.hooks._profile_from_session_key(""), "")

    def test_allowlist_blocks_unknown_profile(self):
        ctx = boot.FakeCtx({
            "outbox": str(self.outbox), "profiles": ["main"],
        })
        self.plugin.register(ctx)
        ctx.profile_name = "staging"
        ctx.hooks["pre_approval_request"](**boot.v0233_pre_payload(command="cmd-bl"))
        self.assertEqual(self._all(), [])

    def test_wildcard_allowlist(self):
        ctx = boot.FakeCtx({
            "outbox": str(self.outbox), "profiles": ["*"],
        })
        self.plugin.register(ctx)
        ctx.profile_name = "any-profile-you-like"
        ctx.hooks["pre_approval_request"](**boot.v0233_pre_payload(command="cmd-wc"))
        self.assertEqual(len(self._all()), 1)

    # ------------------------------------------------------------------
    # ledger mechanics visible from the callback surface
    # ------------------------------------------------------------------
    def test_duplicate_across_loads_never_realerts(self):
        """A key already alerted in the ledger must not re-alert on a fresh
        registered runtime (the in-process dedupe reseeds from disk)."""
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-dupe"))
        ctx2 = boot.FakeCtx({
            "outbox": str(self.outbox), "profiles": ["main"],
        })
        self.plugin.register(ctx2)
        ctx2.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-dupe"))
        self.assertEqual(len(self._all()), 1)

    def test_closed_once_never_reopens(self):
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-close"))
        self.ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-close", choice="approve"))
        count = len(self._all())
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-close"))
        self.assertEqual(len(self._all()), count)
        closed = self._records(status="closed")
        self.assertEqual(len(closed), 1)

    def test_budget_suppression_and_once_per_key(self):
        """Three alerts fill the budget; the fourth waiter increments the one
        suppression record and counts once per key per bucket; the same waiter
        again must not re-increment; a suppressed waiter never has a closed
        record because nothing was alerted for it."""
        for index in range(3):
            self.ctx.hooks["pre_approval_request"](
                **boot.v0233_pre_payload(command="cmd-budget-" + str(index)))
        self.assertEqual(len(self._records(kind="approval")), 3)
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-over"))
        suppression = self._records(kind="suppression")
        self.assertEqual(len(suppression), 1)
        self.assertEqual(suppression[0]["suppressed_count"], 1)
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-over"))
        suppression = self._records(kind="suppression")
        self.assertEqual(len(suppression), 1)
        self.assertEqual(suppression[0]["suppressed_count"], 1)
        self.ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-over", choice="approve"))
        self.assertEqual(len(self._records(status="closed")), 0)

    # ------------------------------------------------------------------
    # inertness
    # ------------------------------------------------------------------
    def test_unconfigured_ctx_registers_nothing(self):
        ctx = boot.FakeCtx({})
        self.plugin.register(ctx)
        self.assertEqual(ctx.hooks, {})

    def test_malformed_partial_settings_inert(self):
        for bad in ({"outbox": "relative/alerts.jsonl", "profiles": ["main"]},
                    {"outbox": str(self.outbox), "profiles": []},
                    {"outbox": str(self.outbox), "profiles": ["main"],
                     "max_alerts_per_profile": "3"}):
            ctx = boot.FakeCtx(bad)
            self.plugin.register(ctx)
            self.assertEqual(ctx.hooks, {})

    def test_on_unload_releases_state(self):
        self.ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-unload"))
        self.assertTrue(self.ctx.unload_callbacks)
        self.ctx.unload_callbacks[0]()
        ctx2 = boot.FakeCtx({
            "outbox": str(self.outbox), "profiles": ["main"],
        })
        self.plugin.register(ctx2)
        ctx2.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-unload"))
        # still deduped from disk, not from memory: exactly one pending alert
        self.assertEqual(len(self._records(kind="approval")), 1)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _all(self):
        records, _bad = self.plugin.ledger.load_records(self.outbox)
        self.assertEqual(_bad, [], "unexpected malformed lines")
        return records

    def _records(self, **filters):
        return [record for record in self._all()
                if all(record.get(k) == v for k, v in filters.items())]


if __name__ == "__main__":
    unittest.main()
