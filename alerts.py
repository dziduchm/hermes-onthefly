"""In-memory alert budget and the suppression window for hermes-onthefly.

Ported 1:1 from the shipped run-controls emitter's budget semantics: at most
``max_alerts_per_profile`` alert records inside one ``alert_window_seconds``
window per profile; a waiter above the budget is not alerted and instead
increments the ONE suppression record for its profile and window bucket,
counted exactly once per key per bucket. All state here is memory only: a
process restart resets it, and the suppression record in the ledger is the
durable trail. The ledger write itself lives in ledger.py; this module is
pure computation plus one small state holder.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .record import (
    KIND_SUPPRESSION,
    RECORD_VERSION,
    STATUS_PENDING,
    SUPPRESS_LABEL_CHAR_CAP,
    _cap,
)

#: The fixed key suffix of a suppression record (not the kind name): sender
#: and display tooling match on the key shape ``profile|<window-start>|suppressed``.
SUPPRESS_KEY_SUFFIX = "suppressed"

VERDICT_ALERT = "alert"
VERDICT_SUPPRESS = "suppress"
VERDICT_COUNTED = "counted"


@dataclass
class BudgetState:
    """Per-process budget memory. ``alert_times``: profile id -> deque of alert
    timestamps inside the window, kept to one window's depth. ``suppressed_seen``:
    profile id -> (window start iso, set of keys already counted as suppressed in
    that bucket) so an overflow waiter counts exactly once per bucket. Both reset
    on restart; the ledger record is the durable trail."""

    alert_times: dict = field(default_factory=dict)
    suppressed_seen: dict = field(default_factory=dict)

    def mark_alert(self, profile: str, moment: datetime) -> None:
        """Record one landed alert for the budget window."""
        self.alert_times.setdefault(str(profile), deque()).append(moment)

    def mark_suppressed(self, profile: str, window_start: str, key: str) -> bool:
        """Record that *key* counted in this window bucket. Returns False when the
        bucket entry is gone (a stale bucket), true otherwise."""
        counted = self.suppressed_seen.get(str(profile))
        if not (isinstance(counted, tuple) and counted[0] == window_start):
            return False
        counted[1].add(key)
        return True

    def count_suppressed(self, profile: str, window_start: str, key: str) -> int:
        """Standalone-mode twin of ``mark_suppressed``: adds *key* to this
        window bucket and returns the bucket's running distinct-key count,
        which is the suppression notice's displayed count (one per key per
        bucket). Returns 0 for a stale bucket, where no notice is due."""
        counted = self.suppressed_seen.get(str(profile))
        if not (isinstance(counted, tuple) and counted[0] == window_start):
            return 0
        counted[1].add(key)
        return len(counted[1])


def window_start_iso(now: datetime, window_seconds: int) -> str:
    """The window bucket the moment falls in, floored by UTC epoch seconds, so
    the suppression dedupe key is stable within a bucket and turns over on
    its own."""
    window = max(1, int(window_seconds))
    bucket = (int(now.timestamp()) // window) * window
    return datetime.fromtimestamp(bucket, timezone.utc).replace(microsecond=0).isoformat()


def suppression_key(profile: str, window_start: str) -> str:
    """The suppression record key: profile, the bucket's window start iso, then
    the fixed suffix."""
    return "|".join((str(profile or ""), window_start, SUPPRESS_KEY_SUFFIX))


def build_suppression_record(profile: str, window_start: str, count: int) -> dict:
    """The one suppression notice per profile and window bucket, a fixed shape:
    label-only free text (no link, no command, no question, no reason) so the
    sender's allowlisted payload re-check accepts and POSTs it like any alert."""
    label = (str(count) + " further alerts suppressed for profile " + str(profile)
             + " in this budget window")
    return {
        "v": RECORD_VERSION,
        "key": suppression_key(profile, window_start),
        "profile": str(profile or ""),
        "kind": KIND_SUPPRESSION,
        "status": STATUS_PENDING,
        "first_seen_iso_utc": window_start,
        "label": _cap(label, SUPPRESS_LABEL_CHAR_CAP),
        "suppressed_count": max(0, int(count)),
    }


def budget_decision(state: BudgetState, profile: str, key: str, now: datetime,
                    max_alerts: int, window_seconds: int) -> tuple:
    """One budget decision: ``("alert", None)`` when under budget; otherwise a
    suppression verdict. Above budget the first overflow waiter per bucket gets
    ``("suppress", window_start)`` and the caller increments the suppression
    record then marks the key seen via ``mark_suppressed``; a key already counted
    in the current bucket gets ``("counted", window_start)`` and must not
    re-increment. Pure: no ledger I/O, no clock reads."""
    profile_id = str(profile)
    recent = state.alert_times.setdefault(profile_id, deque())
    horizon = now - timedelta(seconds=window_seconds)
    while recent and recent[0] < horizon:
        recent.popleft()
    if len(recent) < max(1, int(max_alerts)):
        return VERDICT_ALERT, None
    window_start = window_start_iso(now, window_seconds)
    counted = state.suppressed_seen.get(profile_id)
    if not (isinstance(counted, tuple) and counted[0] == window_start):
        # First overflow of this bucket for the profile: rebuild the bucket map
        # keeping every entry that already names THIS bucket (another profile's
        # counted keys for the same window bucket survive), drop only stale
        # buckets, then start this profile's empty set. (Ported from the
        # shipped emitter's re-review R4 fix.)
        state.suppressed_seen = {
            other_id: other_entry
            for other_id, other_entry in state.suppressed_seen.items()
            if isinstance(other_entry, tuple) and other_entry[0] == window_start}
        counted = (window_start, set())
        state.suppressed_seen[profile_id] = counted
    if key in counted[1]:
        return VERDICT_COUNTED, window_start
    return VERDICT_SUPPRESS, window_start
