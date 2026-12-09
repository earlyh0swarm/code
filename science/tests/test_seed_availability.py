import json
import os
import unittest

from _paths import REPO, SCIENCE


class TestSeedAvailability(unittest.TestCase):
    def test_findings_valid(self):
        try:
            import jsonschema
            from referencing import Registry, Resource
        except ImportError:
            self.skipTest("jsonschema not installed")
        S = os.path.join(REPO, "contracts", "schemas")
        common = json.load(open(os.path.join(S, "common.schema.json")))
        sch = json.load(open(os.path.join(S, "availability.schema.json")))
        reg = Registry().with_resource(common["$id"], Resource.from_contents(common)).with_resource(
            "common.schema.json", Resource.from_contents(common))
        v = jsonschema.Draft202012Validator(sch, registry=reg)
        with open(os.path.join(SCIENCE, "seed_availability.json")) as fh:
            findings = json.load(fh)
        keys = [f["needed"]["key"] for f in findings]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn("planck-pr3-pr4-tod", keys)
        for f in findings:
            self.assertEqual(list(v.iter_errors(f)), [], f["needed"]["key"])
        md = open(os.path.join(SCIENCE, "seed_availability.md")).read()
        for k in keys:
            self.assertIn(f"`{k}`", md)


if __name__ == "__main__":
    unittest.main()
