"""Unit tests for alerts.py: budget decisions, window rollovers, the once
per key per bucket suppression counting, the bucket rebuild on overflow, and
the suppression record shape."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

import _plugin_loader as boot


class WindowStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.alerts = cls.plugin.alerts

    def test_floored_to_the_window(self):
        now = datetime(2026, 11, 24, 12, 3, 21, 7, tzinfo=timezone.utc)
        start = self.alerts.window_start_iso(now, 600)
        self.assertEqual(start, "2026-11-24T12:00:00+00:00")
        start = self.alerts.window_start_iso(now + timedelta(minutes=15), 600)
        self.assertEqual(start, "2026-11-24T12:10:00+00:00")

    def test_bucket_boundary_exact(self):
        now = datetime(2026, 11, 24, 12, 10, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(self.alerts.window_start_iso(now, 600),
                         "2026-11-24T12:10:00+00:00")

    def test_suppression_key_shape(self):
        now = datetime(2026, 11, 24, 12, 0, 0, tzinfo=timezone.utc)
        key = self.alerts.suppression_key("main",
                                          self.alerts.window_start_iso(now, 600))
        self.assertEqual(key, "main|2026-11-24T12:00:00+00:00|suppressed")


class BudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.alerts = cls.plugin.alerts

    def setUp(self):
        self.now = datetime(2026, 11, 24, 12, 1, 0, tzinfo=timezone.utc)
        self.state = self.alerts.BudgetState()

    def _decide(self, key, profile="main", when=None, max_alerts=3,
                window=600):
        verdict, window_start = self.alerts.budget_decision(
            self.state, profile, key, when or self.now, max_alerts, window)
        if verdict == self.alerts.VERDICT_ALERT:
            self.state.mark_alert(profile, when or self.now)
        return verdict, window_start

    def test_under_budget_alerts(self):
        self.assertEqual([self._decide("k%d" % i)[0] for i in range(3)],
                         ["alert", "alert", "alert"])

    def test_over_budget_suppresses_and_counts_once_per_key(self):
        for index in range(3):
            self._decide("k%d" % index)
        verdict, window_start = self._decide("over-1")
        self.assertEqual(verdict, "suppress")
        self.assertTrue(self.state.mark_suppressed("main", window_start, "over-1"))
        verdict, same_window = self._decide("over-1")
        self.assertEqual(verdict, "counted", "same key must not re-increment")
        self.assertEqual(same_window, window_start)
        self.assertEqual(len(window_start), 25)

    def test_different_over_budget_keys_each_count(self):
        for index in range(3):
            self._decide("k%d" % index)
        verdict, window_start = self._decide("over-2")
        self.assertEqual(verdict, "suppress")
        verdict, _w = self._decide("over-3")
        self.assertEqual(verdict, "suppress")

    def test_stale_marks_pruned_by_window(self):
        for index in range(3):
            self._decide("k%d" % index)
        later = self.now + timedelta(seconds=610)
        verdict, _w = self._decide("k-late", when=later)
        self.assertEqual(verdict, "alert", "an old window must free the budget")

    def test_per_profile_budgets_are_independent(self):
        for index in range(3):
            self._decide("k%d" % index, profile="main")
        self.assertEqual(self._decide("main-over")[0], "suppress")
        self.assertEqual(self._decide("stg-1", profile="staging")[0], "alert")

    def test_bucket_rebuild_keeps_live_buckets(self):
        """The ported R4 fix: when profile main overflows in bucket N, staging
        may already hold counted keys for the SAME bucket; a rebuild that
        drops them would double-count staging in this bucket."""
        bucket_start = self.alerts.window_start_iso(self.now, 600)
        self.state.suppressed_seen["staging"] = (bucket_start, {"already-1"})
        for index in range(3):
            self._decide("k%d" % index)
        verdict, window_start = self._decide("main-over")
        self.assertEqual(verdict, "suppress")
        self.assertEqual(self.state.suppressed_seen["staging"],
                         (bucket_start, {"already-1"}))


class SuppressionRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.alerts = cls.plugin.alerts
        cls.record = cls.plugin.record

    def test_shape_and_caps(self):
        built = self.alerts.build_suppression_record("main", "w-start", 2)
        self.assertEqual(set(built), set(self.record.ALLOWLIST_SUPPRESSION_FIELDS))
        self.assertEqual(built["kind"], "suppression")
        self.assertEqual(built["status"], "pending")
        self.assertEqual(built["suppressed_count"], 2)
        self.assertLessEqual(len(built["label"]), self.record.SUPPRESS_LABEL_CHAR_CAP)
        self.assertIn("2 further alerts suppressed", built["label"])

    def test_count_never_negative(self):
        built = self.alerts.build_suppression_record("main", "w", -5)
        self.assertEqual(built["suppressed_count"], 0)


if __name__ == "__main__":
    unittest.main()
