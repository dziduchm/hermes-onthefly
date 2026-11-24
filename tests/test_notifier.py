"""Notifier tests: a local fake ntfy server on loopback HTTP, no real
network, mirroring the repo's test hygiene. Covers one record per delivery
(open, closed, suppression), the config validation matrix for ntfy origins
(https required outside loopback, plain http only for 127.0.0.1 or ::1),
tokens supplied through an env variable NAME or a file PATH (never a raw
token in config, argv or a log line; env NAME wins when both sources are
set), fail-closed delivery when a configured token source is unreadable,
redirect refusal, bounded retries, and the proxy pin. The companion-mode
ledger-only path keeps its tests in test_contract.py.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import _plugin_loader as boot

TOKEN_ENV_NAME = "HERMES_ON_THE_FLY_TEST_TOKEN"


class _FakeNtfyHandler(BaseHTTPRequestHandler):
    """Records every request into the server's list and answers a fixed
    status. A 302 carries a Location to an unreachable loopback port so a
    followed redirect would fail loudly anyway; the plugin must simply refuse
    the redirect (one recorded request, delivery False)."""

    def do_POST(self):  # noqa: N802 - http.server naming
        server: FakeNtfyServer = self.server  # type: ignore[assignment]
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length else b""
        server.requests.append({
            "method": self.command,
            "path": self.path,
            "authorization": self.headers.get("Authorization", ""),
            "content_type": self.headers.get("Content-Type", ""),
            "body": body,
        })
        status = server.next_status
        if status == 302:
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.end_headers()
            self.wfile.write(b"")
            return
        payload = json.dumps({"id": "fake", "topic": "t"}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class FakeNtfyServer(ThreadingHTTPServer):
    """Loopback ntfy stand-in: binds 127.0.0.1 on an ephemeral port."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _FakeNtfyHandler)
        self.requests = []
        self.next_status = 200

    @property
    def url(self):
        return "http://127.0.0.1:{}".format(self.server_address[1])

    def bodies(self):
        return [json.loads(entry["body"]) for entry in self.requests]


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


@contextlib.contextmanager
def captured_warnings():
    """Capture the hermes-onthefly logger's formatted lines so tests can
    assert what was and was not logged (no token value may appear)."""
    capture = _Capture()
    capture.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    log = logging.getLogger("hermes-onthefly")
    log.addHandler(capture)
    try:
        yield capture
    finally:
        log.removeHandler(capture)


@contextlib.contextmanager
def temp_token_env(raw):
    os.environ[TOKEN_ENV_NAME] = raw
    try:
        yield
    finally:
        os.environ.pop(TOKEN_ENV_NAME, None)


class NotifierServerTestCase(unittest.TestCase):
    """Base: a loopback fake ntfy server per test, plus a temp settings dir."""

    def setUp(self):
        self.server = FakeNtfyServer()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.tmp = tempfile.mkdtemp(prefix="onthefly-notify-")
        self.warnings_holder = captured_warnings()
        self.warnings: _Capture = self.warnings_holder.__enter__()

    def tearDown(self):
        self.warnings_holder.__exit__(None, None, None)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ctx(self, **overrides):
        """FakeCtx with ledger disabled by default: the standalone notifier
        mode. Pass outbox=... to test the companion two-sink path."""
        settings = {"profiles": ["main"], "max_alerts_per_profile": 3,
                    "alert_window_seconds": 600, "outbox": None,
                    "ntfy_server": self.server.url, "ntfy_topic": "trial-topic"}
        settings.update(overrides)
        ctx = boot.FakeCtx(settings)
        boot.load_plugin().register(ctx)
        return ctx


