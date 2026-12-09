import re
import unittest

import yaml

from _paths import REPO, SCIENCE

HEX = re.compile(r"^[0-9a-f]{64}$")


def walk(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, f"{path}/{k}")
            yield (f"{path}/{k}", k, v)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}[{i}]")


class TestDatasets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(f"{SCIENCE}/datasets.yaml") as fh:
            cls.d = yaml.safe_load(fh)
        with open(f"{REPO}/contracts/vocab.yaml") as fh:
            cls.vocab = yaml.safe_load(fh)

    def test_every_vocab_dataset_is_covered(self):
        self.assertEqual(set(self.d["datasets"]), set(self.vocab["datasets"]))

    def test_alphabetical(self):
        keys = list(self.d["datasets"])
        self.assertEqual(keys, sorted(keys))
        codes = list(self.d["codes"])
        self.assertEqual(codes, sorted(codes, key=str.lower))

    def test_status_values(self):
        ok = {"confirmed-public", "public-on-request", "not-public", "unconfirmed", "n/a"}
        for k, v in self.d["datasets"].items():
            self.assertIn(v["status"], ok, k)
            if k != "other":
                self.assertIn("checked", v, k)
                self.assertIn("licence", v, k)

    def test_hashes_are_sha256(self):
        for path, key, val in walk(self.d):
            if key == "sha256":
                self.assertRegex(str(val), HEX, path)
            if key == "sha256_status":
                self.assertIn(val, {"computed", "unconfirmed"}, path)


if __name__ == "__main__":
    unittest.main()
