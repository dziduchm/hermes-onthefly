"""hermes-onthefly: budgeted, deduped, redacted approval and clarify alert
delivery as a hooks-only Hermes plugin.

A general hooks-only observer for the stock ``pre_approval_request`` and
``post_approval_response`` pair and the clarify branch of the stock
``on_human_input_request`` and ``on_human_input_resolved`` pair. Delivery
sinks are configured independently and at least one must be set: an optional
local JSONL alert ledger (directory 0700, file 0600) of budget-capped,
deduped, allowlisted, redacted v1 records that a chat-side sender can POST to
a messaging platform, and/or the pluggable notifier, whose first
implementation publishes those same records as one JSON POST to an ntfy
server (self-hosted or ntfy.sh). The network surface is deliberately one
request per record: bounded attempts, https-only outside loopback
(plain http is allowed only to 127.0.0.1 or ::1), redirects refused, proxies
pinned out, and an optional token read at send time from an env variable NAME
or file PATH - never a raw token in config, argv or a log line. The plugin
holds no credential beyond that source reference, spawns no process, and
never writes inside its own repo directory. Fully inert unless configured;
every malformed value, missing gate or contended ledger fails closed. See
README.md and docs/.
"""
from __future__ import annotations

from . import hooks

__all__ = ["register"]


def register(ctx) -> None:
    """Plugin entry point invoked by the Hermes plugin loader with the plugin
    context. Fully inert, registering nothing, when settings are absent or
    malformed."""
    hooks.register(ctx)
