"""Static checks on the workflow files (stdlib only, no YAML parser)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERN = re.compile("/" + "Users/|/" + "home/|/" + "global/")


class TestWorkflows(unittest.TestCase):
    def test_ingest(self):
        text = (ROOT / "workflow.yml").read_text()
        self.assertRegex(text, r"concurrency:\n  group: ingest\n  cancel-in-progress: false")
        self.assertIn('paths: ["inbox/**"]', text)
        self.assertRegex(text, r'cron: "\*/15 \* \* \* \*"')
        self.assertIn("--reruns-github --commit", text)
        # the ledger push happens before reruns are dispatched and before the inbox is cleaned
        self.assertLess(text.index("name: Push ledger"), text.index("name: Dispatch reruns"))
        self.assertLess(text.index("name: Dispatch reruns"), text.index("name: Remove processed"))

    def test_mirror(self):
        text = (ROOT / "mirror.yml").read_text()
        self.assertRegex(text, r"concurrency:\n  group: mirror\n  cancel-in-progress: false")
        self.assertIn("mirror.py run --ledger ledger --store-github", text)
        ingest_wf = (ROOT / "workflow.yml").read_text()
        self.assertIn("--mirror-out", ingest_wf)
        self.assertLess(ingest_wf.index("name: Push ledger"), ingest_wf.index("name: Start product mirroring"))

    def test_digest(self):
        text = (ROOT / "digest.yml").read_text()
        self.assertRegex(text, r"concurrency:\n  group: ingest\n  cancel-in-progress: false")
        self.assertIn("digest.py run --ledger ledger --commit --push", text)
        ingest_wf = (ROOT / "workflow.yml").read_text()
        self.assertIn("--digest-out", ingest_wf)
        self.assertLess(ingest_wf.index("name: Push ledger"), ingest_wf.index("name: Start a digest"))

    def test_pages(self):
        text = (ROOT / "pages.yml").read_text()
        self.assertRegex(text, r"group: pages-wait\n      cancel-in-progress: true")
        self.assertIn('INTERVAL: "600"', text)
        self.assertIn("permissions: {}", text)
        self.assertIn("pages_build.py build", text)

    def test_deployed_names(self):
        """Names set on the inbox repo: vars INGEST_APP_ID, LEDGER_REPO, RERUNS_REPO, CODE_REPO,
        PRODUCTS_REPO (+ HF_DATASET_REPO, CODE_REF); secrets INGEST_APP_PRIVATE_KEY, HF_TOKEN."""
        allowed_vars = {"CODE_REF", "CODE_REPO", "HF_DATASET_REPO", "INGEST_APP_ID", "LEDGER_REPO",
                        "PRODUCTS_REPO", "RERUNS_REPO"}
        allowed_secrets = {"HF_TOKEN", "INGEST_APP_PRIVATE_KEY"}
        for name in ("workflow.yml", "mirror.yml", "digest.yml", "pages.yml"):
            text = (ROOT / name).read_text()
            self.assertLessEqual(set(re.findall(r"vars\.([A-Z_]+)", text)), allowed_vars, name)
            self.assertLessEqual(set(re.findall(r"secrets\.([A-Z_]+)", text)), allowed_secrets, name)
            self.assertNotIn("repository_owner }}/${{ vars.", text, name)

    def test_actions_pinned(self):
        for name in ("workflow.yml", "mirror.yml", "digest.yml", "pages.yml"):
            for ref in re.findall(r"uses: ([^\s]+)", (ROOT / name).read_text()):
                self.assertRegex(ref, r"@[0-9a-f]{40}$", f"{name}: {ref}")

    def test_no_identifying_paths(self):
        for p in ROOT.rglob("*"):
            if p.is_file() and p.suffix in {".py", ".yml", ".md", ".json"}:
                self.assertIsNone(PATTERN.search(p.read_text()), p)


if __name__ == "__main__":
    unittest.main()


class TestRulesVersion(unittest.TestCase):
    def test_ledger_meta_follows_rules_v1(self):
        import sys
        sys.path.insert(0, str(ROOT))
        import ingest
        text = (ROOT.parents[1] / "core" / "rules_v1.yaml").read_text()
        want = re.search(r'^rules_version:\s*"([^"]+)"', text, re.M).group(1)
        self.assertEqual(ingest.rules_version(), want)
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            ingest.init_ledger(Path(d))
            meta = __import__("json").loads((Path(d) / "ledger" / "meta.json").read_text())
        self.assertEqual(meta["rules_version"], want)
