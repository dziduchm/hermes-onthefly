"""hermes-onthefly: budgeted, deduped, redacted approval and clarify alert ledger
emitter as a hooks-only Hermes plugin.

A general hooks-only observer for the stock ``pre_approval_request`` and
``post_approval_response`` pair and the clarify branch of the stock
``on_human_input_request`` and ``on_human_input_resolved`` pair. Its only
output is one local JSONL alert ledger (directory 0700, file 0600) of
budget-capped, deduped, allowlisted, redacted v1 alert records that a
chat-side sender can POST to a messaging platform; the plugin itself does no
network I/O, holds no credential, spawns no process, and never writes inside
its own repo directory. Fully inert unless configured; every malformed value,
missing gate or contended ledger fails closed. See README.md and docs/.
"""
from __future__ import annotations

from . import hooks

__all__ = ["register"]


def register(ctx) -> None:
    """Plugin entry point invoked by the Hermes plugin loader with the plugin
    context. Fully inert, registering nothing, when settings are absent or
    malformed."""
    hooks.register(ctx)
