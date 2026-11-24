"""The four stock hook callbacks for hermes-onthefly.

Fail closed per event: every callback wraps its whole body, logs at most one
warning line per refused event, and never raises into the dispatcher. Payload
fields arrive as keyword arguments with unknown extras tolerated (``**kw``),
so a benign extra field on a future payload cannot break the feature, while
nothing outside the record allowlist can be copied into a record.

The event model: these are hooks, not polls. Each event is one waiter; there
is no next tick to retry on. When the ledger gate is contended the event's
ledger delivery fails with one warning (fail closed, never queued, never
spammed), and when the ntfy notifier is configured its own bounded delivery
gives up per record with one warning. The alert budget still prevents
storms: every key over budget increments the one suppression record for its
profile and window bucket instead of alerting.

Delivery sinks are independent and at least one is configured at load (the
optional ledger outbox, and/or the ntfy notifier). A record lands on the
ledger when an outbox is set (one append under the cross-process gate) and
is published when a notifier is set (one bounded send). The in-memory
dedupe marks the event observed when AT LEAST ONE sink accepted it, so a
partial failure still closes the event exactly once; hooks fire once per
waiter anyway, and the in-memory marking exists so a re-registered duplicate
payload or a duplicate settle can never re-alert or re-post.

One thread-shape note: callback bodies serialize under the runtime lock (the
ledger gate serializes cross-process, this lock the plugin's own threads).
Notifier I/O happens inside that lock on purpose, to keep at-most-once
delivery, and it is bounded per record by the notifier's own attempts and
timeout budget, so a wedged server cannot hold the lock indefinitely.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from . import alerts, config, ledger, record
from .notifier import Notifier, NtfyNotifier

LOG = logging.getLogger("hermes-onthefly")

#: The exact hook names, in registration order.
HOOKS = (
    "pre_approval_request",
    "post_approval_response",
    "on_human_input_request",
    "on_human_input_resolved",
)

#: The payload kind handled on the human-input pair. Every other kind stays
#: silent on purpose: an approval wait fires BOTH this pair and the approval
#: pair (double firing), and sudo or elicitation requests are out of scope
#: by design (see docs/COMPATIBILITY.md).
KIND_HANDLED = record.KIND_CLARIFY

_SESSION_KEY_SPLIT = re.compile(r"[:|]")


@dataclass
class Runtime:
    """Per-load callback runtime: the resolved config, the optional notifier,
    the in-memory dedupe and budget bookkeeping, and the threading lock that
    serializes callback bodies (the ledger gate serializes cross-process;
    this lock serializes the plugin's own threads, since hooks can fire
    concurrently from agent threads). ``warn_logged`` dedupes warning lines
    to at most one per problem kind, because a contended event cannot
    retry."""

    cfg: config.Config
    notifier: Optional[Notifier] = None
    alerted: set = field(default_factory=set)
    closed: set = field(default_factory=set)
    context: dict = field(default_factory=dict)
    budget: alerts.BudgetState = field(default_factory=alerts.BudgetState)
    lock: threading.Lock = field(default_factory=threading.Lock)
    _seeded: bool = False
    _seed_fail_logged: bool = False
    warn_logged: set = field(default_factory=set)

    def seed(self) -> None:
        """Rebuild the dedupe memory from the ledger once per load, before
        the first event: keys already alerted never re-alert, keys already
        closed never close again. Skipped entirely when no outbox is
        configured (standalone notifier mode keeps and rebuilds its
        in-process memory only). A failure leaves empty memory (the shipped
        emitter's same fail-open-but-logged behavior) and retries on the
        next event; the load itself never fails because of it."""
        if self._seeded:
            return
        if self.cfg.outbox is None:
            self._seeded = True
            return
        try:
            alerted, closed, context = ledger.load_state(self.cfg.outbox)
        except Exception as exc:  # noqa: BLE001 - never raise into the dispatcher
            if not self._seed_fail_logged:
                self._seed_fail_logged = True
                LOG.warning("hermes-onthefly: ledger seed refused, memory empty: %s",
                            type(exc).__name__)
            return
        self._seeded = True
        self.alerted.update(alerted)
        self.closed.update(closed)
        self.context.update(context)
        LOG.info("hermes-onthefly: seeded: %d alerted, %d closed keys", len(alerted),
                 len(closed))

    def _warn_once(self, kind: str, message: str) -> None:
        if kind in self.warn_logged:
            return
        self.warn_logged.add(kind)
        LOG.warning("hermes-onthefly: %s", message)

    def profile_for(self, profile_source, payload: dict) -> str:
        """The derived profile label, in order of trust: the active profile
        name read on the firing thread (the hook context inherits the firing
        thread's context), else the bare head of the payload's session key
        before the first ``:`` or ``|`` when it looks like a bare id, else
        ``unknown``."""
        try:
            name = str(profile_source() or "").strip()
        except Exception:  # noqa: BLE001 - broken lookup must not break the event
            name = ""
        if not name:
            name = _profile_from_session_key(payload.get("session_key"))
        return name or "unknown"

    def allowed(self, profile: str) -> bool:
        """The allowlist check: the single ``*`` id allows every profile."""
        return config.WILDCARD_PROFILE in self.cfg.profiles or profile in self.cfg.profiles

    def _alert_flow(self, profile: str, key: str, now: datetime, build) -> None:
        """Shared pre-event flow: dedupe, budget, build, then both delivery
        sinks, then in-memory bookkeeping when at least one sink accepted.
        On a contended ledger nothing lands there and one warning is logged
        (fail closed: events cannot retry); a notifier failure logs one
        warning of its own and leaves the event unmarked unless the ledger
        accepted."""
        with self.lock:
            if key in self.closed or key in self.alerted:
                return
            verdict, window_start = alerts.budget_decision(
                self.budget, profile, key, now,
                self.cfg.max_alerts_per_profile, self.cfg.alert_window_seconds)
            if verdict != alerts.VERDICT_ALERT:
                if verdict == alerts.VERDICT_SUPPRESS:
                    self._suppression_flow(profile, key, window_start)
                return
            built = build(key, now)
            landed = False
            if self.cfg.outbox is not None:
                if ledger.append_record(self.cfg.outbox, built):
                    landed = True
                else:
                    self._warn_once(
                        "append-busy",
                        "ledger busy: alert not appended (fail closed, key unalerted)")
            if self.notifier is not None:
                # deliver() logs exactly one warning on failure and never
                # raises; a False simply leaves this sink out of `landed`.
                if self.notifier.deliver(built):
                    landed = True
            if landed:
                self.alerted.add(key)
                self.context[key] = built
                self.budget.mark_alert(profile, now)

    def _suppression_flow(self, profile: str, key: str, window_start: str) -> None:
        """The over-budget branch: the ONE suppression notice per profile and
        window bucket, incremented durably on the ledger when an outbox is
        configured (the fresh disk state wins, so a sender-marked status is
        never resurrected), and published to the notifier afterwards (its
        count then matches the ledger). With no outbox, the standalone
        notifier mode counts distinct keys per bucket in memory."""
        if self.cfg.outbox is not None:
            landed = ledger.increment_suppression(self.cfg.outbox, profile, window_start)
            if landed:
                self.budget.mark_suppressed(profile, window_start, key)
                if self.notifier is not None:
                    durable = self._fresh_suppression(profile, window_start)
                    if durable is not None:
                        self.notifier.deliver(durable)
                    else:
                        self._warn_once(
                            "suppress-notify-skip",
                            "suppression notice not published (durable record "
                            "not found after write)")
            else:
                self._warn_once(
                    "suppress-busy",
                    "suppression notice not written (ledger busy): waiter "
                    "stays unalerted and uncounted")
        elif self.notifier is not None:
            count = self.budget.count_suppressed(profile, window_start, key)
            if count:
                self.notifier.deliver(
                    alerts.build_suppression_record(profile, window_start, count))

    def _fresh_suppression(self, profile: str, window_start: str) -> Optional[dict]:
        """Read back the suppression record just written for the ledger, so
        the notifier's published count exactly matches the durable state. Any
        read failure skips the publish (the ledger record is the source of
        truth and is already safe)."""
        if self.cfg.outbox is None:
            return None
        try:
            skey = alerts.suppression_key(profile, window_start)
            records, _bad = ledger.load_records(self.cfg.outbox)
        except Exception:  # noqa: BLE001 - a publish must never break the tick
            return None
        for candidate in records:
            if candidate.get("key") == skey:
                return candidate
        return None

    def _close_flow(self, profile: str, key: str, outcome: Any) -> None:
        """Shared post-event flow: exactly one closed record per previously
        alerted key, appended as a new line with the real outcome (never a
        rewrite of a record the sender may have already advanced), and
        published to the notifier when it is configured. Fires only for keys
        loaded or alerted in this process; a suppressed waiter was never
        alerted, so it gets no closed record. The event closes in memory
        when at least one sink accepted it."""
        with self.lock:
            if key in self.closed:
                return
            source = self.context.get(key)
            if source is None:
                return
            closed_record = record.build_closed_record(source, outcome, record.now_utc())
            ledger_ok = False
            if self.cfg.outbox is not None:
                if ledger.append_record(self.cfg.outbox, closed_record):
                    ledger_ok = True
                else:
                    self._warn_once(
                        "close-append-busy",
                        "ledger busy: closed record not appended (fail closed)")
            notify_ok = False
            if self.notifier is not None:
                notify_ok = self.notifier.deliver(closed_record)
            if ledger_ok or notify_ok:
                self.closed.add(key)
                self.context.pop(key, None)
                self.alerted.discard(key)

    def pre_approval(self, profile_source, payload: dict) -> None:
        """A fresh approval prompt became visible. A coalesced follower stays
        silent: the leader's alert already carries the same prompt."""
        if payload.get("coalesced"):
            return
        self.seed()
        profile = self.profile_for(profile_source, payload)
        if not self.allowed(profile):
            return
        key = record.approval_key(profile, payload.get("session_key", ""),
                                  payload.get("command", ""),
                                  payload.get("pattern_keys") or ())
        self._alert_flow(profile, key, record.now_utc(), lambda key2, moment:
                         record.build_approval_record(
                             profile, key2, moment, str(payload.get("command", "") or ""),
                             str(payload.get("description", "") or ""),
                             suffix=self.cfg.closed_label_suffix))

    def post_approval(self, profile_source, payload: dict) -> None:
        """The approval wait settled: append the one closed record with the
        real choice (approve, deny, timeout, cancelled, ...)."""
        self.seed()
        profile = self.profile_for(profile_source, payload)
        if not self.allowed(profile):
            return
        key = record.approval_key(profile, payload.get("session_key", ""),
                                  payload.get("command", ""),
                                  payload.get("pattern_keys") or ())
        self._close_flow(profile, key, payload.get("choice"))

    def human_request(self, profile_source, payload: dict) -> None:
        """A clarify prompt became visible. Other kinds stay silent: an
        approval wait double fires with the approval pair, and sudo or
        elicitation waits are out of scope by design."""
        if payload.get("kind") != KIND_HANDLED:
            return
        self.seed()
        profile = self.profile_for(profile_source, payload)
        if not self.allowed(profile):
            return
        key = record.clarify_key(profile, payload.get("session_key", ""),
                                 payload.get("request_id", ""))
        self._alert_flow(profile, key, record.now_utc(), lambda key2, moment:
                         record.build_clarify_record(
                             profile, key2, moment, str(payload.get("prompt", "") or ""),
                             suffix=self.cfg.closed_label_suffix))

    def human_resolved(self, profile_source, payload: dict) -> None:
        """The clarify wait settled: append the one closed record with the
        real outcome string."""
        if payload.get("kind") != KIND_HANDLED:
            return
        self.seed()
        profile = self.profile_for(profile_source, payload)
        if not self.allowed(profile):
            return
        key = record.clarify_key(profile, payload.get("session_key", ""),
                                 payload.get("request_id", ""))
        self._close_flow(profile, key, payload.get("outcome"))


def _profile_from_session_key(session_key: Any) -> str:
    """The bare head of a session key before the first ``:`` or ``|``, when it
    looks like a bare id (no slash, no whitespace, non-empty); empty for a
    path-shaped or whitespace-bearing head, which is a directory reference and
    never a served profile id."""
    text = str(session_key or "").strip()
    if not text:
        return ""
    head = _SESSION_KEY_SPLIT.split(text, 1)[0].strip()
    if not head or "/" in head or any(character.isspace() for character in head):
        return ""
    return head


def register(ctx) -> None:
    """Load-time entry point: resolve settings once, register the four hook
    callbacks plus the on_unload teardown when configured, or log one inert
    line and register nothing when the plugin is unconfigured or malformed.
    Never raises: a partially registered callback set is unloaded wholesale by
    the manager on any load failure, and every callback guards its own body."""
    try:
        cfg = config.resolve_config(ctx.get_config)
    except Exception as exc:  # noqa: BLE001 - never break the plugin load
        LOG.warning("hermes-onthefly stays inert: settings read refused (%s)",
                    type(exc).__name__)
        return
    if cfg is None:
        LOG.warning("hermes-onthefly stays inert: set a non-empty profiles "
                    "allowlist and at least one delivery sink (an absolute "
                    "outbox path, or a valid ntfy server and topic) to enable")
        return
    for note in cfg.dropped_sinks:
        LOG.warning("hermes-onthefly: %s; the configured remaining sink "
                    "(if any) still arms", note)
    runtime = Runtime(cfg, notifier=NtfyNotifier(cfg.ntfy) if cfg.ntfy else None)

    def profile_source():
        """The active profile name via the plugin context, read at callback time
        on the firing thread; the callback's context inherits the firing thread's
        HERMES_HOME contextvar."""
        try:
            return getattr(ctx, "profile_name", "")
        except Exception:  # noqa: BLE001 - a broken context read never breaks an event
            return ""

    def guarded(body):
        """One fail-closed wrapper per callback: never raises, at most one
        warning line per refused event, extra unknown payload fields tolerated
        via ``**payload``."""

        def handler(**payload):
            try:
                body(profile_source, payload)
            except Exception as exc:  # noqa: BLE001 - observability never breaks a prompt
                LOG.warning("hermes-onthefly: %s event refused: %s",
                            body.__name__, type(exc).__name__)

        return handler

    bodies = {
        "pre_approval_request": runtime.pre_approval,
        "post_approval_response": runtime.post_approval,
        "on_human_input_request": runtime.human_request,
        "on_human_input_resolved": runtime.human_resolved,
    }
    for hook_name in HOOKS:
        ctx.register_hook(hook_name, guarded(bodies[hook_name]))
    ctx.on_unload(unload_for(runtime))

    sinks = []
    if cfg.outbox is not None:
        sinks.append("ledger at " + str(cfg.outbox))
    if runtime.notifier is not None:
        sinks.append(runtime.notifier.describe())
    wildcard = " (or the single * for all profiles)" \
        if config.WILDCARD_PROFILE in cfg.profiles else ""
    LOG.info("hermes-onthefly ready: profiles=%s%s, budget=%d alerts per %ds, "
             "delivery: %s", ", ".join(cfg.profiles), wildcard,
             cfg.max_alerts_per_profile, cfg.alert_window_seconds,
             " and ".join(sinks))


def unload_for(runtime: Runtime):
    """The on_unload callback factory: release the in-memory bookkeeping so a
    force reload never inherits stale dedupe or budget state."""

    def unload():
        with runtime.lock:
            runtime.alerted.clear()
            runtime.closed.clear()
            runtime.context.clear()
            runtime.budget.alert_times.clear()
            runtime.budget.suppressed_seen.clear()
        LOG.info("hermes-onthefly: unloaded, in-memory state released")

    return unload
