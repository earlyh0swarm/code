"""v1.3.11: light product stages are spot-checked by reproducing the declared product bytes."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import schema_check  # noqa: E402
import score  # noqa: E402
from test_rerun import RULES  # noqa: E402

SHA = "7a2191bc7147461f29cfc0d13904293e25ce310dff520bbd8589f8d5578eda77"
JOB = {"object_id": "c0001", "bundle_sha256": "0" * 64, "started_at": "2026-12-10T00:00:00Z",
       "mode": "product", "expected_products": [SHA], "log": []}


class ProductMode(unittest.TestCase):
    def run_score(self, spot, exit_code=0):
        d = Path(tempfile.mkdtemp())
        out = d / "spotcheck.json"
        if spot is not None:
            out.write_text(json.dumps(spot))
        r = score.score(dict(JOB), {"exit_code": exit_code, "image_digest": "x"}, out, RULES)
        self.assertEqual(schema_check.validate_rerun_result(r, proposed=True), [])
        return r

    def test_reproduced_product_passes(self):
        r = self.run_score({"product_sha256": SHA, "valid": True})
        self.assertTrue(r["pass"])
        self.assertEqual(r["mode"], "product")

    def test_different_bytes_fail(self):
        r = self.run_score({"product_sha256": "0" * 64})
        self.assertEqual(r["failure"], "product_mismatch")

    def test_missing_output_or_failed_run_is_bad_bundle(self):
        self.assertEqual(self.run_score(None)["failure"], "bad_bundle")
        self.assertEqual(self.run_score({"product_sha256": SHA}, exit_code=1)["failure"], "bad_bundle")


if __name__ == "__main__":
    unittest.main()


class NumericFallback(unittest.TestCase):
    """Floating-point products differ in the last digits across platforms: compare numerically (1e-6)."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "out").mkdir()
        (self.d / "expected").mkdir()
        self.posted = "# header A\n0.001 1.234567890123456e-10 0.05\n0.01 2.5e-05 0.05\n"
        self.sha = "a" * 64
        (self.d / "expected" / self.sha).write_text(self.posted)

    def score(self, produced):
        (self.d / "out" / "rate_table.txt").write_text(produced)
        (self.d / "out" / "spotcheck.json").write_text(json.dumps({"product_sha256": "b" * 64}))
        job = dict(JOB, expected_products=[self.sha], work=str(self.d))
        return score.score(job, {"exit_code": 0, "image_digest": "x"}, self.d / "out" / "spotcheck.json", RULES)

    def test_last_digit_jitter_passes(self):
        r = self.score("# header B (different comment)\n0.001 1.234567890123499e-10 0.05\n0.01 2.5000000000001e-05 0.05\n")
        self.assertTrue(r["pass"], r)
        self.assertEqual(r["tests"]["product"]["match_by"], "numeric")
        self.assertEqual(schema_check.validate_rerun_result(r, proposed=True), [])

    def test_real_difference_fails(self):
        r = self.score("0.001 1.2346e-10 0.05\n0.01 2.6e-05 0.05\n")
        self.assertEqual(r["failure"], "product_mismatch")

    def test_missing_declared_bytes_fails(self):
        (self.d / "expected" / self.sha).unlink()
        r = self.score(self.posted)
        self.assertEqual(r["failure"], "product_mismatch")


class ManifestNote(unittest.TestCase):
    def test_note_is_accepted(self):
        import rerun
        raw = json.dumps([{"url": "https://example.org/a.fits", "sha256": "a" * 64, "dest": "a.fits",
                           "note": "published ACT DR6 map"}]).encode()
        self.assertEqual(rerun.parse_manifest(raw, False)[0]["dest"], "a.fits")
