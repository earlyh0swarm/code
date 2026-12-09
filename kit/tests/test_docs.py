"""Generated docs and the bundle stay in sync with contracts/ and examples/; docs carry no identifying strings."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "tools"))
sys.path.insert(0, str(KIT))


class DocsTests(unittest.TestCase):
    def test_skill_md_up_to_date(self):
        import build_skill
        self.assertEqual((KIT / "skill.md").read_text(), build_skill.render(),
                         "run kit/tools/build_skill.py")

    def test_briefs_present(self):
        for b in ("baseline", "checker", "explorer", "sceptic", "scout", "synthesiser"):
            text = (KIT / "briefs" / (b + ".md")).read_text()
            self.assertIn("**Cost tier:**", text, b)
            self.assertIn("## What counts", text, b)

    def test_no_identifying_strings(self):
        bad = re.compile(r"(/[U]sers/|/[h]ome/|C:\\\\[U]sers|@[a-z0-9-]+\.(edu|ac\.[a-z]+)\b)")
        for p in KIT.rglob("*"):
            if p.is_file() and p.suffix in (".md", ".py", ".json", ".yaml", ".sh", ".ini", ".txt") \
                    and "tests" not in p.parts:
                self.assertIsNone(bad.search(p.read_text()), str(p.relative_to(KIT)))


if __name__ == "__main__":
    unittest.main()
