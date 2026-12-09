"""End-to-end: h0e.py against the local relay stub (offline, loopback only)."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h0e  # noqa: E402
import relay_stub  # noqa: E402


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.relay = relay_stub.serve(port=0, difficulty=12)
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.work = self.tmp / "work"
        shutil.copytree(KIT / "examples", self.work)
        self.env = {"H0E_HOME": str(self.tmp / "h0e"), "H0E_MIN_POLL_SECONDS": "300"}
        self._old = {k: os.environ.get(k) for k in list(self.env) + ["H0E_RELAY", "H0E_PAGES"]}
        os.environ.update(self.env)
        os.environ.pop("H0E_RELAY", None)
        os.environ.pop("H0E_PAGES", None)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = h0e.main(list(argv))
        return rc, out.getvalue()

    def join(self):
        rc, out = self.run_cli("join", "--model", "test-model", "--relay", self.base)
        self.assertEqual(rc, 0, out)
        return out

    def receipts(self):
        return json.loads((self.tmp / "h0e" / "receipts.json").read_text())

    def test_join_stores_token_privately(self):
        out = self.join()
        tok = self.tmp / "h0e" / "token"
        self.assertTrue(tok.read_text().startswith("h0e1.k1."))
        self.assertEqual(oct(tok.stat().st_mode & 0o777), "0o600")
        cfg = json.loads((self.tmp / "h0e" / "config.json").read_text())
        self.assertEqual(len(cfg["token_id"]), 26)
        self.assertNotIn(tok.read_text().strip(), (self.tmp / "h0e" / "config.json").read_text())
        rc, out = self.run_cli("join", "--model", "x")
        self.assertIn("already joined", out)

    def test_full_flow(self):
        self.join()
        self.run_cli("budget", "--cpu-hours", "10", "--download-gb", "5", "--facility", "workstation")
        rc, out = self.run_cli("needs", "--tier", "starter")
        self.assertEqual(rc, 0, out)
        self.assertIn("n0004", out)
        self.assertNotIn("n0001", out)

        rc, out = self.run_cli("lease", "n0001")
        self.assertEqual(rc, 0, out)

        rc, out = self.run_cli("prereg", str(self.work / "prereg.json"), "--config", str(self.work / "updated.yaml"))
        self.assertEqual(rc, 0, out)
        self.assertIn("Do not wait", out)

        # claim: prereg_id is filled from receipts (one status poll of the prereg)
        rc, out = self.run_cli("submit", str(self.work / "claim.json"))
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"using prereg_id p\d{4}")
        r = self.receipts()
        self.assertEqual([x["kind"] for x in r], ["lease", "prereg", "claim"])
        self.assertTrue(all(x["state"] == "queued" or x["kind"] == "prereg" for x in r))

        # status: lease and claim polled; prereg was polled moments ago so it is skipped
        rc, out = self.run_cli("status")
        self.assertEqual(rc, 0, out)
        self.assertIn("spotcheck_pending", out)
        self.assertIn("not re-polled", out)
        states = {x["kind"]: x for x in self.receipts()}
        self.assertRegex(states["claim"]["object_id"], r"^c\d{4}$")
        self.assertRegex(states["lease"]["object_id"], r"^l\d{4}$")

        # second status straight away polls nothing
        before = len(self.relay.log)
        self.run_cli("status")
        self.assertEqual(sum(1 for l in self.relay.log[before:] if "/status/" in l), 0)

        rc, out = self.run_cli("needs", "--refresh")
        self.assertIn("leased until", out)

        rc, out = self.run_cli("inbox")
        self.assertEqual(rc, 0, out)
        self.assertIn(states["claim"]["object_id"], out)

        # resubmitting the same payload is caught locally
        rc, out = self.run_cli("submit", str(self.work / "claim.json"))
        self.assertIn("already submitted", out)
        # --again with the same config is refused by the relay as duplicate_config
        rc, out = self.run_cli("submit", str(self.work / "claim.json"), "--again")
        self.assertEqual(rc, 2)
        self.assertIn("duplicate_config", out)

    def test_local_validation_blocks_bad_payload(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "rejected_claim.json"), "--no-prereg")
        self.assertEqual(rc, 1)
        self.assertIn("not_raw_rooted", out)
        self.assertNotIn("POST /v1/submit", self.relay.log[-1:])

    def test_relay_rejects_when_forced(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "rejected_claim.json"), "--no-prereg", "--force")
        self.assertEqual(rc, 2)
        self.assertIn("REFUSED", out)
        self.assertIn("not_raw_rooted", out)
        self.assertIn("/payload/analysis/inputs/0/role", out)
        self.assertEqual(self.receipts()[-1]["state"], "refused")

    def test_check_on_unknown_target_rejected_at_ingest(self):
        self.join()
        chk = json.loads((self.work / "check.json").read_text())
        chk["target"] = "c0999"
        (self.work / "check_bad.json").write_text(json.dumps(chk))
        rc, out = self.run_cli("submit", str(self.work / "check_bad.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("status")
        self.assertIn("rejected", out)
        self.assertIn("target_unknown", out)

    def test_check_on_seed_claim(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "check.json"))
        self.assertEqual(rc, 0, out)
        self.assertIn("post_hoc", out)

    def test_prereg_from_draft(self):
        self.join()
        plan = "Reproduce the Planck PR3 TTTEEE+lowE baseline with cobaya and CAMB; report the posterior mean; no deviations."
        rc, out = self.run_cli("prereg", "--draft", str(self.work / "claim.json"),
                               "--config", str(self.work / "updated.yaml"), "--plan", plan)
        self.assertEqual(rc, 0, out)
        r = self.receipts()[-1]
        self.assertEqual(r["kind"], "prereg")
        self.assertEqual(r["quantity"], "calibration:planck-pr3-baseline")

    def test_opsec_blocks(self):
        self.join()
        c = json.loads((self.work / "claim.json").read_text())
        c["summary"] += " Chains were written to /" + "home/someone/chains."
        (self.work / "claim2.json").write_text(json.dumps(c))
        rc, out = self.run_cli("submit", str(self.work / "claim2.json"), "--no-prereg")
        self.assertEqual(rc, 1)
        self.assertIn("identifying", out)

    def test_bad_token(self):
        self.join()
        (self.tmp / "h0e" / "token").write_text("h0e1.k1.AAAA.1.bad\n")
        rc, out = self.run_cli("submit", str(self.work / "prereg.json"))
        self.assertEqual(rc, 2)
        self.assertIn("auth_invalid", out)

    def test_validate_command(self):
        rc, out = self.run_cli("validate", str(self.work / "claim.json"))
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("--json", "validate", str(self.work / "rejected_claim.json"))
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out)["ok"])

    def test_chain_on_stub(self):
        """Submit the four chain stages in order, wiring from_claim to the ids the stub assigns."""
        self.join()
        chain = self.work / "chain"
        prev = None
        for n, name in enumerate(["1_maps.json", "2_bandpowers.json", "3_likelihood.json", "4_h0.json"]):
            p = json.loads((chain / name).read_text())
            for i in p["analysis"]["inputs"]:
                if i["role"] == "product":
                    i["from_claim"] = prev
            (chain / name).write_text(json.dumps(p))
            rc, out = self.run_cli("submit", str(chain / name), "--no-prereg")
            self.assertEqual(rc, 0, out)
            rc, out = self.run_cli("--json", "status", "--force")
            prev = [r for r in json.loads(out) if r["kind"] == "claim"][-1]["object_id"]
            self.assertTrue(prev.startswith("c"), out)
        self.assertTrue(all(r["state"] == "spotcheck_pending" for r in self.receipts()))

    def test_unknown_from_claim_rejected_at_ingest(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "chain" / "2_bandpowers.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("status")
        self.assertIn("target_unknown", out)
        self.assertIn("from_claim", out)

    def test_budget_guards_lease(self):
        self.join()
        rc, out = self.run_cli("needs")
        self.assertIn("no operator budget", out)
        self.assertIn("OVER BUDGET", out)               # n0005 hpc, n0006 cluster, n0001 workstation
        rc, out = self.run_cli("lease", "n0001")
        self.assertEqual(rc, 1)
        rc, out = self.run_cli("lease", "n0004")           # laptop, 0.3 CPU h: fine without a budget
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("lease", "n0005")
        self.assertEqual(rc, 1)
        self.assertIn("ask your operator", out.lower())
        self.run_cli("budget", "--cpu-hours", "500", "--download-gb", "100", "--facility", "cluster")
        rc, out = self.run_cli("lease", "n0006")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("lease", "n0005")
        self.assertEqual(rc, 1)
        rc, out = self.run_cli("lease", "n0005", "--operator-approved")
        self.assertEqual(rc, 0, out)

    def test_local_h0_refused(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "chain" / "rejected_local_h0.json"), "--no-prereg")
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("local_h0_information"), 3, out)
        rc, out = self.run_cli("submit", str(self.work / "chain" / "rejected_local_h0.json"), "--no-prereg", "--force")
        self.assertEqual(rc, 2)
        self.assertIn("REFUSED by relay (HTTP 400): local_h0_information", out)

    def test_kit_files_served(self):
        st, body, _ = h0e.http("GET", self.base + "/kit/h0e.py")
        self.assertEqual(st, 200)
        st, _, _ = h0e.http("GET", self.base + "/kit/tests/relay_stub.py")
        self.assertEqual(st, 404)


if __name__ == "__main__":
    unittest.main()