class ConfigMatrixTests(unittest.TestCase):
    """The ntfy piece of the fail-closed settings matrix (strict settings
    gate; the lenient trial-mirror behavior is covered in test_config.py)."""

    module = boot.load_plugin()

    def _cfg(self, **settings):
        def getter(key, default=None):
            return settings.get(key, default)
        return self.module.config.from_settings(getter)

    def test_https_origin_with_topic_resolves(self):
        cfg = self._cfg(profiles=["main"], ntfy_server="https://ntfy.example.net",
                        ntfy_topic="ops-alerts")
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.ntfy.origin, "https://ntfy.example.net")
        self.assertEqual(cfg.ntfy.topic, "ops-alerts")
        self.assertIsNone(cfg.outbox)

    def test_standalone_activation_requires_only_profiles_and_target(self):
        cfg = self._cfg(profiles=["main"], ntfy_server="https://ntfy.example.net",
                        ntfy_topic="ops-alerts", outbox="")
        self.assertIsNotNone(cfg)
        self.assertIsNone(cfg.outbox)
        self.assertIsNotNone(cfg.ntfy)

    def test_plain_http_only_loopback(self):
        for origin in ("http://127.0.0.1:18765", "http://127.0.0.1",
                       "http://[::1]:18765", "http://[::1]"):
            cfg = self._cfg(profiles=["main"], ntfy_server=origin,
                            ntfy_topic="ok")
            self.assertIsNotNone(cfg, origin)

    def test_non_loopback_plain_http_fails_closed(self):
        for origin in ("http://ntfy.example.net", "http://8.8.8.8:8080",
                       "http://localhost:8080"):
            self.assertIsNone(
                self._cfg(profiles=["main"], ntfy_server=origin,
                          ntfy_topic="ok"), origin)

    def test_credentials_path_query_rejected(self):
        for origin in ("https://user:pass@ntfy.example.net",
                       "https://ntfy.example.net/some/path",
                       "https://ntfy.example.net/", "https://ntfy.example.net/?q=1",
                       "https://ntfy.example.net#frag", "ftp://ntfy.example.net"):
            self.assertIsNone(
                self._cfg(profiles=["main"], ntfy_server=origin,
                          ntfy_topic="ok"), origin)

    def test_bad_ports_rejected_at_resolution(self):
        for origin in ("https://ntfy.example.net:0abc",
                       "https://ntfy.example.net:99999",
                       "https://ntfy.example.net:0",
                       "http://127.0.0.1:7f"):
            self.assertIsNone(
                self._cfg(profiles=["main"], ntfy_server=origin,
                          ntfy_topic="ok"), origin)
        ok = self._cfg(profiles=["main"], ntfy_server="https://ntfy.example.net:443",
                       ntfy_topic="ok")
        self.assertIsNotNone(ok)
        self.assertEqual(ok.ntfy.origin, "https://ntfy.example.net:443")
        loop = self._cfg(profiles=["main"], ntfy_server="http://127.0.0.1:18765",
                         ntfy_topic="ok")
        self.assertIsNotNone(loop)

    def test_topic_charset_and_length(self):
        base = {"profiles": ["main"], "ntfy_server": "https://ntfy.example.net"}
        self.assertIsNotNone(self._cfg(**base, ntfy_topic="Ops-Alerts_1"))
        for topic in ("", "has space", "has.dot", "has/slash", "a" * 65):
            self.assertIsNone(self._cfg(profiles=["main"],
                                        ntfy_server="https://ntfy.example.net",
                                        ntfy_topic=topic), topic)

    def test_one_leg_missing_fails_closed(self):
        self.assertIsNone(self._cfg(profiles=["main"], ntfy_topic="ok"))
        self.assertIsNone(self._cfg(profiles=["main"],
                                    ntfy_server="https://ntfy.example.net"))

    def test_token_sources_shape_not_value(self):
        base = {"profiles": ["main"], "ntfy_server": "https://ntfy.example.net",
                "ntfy_topic": "ok"}
        self.assertIsNotNone(self._cfg(**base, ntfy_token_env="NTFY_TOKEN"))
        # A path that is absolute on the RUNNING platform: a POSIX-shaped
        # string is not a usable absolute path on Windows, where the gate
        # fails closed by design (see docs/CONFIG.md).
        self.assertIsNotNone(self._cfg(**base, ntfy_token_file=os.path.join(
            tempfile.gettempdir(), "ntfy-token")))
        # Source SHAPE is validated, never a token value: a raw-looking value
        # that happens to match the identifier grammar stays a NAME. Values
        # outside the grammar (spaces, dots, digits first, non-strings) fail.
        self.assertIsNone(self._cfg(**base, ntfy_token_env="relative-token.txt"))
        self.assertIsNone(self._cfg(**base, ntfy_token_env="has space"))
        self.assertIsNone(self._cfg(**base, ntfy_token_env="1NTFY"))
        self.assertIsNone(self._cfg(**base, ntfy_token_env=7))
        self.assertIsNone(self._cfg(**base, ntfy_token_file="relative-path.txt"))
        self.assertIsNone(self._cfg(**base, ntfy_token_file=5))

    def test_timeout_bounds(self):
        base = {"profiles": ["main"], "ntfy_server": "https://ntfy.example.net",
                "ntfy_topic": "ok"}
        self.assertIsNotNone(self._cfg(**base, ntfy_timeout_seconds=1))
        self.assertIsNotNone(self._cfg(**base, ntfy_timeout_seconds=30))
        for value in (0, 31, "4", 4.0, True):
            self.assertIsNone(self._cfg(**base, ntfy_timeout_seconds=value))

    def test_neither_sink_fails_closed(self):
        self.assertIsNone(self._cfg(profiles=["main"]))
        self.assertIsNone(self._cfg(profiles=["main"], outbox="", ntfy_server="",
                                    ntfy_topic=""))


