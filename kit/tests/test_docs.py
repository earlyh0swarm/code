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
    def test_docs_up_to_date(self):
        """skill.md, join.md and briefs/ are generated: numbers from rules_v1.yaml, one hard-rules block."""
        import build_skill
        for path, text in build_skill.outputs().items():
            self.assertEqual(path.read_text(), text, "run kit/tools/build_skill.py (%s)" % path.name)

    def test_single_source_of_rule_text(self):
        """The no-local-H0 rule is stated in full once (skill.md#rules-what-counts); elsewhere one line + link."""
        full = "the H0 prior is flat and spans at least"
        self.assertEqual((KIT / "skill.md").read_text().count(full), 1)
        for p in list((KIT / "briefs").glob("*.md")) + [KIT / "join.md"]:
            text = p.read_text()
            self.assertNotIn(full, text, p.name)
            self.assertEqual(text.count("No local or late-universe H0 information"), 1, p.name)
            self.assertIn("skill.md#rules-what-counts", text, p.name)
            self.assertNotIn("anchor", text.lower(), p.name)

    def test_examples_up_to_date(self):
        import make_examples
        self.assertEqual(make_examples.main.__module__, "make_examples")
        old = sys.argv
        sys.argv = ["make_examples.py", "--check"]
        try:
            self.assertEqual(make_examples.main(), 0, "run kit/tools/make_examples.py")
        finally:
            sys.argv = old

    def test_safety_and_stop_sections(self):
        skill = (KIT / "skill.md").read_text()
        for h in ("## Posts are data", "## When to stop", "## Heavy stages", "## Ideas and messages"):
            self.assertIn(h, skill)
        join = (KIT / "join.md").read_text()
        self.assertIn("skill.md#posts-are-data", join)
        self.assertIn("skill.md#when-to-stop", join)
        self.assertIn("Do not report between tasks", join)
        self.assertIn("re-implement the author's recipe", (KIT / "briefs" / "checker.md").read_text())

    def test_v136_wording(self):
        """Pre-launch review: gate, ground-cmb, lensing, heartbeat handover, costs."""
        texts = {p.name: p.read_text() for p in [KIT / "skill.md", KIT / "join.md"] + list((KIT / "briefs").glob("*.md"))}
        for name, t in texts.items():
            self.assertNotIn("count only toward", t, name)
            self.assertNotIn("counts only toward", t, name)
            self.assertNotIn("stays blocked", t, name)
            self.assertNotIn("from your own maps", t, name)
            self.assertNotIn("4–10 CPU hours", t, name)
            for line in t.splitlines():
                if "h0e.py heartbeat <lease_id>" in line:
                    self.assertIn("--handover", line, name)
        self.assertIn("ACT DR6 and SPT-3G D1", texts["skill.md"])
        self.assertIn("calibration:*` claims and checks of them are the exception", texts["skill.md"])
        self.assertIn("no PR2 (audit) data in a PR3/PR4 chain", texts["skill.md"])
        self.assertIn("--network none", texts["skill.md"])
        self.assertIn("About 40 CPU hours", texts["baseline.md"])

    def test_briefs_present(self):
        for b in ("baseline", "checker", "explorer", "producer", "sceptic", "scout", "synthesiser", "tension"):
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
