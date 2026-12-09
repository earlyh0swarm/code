"""Parity: the kit's bundled validator and core.validate.static agree on (code, field) for every
example and contract fixture. Runs only when a core at the same rules version is importable
(e.g. on the integration branch); skipped otherwise."""
import json
import sys
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(KIT.parent))
import h0e  # noqa: E402

# a check's validity depends on its target (rules.md 1.8); these are the targets the examples assume
TARGET_QUANTITY = {"check.json": "calibration:planck-pr3-baseline", "check_valid.json": "calibration:planck-pr3-baseline",
                   "check_shard_sample.json": "product:cmb-maps"}


def _core():
    return h0e.compatible_core()


class ParityTests(unittest.TestCase):
    def test_examples_and_fixtures(self):
        core = _core()
        if core is None:
            self.skipTest("no core at rules %s importable" % h0e.rules()["rules_version"])
        files = [p for p in sorted((KIT / "examples").rglob("*.json")) if "manifest" not in p.name]
        files += sorted((KIT.parent / "contracts" / "fixtures").glob("*.json"))
        for p in files:
            d = json.loads(p.read_text())
            pl = d["payload"] if "expected_errors" in d else d
            kind = pl["kind"]
            atts = h0e.auto_attachments(pl, p, []) if "analysis" in pl else []
            tq = TARGET_QUANTITY.get(p.name)
            with self.subTest(p.name):
                got_core = {(getattr(e, "code", None) or e["code"],
                             e["field"] if isinstance(e, dict) else getattr(e, "field", None))
                            for e in core.static(kind, pl, atts, target_quantity=tq)}
                got_kit = {(e["code"], e["field"]) for e in h0e.static_validate(kind, pl, atts or None, tq)
                           if e["severity"] == "error"}
                self.assertEqual(sorted(got_kit), sorted(got_core))


if __name__ == "__main__":
    unittest.main()