class DeliveryTests(NotifierServerTestCase):
    """End-to-end delivery over the loopback fake server, through the same
    guarded hooks the dispatcher invokes."""

    def _fire_open(self, ctx, command):
        ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command=command))

    def test_open_record_shape(self):
        ctx = self.ctx()
        self._fire_open(ctx, "cmd-open")
        body = self.server.bodies()[0]
        self.assertEqual(body["topic"], "trial-topic")
        # The approval label is the description excerpt; the message carries
        # the redacted command and the reason line.
        self.assertEqual(body["title"], "clear old delivery logs")
        self.assertEqual(body["message"], "cmd-open\nclear old delivery logs")

    def test_clarify_open_record_shape(self):
        ctx = self.ctx()
        ctx.hooks["on_human_input_request"](
            **boot.v0233_clarify_request_payload(prompt="Use staging or prod?"))
        body = self.server.bodies()[0]
        self.assertEqual(body["topic"], "trial-topic")
        self.assertEqual(body["title"], "Use staging or prod?")
        self.assertEqual(body["message"], "Use staging or prod?")

    def test_closed_record_shape(self):
        ctx = self.ctx()
        self._fire_open(ctx, "cmd-open")
        ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-open"))
        body = self.server.bodies()[1]
        self.assertEqual(body["topic"], "trial-topic")
        self.assertEqual(body["title"], "Settled: deny (main)")
        self.assertTrue(body["message"].startswith("kind approval settled"))

    def test_clarify_closed_record_shape(self):
        ctx = self.ctx()
        ctx.hooks["on_human_input_request"](
            **boot.v0233_clarify_request_payload(prompt="Publish now?"))
        ctx.hooks["on_human_input_resolved"](
            **boot.v0233_clarify_resolved_payload())
        body = self.server.bodies()[1]
        self.assertEqual(body["title"], "Settled: used staging (main)")
        self.assertTrue(body["message"].startswith("kind clarify settled"))

    def test_suppression_record_delivered_not_fourth_alert(self):
        ctx = self.ctx(max_alerts_per_profile=2, alert_window_seconds=60)
        self._fire_open(ctx, "cmd-a")
        self._fire_open(ctx, "cmd-b")
        self._fire_open(ctx, "cmd-c")
        bodies = self.server.bodies()
        self.assertEqual(len(bodies), 3)
        self.assertIn("1 further alerts suppressed for profile main",
                      bodies[2]["title"])
        self.assertNotIn("cmd-c", json.dumps(bodies[2]))

    def test_standalone_writes_no_ledger(self):
        ctx = self.ctx()
        self._fire_open(ctx, "cmd-open")
        ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-open"))
        files = [path.name for path in Path(self.tmp).iterdir()]
        self.assertEqual(files, [])

    def test_companion_mode_writes_both_sinks(self):
        outbox = Path(self.tmp) / "alerts.jsonl"
        ctx = self.ctx(outbox=str(outbox))
        self._fire_open(ctx, "cmd-open")
        ctx.hooks["post_approval_response"](
            **boot.v0233_post_payload(command="cmd-open"))
        lines = outbox.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        body = self.server.bodies()
        self.assertEqual(len(body), 2)
        self.assertEqual(body[0]["title"], "clear old delivery logs")
        self.assertIn("clear old delivery logs", lines[0])
        self.assertTrue(body[1]["title"].startswith("Settled: deny"))
        self.assertEqual(json.loads(lines[1])["outcome"], "deny")

    def test_budget_gates_before_notifier(self):
        ctx = self.ctx(max_alerts_per_profile=1, alert_window_seconds=60)
        self._fire_open(ctx, "cmd-a")
        self._fire_open(ctx, "cmd-b")
        bodies = self.server.bodies()
        self.assertEqual(len(bodies), 2)
        self.assertEqual(bodies[0]["title"], "clear old delivery logs")
        self.assertIn("further alerts suppressed", bodies[1]["title"])

    def test_token_via_env_name(self):
        token = "tk-env-3f9d21c0"
        with temp_token_env(token):
            ctx = self.ctx(ntfy_token_env=TOKEN_ENV_NAME)
            self._fire_open(ctx, "cmd-open")
        sent = self.server.requests[0]["authorization"]
        self.assertEqual(sent, "Bearer " + token)
        for line in self.warnings.lines:
            self.assertNotIn(token, line)

    def test_env_name_wins_over_file(self):
        token = "tk-env-4c1b90ab"
        file_token = "tk-file-11111111"
        token_file = Path(self.tmp) / "token.txt"
        token_file.write_text(file_token + "\n", encoding="utf-8")
        with temp_token_env(token):
            ctx = self.ctx(ntfy_token_env=TOKEN_ENV_NAME,
                           ntfy_token_file=str(token_file))
            self._fire_open(ctx, "cmd-open")
        sent = self.server.requests[0]["authorization"]
        self.assertEqual(sent, "Bearer " + token)
        self.assertNotIn(file_token, sent)

    def test_token_via_file_path(self):
        token = "tk-file-77aa23ce"
        token_file = Path(self.tmp) / "token.txt"
        token_file.write_text(token + "\n", encoding="utf-8")
        ctx = self.ctx(ntfy_token_file=str(token_file))
        self._fire_open(ctx, "cmd-open")
        sent = self.server.requests[0]["authorization"]
        self.assertEqual(sent, "Bearer " + token)
        for line in self.warnings.lines:
            self.assertNotIn(token, line)

    @unittest.skipUnless(os.name == "posix", "chmod is POSIX-only")
    def test_unreadable_token_file_fails_closed(self):
        token = "tk-file-locked"
        token_file = Path(self.tmp) / "token.txt"
        token_file.write_text(token + "\n", encoding="utf-8")
        token_file.chmod(0o000)
        try:
            ctx = self.ctx(ntfy_token_file=str(token_file))
            self._fire_open(ctx, "cmd-open")
        finally:
            token_file.chmod(0o600)
        self.assertEqual(self.server.requests, [])
        self.assertGreaterEqual(len(self.warnings.lines), 1)
        self.assertIn("token", self.warnings.lines[-1].lower())
        self.assertNotIn(token, "".join(self.warnings.lines))

    def test_missing_token_env_fails_closed(self):
        ctx = self.ctx(ntfy_token_env="HERMES_ON_THE_FLY_UNSET_TOKEN_XZ")
        self._fire_open(ctx, "cmd-open")
        self.assertEqual(self.server.requests, [])
        self.assertTrue(any("token" in line.lower() for line in self.warnings.lines))

    def test_empty_token_file_fails_closed(self):
        token_file = Path(self.tmp) / "empty.txt"
        token_file.write_text("", encoding="utf-8")
        ctx = self.ctx(ntfy_token_file=str(token_file))
        self._fire_open(ctx, "cmd-open")
        self.assertEqual(self.server.requests, [])

    def test_redirect_is_refused(self):
        ctx = self.ctx()
        self.server.next_status = 302
        self._fire_open(ctx, "cmd-open")
        # The 302 counts as a failed attempt (bounded retries apply), but no
        # request is ever re-issued to the Location target.
        self.assertEqual(len(self.server.requests), 2)
        self.assertTrue(all(entry["path"] == "/" for entry in self.server.requests))
        self.assertTrue(any("delivery failed" in line for line in self.warnings.lines))

    def test_bounded_retries_then_give_up(self):
        ctx = self.ctx()
        self.server.next_status = 500
        self._fire_open(ctx, "cmd-open")
        self.assertEqual(len(self.server.requests), 2)

    def test_proxy_environment_ignored(self):
        saved = {name: os.environ.get(name)
                 for name in ("http_proxy", "https_proxy", "HTTP_PROXY",
                              "HTTPS_PROXY", "all_proxy", "ALL_PROXY")}
        for name in saved:
            os.environ[name] = "http://127.0.0.1:9/dead"
        try:
            ctx = self.ctx()
            self._fire_open(ctx, "cmd-open")
            self.assertEqual(len(self.server.requests), 1)
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    def test_in_flight_server_down_gives_up_with_warning(self):
        dead_origin = self.server.url
        self.server.shutdown()
        self.server.server_close()
        ctx = self.ctx(ntfy_server=dead_origin)
        ctx.hooks["pre_approval_request"](
            **boot.v0233_pre_payload(command="cmd-open"))
        # The failure is bounded: at most NTFY_ATTEMPTS attempts, then one
        # warning; the event stays unmarked, nothing is written (no ledger).
        self.assertEqual(len(self.server.requests), 0)
        self.assertTrue(any("delivery failed" in line
                            for line in self.warnings.lines))


