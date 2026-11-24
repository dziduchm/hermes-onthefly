"""Unit tests for record.py: caps, truncation markers, dedupe keys, the hard
2 KB cap, and the exact allowlist shapes of the three built record kinds."""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

import _plugin_loader as boot


class CapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.record = cls.plugin.record

    def test_under_cap_passthrough(self):
        self.assertEqual(self.record._cap("hello", 80), "hello")

    def test_over_cap_cut_with_marker(self):
        cut = self.record._cap("x" * 81, 80)
        self.assertEqual(len(cut), 80)
        self.assertTrue(cut.endswith(" (truncated)"))

    def test_exact_cap_not_marked(self):
        cut = self.record._cap("x" * 80, 80)
        self.assertEqual(cut, "x" * 80)
        self.assertFalse(cut.endswith(" (truncated)"))

    def test_tiny_cap_plain_cut(self):
        cut = self.record._cap("abcdefghij", 5)
        self.assertEqual(cut, "abcde")


class KeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.record = cls.plugin.record

    def test_approval_key_deterministic_and_opaque(self):
        first = self.record.approval_key("main", "main|prod:abc", "rm -rf /x",
                                         ("b:dash", "rm:-rf"))
        second = self.record.approval_key("main", "main|prod:abc", "rm -rf /x",
                                          ("rm:-rf", "b:dash"))
        self.assertEqual(first, second, "pattern set order must not matter")
        self.assertTrue(first.startswith("main|"))
        self.assertEqual(len(first), len("main|") + 20)
        self.assertNotIn("rm -rf", first)
        self.assertNotIn("abc", first[5:])
        int(first.split("|", 1)[1], 16)

    def test_approval_key_identity_axes(self):
        base = ("main", "main|k", "cmd", ("p1",))
        variants = [
            ("other", "main|k", "cmd", ("p1",)),   # profile
            ("main", "stg|k", "cmd", ("p1",)),     # session
            ("main", "main|k", "cmd2", ("p1",)),   # command
            ("main", "main|k", "cmd", ("p2",)),    # pattern set
        ]
        keys = {self.record.approval_key(*base)} | {
            self.record.approval_key(*variant) for variant in variants}
        self.assertEqual(len(keys), 5, "every identity axis must change the key")

    def test_clarify_key_distinct_from_approval(self):
        clarify = self.record.clarify_key("main", "main|k", "r-1")
        approval = self.record.approval_key("main", "main|k", "r-1", ())
        self.assertNotEqual(clarify, approval)
        self.assertNotEqual(self.record.clarify_key("main", "main|k", "r-1"),
                            self.record.clarify_key("main", "main|k", "r-2"))


class BuilderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.record = cls.plugin.record
        cls.now = datetime(2026, 11, 24, 12, 0, 0,
                           tzinfo=timezone.utc)

    def test_approval_record_shape_exact(self):
        built = self.record.build_approval_record(
            "main", "k|1", self.now, "rm -rf /x", "clear the cache")
        self.assertEqual(set(built) | {"question"},
                         set(self.record.ALLOWLIST_ALERT_FIELDS))
        self.assertEqual(built["v"], 1)
        self.assertEqual(built["kind"], "approval")
        self.assertEqual(built["status"], "pending")
        self.assertIs(built["actionable"], True)
        self.assertEqual(built["label"], "clear the cache")
        self.assertEqual(built["reason"], "clear the cache")
        self.assertEqual(built["command"], "rm -rf /x")
        self.assertEqual(built["first_seen_iso_utc"], "2026-11-24T12:00:00+00:00")

    def test_approval_label_falls_back_to_command(self):
        built = self.record.build_approval_record("main", "k|1", self.now,
                                                  "rm -rf /x", "   ")
        self.assertEqual(built["label"], "rm -rf /x")

    def test_closed_label_suffix_appended_and_capped(self):
        built = self.record.build_approval_record(
            "main", "k|1", self.now, "cmd", "desc", suffix="settle hint")
        self.assertEqual(built["label"], "desc (settle hint)")
        long_label = self.record.build_approval_record(
            "main", "k|1", self.now, "cmd", "d" * 300, suffix="s")
        self.assertEqual(len(long_label["label"]), 80)

    def test_clarify_record_shape_exact(self):
        built = self.record.build_clarify_record(
            "main", "k|2", self.now, "staging or production?")
        self.assertEqual(set(built) | {"command", "reason"},
                         set(self.record.ALLOWLIST_ALERT_FIELDS))
        self.assertEqual(built["kind"], "clarify")
        self.assertEqual(built["question"], "staging or production?")
        self.assertNotIn("command", built)
        self.assertNotIn("reason", built)

    def test_display_caps(self):
        built = self.record.build_approval_record(
            "main", "k|3", self.now, "c" * 500, "r" * 500)
        self.assertEqual(len(built["label"]), self.record.LABEL_CHAR_CAP)
        self.assertEqual(len(built["reason"]), self.record.REASON_CHAR_CAP)
        self.assertEqual(len(built["command"]), self.record.FREE_TEXT_CHAR_CAP)
        self.assertTrue(built["reason"].endswith(" (truncated)"))

    def test_hard_two_kb_cap(self):
        built = self.record.build_approval_record(
            "main", "k|4", self.now, "z" * 4000, "z" * 4000)
        payload = json.dumps(built, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.assertLessEqual(len(payload), self.record.MAX_RECORD_BYTES)

    def test_closed_record_shape_exact(self):
        source = {"key": "k|5", "profile": "main", "kind": "approval",
                  "status": "pending", "label": "secret label",
                  "command": "secret command",
                  "first_seen_iso_utc": self.now.isoformat()}
        closed = self.record.build_closed_record(source, "deny", self.now)
        self.assertEqual(set(closed), set(self.record.ALLOWLIST_CLOSED_FIELDS))
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["outcome"], "deny")
        self.assertEqual(closed["closed_iso_utc"], "2026-11-24T12:00:00+00:00")
        for forbidden in ("label", "reason", "command", "question", "link"):
            self.assertNotIn(forbidden, closed)

    def test_closed_outcome_normalization(self):
        closed = self.record.build_closed_record(
            {"key": "k", "profile": "main"}, "", self.now)
        self.assertEqual(closed["outcome"], self.record.CLOSED_OUTCOME_UNKNOWN)
        closed = self.record.build_closed_record(
            {"key": "k", "profile": "main"}, None, self.now)
        self.assertEqual(closed["outcome"], self.record.CLOSED_OUTCOME_UNKNOWN)


class FitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.record = cls.plugin.record

    def test_fit_record_alone(self):
        big = {"v": 1, "key": "k", "profile": "p", "kind": "approval",
               "status": "pending", "actionable": True, "label": "x",
               "reason": "y", "command": "c" * 3000,
               "first_seen_iso_utc": "2026-01-01T00:00:00+00:00"}
        fitted = self.record.fit_record(big)
        payload = json.dumps(fitted, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.assertLessEqual(len(payload), self.record.MAX_RECORD_BYTES)
        self.assertEqual(len(fitted["command"]), len(big["command"]) // 2)

    def test_fit_loop_terminates_on_shrinking(self):
        huge = {"v": 1, "key": "k", "profile": "p", "kind": "approval",
                "status": "pending", "actionable": True, "label": "L" * 4000,
                "reason": "R" * 4000, "command": "C" * 4000,
                "first_seen_iso_utc": "2026-01-01T00:00:00+00:00"}
        fitted = self.record.fit_record(huge)
        payload = json.dumps(fitted, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.assertLessEqual(len(payload), self.record.MAX_RECORD_BYTES)


if __name__ == "__main__":
    unittest.main()
