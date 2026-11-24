"""Unit tests for config.py: the two-tier fail-closed gate, the settings
matrix against the manifest schema types, and the trial environment mirrors."""
from __future__ import annotations

import os
import unittest

import _plugin_loader as boot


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
        cfg = self._resolve({"outbox": "/x/alerts.jsonl", "profiles": ["main"]})
        self.assertIsNotNone(cfg)
        self.assertEqual(str(cfg.outbox), "/x/alerts.jsonl")
        self.assertEqual(cfg.profiles, ("main",))
        self.assertEqual(cfg.max_alerts_per_profile, 3)
        self.assertEqual(cfg.alert_window_seconds, 600)
        self.assertEqual(cfg.public_url, "")
        self.assertEqual(cfg.closed_label_suffix, "")

    def test_profiles_comma_string(self):
        cfg = self._resolve({"outbox": "/x/alerts.jsonl",
                             "profiles": "main, staging ,main"})
        self.assertEqual(cfg.profiles, ("main", "staging"))

    def test_profiles_star_wildcard(self):
        cfg = self._resolve({"outbox": "/x/alerts.jsonl", "profiles": ["*"]})
        self.assertEqual(cfg.profiles, ("*",))

    def test_fail_closed_matrix(self):
        bad_settings = [
            {},                                                     # nothing
            {"outbox": "/x/alerts.jsonl"},                          # profiles missing
            {"outbox": "/x/alerts.jsonl", "profiles": []},          # empty allowlist
            {"outbox": "/x/alerts.jsonl", "profiles": ""},          # empty string
            {"outbox": "relative/alerts.jsonl", "profiles": ["m"]},  # relative path
            {"outbox": None, "profiles": ["main"]},                 # wrong type outbox
            {"outbox": "/x/alerts.jsonl", "profiles": [4]},         # wrong type entries
            {"outbox": "/x/alerts.jsonl", "profiles": "main",
             "max_alerts_per_profile": "3"},                        # wrong type int
            {"outbox": "/x/alerts.jsonl", "profiles": "main",
             "max_alerts_per_profile": 0},                          # below 1
            {"outbox": "/x/alerts.jsonl", "profiles": "main",
             "alert_window_seconds": True},                         # bool is not int
            {"outbox": "/x/alerts.jsonl", "profiles": "main",
             "alert_window_seconds": 0},                            # below 1
            {"outbox": "/x/alerts.jsonl", "profiles": "main",
             "public_url": "ftp://host"},                            # wrong scheme
            {"outbox": "/x/alerts.jsonl", "profiles": "main",
             "public_url": "not-a-url"},                             # no scheme
            {"outbox": "/x/alerts.jsonl", "profiles": "main",
             "closed_label_suffix": 5},                              # wrong type suffix
        ]
        for settings in bad_settings:
            with self.subTest(settings=settings):
                self.assertIsNone(self._resolve(settings))

    def test_interval_setting_ignored(self):
        cfg = self._resolve({"outbox": "/x/alerts.jsonl", "profiles": ["main"],
                             "interval": "not-even-a-number"})
        self.assertIsNotNone(cfg, "interval must stay accepted and ignored")

    def test_public_url_optional_https(self):
        cfg = self._resolve({"outbox": "/x/alerts.jsonl", "profiles": ["main"],
                             "public_url": "https://dashboard.example"})
        self.assertEqual(cfg.public_url, "https://dashboard.example")

    def test_config_is_frozen(self):
        cfg = self._resolve({"outbox": "/x/alerts.jsonl", "profiles": ["main"]})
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
        self.assertEqual(str(cfg.outbox), "/env/alerts.jsonl")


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
