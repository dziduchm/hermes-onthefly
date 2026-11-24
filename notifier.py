"""Pluggable delivery for hermes-onthefly: one notifier interface, ntfy first.

A notifier receives one already-built record (an open alert, a closed record
or a suppression notice) after every plugin gate has passed, and is expected
to log nothing sensitive and never raise. The first implementation publishes
to an ntfy server (self-hosted or ntfy.sh): one JSON publish request per
record. The delivery rules below mirror the companion sender's verified
transport constraints and are part of the plugin's security model:

- HTTPS only, except plain HTTP which is allowed only to the loopback
  origins (127.0.0.1 or ::1) so local tests and a local trial server can
  run; everything else is rejected at config resolution time upstream.
- Redirects count as failures: the opener installs a redirect handler that
  refuses to follow any 3xx, so a redirect can never silently move the post
  (and the token) to another host.
- Proxy environment variables are ignored entirely: the opener is pinned
  with ProxyHandler({}), exactly like the companion sender.
- Bounded work per record: at most NTFY_ATTEMPTS attempts per record with a
  short backoff, each bounded by the configured timeout in seconds; then the
  notifier gives up per record (one warning, no queueing, no retry ledger).
- The optional token is loaded at send time from an environment variable
  NAME or a file PATH (the name in that pair wins when both are configured);
  it is attached as the Authorization header only. It never appears in any
  log line, config value, ledger record or exception message: failures are
  logged as the error type name plus the redacted destination
  (host[:port]/topic only, never a credential or the response body).

All rendering draws from the record's allowlisted fields only: the payload
text arrives already redacted and capped by record.py, so nothing here can
re-derive raw content.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

LOG = logging.getLogger("hermes-onthefly")

#: Bounded per-record delivery: at most this many attempts (one initial send
#: plus one retry), a short backoff between them, each bounded per attempt by
#: the timeout. After giving up, the record is dropped with one warning.
NTFY_ATTEMPTS = 2
NTFY_ATTEMPT_BACKOFF_SECONDS = 0.25

#: Default and maximum per-attempt timeout in seconds. A larger value fails
#: closed at settings resolution (a wedged server must never hold an agent
#: thread much longer than this).
NTFY_DEFAULT_TIMEOUT_SECONDS = 4
NTFY_MAX_TIMEOUT_SECONDS = 30

#: Topic the trial env mirror falls back to when the server mirror is set
#: without an explicit one. The strict settings gate always requires an
#: explicit ntfy_topic.
NTFY_DEFAULT_TOPIC = "hermes-approval-alerts"

#: ntfy topic charset: 1 to 64 characters of [A-Za-z0-9_-]. Anything else
#: fails closed before a URL is ever built.
NTFY_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

#: An environment variable NAME accepted as a token source. Anything that
#: does not look like a plain identifier fails closed: no shell, no command
#: substitution semantics, no "NAME:default" syntax.
NTFY_TOKEN_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: The only hostnames that may serve plain HTTP. Anything else requires
#: HTTPS. urlsplit already lowercases and unbrackets the hostname, so both
#: literals compare directly.
HTTP_LOOPBACK_HOSTS = ("127.0.0.1", "::1")

#: Longest rendered title, independent of the record caps (records are more
#: conservative than this, but the notifier never trusts an unknown caller).
TITLE_CHAR_CAP = 200


@dataclass(frozen=True)
class NtfyTarget:
    """A validated, resolved ntfy destination. ``origin`` is the normalized
    server origin without a trailing slash; ``token_env`` and ``token_file``
    are SOURCES, never token values, and at most the env name wins when both
    are set."""

    origin: str
    topic: str
    token_env: str = ""
    token_file: str = ""
    timeout_seconds: int = NTFY_DEFAULT_TIMEOUT_SECONDS


def parse_ntfy_origin(value) -> str | None:
    """Normalize and validate an ntfy server origin. Returns the origin
    without a trailing slash, or None when the value is not a usable https
    origin (or a loopback http origin). Credentials (user:pass@), query and
    fragment parts, and any path beyond the root are rejected."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    split = urllib.parse.urlsplit(candidate)
    if split.scheme not in ("http", "https") or split.hostname is None:
        return None
    if split.username is not None or split.password is not None:
        return None
    if split.query or split.fragment or split.path:
        return None
    if split.scheme == "http" and split.hostname not in HTTP_LOOPBACK_HOSTS:
        return None
    # The port must be a usable 1 to 65535 integer: accessing .port raises
    # ValueError for a syntactically bad one (for example https://host:0abc),
    # and out-of-range or zero-port origins are rejected at resolution rather
    # than producing a target that fails on every send.
    try:
        port = split.port
    except ValueError:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    # Rebuild from the original netloc (which carries the port and, for IPv6,
    # the bracket form) since it contains no credentials at this point.
    return split.scheme + "://" + split.netloc


