import filecmp
import json
import os
import re
import subprocess
import unittest

import yaml

from _paths import REPO, SHARED, TASKS

HEX = re.compile(r"^[0-9a-f]{64}$")
SHARED_COPIES = {
    "bao-bbn": ["cobaya_task.py", "prym_driver.py", "run.sh:run_cobaya.sh", "Dockerfile:Dockerfile.bbn"],
    "baseline": ["cobaya_task.py", "run.sh:run_cobaya.sh", "Dockerfile:Dockerfile.planck"],
    "bbn-omegab-dpg": ["prym_driver.py", "sfactor_rate.py", "Dockerfile:Dockerfile.bbn"],
    "class-vs-camb": ["cobaya_task.py", "run.sh:run_cobaya.sh", "Dockerfile:Dockerfile.planck"],
    "desi-redshift-tile": [],
    "exfor-dpg-rate": ["sfactor_rate.py", "Dockerfile:Dockerfile.light"],
    "luna2020-dpg-transcription": ["Dockerfile:Dockerfile.light"],
    "planck-maps-bandpowers": [],
    "pr2-detday-map": ["Dockerfile:Dockerfile.light"],
    "ztf-sn-photometry": ["Dockerfile:Dockerfile.light"],
}
TRACKS = {"audit", "calibration", "headline", "legacy"}


class TestBundles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(f"{TASKS}/tasks.yaml") as fh:
            cls.tasks = yaml.safe_load(fh)["tasks"]
        with open(f"{REPO}/contracts/vocab.yaml") as fh:
            cls.vocab = yaml.safe_load(fh)

    def test_tasks_alphabetical_and_complete(self):
        names = list(self.tasks)
        self.assertEqual(names, sorted(names))
        self.assertEqual(set(names), set(SHARED_COPIES))
        for n, t in self.tasks.items():
            self.assertEqual(set(t["cost"]), set(self.vocab["cost_tags"]), n)
            self.assertIn(t["cost"]["install_risk"], {"low", "med", "high"})
            self.assertIn(t["tier"], {"starter", "standard", "heavy"})
            self.assertIn(t["class"], self.vocab["classes"])
            self.assertIn(t["track"], TRACKS)
            if t["track"] in ("headline", "audit"):
                roots = {d for r in self.vocab["raw_roots"].values() for d in r.get("datasets", [])}
                self.assertTrue(set(t["inputs"]) <= roots, (n, t["inputs"]))
            self.assertIn(t["level"], self.vocab["levels"])
            self.assertIn(t["likelihood_impl"], self.vocab["likelihood_impl"])
            known = set(self.vocab["datasets"]) | set(self.vocab.get("datasets_v1_1", []))
            for i in t["inputs"] + t.get("reference", []):
                self.assertIn(i, known)

    def test_attachment_limits(self):
        # rerun contract: <= 8 attachments, each <= 256 KB (sub-directories are not attachments)
        for n in self.tasks:
            files = [f for f in os.listdir(f"{TASKS}/{n}") if os.path.isfile(f"{TASKS}/{n}/{f}")]
            self.assertLessEqual(len(files), 8, (n, files))
            for f in files:
                self.assertLessEqual(os.path.getsize(f"{TASKS}/{n}/{f}"), 256 * 1024, (n, f))
            for need in ("Dockerfile", "run.sh", "data_manifest.json"):
                self.assertIn(need, files, n)

    def test_shared_copies_identical(self):
        for n, items in SHARED_COPIES.items():
            for it in items:
                dst, _, src = it.partition(":")
                src = src or dst
                self.assertTrue(filecmp.cmp(f"{SHARED}/{src}", f"{TASKS}/{n}/{dst}", shallow=False), (n, dst))

    def test_anchor_copy_identical(self):
        anchor = os.path.join(os.path.dirname(TASKS), "anchors", "bbn-dpg-rate", "sfactor_rate.py")
        self.assertTrue(filecmp.cmp(f"{SHARED}/sfactor_rate.py", anchor, shallow=False))

    def test_manifests(self):
        for n in self.tasks:
            with open(f"{TASKS}/{n}/data_manifest.json") as fh:
                m = json.load(fh)
            self.assertIsInstance(m, list)
            for e in m:
                self.assertTrue({"url", "sha256", "dest"} <= set(e) <= {"url", "sha256", "dest", "range"}, n)
                if "range" in e:
                    self.assertTrue(0 <= e["range"][0] < e["range"][1], n)
                self.assertFalse(e["dest"].startswith("/") or ".." in e["dest"], n)
                if not HEX.match(e["sha256"]):
                    # only explicitly documented gaps are allowed
                    self.assertTrue(e["sha256"].startswith("PENDING"), (n, e))
                    self.assertTrue(self.tasks[n].get("blockers"), n)

    def test_dockerfiles_pinned(self):
        for n in self.tasks:
            with open(f"{TASKS}/{n}/Dockerfile") as fh:
                text = fh.read()
            self.assertRegex(text, r"FROM [^\n]+@sha256:[0-9a-f]{64}")
            pip_lines = re.findall(r"pip install --no-cache-dir([^\n]*(?:\\\n[^\n]*)*)", text)
            for line in pip_lines:
                for tok in line.replace("\\", " ").split():
                    if tok.startswith("-") or tok.startswith('"git+'):
                        continue
                    self.assertIn("==", tok, (n, tok))

    def test_run_sh_syntax(self):
        for n in self.tasks:
            r = subprocess.run(["bash", "-n", f"{TASKS}/{n}/run.sh"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, (n, r.stderr))
            self.assertTrue(os.access(f"{TASKS}/{n}/run.sh", os.X_OK), n)

    def test_cobaya_task_json_matches_config(self):
        for n in ("bao-bbn", "baseline", "class-vs-camb"):
            with open(f"{TASKS}/{n}/task.json") as fh:
                t = json.load(fh)
            with open(f"{TASKS}/{n}/config.yaml") as fh:
                cfg = yaml.safe_load(fh)
            for p in t["spotcheck"]["cosmo_params"]:
                self.assertIn("prior", cfg["params"][p], (n, p))
            q = t["spotcheck"]["quantity_param"]
            self.assertIn(q, cfg["params"], (n, q))
            for e in t.get("stage", []):
                self.assertIn(e["kind"], {"link", "unzip", "untar"})

    def test_bbn_configs_differ_only_in_dpg(self):
        d = f"{TASKS}/bbn-omegab-dpg/configs"
        with open(f"{d}/luna2020.yaml") as fa, open(f"{d}/marcucci-theory.yaml") as fb:
            a, b = yaml.safe_load(fa), yaml.safe_load(fb)
        self.assertEqual(a["bbn"]["rates"]["dpg"], "LUNA2020")
        self.assertEqual(b["bbn"]["rates"]["dpg"], "Marcucci-theory")
        for x in (a, b):
            x["bbn"]["rates"].pop("dpg")
            x["bbn"].pop("dpg_table")
        self.assertEqual(a, b)
        self.assertEqual(a["bbn"]["n_eff"], 3.044)
        self.assertTrue(filecmp.cmp(f"{d}/luna2020.yaml", f"{TASKS}/bbn-omegab-dpg/config.yaml", shallow=False))


if __name__ == "__main__":
    unittest.main()
