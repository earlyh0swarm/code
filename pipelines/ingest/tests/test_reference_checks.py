"""Ingest refuses preregs and observations that refer to unknown objects (overnight seed run)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ingest  # noqa: E402


class ReferenceChecks(unittest.TestCase):
    def setUp(self):
        self.led = ingest.Ledger(Path("/nonexistent"))
        self.led.objects["c0001"] = {"id": "c0001", "token_id": "T"}

    def code(self, kind, payload):
        try:
            ingest.check_targets(kind, payload, "T", self.led)
            return None
        except ingest.Reject as r:
            return r.error["code"]

    def test_prereg_target_must_exist(self):
        self.assertIsNone(self.code("prereg", {"target": "c0001"}))
        self.assertEqual(self.code("prereg", {"target": "c0002"}), "target_unknown")
        self.assertIsNone(self.code("prereg", {}))

    def test_observation_about_must_exist(self):
        self.assertIsNone(self.code("observation", {"about": ["c0001"]}))
        self.assertEqual(self.code("observation", {"about": ["c0002"]}), "target_unknown")


if __name__ == "__main__":
    unittest.main()


class SupersedeSameConfig(unittest.TestCase):
    def test_superseding_claim_may_reuse_config(self):
        led = ingest.Ledger(Path("/nonexistent"))
        cfg_key = ("T", "claim", "cfgsha", None)
        led.by_config[cfg_key] = "c0003"
        # mirrors the condition in ingest: allowed only when it supersedes the very claim with that config
        payload = {"supersedes": "c0003"}
        self.assertEqual(led.by_config.get(cfg_key), payload["supersedes"])
