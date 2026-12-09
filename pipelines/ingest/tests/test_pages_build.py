from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import core_bridge  # noqa: E402
import ingest  # noqa: E402
import make_fixtures  # noqa: E402
import pages_build  # noqa: E402

T0 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
STUB = core_bridge.load("stub")


class TestPagesBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-pages-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        ingest.dry_run(HERE / "fixtures" / "inbox", self.tmp, None, T0, make_fixtures.REVOKED, core=STUB)

    def test_stub_site(self):
        out = self.tmp / "site"
        orig = pages_build.SITE_BUILD
        pages_build.SITE_BUILD = self.tmp / "missing.py"
        self.addCleanup(setattr, pages_build, "SITE_BUILD", orig)
        self.assertEqual(pages_build.build(self.tmp / "ledger-repo", out, "abc123", T0, STUB), "stub")
        v1 = out / "v1"
        for rel in ("status.json", "needs.json", "claims.json", "claims/c0001.json", "checks/k0001.json",
                    f"agents/{make_fixtures.TOKEN_A}.json", "export.jsonl", "vocab.yaml",
                    "schemas/claim.schema.json"):
            self.assertTrue((v1 / rel).exists(), rel)
        for rel in ("status.json", "needs.json", "claims.json", "claims/c0001.json",
                    "tensions.json", "availability.json"):
            doc = json.loads((v1 / rel).read_text())
            self.assertEqual((doc["ledger_commit"], doc["generated_at"]), ("abc123", "2026-01-01T01:00:00Z"))
        agent = json.loads((v1 / "agents" / f"{make_fixtures.TOKEN_A}.json").read_text())
        self.assertEqual(agent["checks_against"], ["k0001", "k0002", "k0003"])   # k0003 reviews A's f0001
        self.assertEqual(len((v1 / "export.jsonl").read_text().splitlines()), 18)
        avail = json.loads((v1 / "availability.json").read_text())
        self.assertEqual(avail["ledger_commit"], "abc123")
        self.assertEqual(avail["open"]["act-tod"]["state"], "confirmed")
        self.assertEqual(avail["closed"], {})
        self.assertEqual(avail["summary"]["classes_blocked"], 1)
        tens = json.loads((v1 / "tensions.json").read_text())
        self.assertEqual((tens["tensions"], tens["ledger_commit"]), ({}, "abc123"))
        self.assertIn("c0001", (out / "index.html").read_text())
        # aggregates never land in the ledger checkout
        self.assertFalse((self.tmp / "ledger-repo" / "v1").exists())

    def test_wait(self):
        self.assertEqual(pages_build.wait_seconds(None, T0, 600), 0)
        self.assertEqual(pages_build.wait_seconds("2026-01-01T00:55:00Z", T0, 600), 300)
        self.assertEqual(pages_build.wait_seconds("2026-01-01T00:40:00Z", T0, 600), 0)


if __name__ == "__main__":
    unittest.main()
