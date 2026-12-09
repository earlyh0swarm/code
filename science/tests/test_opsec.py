"""No home paths, hostnames or e-mail addresses in science/ (mirrors WS8's opsec-lint)."""
import os
import re
import unittest

from _paths import SCIENCE

PATTERNS = [re.compile(p) for p in (r"/Users/", r"/home/", r"/private/tmp", r"[\w.+-]+@[\w-]+\.[\w.]+",
                                    r"\.local\b", r"prefix:")]
ALLOW = {r"[\w.+-]+@[\w-]+\.[\w.]+": ("@sha256:", "git+https://", "@v0.16", "@<commit>", "@${CLIPY_COMMIT}")}


class TestOpsec(unittest.TestCase):
    def test_no_leaks(self):
        bad = []
        for root, _, files in os.walk(SCIENCE):
            if "__pycache__" in root:
                continue
            for f in files:
                if f == "test_opsec.py" or f.endswith((".pyc",)):
                    continue
                path = os.path.join(root, f)
                with open(path, errors="replace") as fh:
                    for n, line in enumerate(fh, 1):
                        for pat in PATTERNS:
                            if pat.search(line):
                                allowed = ALLOW.get(pat.pattern, ())
                                if any(a in line for a in allowed):
                                    continue
                                bad.append(f"{os.path.relpath(path, SCIENCE)}:{n}: {line.strip()[:80]}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
