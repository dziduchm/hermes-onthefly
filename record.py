"""Record construction for hermes-onthefly: field allowlist, caps, dedupe keys.

Mirrors the shipped run-controls alert ledger contract, version 1: one JSON
object per line, records carry exactly the allowlisted fields for their kind
(plus the lifecycle ``status`` field), display text is capped (label 80,
reason 300, command and question 400) with a real-truncation marker, and the
serialized record never exceeds a hard 2 KB cap. Records are built field by
field, never by copying a payload: nothing a hook adds beyond the fields
named below can reach a ledger line.

Never in a record: any token, digest, session identifier, expiry, link, minted
secret or raw payload field outside the allowlist. The dedupe key is an
opaque sha256 prefix prefixed with the derived profile label; it never
contains the raw command, question or session key.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

RECORD_VERSION = 1
STATUS_PENDING = "pending"
STATUS_CLOSED = "closed"
KIND_APPROVAL = "approval"
KIND_CLARIFY = "clarify"
KIND_SUPPRESSION = "suppression"

LABEL_CHAR_CAP = 80
REASON_CHAR_CAP = 300
FREE_TEXT_CHAR_CAP = 400
SUPPRESS_LABEL_CHAR_CAP = 300
TRUNCATION_MARK = " (truncated)"
MAX_RECORD_BYTES = 2048
KEY_DIGEST_CHARS = 20
CLOSED_OUTCOME_UNKNOWN = "unknown"

#: The exact field sets a record may ever carry, per kind. The sender-side
#: re-check in the companion sender knows the alert shape and the bookkeeping
#: fields; the closed and suppression shapes are subsets.
ALLOWLIST_ALERT_FIELDS = (
    "v", "key", "profile", "kind", "status", "actionable", "label", "reason",
    "command", "question", "first_seen_iso_utc",
)
ALLOWLIST_CLOSED_FIELDS = (
    "v", "key", "profile", "kind", "status", "outcome", "closed_iso_utc",
    "first_seen_iso_utc",
)
ALLOWLIST_SUPPRESSION_FIELDS = (
    "v", "key", "profile", "kind", "status", "first_seen_iso_utc", "label",
    "suppressed_count",
)


def _cap(value: str, cap: int) -> str:
    """Cap *value* to *cap* characters; real truncations carry the marker.
    When the cap leaves no room for the marker the cut stays plain."""
    if len(value) <= cap:
        return value
    keep = cap - len(TRUNCATION_MARK)
    if keep < 0:
        return value[:cap]
    return value[:keep] + TRUNCATION_MARK


def _record_bytes(record: dict) -> int:
    return len(json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def _shrink(text: str) -> str:
    """One step of the record size ladder: halve a free-text field."""
    target = max(0, len(text) // 2)
    return _cap(text[:target], target)


def fit_record(record: dict) -> dict:
    """Hard 2 KB serialized record cap: halve the largest free-text field until
    the serialized record fits. The fixed identity fields alone sit far below
    the cap, so this loop always ends."""
    shrinkable = ("command", "question", "reason", "label")
    fitted = dict(record)
    while _record_bytes(fitted) > MAX_RECORD_BYTES:
        field_name = max(shrinkable, key=lambda name: len(fitted.get(name) or ""))
        text = fitted.get(field_name)
        if not isinstance(text, str) or not text:
            break
        fitted[field_name] = _shrink(text)
    return fitted


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat()


def _alert_label(text: str, suffix: str) -> str:
    """The capped alert label: the excerpt text, then the optional constant
    suffix in parentheses. Parenthesized so the suffix can never form a
    markdown link shape with the text before it."""
    base = text.strip() or "alert"
    if suffix.strip():
        base = base + " (" + suffix.strip() + ")"
    return _cap(base, LABEL_CHAR_CAP)


def approval_key(profile: str, session_key: str, command: str, pattern_keys) -> str:
    """The approval dedupe key: an opaque sha256 prefix over exactly the
    identity one approval answer covers (the session, the redacted command and
    the sorted pattern-key set), prefixed with the derived profile label.
    Deterministic across processes; never contains the raw command."""
    joined = "|".join((
        KIND_APPROVAL,
        str(session_key or ""),
        str(command or ""),
        ",".join(sorted(str(part) for part in (pattern_keys or ()))),
    ))
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:KEY_DIGEST_CHARS]
    return str(profile or "") + "|" + digest


def clarify_key(profile: str, session_key: str, request_id: str) -> str:
    """The clarify dedupe key over the human-input request identity."""
    joined = "|".join((KIND_CLARIFY, str(session_key or ""), str(request_id or "")))
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:KEY_DIGEST_CHARS]
    return str(profile or "") + "|" + digest


def build_approval_record(profile: str, key: str, first_seen: datetime,
                          command: str, description: str, suffix: str = "") -> dict:
    """One v1 approval alert record: always actionable, the label excerpted
    from the description when present (else the command), reason carries the
    description, command the command. Never a question field."""
    label_base = description.strip() or command.strip() or KIND_APPROVAL
    built = {
        "v": RECORD_VERSION,
        "key": key,
        "profile": str(profile or ""),
        "kind": KIND_APPROVAL,
        "status": STATUS_PENDING,
        "actionable": True,
        "label": _alert_label(label_base, suffix),
        "reason": _cap(str(description or ""), REASON_CHAR_CAP),
        "command": _cap(str(command or ""), FREE_TEXT_CHAR_CAP),
        "first_seen_iso_utc": _iso(first_seen),
    }
    return fit_record(built)


def build_clarify_record(profile: str, key: str, first_seen: datetime,
                         prompt: str, suffix: str = "") -> dict:
    """One v1 clarify alert record: always actionable (the question wants an
    answer), the label excerpted from the question text. Never a command field
    and never a reason field."""
    label_base = prompt.strip() or KIND_CLARIFY
    built = {
        "v": RECORD_VERSION,
        "key": key,
        "profile": str(profile or ""),
        "kind": KIND_CLARIFY,
        "status": STATUS_PENDING,
        "actionable": True,
        "label": _alert_label(label_base, suffix),
        "question": _cap(str(prompt or ""), FREE_TEXT_CHAR_CAP),
        "first_seen_iso_utc": _iso(first_seen),
    }
    return fit_record(built)


def build_closed_record(source: dict, outcome: str, closed_at: datetime) -> dict:
    """One closed record built from the original alert record: identity fields
    copied from the source, the real outcome string (an empty or non-string
    outcome collapses to ``unknown``), no link, no alert display text and no
    command or question."""
    outcome_text = str(outcome).strip() if isinstance(outcome, str) else ""
    built = {
        "v": RECORD_VERSION,
        "key": str(source.get("key", "")),
        "profile": str(source.get("profile", "")),
        "kind": str(source.get("kind", KIND_APPROVAL)),
        "status": STATUS_CLOSED,
        "outcome": _cap(outcome_text or CLOSED_OUTCOME_UNKNOWN, 100),
        "closed_iso_utc": _iso(closed_at),
        "first_seen_iso_utc": str(source.get("first_seen_iso_utc", "")),
    }
    return built
