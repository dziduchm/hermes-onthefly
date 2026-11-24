"""Unit tests for config.py: the two-tier fail-closed gate, the settings
matrix against the manifest schema types, and the trial environment mirrors."""
from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path

import _plugin_loader as boot

#: A path that is absolute on the RUNNING platform. The settings-gate
#: fixtures use it instead of POSIX-shaped strings: a bare-rooted path like
#: "/x/alerts.jsonl" is absolute on POSIX but is not a usable absolute path
#: on Windows (no drive), where the gate fails closed by design. See
#: docs/CONFIG.md for the rule.
ABS_OUTBOX = os.path.join(tempfile.gettempdir(), "alerts.jsonl")


def env(**values):
    base = {name: "" for name in os.environ if name.startswith(
        "HERMES_WEBAPP_RUN_ALERTS_")}
    base.update(values)
    return base


class SettingsGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.config = cls.plugin.config

    def _resolve(self, settings):
        return self.config.resolve_config(lambda key, default=None:
                                          settings.get(key, default), env={})

    def test_empty_settings_inert(self):
        self.assertIsNone(self._resolve({}), "no settings at all must stay inert")

    def test_working_settings(self):
        cfg = self._resolve({"outbox": ABS_OUTBOX, "profiles": ["main"]})
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.outbox, Path(ABS_OUTBOX))
        self.assertEqual(cfg.profiles, ("main",))
        self.assertEqual(cfg.max_alerts_per_profile, 3)
        self.assertEqual(cfg.alert_window_seconds, 600)
        self.assertEqual(cfg.public_url, "")
        self.assertEqual(cfg.closed_label_suffix, "")

    def test_profiles_comma_string(self):
        cfg = self._resolve({"outbox": ABS_OUTBOX,
                             "profiles": "main, staging ,main"})
        self.assertEqual(cfg.profiles, ("main", "staging"))

    def test_profiles_star_wildcard(self):
        cfg = self._resolve({"outbox": ABS_OUTBOX, "profiles": ["*"]})
        self.assertEqual(cfg.profiles, ("*",))

    def test_fail_closed_matrix(self):
        bad_settings = [
            {},                                                     # nothing
            {"outbox": ABS_OUTBOX},                                 # profiles missing
            {"outbox": ABS_OUTBOX, "profiles": []},                 # empty allowlist
            {"outbox": ABS_OUTBOX, "profiles": ""},                 # empty string
            {"outbox": "relative/alerts.jsonl", "profiles": ["m"]},  # relative path
            {"outbox": None, "profiles": ["main"]},                 # wrong type outbox
            {"outbox": ABS_OUTBOX, "profiles": [4]},                # wrong type entries
            {"outbox": ABS_OUTBOX, "profiles": "main",
             "max_alerts_per_profile": "3"},                        # wrong type int
            {"outbox": ABS_OUTBOX, "profiles": "main",
             "max_alerts_per_profile": 0},                          # below 1
            {"outbox": ABS_OUTBOX, "profiles": "main",
             "alert_window_seconds": True},                         # bool is not int
            {"outbox": ABS_OUTBOX, "profiles": "main",
             "alert_window_seconds": 0},                            # below 1
            {"outbox": ABS_OUTBOX, "profiles": "main",
             "public_url": "ftp://host"},                            # wrong scheme
            {"outbox": ABS_OUTBOX, "profiles": "main",
             "public_url": "not-a-url"},                             # no scheme
            {"outbox": ABS_OUTBOX, "profiles": "main",
             "closed_label_suffix": 5},                              # wrong type suffix
        ]
        for settings in bad_settings:
            with self.subTest(settings=settings):
                self.assertIsNone(self._resolve(settings))

    def test_interval_setting_ignored(self):
        cfg = self._resolve({"outbox": ABS_OUTBOX, "profiles": ["main"],
                             "interval": "not-even-a-number"})
        self.assertIsNotNone(cfg, "interval must stay accepted and ignored")

    def test_public_url_optional_https(self):
        cfg = self._resolve({"outbox": ABS_OUTBOX, "profiles": ["main"],
                             "public_url": "https://dashboard.example"})
        self.assertEqual(cfg.public_url, "https://dashboard.example")

    def test_malformed_outbox_dropped_other_sink_arms(self):
        cfg = self._resolve({"outbox": "relative/alerts.jsonl",
                             "profiles": ["main"],
                             "ntfy_server": "https://ntfy.example.net",
                             "ntfy_topic": "ops-alerts"})
        self.assertIsNotNone(cfg,
                             "a malformed sink drops that sink, not the feature")
        self.assertIsNone(cfg.outbox)
        self.assertIsNotNone(cfg.ntfy)
        self.assertEqual(len(cfg.dropped_sinks), 1)
        self.assertIn("ledger", cfg.dropped_sinks[0])
        self.assertNotIn("relative", cfg.dropped_sinks[0],
                         "a dropped-sink note names the sink and reason, never the value")
        self.assertNotIn("alerts.jsonl", cfg.dropped_sinks[0])

    def test_malformed_ntfy_dropped_other_sink_arms(self):
        cfg = self._resolve({"outbox": ABS_OUTBOX, "profiles": ["main"],
                             "ntfy_server": "https://ntfy.example.net",
                             "ntfy_topic": "bad topic"})
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.outbox, Path(ABS_OUTBOX))
        self.assertIsNone(cfg.ntfy)
        self.assertEqual(len(cfg.dropped_sinks), 1)
        self.assertIn("ntfy", cfg.dropped_sinks[0])
        self.assertNotIn("bad topic", cfg.dropped_sinks[0])

    def test_malformed_ntfy_token_source_or_timeout_dropped(self):
        base = {"outbox": ABS_OUTBOX, "profiles": ["main"],
                "ntfy_server": "https://ntfy.example.net", "ntfy_topic": "ok"}
        cfg = self._resolve(dict(base, ntfy_timeout_seconds=99))
        self.assertIsNotNone(cfg)
        self.assertIsNone(cfg.ntfy)
        self.assertIn("timeout", " ".join(cfg.dropped_sinks))
        cfg = self._resolve(dict(base, ntfy_token_file="relative.txt"))
        self.assertIsNotNone(cfg)
        self.assertIsNone(cfg.ntfy)
        self.assertIn("token source", " ".join(cfg.dropped_sinks))

    def test_both_sinks_malformed_stays_inert(self):
        self.assertIsNone(
            self._resolve({"outbox": "relative/alerts.jsonl", "profiles": ["main"],
                           "ntfy_server": "https://ntfy.example.net",
                           "ntfy_topic": "bad topic"}),
            "with no sink resolving the plugin stays inert")

    def test_env_malformed_ntfy_mirror_records_drop_note(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="http://ntfy.example.net",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC="trial-topic")
        cfg = self.config.resolve_config(lambda key, default=None: None, env=mirror)
        self.assertIsNotNone(cfg)
        self.assertIsNone(cfg.ntfy)
        self.assertEqual(len(cfg.dropped_sinks), 1)
        self.assertIn("ntfy", cfg.dropped_sinks[0])

    def test_env_no_malformed_sinks_no_notes(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="http://127.0.0.1:18765",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC="trial-topic")
        cfg = self.config.resolve_config(lambda key, default=None: None, env=mirror)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.dropped_sinks, ())

    def test_config_is_frozen(self):
        cfg = self._resolve({"outbox": ABS_OUTBOX, "profiles": ["main"]})
        with self.assertRaises(Exception):
            cfg.profiles = ("other",)


class EnvGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.config = cls.plugin.config

    def _resolve(self, mirror):
        return self.config.resolve_config(lambda key, default=None: None, env=mirror)

    def test_any_env_key_present_takes_over(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_INTERVAL="garbage")
        self.assertIsNone(self._resolve(mirror),
                          "an env trial with a missing outbox stays off")
        mirror = dict(env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl"),
                      HERMES_WEBAPP_RUN_ALERTS_INTERVAL="garbage")
        self.assertIsNone(self._resolve(mirror), "env requires a profile list too")

    def test_notifier_only_env_trial(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="https://ntfy.example.net",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main")
        cfg = self._resolve(mirror)
        self.assertIsNotNone(cfg)
        self.assertIsNone(cfg.outbox)
        self.assertEqual(cfg.ntfy.origin, "https://ntfy.example.net")
        self.assertEqual(cfg.ntfy.topic, "hermes-approval-alerts",
                         "the documented default ntfy topic")

    def test_notifier_env_with_ledger_trial(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="http://127.0.0.1:18765",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC="trial-topic",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOKEN_ENV="NTFY_TOKEN")
        cfg = self._resolve(mirror)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.ntfy.topic, "trial-topic")
        self.assertEqual(cfg.ntfy.token_env, "NTFY_TOKEN")
        self.assertEqual(cfg.ntfy.token_file, "")

    def test_notifier_env_malformed_target_dropped(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="http://ntfy.example.net",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC="trial-topic")
        cfg = self._resolve(mirror)
        self.assertIsNotNone(cfg)
        self.assertIsNone(cfg.ntfy,
                          "non-loopback plain http never becomes a target")
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="http://127.0.0.1:18765",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC="bad topic")
        self.assertIsNone(self._resolve(mirror).ntfy)

    def test_notifier_env_relative_token_file_dropped(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="http://127.0.0.1:18765",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC="trial-topic",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOKEN_FILE="relative.txt")
        cfg = self._resolve(mirror)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.ntfy.token_file, "")

    def test_notifier_env_requires_profiles(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_NTFY_SERVER="https://ntfy.example.net",
                     HERMES_WEBAPP_RUN_ALERTS_NTFY_TOPIC="trial-topic")
        self.assertIsNone(self._resolve(mirror),
                          "an env trial still requires a profile list")

    def test_trial_minimum(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main")
        cfg = self._resolve(mirror)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.max_alerts_per_profile, 3,
                         "the trial mirror holds no budget knobs")
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main,dev")
        self.assertEqual(self._resolve(mirror).profiles, ("main", "dev"))

    def test_trial_interval_ignored(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_INTERVAL="zzz")
        self.assertIsNotNone(self._resolve(mirror))

    def test_trial_malformed_public_url_dropped(self):
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/x/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main",
                     HERMES_WEBAPP_RUN_ALERTS_PUBLIC_URL="ftp://host")
        cfg = self._resolve(mirror)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.public_url, "",
                         "alerts render without a link instead of going inert")

    def test_env_wins_over_settings(self):
        ok_settings = {"outbox": "relative-bad", "profiles": ["main"]}
        mirror = env(HERMES_WEBAPP_RUN_ALERTS_OUTBOX="/env/alerts.jsonl",
                     HERMES_WEBAPP_RUN_ALERTS_PROFILES="main")
        cfg = self.config.resolve_config(
            lambda key, default=None: ok_settings.get(key, default), env=mirror)
        self.assertEqual(cfg.outbox, Path("/env/alerts.jsonl"))


