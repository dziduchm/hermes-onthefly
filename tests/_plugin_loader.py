"""Test bootstrap: import the repo-root plugin package exactly the way the
Hermes loader does at runtime (importlib spec on __init__.py with
submodule_search_locations), under a test-scoped parent namespace. Also
provides the fake plugin context used across the suite: it mirrors the
v0.23.3 PluginContext surface the plugin touches (get_config, register_hook,
on_unload, profile_name).
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

_MODULE_NAME = "hermes_plugins_test.hermes_onthefly"


def load_plugin():
    """Import and cache the plugin package for this test process."""
    if _MODULE_NAME in sys.modules:
        return sys.modules[_MODULE_NAME]
    parent = _MODULE_NAME.partition(".")[0]
    if parent not in sys.modules:
        namespace = types.ModuleType(parent)
        namespace.__path__ = []
        namespace.__package__ = parent
        sys.modules[parent] = namespace
    spec = importlib.util.spec_from_file_location(
        _MODULE_NAME, str(REPO_ROOT / "__init__.py"),
        submodule_search_locations=[str(REPO_ROOT)])
    if spec is None or spec.loader is None:  # pragma: no cover - repo is broken
        raise RuntimeError("plugin spec failed to load from " + str(REPO_ROOT))
    module = importlib.util.module_from_spec(spec)
    module.__package__ = _MODULE_NAME
    module.__path__ = [str(REPO_ROOT)]
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


class FakeCtx:
    """The minimal PluginContext surface the plugin uses. profile_name is a
    class attribute so tests can set the firing-thread's active profile."""

    profile_name = "main"

    def __init__(self, settings=None):
        self.settings = settings if settings is not None else {}
        self.hooks = {}
        self.unload_callbacks = []

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def on_unload(self, callback):
        self.unload_callbacks.append(callback)


def configured_ctx(tmp_path: Path, **overrides) -> FakeCtx:
    """A FakeCtx with a working settings block: ledger inside tmp_path,
    allowlist [main], default budget 3 per 600 seconds."""
    settings = {
        "outbox": str(tmp_path / "alerts.jsonl"),
        "profiles": ["main"],
        "max_alerts_per_profile": 3,
        "alert_window_seconds": 600,
    }
    settings.update(overrides)
    ctx = FakeCtx(settings)
    load_plugin().register(ctx)
    return ctx


def v0233_pre_payload(**overrides) -> dict:
    """The pre_approval_request construction-site payload for v0.23.3:
    command, description, pattern_key, pattern_keys, session_key, surface,
    plus the dispatch-injected context ids (turn_id and tool_call_id
    unconditionally, session_id when the session id is set) and
    telemetry_schema_version, which dispatch folds into every fired hook. A
    coalesced follower carries coalesced: True and the leader's payload.

    Recorded against git show caafe538:tools/approval_gateway_wait.py (v0.23.3)
    and caafe538:tools/approval_context.py; the contract test freezes this set."""
    payload = {
        "command": "rm /var/log/delivery.log",
        "description": "clear old delivery logs",
        "pattern_key": "bash:*",
        "pattern_keys": ("bash:dash", "rm:-rf"),
        "session_key": "main|prod:abc123",
        "surface": "cli",
        "session_id": "s-3",
        "turn_id": "t-1",
        "tool_call_id": "c-1",
        "telemetry_schema_version": "hermes.observer.v1",
    }
    payload.update(overrides)
    return payload


def v0233_post_payload(**overrides) -> dict:
    """The post_approval_response construction-site payload: the same site
    fields plus the settled choice. The settle is a union - optional extras
    (cancelled, coalesced, decided_by) ride through kwargs alongside choice."""
    payload = v0233_pre_payload(**overrides)
    payload.setdefault("choice", "deny")
    return payload


def v0233_clarify_request_payload(**overrides) -> dict:
    """The on_human_input_request clarify-branch payload for v0.23.3:
    kind, request_id, session_id, session_key, platform, prompt, built
    site-side by human_input_hooks (which calls invoke_hook directly, so
    turn_id and tool_call_id never appear here), while
    telemetry_schema_version still arrives because dispatch folds it into
    every fired hook call.

    Recorded against git show caafe538:tools/human_input_hooks.py and
    caafe538:tools/clarify_tool.py; the contract test freezes this set."""
    payload = {
        "kind": "clarify",
        "request_id": "r-9",
        "session_id": "s-3",
        "session_key": "main|prod:abc123",
        "platform": "telegram",
        "prompt": "Use the staging or production database?",
        "telemetry_schema_version": "hermes.observer.v1",
    }
    payload.update(overrides)
    return payload


def v0233_clarify_resolved_payload(**overrides) -> dict:
    """The on_human_input_resolved clarify-branch payload: the request fields
    plus the settled outcome string."""
    payload = v0233_clarify_request_payload(**overrides)
    payload.setdefault("outcome", "used staging")
    return payload
