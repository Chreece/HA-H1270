"""Offline regression tests for the actual publication helper."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "recorder_snapshot", ROOT / "custom_components/govee_light_local/recorder_snapshot.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class RecorderSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.snapshot = MODULE.RecorderSnapshot(clock=lambda: self.now)

    def test_repeated_status_reports(self):
        state = {"reported_status": "off", "reported_at": 0, "screen_sync": {
            "video_active": False, "received_frames": 0, "fixture_reported_at": 0}}
        original = self.snapshot.view(state)
        for i in range(1, 600):
            self.now = i / 10
            state["reported_at"] = i
            state["screen_sync"]["received_frames"] = i
            state["screen_sync"]["fixture_reported_at"] = i
            self.assertEqual(self.snapshot.view(state), original)
        self.now = 60.0
        self.assertEqual(self.snapshot.view(state)["reported_at"], 599)

    def test_meaningful_updates_are_immediate(self):
        state = {"reported_status": "off", "reported_at": 0, "screen_sync": {
            "video_active": False, "last_error": None}}
        self.snapshot.view(state)
        self.now = 1.0
        state["reported_status"] = "on"
        self.assertEqual(self.snapshot.view(state)["reported_status"], "on")
        self.now = 2.0
        state["screen_sync"]["video_active"] = True
        self.assertTrue(self.snapshot.view(state)["screen_sync"]["video_active"])
        self.now = 3.0
        state["screen_sync"]["last_error"] = "connection failed"
        self.assertEqual(self.snapshot.view(state)["screen_sync"]["last_error"], "connection failed")
        self.now = 4.0
        state["unknown_future_field"] = True
        self.assertTrue(self.snapshot.view(state)["unknown_future_field"])

    def test_coordinator_mutations_do_not_mutate_snapshot(self):
        state = {"screen_sync": {"received_frames": 1}}
        saved = self.snapshot.view(state)
        state["screen_sync"]["received_frames"] = 2
        self.assertEqual(saved["screen_sync"]["received_frames"], 1)


if __name__ == "__main__":
    unittest.main()
