"""The alert ledger for hermes-onthefly: cross-process gate, append, rewrite, prune.

One JSON object per line, version-1 records. Every ledger mutation holds the
advisory gate on the sidecar file next to the ledger (outbox path plus
``.lock``, created 0600 inside the 0700 ledger directory), shared with the
companion sender process, which holds the same gate bounded for its whole
load, mutate, rewrite tick. The gate is taken NON-BLOCKING on every side the
plugin controls, because hook callbacks must never block: a contended tick
fails closed (no write, one warning line) instead of waiting.

Writes are append-first and full-file-atomic-rewrite-second: single-line
appends (O_APPEND, single write, fsync, 0600) for alert and closed records,
and a mkstemp/fsync/rename rewrite for the suppression increment, which is
the only in-place update and which prunes. The plugin never rewrites a record
the sender may have already advanced: closed records are appended as new
lines, and the suppression increment reloads fresh disk state under the gate
so a sender-marked status survives untouched.

Corruption handling matches the shipped emitter: lines that do not parse to a
JSON object are skipped on load and quarantined exactly once to the sidecar
``.bad.jsonl`` file the sender reaps with the same rule.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import alerts
from .record import KIND_SUPPRESSION, STATUS_CLOSED, STATUS_PENDING

LOG = logging.getLogger("hermes-onthefly")

PRUNE_DAYS = 14
MAX_RECORDS = 5000
LEDGER_DIR_MODE = 0o700
LEDGER_FILE_MODE = 0o600
BAD_SUFFIX = ".bad.jsonl"

# The platform lock modules, chosen at import time exactly as the sender does:
# fcntl.flock on POSIX, msvcrt.locking on Windows, a fail-closed no-gate on
# platforms with neither (the tick is skipped whole, never unguarded).
_fcntl = None
_msvcrt = None
if os.name == "posix":
    try:
        import fcntl as _fcntl
    except ImportError:  # pragma: no cover - never expected on a POSIX box
        _fcntl = None
elif os.name == "nt":
    try:
        import msvcrt as _msvcrt
    except ImportError:  # pragma: no cover - never expected on Windows
        _msvcrt = None


def bad_path(outbox: Path) -> Path:
    """The quarantine file next to the ledger, derived the same way the sender
    derives it: name minus ``.jsonl`` plus ``.bad.jsonl``, else name plus the
    suffix, so both writers reap the same single file."""
    name = Path(outbox).name
    stem = name[:-len(".jsonl")] if name.endswith(".jsonl") else name
    return Path(outbox).parent / (stem + BAD_SUFFIX)


def _quarantine(outbox: Path, bad_lines: list) -> None:
    """Append malformed raw lines to the quarantine file exactly once each."""
    if not bad_lines:
        return
    target = bad_path(outbox)
    seen: set = set()
    if target.exists():
        try:
            seen.update(target.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            seen = set()
    fresh = [line for line in bad_lines if line not in seen]
    if not fresh:
        return
    try:
        os.makedirs(str(target.parent), exist_ok=True)
        with open(str(target), "a", encoding="utf-8") as handle:
            handle.write("".join(line + "\n" for line in fresh))
        _harden_file(target)
    except OSError:
        LOG.warning("hermes-onthefly: quarantine write refused")


def load_records(outbox: Path):
    """Parse the ledger: valid single JSON-object lines only. Returns
    ``(records, bad_lines)``; bad raw lines are quarantined once each right
    here, so both this loader and the sender reap the same guarantee."""
    records: list = []
    bad_lines: list = []
    outbox = Path(outbox)
    try:
        raw = outbox.read_text(encoding="utf-8", errors="strict")
    except FileNotFoundError:
        return records, bad_lines
    except (OSError, UnicodeDecodeError):
        LOG.warning("hermes-onthefly: ledger unreadable")
        return records, bad_lines
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            bad_lines.append(line)
            continue
        if not isinstance(parsed, dict):
            bad_lines.append(line)
            continue
        records.append(parsed)
    _quarantine(outbox, bad_lines)
    return records, bad_lines


def _record_stamp(record: dict) -> datetime | None:
    """The pruning stamp: closed time for closed records, first_seen otherwise;
    None keeps the record (an unstamped record is never pruned)."""
    stamp_text = record.get("closed_iso_utc") if record.get("status") == STATUS_CLOSED \
        else record.get("first_seen_iso_utc")
    if not isinstance(stamp_text, str) or not stamp_text:
        return None
    try:
        stamp = datetime.fromisoformat(stamp_text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def prune_records(records: list, now: datetime) -> list:
    """Drop records older than PRUNE_DAYS (by first_seen for open and
    suppression records, by closed time for closed records), then keep at most
    the last MAX_RECORDS in file order."""
    kept: list = []
    for record in records:
        stamp = _record_stamp(record)
        if stamp is None:
            kept.append(record)
            continue
        if now - stamp < timedelta(days=PRUNE_DAYS):
            kept.append(record)
    if len(kept) > MAX_RECORDS:
        kept = kept[-MAX_RECORDS:]
    return kept


def _harden_file(path: Path) -> None:
    """Best-effort owner-only file mode on POSIX. On Windows the ledger file's
    privacy comes from the owning user profile directory's ACL: the plugin
    holds no subprocess privilege escalation, so it deliberately does no
    icacls ACL tightening there (documented in SECURITY.md)."""
    if os.name != "posix":
        return
    try:
        # Literal on purpose: the sast scanner verifies this byte-for-byte,
        # and tests/test_ledger.py asserts the LEDGER_FILE_MODE constant
        # equals it, which keeps the named constant the single source of
        # truth for every other ledger file open.
        os.chmod(str(path), 0o600)
    except OSError:
        LOG.warning("hermes-onthefly: ledger chmod refused")


def _harden_dir(path: Path) -> None:
    """POSIX chmod to 0700; a deliberate no-op on Windows, matching the
    sender's hardening semantics (a per-user profile path is already
    owner-only there, and tightening a live shared dir can wedge access)."""
    if os.name != "posix":
        return
    try:
        # 0700 is the tightest sane owner-only DIRECTORY mode; the
        # insecure-file-permissions rule assumes a file (it suggests 0o644),
        # so this single documented skip is a false positive, not a
        # suppression of a real finding. See SECURITY.md.
        os.chmod(str(path), 0o700)  # nosemgrep
    except OSError:
        LOG.warning("hermes-onthefly: ledger dir chmod refused")


def ensure_ledger(outbox: Path) -> None:
    """Create and harden the ledger location: the 0700 parent directory and
    the 0600 ledger file when it exists (best-effort, never fatal)."""
    outbox = Path(outbox)
    os.makedirs(str(outbox.parent), exist_ok=True)
    _harden_dir(outbox.parent)
    if outbox.exists():
        _harden_file(outbox)


@contextlib.contextmanager
def ledger_gate(outbox: Path):
    """The cross-process ledger gate: advisory LOCK on the sidecar file next to
    the ledger (outbox path plus ``.lock``, created 0600 inside the 0700
    ledger directory), shared with the companion sender process. Taken
    NON-BLOCKING: when the gate is held elsewhere this yields False and the
    caller must skip the mutation whole (no write, no in-memory state update).
    On a platform with no lock primitive, or an unavailable sidecar, it fails
    closed the same way."""
    if _fcntl is None and _msvcrt is None:
        LOG.warning("hermes-onthefly: no cross-process ledger gate on this platform, "
                    "event skipped")
        yield False
        return
    gate = Path(str(outbox) + ".lock")
    try:
        os.makedirs(str(gate.parent), exist_ok=True)
        _harden_dir(gate.parent)
        fd = os.open(str(gate), os.O_RDWR | os.O_CREAT, LEDGER_FILE_MODE)
    except OSError as exc:
        LOG.warning("hermes-onthefly: ledger gate unavailable, event skipped: %s",
                    type(exc).__name__)
        yield False
        return
    acquired = False
    try:
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, LEDGER_FILE_MODE)
        except OSError:
            pass
        try:
            if _fcntl is not None:
                _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            elif _msvcrt is not None:
                _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
        except (BlockingIOError, OSError):
            LOG.info("hermes-onthefly: ledger busy, event skipped")
        else:
            acquired = True
        yield acquired
    finally:
        if acquired:
            try:
                if _fcntl is not None:
                    _fcntl.flock(fd, _fcntl.LOCK_UN)
                elif _msvcrt is not None:
                    _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        os.close(fd)


def append_record(outbox: Path, record: dict) -> bool:
    """One alert record, one appended line under the gate (O_APPEND single
    write, fsync, 0600). Returns False when the gate was contended: the record
    was NOT written and the caller must not update its in-memory bookkeeping
    (fail closed: the event is lost with one logged warning, never queued)."""
    outbox = Path(outbox)
    with ledger_gate(outbox) as locked:
        if not locked:
            return False
        ensure_ledger(outbox)
        data = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        fd = os.open(str(outbox), os.O_WRONLY | os.O_APPEND | os.O_CREAT, LEDGER_FILE_MODE)
        try:
            offset = 0
            while offset < len(data):
                offset += os.write(fd, data[offset:])
            os.fsync(fd)
        finally:
            os.close(fd)
        return True


def rewrite_records(outbox: Path, records: list) -> None:
    """Full-file atomic rewrite under the gate: mkstemp in the ledger dir,
    write, fsync, rename, then the POSIX file hardening. The harden lands
    AFTER the rename and POSIX-only so a read-only attribute can never break
    the replace on Windows."""
    outbox = Path(outbox)
    ensure_ledger(outbox)
    payload = "".join(
        json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n" for record in records)
    fd, tmp_path = tempfile.mkstemp(dir=str(outbox.parent), prefix=".alerts-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, str(outbox))
        _harden_file(outbox)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_state(outbox: Path):
    """Rebuild the plugin's dedupe bookkeeping from the ledger: keys with an
    alert record never re-alert, keys with a closed record stay closed, and
    every alerted key keeps its original record as the closed record's
    identity source. Suppression notices never enter this bookkeeping.
    Returns ``(alerted_keys, closed_keys, context)``."""
    records, _bad = load_records(Path(outbox))
    alerted: set = set()
    closed: set = set()
    context: dict = {}
    for record in records:
        key = record.get("key")
        if not isinstance(key, str) or not key:
            continue
        if record.get("kind") == KIND_SUPPRESSION:
            continue
        if record.get("status") == STATUS_CLOSED:
            closed.add(key)
            continue
        if key not in alerted:
            alerted.add(key)
            context[key] = record
    return alerted, closed, context


def increment_suppression(outbox: Path, profile: str, window_start: str) -> bool:
    """Ensure the one suppression record for the profile and window bucket
    exists and carries count + 1: under the gate, load the fresh disk state,
    increment (or append), prune and atomically rewrite. Returns False when
    the gate was contended or the rewrite failed: nothing written, nothing
    counted. A record that is no longer pending is left untouched and True is
    returned: the sender already consumed the notice, the count freezes at its
    first post, and a sent notice is never resurrected nor re-POSTed with a
    higher count."""
    outbox = Path(outbox)
    with ledger_gate(outbox) as locked:
        if not locked:
            return False
        records, _bad = load_records(outbox)
        skey = alerts.suppression_key(profile, window_start)
        target = None
        count = 0
        for candidate in records:
            if candidate.get("key") != skey:
                continue
            prior = candidate.get("suppressed_count")
            count = prior if isinstance(prior, int) and prior >= 0 else 0
            target = candidate
            break
        if target is not None and target.get("status") != STATUS_PENDING:
            return True
        fresh = alerts.build_suppression_record(profile, window_start, count + 1)
        if target is not None:
            records[records.index(target)] = fresh
        else:
            records.append(fresh)
        try:
            rewrite_records(outbox, prune_records(records, datetime.now(timezone.utc)))
        except OSError as exc:
            LOG.warning("hermes-onthefly: suppression rewrite refused: %s",
                        type(exc).__name__)
            return False
        return True