class RegisterSinkDropWarningTests(unittest.TestCase):
    """The hooks-level tier of F1: when one sink is dropped while the other
    resolves, load logs exactly one warning per dropped sink (naming sink and
    reason, never a value) and the remaining sink still arms the hooks."""

    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()

    def _ctx(self, **settings):
        return boot.FakeCtx({
            "outbox": "relative/alerts.jsonl",
            "profiles": ["main"],
            "ntfy_server": "http://127.0.0.1:18765",
            "ntfy_topic": "trial-topic",
        } | settings)

    def test_dropped_sink_warns_and_remaining_sink_arms(self):
        ctx = self._ctx()
        with self.assertLogs("hermes-onthefly", level="WARNING") as captured:
            self.plugin.register(ctx)
        joined = " | ".join(captured.output)
        self.assertIn("ledger", joined)
        self.assertIn("dropped", joined)
        self.assertNotIn("relative", joined, "the malformed value is never logged")
        self.assertIn("pre_approval_request", ctx.hooks)
        self.assertIn("on_human_input_request", ctx.hooks)
        self.assertEqual(len(ctx.unload_callbacks), 1)

    def test_clean_settings_no_drop_warning(self):
        ctx = self._ctx(outbox=ABS_OUTBOX)
        with self.assertLogs("hermes-onthefly", level="INFO") as captured:
            self.plugin.register(ctx)
        warnings = [record.getMessage() for record in captured.records
                    if record.levelno >= logging.WARNING]
        self.assertEqual(warnings, [], "no drops, no warning: only the ready info line")
        self.assertIn("pre_approval_request", ctx.hooks)


class ProfileParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.config = cls.plugin.config

    def test_shapes(self):
        self.assertEqual(self.config.profiles_from(["a", "b"]), ("a", "b"))
        self.assertEqual(self.config.profiles_from("a,b"), ("a", "b"))
        self.assertEqual(self.config.profiles_from([]), ())
        self.assertEqual(self.config.profiles_from(None), ())
        self.assertEqual(self.config.profiles_from({"x": 1}), ())
        self.assertEqual(self.config.profiles_from([1, "a"]), (),
                         "non-string entries fail closed")
        self.assertEqual(self.config.profiles_from("*"), ("*",))


if __name__ == "__main__":
    unittest.main()