def parse_ntfy_topic(value) -> str | None:
    """Validate an ntfy topic: 1 to 64 characters of [A-Za-z0-9_-]."""
    if not isinstance(value, str):
        return None
    topic = value.strip()
    if not topic or NTFY_TOPIC_RE.match(topic) is None:
        return None
    return topic


def parse_ntfy_token_env(value) -> str | None:
    """Validate an environment variable NAME used as a token source; empty
    means no token source. Returns the stripped name or None when malformed."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name:
        return ""
    if NTFY_TOKEN_ENV_RE.match(name) is None:
        return None
    return name


def parse_ntfy_token_file(value) -> str | None:
    """Validate a token file PATH; empty means no token source. The path must
    be absolute (a relative path would silently depend on the gateway's
    working directory, exactly what the outbox validation refuses)."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    path = value.strip()
    if not path:
        return ""
    # Absolute for the running platform, same rule as the outbox: pathlib's
    # is_absolute(), whose answer is stable across supported interpreters and
    # rejects drive dependent paths on Windows (os.path.isabs used to accept
    # a bare rooted path like "/x/token" there until 3.13).
    if not Path(path).is_absolute():
        return None
    return path


def parse_ntfy_timeout(value) -> int | None:
    """Validate the per-attempt timeout: an int (never a bool) from 1 to
    NTFY_MAX_TIMEOUT_SECONDS; None when malformed."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1 or value > NTFY_MAX_TIMEOUT_SECONDS:
        return None
    return value


def load_token(target: NtfyTarget, env=None) -> str | None:
    """Resolve the token at send time: the env NAME wins when both sources
    are configured. Returns the token string, "" when no token source is
    configured (still deliverable, anonymous), or None when a configured
    source is absent or unreadable. Never logs and never includes any part
    of the token in a returned error: the caller only distinguishes the
    three outcomes."""
    env = os.environ if env is None else env
    if target.token_env:
        raw = env.get(target.token_env)
        if not isinstance(raw, str):
            return None
        token = raw.strip()
        return token or None
    if target.token_file:
        try:
            with open(target.token_file, encoding="utf-8", errors="strict") as handle:
                token = handle.read().strip()
        except (OSError, UnicodeDecodeError):
            return None
        return token or None
    return ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Every 3xx is a delivery failure: redirect_request returning None makes
    the opener raise HTTPError for the redirect response instead of silently
    reposting (with the Authorization header) somewhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


#: The pluggable delivery interface (structural, typing only): any object
#: with these two methods satisfies it, and NtfyNotifier is the first
#: implementation. Hooks build one at load time and hand it every
#: already-gated record; it is expected to log nothing sensitive and never
#: raise into the caller.
class Notifier(Protocol):

    def describe(self) -> str:
        """One redacted destination line for the load banner."""
        ...

    def deliver(self, record: dict) -> bool:
        """Deliver one record; False means the bounded attempts all failed
        (the caller already warned) and the record is left for the next
        surface."""
        ...


class NtfyNotifier:
    """The ntfy implementation of the notifier interface: one deliver(record)
    per already-gated record, JSON publish, bounded attempts, fail-closed
    token handling, redacted failure logs."""

    def __init__(self, target: NtfyTarget, env=None):
        self.target = target
        self._env = env
        self._token_fail_logged = False
        self._token_fail_lock = threading.Lock()

    # ------------------------------------------------------------------
    # interface
    # ------------------------------------------------------------------
    def describe(self) -> str:
        """A redacted one-line description for log banners: host[:port] and
        topic only. Never the origin string as a whole (a stray credential
        could not survive validation anyway) and never the token."""
        split = urllib.parse.urlsplit(self.target.origin)
        return "ntfy://{}/{}".format(split.netloc, self.target.topic)

    def deliver(self, record: dict) -> bool:
        """Publish one record. Returns True only on a confirmed 2xx. Any
        failure logs exactly one warning per record (attempt failure type and
        the redacted destination) and returns False; nothing raises."""
        title, message = render_payload(record)
        payload = json.dumps(
            {"topic": self.target.topic, "title": title, "message": message},
            ensure_ascii=False, sort_keys=True).encode("utf-8")
        token = load_token(self.target, self._env)
        if token is None:
            with self._token_fail_lock:
                if not self._token_fail_logged:
                    self._token_fail_logged = True
                    LOG.warning("hermes-onthefly: ntfy token source unreadable "
                                "(%s), delivery skipped: %s", self._token_source_kind(),
                                self.describe())
            return False
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        last_type = "unknown"
        last_status = None
        for attempt in range(NTFY_ATTEMPTS):
            if attempt:
                time.sleep(NTFY_ATTEMPT_BACKOFF_SECONDS)
            try:
                request = urllib.request.Request(
                    self.target.origin, data=payload, headers=headers, method="POST")
                response = self._fresh_opener().open(request, timeout=self.target.timeout_seconds)
                with contextlib.closing(response):
                    code = getattr(response, "status", None) or response.getcode()
                    if 200 <= int(code) < 300:
                        return True
                    last_status = int(code)
            except urllib.error.HTTPError as exc:
                last_type = type(exc).__name__
                last_status = exc.code
                with contextlib.closing(exc):
                    pass
            except (urllib.error.URLError, OSError, ValueError) as exc:
                # These carry no response body to drain; only the error type
                # name is retained for the single warning line.
                last_type = type(exc).__name__
        LOG.warning("hermes-onthefly: ntfy delivery failed after %d attempt(s) "
                    "(%s%s): %s", NTFY_ATTEMPTS, last_type,
                    (" " + str(last_status)) if last_status is not None else "",
                    self.describe())
        return False

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _token_source_kind(self) -> str:
        if self.target.token_env:
            return "env variable"
        if self.target.token_file:
            return "file " + self.target.token_file
        return "unknown"

    def _fresh_opener(self):
        """A fresh opener per attempt, pinned to ProxyHandler({}) so proxy
        environment variables can never reroute a post, and to the no-follow
        redirect handler so a 3xx stays a failure."""
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect())


def render_payload(record: dict) -> tuple:
    """Render one record into (title, message), drawing only from the
    allowlisted record fields (all already redacted and capped by record.py).
    Every kind has a fixed shape; an unknown kind degrades to a label-only
    notice rather than echoing raw fields."""
    kind = str(record.get("kind", ""))
    profile = str(record.get("profile", ""))
    label = str(record.get("label", "")) or kind or "alert"
    if record.get("status") == "closed":
        # The closed record drops the alert display text on purpose; the
        # render carries identity plus the real outcome only.
        outcome = str(record.get("outcome", ""))
        title = ("Settled: " + (outcome or "unknown") + " (" + profile + ")")
        message = ("kind " + kind + " settled, first seen "
                   + str(record.get("first_seen_iso_utc", "")))
        return _cap(title), message
    if kind == "approval":
        message = str(record.get("command", ""))
        reason = str(record.get("reason", ""))
        if reason:
            message = (message + "\n" + reason) if message else reason
        return _cap(label), message
    if kind == "clarify":
        return _cap(label), str(record.get("question", ""))
    if kind == "suppression":
        notice = ("Budget reached for profile " + profile + "; further waiters "
                  "are counted in one suppression notice for this window")
        return _cap(label or notice), notice
    return _cap(label), kind or "unknown record"


def _cap(value, cap=TITLE_CHAR_CAP):
    """Small title cap with the plugin's truncation marker, in self-defense
    against a caller passing an uncapped record."""
    value = str(value)
    if len(value) <= cap:
        return value
    return value[: max(0, cap - len(" (truncated)"))] + (" (truncated)")
