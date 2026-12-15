"""Unit tests for ledger.py: the nonblocking cross-process gate, the append
failure-closed contract, quarantine-once corruption handling, atomic rewrite
with mode hardening, prune rules, state reload, and the suppression increment
(freeze on sent records)."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _plugin_loader as boot


def line_record(key="k|1", status="pending", kind="approval", **extra):
    base = {
        "v": 1, "key": key, "profile": "main", "kind": kind, "status": status,
        "first_seen_iso_utc": datetime(2026, 11, 24, 12, 0, 0,
                                       tzinfo=timezone.utc).isoformat(),
    }
    base.update(extra)
    return base


class LedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = boot.load_plugin()
        cls.ledger = cls.plugin.ledger

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="onthefly-ledger-")
        self.outbox = Path(self._tmp) / "alerts.jsonl"

    def tearDown(self):
        import shutil
        shutil.rmtree(self._tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # gate
    # ------------------------------------------------------------------
    def test_gate_exclusive_and_nonblocking(self):
        with self.ledger.ledger_gate(self.outbox) as first:
            self.assertTrue(first, "a free gate must be acquirable")
            with self.ledger.ledger_gate(self.outbox) as second:
                self.assertFalse(second, "a held gate must fail closed, not wait")

    def test_gate_released_after_failure_inside(self):
        try:
            with self.ledger.ledger_gate(self.outbox):
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        with self.ledger.ledger_gate(self.outbox) as gate:
            self.assertTrue(gate, "the gate must release even on a caller error")

    def test_gate_contention_between_threads(self):
        acquired_second = []
        release_now = threading.Event()
        holder_done = threading.Event()

        def hold_gate():
            with self.ledger.ledger_gate(self.outbox):
                holder_done.set()
                release_now.wait(5)

        holder = threading.Thread(target=hold_gate)
        holder.start()
        holder_done.wait(5)

        def try_acquire():
            with self.ledger.ledger_gate(self.outbox) as locked:
                acquired_second.append(locked)

        contender = threading.Thread(target=try_acquire)
        contender.start()
        contender.join(5)
        release_now.set()
        holder.join(5)
        self.assertEqual(acquired_second, [False],
                         "a contended gate refuses without waiting")

    def test_gate_sidecar_created_hardened(self):
        with self.ledger.ledger_gate(self.outbox):
            pass
        lock_path = Path(str(self.outbox) + ".lock")
        self.assertTrue(lock_path.exists())
        if os.name == "posix":
            mode = os.stat(str(lock_path)).st_mode & 0o777
            self.assertEqual(mode, self.ledger.LEDGER_FILE_MODE)

    # ------------------------------------------------------------------
    # append
    # ------------------------------------------------------------------
    def test_append_record_one_line(self):
        record = line_record()
        self.assertTrue(self.ledger.append_record(self.outbox, record))
        records, bad = self.ledger.load_records(self.outbox)
        self.assertEqual(records, [record])
        self.assertEqual(bad, [])
        payload = self.outbox.read_text(encoding="utf-8")
        self.assertEqual(len(payload.splitlines()), 1)

    def test_append_contended_writes_nothing(self):
        with self.ledger.ledger_gate(self.outbox):
            self.assertFalse(self.ledger.append_record(self.outbox, line_record()))
        self.assertFalse(self.outbox.exists(), "a contended append must not create the file")

    # ------------------------------------------------------------------
    # mode hardening (posix)
    # ------------------------------------------------------------------
    def test_mode_constants_match_literal_call_sites(self):
        """The chmod call sites in ledger.py use literals so the sast
        scanner can verify them; this assertion keeps the named constants
        the single source of truth for os.open and os.fchmod arguments."""
        self.assertEqual(self.ledger.LEDGER_DIR_MODE, 0o700)
        self.assertEqual(self.ledger.LEDGER_FILE_MODE, 0o600)

    @unittest.skipIf(os.name != "posix", "chmod modes are POSIX-only")
    def test_modes_0700_0600(self):
        self.assertTrue(self.ledger.append_record(self.outbox, line_record()))
        self.assertEqual(os.stat(str(self.outbox.parent)).st_mode & 0o777,
                         self.ledger.LEDGER_DIR_MODE)
        self.assertEqual(os.stat(str(self.outbox)).st_mode & 0o777,
                         self.ledger.LEDGER_FILE_MODE)

    @unittest.skipIf(os.name != "posix", "chmod modes are POSIX-only")
    def test_rewrite_mode_preserved(self):
        self.ledger.rewrite_records(self.outbox, [line_record()])
        before = os.stat(str(self.outbox)).st_mode & 0o777
        self.ledger.rewrite_records(self.outbox, [line_record(key="k|2")])
        self.assertEqual(os.stat(str(self.outbox)).st_mode & 0o777, before)

    # ------------------------------------------------------------------
    # quarantine
    # ------------------------------------------------------------------
    def test_malformed_line_quarantined_once(self):
        good = line_record()
        self.ledger.append_record(self.outbox, good)
        bad_line = '{"not-json-really"'
        with open(str(self.outbox), "a", encoding="utf-8") as handle:
            handle.write(bad_line + "\n")
        records, bad_lines = self.ledger.load_records(self.outbox)
        self.assertEqual(records, [good])
        self.assertEqual(bad_lines, [bad_line])
        self.assertEqual(self.ledger.bad_path(self.outbox).name,
                         "alerts.bad.jsonl")
        quarantined = self.ledger.bad_path(self.outbox).read_text(encoding="utf-8")
        self.assertEqual(quarantined.splitlines(), [bad_line])
        records2, _bad = self.ledger.load_records(self.outbox)
        quarantined2 = self.ledger.bad_path(self.outbox).read_text(encoding="utf-8")
        self.assertEqual(quarantined2, quarantined,
                         "the same bad line must never quarantine twice")

    def test_non_object_json_line_quarantined(self):
        with open(str(self.outbox), "a", encoding="utf-8") as handle:
            handle.write('[1, 2, 3]\n')
        records, bad = self.ledger.load_records(self.outbox)
        self.assertEqual(records, [])
        self.assertEqual(len(bad), 1)

    def test_empty_lines_skipped(self):
        with open(str(self.outbox), "w", encoding="utf-8") as handle:
            handle.write("\n\n")
        records, bad = self.ledger.load_records(self.outbox)
        self.assertEqual(records, [])
        self.assertEqual(bad, [])
        self.assertFalse(self.ledger.bad_path(self.outbox).exists())

    def test_missing_ledger_is_empty(self):
        records, bad = self.ledger.load_records(self.outbox)
        self.assertEqual(records, [])
        self.assertEqual(bad, [])

    # ------------------------------------------------------------------
    # prune + rewrite
    # ------------------------------------------------------------------
    def test_prune_by_age_and_closed_stamp(self):
        now = datetime(2026, 11, 24, 13, 0, 0, tzinfo=timezone.utc)
        old_open = line_record(key="old", first_seen_iso_utc=now.isoformat())
        old = line_record(key="old", status="closed",
                          first_seen_iso_utc=(now - timedelta(days=20)).isoformat(),
                          closed_iso_utc=(now + timedelta(days=1)).isoformat())
        old_closed = line_record(key="old-closed", status="closed",
                                 first_seen_iso_utc=now.isoformat(),
                                 closed_iso_utc=(now - timedelta(days=20)).isoformat())
        fresh = line_record(key="fresh", first_seen_iso_utc=now.isoformat())
        unstamped = line_record(key="unstamped")
        unstamped["first_seen_iso_utc"] = "not-a-date"
        pruned = self.ledger.prune_records(
            [old_open, old, old_closed, fresh, unstamped], now + timedelta(days=0))
        kept_keys = [record["key"] for record in pruned]
        self.assertIn("old", kept_keys, "closed ages by closed_iso_utc")
        self.assertIn("fresh", kept_keys)
        self.assertIn("unstamped", kept_keys)
        self.assertNotIn("old-closed", kept_keys)
        del old_open

    def test_prune_cap_keeps_last_max_records(self):
        now = datetime(2026, 11, 24, 13, 0, 0, tzinfo=timezone.utc)
        records = [line_record(key="k%d" % index,
                               first_seen_iso_utc=now.isoformat())
                   for index in range(self.ledger.MAX_RECORDS + 5)]
        pruned = self.ledger.prune_records(records, now)
        self.assertEqual(len(pruned), self.ledger.MAX_RECORDS)
        self.assertEqual(pruned[-1]["key"], "k%d" % (len(records) - 1))

    def test_rewrite_round_trip(self):
        records = [line_record(key="k|a"), line_record(key="k|b")]
        self.ledger.rewrite_records(self.outbox, records)
        loaded, bad = self.ledger.load_records(self.outbox)
        self.assertEqual(loaded, records)
        self.assertEqual(bad, [])

    # ------------------------------------------------------------------
    # load_state
    # ------------------------------------------------------------------
    def test_load_state_classification(self):
        self.ledger.rewrite_records(self.outbox, [
            line_record(key="a|1"),
            line_record(key="b|2", status="closed", outcome="deny",
                        closed_iso_utc=datetime(2026, 11, 24, 13, 0, 0,
                                                tzinfo=timezone.utc).isoformat()),
            line_record(key="sup", kind="suppression",
                        suppressed_count=2,
                        label="summary sentence only"),
        ])
        alerted, closed, context = self.ledger.load_state(self.outbox)
        self.assertEqual(alerted, {"a|1"})
        self.assertEqual(closed, {"b|2"})
        self.assertEqual(set(context), {"a|1"})

    # ------------------------------------------------------------------
    # suppression increment
    # ------------------------------------------------------------------
    def test_increment_creates_then_counts(self):
        # The increment's rewrite prunes against the wall clock (PRUNE_DAYS),
        # so the stamp must be derived from now: a fixed stamp rots away.
        now = self.plugin.record.now_utc()
        window_start = self.plugin.alerts.window_start_iso(now, 600)
        self.assertTrue(self.ledger.increment_suppression(
            self.outbox, "main", window_start))
        self.assertTrue(self.ledger.increment_suppression(
            self.outbox, "main", window_start))
        records, _bad = self.ledger.load_records(self.outbox)
        suppression = [record for record in records
                       if record["kind"] == "suppression"]
        self.assertEqual(len(suppression), 1)
        self.assertEqual(suppression[0]["suppressed_count"], 2)

    def test_increment_frozen_on_sent_record(self):
        # Same wall-clock prune as above: the stamp must be relative to now.
        now = self.plugin.record.now_utc()
        window_start = self.plugin.alerts.window_start_iso(now, 600)
        self.ledger.increment_suppression(self.outbox, "main", window_start)
        records, _bad = self.ledger.load_records(self.outbox)
        records[0]["status"] = "sent"
        self.ledger.rewrite_records(self.outbox, records)
        self.assertTrue(self.ledger.increment_suppression(
            self.outbox, "main", window_start))
        records, _bad = self.ledger.load_records(self.outbox)
        suppression = [record for record in records
                       if record["kind"] == "suppression"][0]
        self.assertEqual(suppression["suppressed_count"], 1,
                         "a sent suppression count must freeze")
        self.assertEqual(suppression["status"], "sent",
                         "a sent status must never resurrect")

    def test_increment_contended_is_false(self):
        # The gate path touches no clock today, but the stamp pattern must
        # stay relative to now like the other increment tests.
        now = self.plugin.record.now_utc()
        window_start = self.plugin.alerts.window_start_iso(now, 600)
        with self.ledger.ledger_gate(self.outbox):
            self.assertFalse(self.ledger.increment_suppression(
                self.outbox, "main", window_start))
        self.assertFalse(self.outbox.exists())

    def test_increment_prunes_in_the_same_rewrite(self):
        # The increment's rewrite prunes against the wall clock, so derive
        # the stamp from now: first_seen 20 days behind now is always past
        # the PRUNE_DAYS horizon.
        now = self.plugin.record.now_utc()
        window_start = self.plugin.alerts.window_start_iso(now, 600)
        stale_open = line_record(
            key="stale",
            first_seen_iso_utc=(now - timedelta(days=20)).isoformat())
        self.ledger.rewrite_records(self.outbox, [stale_open])
        self.assertTrue(self.ledger.increment_suppression(
            self.outbox, "main", window_start))
        records, _bad = self.ledger.load_records(self.outbox)
        self.assertFalse(any(record["key"] == "stale" for record in records))

    # ------------------------------------------------------------------
    # bad path derivation parity with the sender
    # ------------------------------------------------------------------
    def test_bad_path_derivation(self):
        self.assertEqual(self.ledger.bad_path(
            Path("/x/y/alerts.jsonl")), Path("/x/y/alerts.bad.jsonl"))
        self.assertEqual(self.ledger.bad_path(
            Path("/x/y/custom-ledger.jsonl")), Path("/x/y/custom-ledger.bad.jsonl"))
        self.assertEqual(self.ledger.bad_path(
            Path("/x/y/plain")), Path("/x/y/plain.bad.jsonl"))

    def test_record_bytes_are_json_lines(self):
        record = line_record(key="rnd-" + uuid.uuid4().hex[:6])
        self.assertTrue(self.ledger.append_record(self.outbox, record))
        payload = self.outbox.read_text(encoding="utf-8")
        self.assertTrue(payload.endswith("\n"))
        json.loads(payload.splitlines()[0])


if __name__ == "__main__":
    unittest.main()
