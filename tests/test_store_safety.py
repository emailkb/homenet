"""Persistence tests use an isolated directory and never import the live app/poller."""
import copy
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import store as module
from app.store import Store


def device(mac="A", **fields):
    return {"mac": mac, "name": f"fixture-{mac}", "ip": "192.0.2.1", "online": True,
            "down": 3, "up": 2, **fields}


class StoreSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.tmp) / "seen.json"
        self.t = 0
        self.enterContext(patch.object(module.time, "monotonic", side_effect=lambda: self.t))
        self.enterContext(patch.object(module, "now_iso", side_effect=lambda: f"fixture-t{self.t}"))

    def saved(self):
        return json.loads(self.path.read_bytes())

    def test_throttle_batches_observations_and_flush_commits_the_tail_once(self):
        s = Store(self.path)
        with patch.object(os, "replace", wraps=os.replace) as replace:
            s.flush()
            s.update([])
            self.assertFalse(self.path.exists())
            s.update([device()])
            for self.t in range(1, module.FLUSH_INTERVAL):
                s.update([device()])
            self.assertEqual(replace.call_count, 1)
            self.assertEqual(self.saved()["seen"]["A"]["last_seen"], "fixture-t0")
            self.t = module.FLUSH_INTERVAL
            s.update([device()])
            self.assertEqual(replace.call_count, 2)
            self.t += 1
            s.update([device(name="new name"), device("B")])
            self.assertNotIn("B", self.saved()["seen"])
            s.flush()
            s.flush()
            self.assertEqual(replace.call_count, 3)
        restored = Store(self.path)
        self.assertEqual(restored.seen, s.seen)
        self.assertEqual(restored.events, s.events)
        self.assertEqual(restored.seen["A"], {"first_seen": "fixture-t0", "last_seen": f"fixture-t{self.t}",
                                             "name": "new name", "ip": "192.0.2.1"})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode) & 0o077, 0)

    def test_rate_only_updates_are_bounded_and_do_not_dirty_metadata(self):
        s = Store(self.path)
        with patch.object(os, "replace", wraps=os.replace) as replace:
            row = device()
            for n in range(module.HISTORY_LEN + 3):
                row.update(down=n, up=0)
                s.update([row])  # all within the same timestamp, but each is a genuine sample
                s.flush()
            self.assertEqual(replace.call_count, 1)
            self.assertEqual(row["history"], list(range(3, module.HISTORY_LEN + 3)))
            s.update([device(ip="192.0.2.2")])
            s.flush()
            self.assertEqual(replace.call_count, 2)
            self.assertEqual(self.saved()["seen"]["A"]["ip"], "192.0.2.2")

    def test_display_only_never_creates_state_or_a_baseline(self):
        s = Store(self.path)
        self.t = module.WARMUP + 1
        s.update([device("Snapshot")], record_events=False)
        for flag in ("idle", "cached", "snapshot", "grace"):
            row = device("Synthetic", **{flag: True})
            s.update([row])
            self.assertEqual((row["first_seen"], row["last_seen"], row["history"]), (None, None, []))
        s.flush()
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assertEqual((s.seen, s.rates), ({}, {}))
        s.update([device()])
        self.assertEqual(s.events, [])  # the first genuine poll was a baseline, not a join

    def test_read_only_polls_enrich_without_mutating_any_tracking_or_flushing_pending_work(self):
        s = Store(self.path)
        s.update([device()])
        self.t = 1
        s.update([device(up=10)])  # leave a real update pending
        before = copy.deepcopy((s.seen, s.events, s.rates, s._online_prev, s._last))
        self.t = module.WARMUP + module.GRACE + module.FLUSH_INTERVAL
        with patch.object(s, "_save", side_effect=AssertionError("presentation attempted I/O")):
            for state in ("idle", "cached", "snapshot"):
                for rows, record in (([device(name="stale"), device("B")], False),
                                     ([device(source=state), device("B", source=state)], True)):
                    s.update(rows, record_events=record)
                    self.assertEqual((rows[0]["first_seen"], rows[0]["last_seen"], rows[0]["history"]),
                                     ("fixture-t0", "fixture-t1", [5, 13]))
                    self.assertIsNone(rows[1]["first_seen"])
                    self.assertEqual(rows[1]["history"], [])
                    rows[0]["history"].clear()  # detached view, not the rolling history
            s.update([], record_events=False)
        self.assertEqual(before, (s.seen, s.events, s.rates, s._online_prev, s._last))
        self.assertEqual(self.saved()["seen"]["A"]["last_seen"], "fixture-t0")
        s.flush()
        self.assertEqual(self.saved()["seen"], s.seen)
        s.update([device("B")])
        self.assertEqual([(e["kind"], e["mac"]) for e in s.events], [("joined", "B"), ("left", "A")])

    def test_grace_only_debounces_membership_never_creates_samples_or_refreshes_last_seen(self):
        s = Store(self.path)
        s.update([])
        self.t = module.WARMUP + 1
        s.update([device()])
        last_seen = s.seen["A"]["last_seen"]
        self.t += module.GRACE - 1
        rows = []
        s.update(rows)
        ghost, = rows
        self.assertTrue(ghost["grace"])
        self.assertEqual((ghost["down"], ghost["up"], ghost["history"], ghost["last_seen"]),
                         (0, 0, [5], last_seen))
        s.update([ghost, device("B", cached=True), device("C")])  # mixed input
        self.assertEqual(set(s.seen), {"A", "C"})
        self.t += 1
        rows = [device("C")]
        s.update(rows)
        self.assertEqual([d["mac"] for d in rows], ["C"])
        self.assertEqual([(e["kind"], e["mac"]) for e in s.events],
                         [("joined", "A"), ("joined", "C"), ("left", "A")])
        self.assertEqual((list(s.rates["A"]), s.seen["A"]["last_seen"]), ([5], last_seen))
        s.flush()
        self.assertEqual(Store(self.path).events, s.events)

    def test_offline_row_is_not_an_online_sighting_or_rate_sample(self):
        s = Store(self.path)
        rows = [device(online=False)]
        s.update(rows)
        s.flush()
        self.assertEqual((s.seen, s.events, s.rates), ({}, [], {}))
        self.assertFalse(self.path.exists())
        self.assertEqual(rows[0]["history"], [])

    def test_legacy_history_and_extension_fields_survive_roundtrip(self):
        event = {"ts": "past", "kind": "joined", "mac": "Z", "name": "past name", "v": 4}
        seen = {"Z": {"first_seen": "long ago", "last_seen": "past", "unknown": [1, 2]},
                "A": {"first_seen": "older", "note": "keep this"}}
        for legacy in ({"seen": seen}, {"events": [event]}, {"seen": seen, "events": [event], "v": 2}):
            with self.subTest(legacy=legacy):
                self.path.write_text(json.dumps(legacy))
                s = Store(self.path)
                row = device("Z", name="not an observation")
                s.update([row], False)
                self.assertEqual(row["first_seen"], "long ago" if "seen" in legacy else None)
                s.update([device()])
                s.flush()
                saved = self.saved()
                self.assertEqual(saved["events"], legacy.get("events", []))
                if "seen" in legacy:
                    self.assertEqual(saved["seen"]["Z"], seen["Z"])
                    self.assertEqual(saved["seen"]["A"]["first_seen"], "older")
                    self.assertEqual(saved["seen"]["A"]["note"], "keep this")
                if "v" in legacy:
                    self.assertEqual(saved["v"], 2)

    def test_corrupt_or_unrecognized_state_is_visible_and_left_byte_for_byte_intact(self):
        for raw in (b"", b"{", b"\xff", b"[]", b'{"unknown":4}', b'{"seen":[]}',
                    b'{"seen":{"A":null}}', b'{"seen":{"A":{}}}', b'{"events":{}}',
                    b'{"events":[null]}', b'{"events":[{}]}', b'{"seen":{},"seen":{}}',
                    b'{"seen":{},"extra":NaN}'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "seen.json; file left untouched"):
                    Store(self.path)
                self.assertEqual(self.path.read_bytes(), raw)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_unreadable_is_not_confused_with_first_run(self):
        self.path.write_bytes(b'{"seen":{}}')
        with patch.object(Path, "open", side_effect=PermissionError("unreadable")):
            with self.assertRaisesRegex(PermissionError, "unreadable"):
                Store(self.path)
        self.assertEqual(self.path.read_bytes(), b'{"seen":{}}')

    def test_sync_order_and_atomic_visibility(self):
        s = Store(self.path)
        s.update([device()])
        old = self.path.read_bytes()
        self.t = 1
        s.update([device("B")])
        steps = []
        sync, replace = os.fsync, os.replace

        def track_sync(fd):
            steps.append("sync-directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "sync-file")
            return sync(fd)

        def track_replace(src, dst):
            steps.append("replace")
            self.assertEqual((Path(src).parent, Path(dst)), (self.path.parent, self.path))
            self.assertEqual(self.path.read_bytes(), old)
            self.assertEqual(json.loads(Path(src).read_bytes())["seen"], s.seen)
            return replace(src, dst)

        with patch.object(os, "fsync", side_effect=track_sync), patch.object(os, "replace", side_effect=track_replace):
            s.flush()
        self.assertEqual(steps, ["sync-file", "replace", "sync-directory"])
        self.assertEqual(self.saved()["seen"], s.seen)

    def test_failed_pre_replace_steps_preserve_old_bytes_clean_temp_and_allow_retry(self):
        for target in ("json.dump", "os.fsync", "os.replace"):
            with self.subTest(target=target):
                self.t = 0
                self.path.unlink(missing_ok=True)
                s = Store(self.path)
                s.update([device()])
                original = self.path.read_bytes()
                self.t += 1
                s.update([device("B")])
                with patch("app.store." + target, side_effect=OSError("write failed")):
                    with self.assertRaisesRegex(OSError, "write failed"):
                        s.flush()
                self.assertEqual(s.persistence_error, "write failed")
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])
                s.flush()
                self.assertEqual(self.saved()["seen"], s.seen)
                self.assertIsNone(s.persistence_error)

    def test_directory_sync_failure_after_replace_is_visible_and_retried(self):
        s = Store(self.path)
        sync = os.fsync

        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError("directory sync failed")
            return sync(fd)

        with patch.object(os, "fsync", side_effect=fail_directory), self.assertLogs(module.log, "ERROR") as logs:
            s.update([device()])
        self.assertIn("directory sync failed", "\n".join(logs.output))
        self.assertEqual(s.persistence_error, "directory sync failed")
        self.assertEqual(self.saved()["seen"], s.seen)  # already renamed; still pending durability
        with patch.object(os, "fsync", wraps=sync) as synced:
            s.flush()
            self.assertEqual(synced.call_count, 2)
        self.assertIsNone(s.persistence_error)

    def test_automatic_write_failures_are_reported_and_retries_throttled(self):
        s = Store(self.path)
        with patch.object(os, "replace", side_effect=OSError("disk full")) as fail:
            with self.assertLogs(module.log, "ERROR") as logs:
                s.update([device()])
                self.t = 1
                s.update([device("B")])
            self.assertEqual(fail.call_count, 1)
            self.assertIn("disk full", "\n".join(logs.output))
            self.assertFalse(self.path.exists())
        self.t = module.FLUSH_INTERVAL
        s.update([device("C")])
        self.assertEqual(set(self.saved()["seen"]), {"A", "B", "C"})
        self.assertIsNone(s.persistence_error)

    def test_changed_or_removed_file_is_not_silently_replaced_by_pending_state(self):
        for external in (b"broken history", None):
            with self.subTest(external=external):
                self.path.write_bytes(b'{"seen":{}}')
                s = Store(self.path)
                s.update([device()])
                self.t += 1
                s.update([device("B")])
                if external is None:
                    self.path.unlink()
                else:
                    self.path.write_bytes(external)
                with self.assertRaisesRegex(OSError, "refusing to overwrite"):
                    s.flush()
                self.assertEqual(self.path.read_bytes() if self.path.exists() else None, external)
                self.assertEqual(list(self.path.parent.glob(".seen.json.*")), [])
