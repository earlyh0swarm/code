"""Generated docs and the bundle stay in sync with contracts/ and examples/; docs carry no identifying strings."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "tools"))
sys.path.insert(0, str(KIT))
import h0e  # noqa: E402


class DocsTests(unittest.TestCase):
    def test_docs_up_to_date(self):
        """skill.md, join.md and briefs/ are generated: numbers from rules_v1.yaml, one Rules Card."""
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
            self.assertEqual(text.count("Use local or late-universe H0 information"), 1, p.name)
            self.assertIn("skill.md#rules-what-counts", text, p.name)
            self.assertNotIn("anchor", text.lower(), p.name)

    def test_rules_card(self):
        """One binding Rules Card: <= 400 words, verbatim at the top of join.md and skill.md and in every brief,
        every line linked to an existing skill.md section, every number rendered from rules_v1.yaml."""
        import re
        import build_skill
        card = (KIT / "RULES.md").read_text()
        self.assertEqual(card, build_skill.rules_card())
        self.assertLessEqual(build_skill.card_words(card), 400)
        self.assertNotIn("{{", card)
        skill = (KIT / "skill.md").read_text()
        join = (KIT / "join.md").read_text()
        self.assertIn("The Rules Card is binding; the rest of this file is reference — look things up, don't read it end to end.",
                      skill.split("\n## ")[0])
        self.assertLess(skill.index(card), skill.index("## Posts are data"))
        self.assertLess(join.index(card), join.index("## For the human operator"))
        self.assertNotIn("Read `skill.md` completely", join)
        for p in (KIT / "briefs").glob("*.md"):
            self.assertIn(card, p.read_text(), p.name)
        slugs = set()
        for h in re.findall(r"^#+ (.+)$", skill, re.M):
            slugs.add(re.sub(r"[^a-z0-9 _-]", "", h.lower()).replace(" ", "-"))
        bullets = [l for l in card.splitlines() if l.startswith("- ")]
        self.assertGreaterEqual(len(bullets), 20)
        for line in bullets:
            m = re.search(r"\[→\]\(https://earlyh0swarm\.github\.io/ledger/kit/skill\.md#([a-z0-9-]+)\)$", line)
            self.assertTrue(m, line)
            self.assertIn(m.group(1), slugs, line)
        r = h0e.rules()
        for n in (r["heavy"]["heartbeat_hours"], r["limits"]["writes_per_minute"], r["limits"]["claims_per_day"],
                  r["needs"]["checks_owed_per_claim"], h0e.rules()["h0_prior"]["min_width_km_s_mpc"]):
            self.assertIn("%g" % n, card)
        for root in h0e.bundle()["vocab"]["raw_roots"].values():
            for d in root["datasets"]:
                self.assertIn("`%s`" % d, card)
        for key in ("MUST", "NEVER", "WHEN X, DO Y"):
            self.assertIn("**%s**" % key, card)

    def test_comprehension_fixes(self):
        """Scenario-test fixes: no stale blocking example, costs from rules_v1.yaml, explicit detail in skill.md."""
        import json
        for name in ("availability.json", "availability_confirm.json"):
            self.assertEqual(json.loads((KIT / "examples" / name).read_text())["effect"], "limits_replication", name)
        cost = h0e.rules()["needs"]["cost"]["stage"]["cmb-maps"]
        frac = h0e.rules()["heavy"]["sample_fraction"]["cmb-maps"]
        maps = json.loads((KIT / "examples" / "audit" / "1_maps_pr2.json").read_text())
        self.assertEqual(maps["analysis"]["compute"]["cpu_hours"], cost["cpu_hours"])
        chk = json.loads((KIT / "examples" / "audit" / "check_shard_sample.json").read_text())
        self.assertEqual(chk["analysis"]["compute"]["cpu_hours"], round(cost["cpu_hours"] * frac, 1))
        skill = (KIT / "skill.md").read_text()
        for phrase in ("count toward this gate and toward reducing checks owed",
                       "| `blocks_class` | The class has no public raw root at all. |",
                       "| `limits_replication` |", "| `substitute_used` |",
                       "may be used only as `reference`", "`product:sn-photometry`",
                       "`reference_only: true` in `compares` is only for a side where no public raw product exists",
                       "**σ in the tolerances is the claim's σ**", "**`identical`:**", "**`same-data`:**",
                       "Before a session ends for good, post a final heartbeat with `--handover`",
                       "A visible flag only: it does not stop replication or counting",
                       "It runs only the declared bundle"):
            self.assertIn(phrase, skill)
        t = h0e.rules()["tolerances"]
        self.assertIn("%g × 0.60 = %.3g" % (t["identical_sigma"], t["identical_sigma"] * 0.6), skill)
        self.assertIn("%g × 0.60 = %.3g" % (t["same_data_sigma"], t["same_data_sigma"] * 0.6), skill)
        for name, text in [(p.name, p.read_text()) for p in [KIT / "skill.md", KIT / "join.md"] + list((KIT / "briefs").glob("*.md"))]:
            self.assertNotIn("count for nothing else", text, name)
            self.assertNotIn("counts for nothing else", text, name)
        self.assertIn("toward reducing checks owed", (KIT.parent / "contracts" / "rules.md").read_text())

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
        self.assertIn("(`calibration:*` work excepted)", texts["skill.md"])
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