class RenderAndHelperTests(unittest.TestCase):
    """Unit surface: render shapes per kind, title cap, redacted describe."""

    def setUp(self):
        self.module = boot.load_plugin().notifier

    def test_approval_render(self):
        title, message = self.module.render_payload({
            "v": 1, "kind": "approval", "profile": "main", "status": "pending",
            "label": "Approval wait (cli): clear logs",
            "command": "rm /var/log/x", "reason": "cleanup"})
        self.assertEqual(title, "Approval wait (cli): clear logs")
        self.assertEqual(message, "rm /var/log/x\ncleanup")

    def test_clarify_and_suppression_render(self):
        title, message = self.module.render_payload({
            "kind": "clarify", "profile": "main", "status": "pending",
            "label": "Clarify wait: db", "question": "staging or prod?"})
        self.assertEqual(message, "staging or prod?")
        title, message = self.module.render_payload({
            "kind": "suppression", "profile": "main", "status": "pending",
            "label": "2 further alerts suppressed for profile main",
            "suppressed_count": 2})
        self.assertEqual(title, "2 further alerts suppressed for profile main")
        self.assertIn("Budget reached for profile main", message)

    def test_closed_render_uses_outcome(self):
        title, message = self.module.render_payload({
            "kind": "approval", "profile": "main", "status": "closed",
            "outcome": "approve", "first_seen_iso_utc": "2026-11-24T10:00:00+00:00"})
        self.assertEqual(title, "Settled: approve (main)")
        self.assertIn("kind approval settled", message)

    def test_unknown_kind_falls_back(self):
        title, message = self.module.render_payload({
            "kind": "future-kind", "profile": "main", "status": "pending"})
        self.assertEqual(title, "future-kind")
        self.assertEqual(message, "future-kind")

    def test_title_cap(self):
        title, _message = self.module.render_payload({
            "kind": "clarify", "profile": "main", "status": "pending",
            "label": "x" * 500, "question": "q"})
        self.assertEqual(len(title), 200)
        self.assertTrue(title.endswith(" (truncated)"))

    def test_describe_is_redacted(self):
        target = self.module.NtfyTarget(origin="https://ntfy.example.net:443",
                                        topic="ops", token_env="NTFY_TOKEN")
        notifier = self.module.NtfyNotifier(target)
        self.assertEqual(notifier.describe(), "ntfy://ntfy.example.net:443/ops")
        self.assertNotIn("NTFY_TOKEN", notifier.describe())

    def test_load_token_precedence_and_missing(self):
        target = self.module.NtfyTarget(origin="https://h", topic="t",
                                        token_env="A", token_file="/nope")
        self.assertEqual(self.module.load_token(target, env={"A": " tok-a "}),
                         "tok-a")
        self.assertIsNone(self.module.load_token(target, env={}))
        file_target = self.module.NtfyTarget(origin="https://h", topic="t",
                                             token_file="/nope")
        self.assertIsNone(self.module.load_token(file_target, env={}))
        anon = self.module.NtfyTarget(origin="https://h", topic="t")
        self.assertEqual(self.module.load_token(anon, env={}), "")


if __name__ == "__main__":
    unittest.main()
