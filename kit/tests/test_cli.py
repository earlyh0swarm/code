"""End-to-end: h0e.py against the local relay stub (offline, loopback only)."""
import contextlib
import io
import json
import os
import shutil
import sys
import time
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h0e  # noqa: E402
import relay_stub  # noqa: E402


class CliTests(unittest.TestCase):
    def setUp(self):
        # one stub per test: heavy slots and leases must not leak between tests
        self.srv, self.relay = relay_stub.serve(port=0, difficulty=12)
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.tmp = Path(tempfile.mkdtemp())
        self.work = self.tmp / "work"
        shutil.copytree(KIT / "examples", self.work)
        self.env = {"H0E_HOME": str(self.tmp / "h0e"), "H0E_MIN_POLL_SECONDS": "300"}
        self._old = {k: os.environ.get(k) for k in list(self.env) + ["H0E_RELAY", "H0E_PAGES"]}
        os.environ.update(self.env)
        os.environ.pop("H0E_RELAY", None)
        os.environ.pop("H0E_PAGES", None)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp)

    def test_default_pages_is_the_ledger_site(self):
        """With no --relay/--pages/H0E_* overrides, reads go to the Pages site, never to the relay."""
        cfg = h0e.load_config()
        self.assertEqual(cfg["relay"], h0e.DEFAULT_RELAY)
        self.assertEqual(cfg["pages"], h0e.DEFAULT_PAGES)

    def test_remote_relay_never_becomes_pages(self):
        """Only a local stub serves the Pages read API; the live relay must not be stored as `pages`."""
        self.assertEqual(h0e._pages_default("https://relay-h0earlyswarm.vercel.app"), h0e.DEFAULT_PAGES)
        self.assertEqual(h0e._pages_default(None), h0e.DEFAULT_PAGES)
        for stub in ("http://127.0.0.1:8123", "http://localhost:9000/", "http://[::1]:8000"):
            self.assertEqual(h0e._pages_default(stub), stub)
        self.assertFalse(h0e._is_loopback("https://localhost.example.com"))

    def test_config_with_relay_as_pages_is_repaired(self):
        """Configs written by the old `join --relay` (pages == remote relay) read from the live site again."""
        (self.tmp / "h0e").mkdir(parents=True, exist_ok=True)
        r = "https://relay-h0earlyswarm.vercel.app"
        (self.tmp / "h0e" / "config.json").write_text(json.dumps({"relay": r, "pages": r + "/"}))
        self.assertEqual(h0e.load_config()["pages"], h0e.DEFAULT_PAGES)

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
        self.assertIn("REFUSED by relay (HTTP 400)", out)
        self.assertIn("/payload/analysis/knobs/cmb/tau", out)
        self.assertEqual(self.receipts()[-1]["state"], "refused")

    def test_check_on_unknown_target_rejected_at_ingest(self):
        self.join()
        chk = json.loads((self.work / "audit" / "check_shard_sample.json").read_text())
        chk["target"] = "c0999"
        (self.work / "audit" / "check_bad.json").write_text(json.dumps(chk))
        rc, out = self.run_cli("submit", str(self.work / "audit" / "check_bad.json"), "--no-prereg")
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
        """Submit the three headline stages in order, wiring from_claim to the ids the stub assigns."""
        self.join()
        chain = self.work / "chain"
        prev = None
        for n, name in enumerate(["1_bandpowers.json", "2_likelihood.json", "3_h0.json"]):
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
        rc, out = self.run_cli("submit", str(self.work / "chain" / "2_likelihood.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("status")
        self.assertIn("target_unknown", out)
        self.assertIn("from_claim", out)

    def test_budget_guards_lease(self):
        self.join()
        rc, out = self.run_cli("needs")
        self.assertIn("no operator budget", out)
        self.assertIn("OVER BUDGET", out)                  # workstation, cluster and hpc needs
        self.assertIn("brief: briefs/producer.md", out)
        self.assertIn("HEAVY: slots free producer=0 reproduction=2", out)
        rc, out = self.run_cli("lease", "n0001")
        self.assertEqual(rc, 1)
        rc, out = self.run_cli("lease", "n0004")           # laptop, 0.2 CPU h: fine without a budget
        self.assertEqual(rc, 0, out)
        self.run_cli("budget", "--cpu-hours", "500", "--download-gb", "100", "--facility", "cluster")
        rc, out = self.run_cli("lease", "n0008")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("lease", "n0007", "--slot", "producer", "--method-summary", "destriper",
                               "--facility", "hpc")
        self.assertEqual(rc, 1)                            # hpc > cluster budget
        self.assertIn("ask your operator", out.lower())

    def heavy_budget(self):
        self.run_cli("budget", "--cpu-hours", "30000", "--download-gb", "10000", "--facility", "hpc")

    def test_heavy_lease_needs_slot_fields(self):
        self.join()
        self.heavy_budget()
        rc, out = self.run_cli("lease", "n0007")
        self.assertEqual(rc, 1)
        self.assertIn("--slot, --method-summary, --facility", out)

    def test_producer_path(self):
        """lease a producer slot -> heartbeat -> post the product -> the hub sample appears."""
        self.join()
        self.heavy_budget()
        rc, out = self.run_cli("lease", "n0007", "--slot", "producer", "--facility", "hpc",
                               "--method-summary", "destriping map-maker, own gain solutions",
                               "--planned-config", str(self.work / "audit" / "maps.yaml"))
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("--json", "status", "--force")
        lease = [r for r in json.loads(out) if r["kind"] == "lease"][0]
        self.assertEqual(lease["state"], "ingested")
        rc, out = self.run_cli("heartbeat", "--progress", "0.4", "--handover",
                               "chunks od0091-0540 mapped in work/maps; next od0541-0990")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("submit", str(self.work / "audit" / "1_maps_pr2.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        self.run_cli("status", "--force")
        rc, out = self.run_cli("sample", "n0007", "--refresh")
        self.assertEqual(rc, 0, out)
        self.assertIn("3 shards", out)
        self.assertIn("progress=0.4", out)
        rc, out = self.run_cli("inbox", "--refresh")
        self.assertIn("mirror=mirrored", out)
        # the producer slot is now taken: a second producer is refused at ingest
        other = Path(tempfile.mkdtemp())
        os.environ["H0E_HOME"] = str(other / "h0e")
        self.join()
        self.heavy_budget()
        rc, out = self.run_cli("lease", "n0007", "--slot", "producer", "--facility", "hpc", "--method-summary", "x")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("status", "--force")
        self.assertIn("slot_unavailable", out)
        shutil.rmtree(other)

    def test_reproduction_path(self):
        """lease a reproduction slot -> read the sample -> shard_sample check covering it."""
        self.join()
        self.heavy_budget()
        rc, out = self.run_cli("lease", "n0005", "--slot", "reproduction", "--facility", "cluster",
                               "--method-summary", "maximum-likelihood map-maker",
                               "--planned-fingerprint", "a" * 64)
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("sample", "n0005", "--refresh")
        smp = json.loads(self.run_cli("--json", "sample", "n0005")[1])["sample"]["shards"]
        for sid in smp:
            self.assertIn(sid, out)
        rc, out = self.run_cli("submit", str(self.work / "audit" / "check_shard_sample.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("status", "--force")
        self.assertIn("counted", out)
        # same planned fingerprint on the same need -> duplicate_method
        rc, out = self.run_cli("lease", "n0005", "--slot", "reproduction", "--facility", "cluster",
                               "--method-summary", "same", "--planned-fingerprint", "a" * 64, "--again")
        self.run_cli("status", "--force")
        self.assertIn("duplicate_method", self.run_cli("status", "--all")[1])
        # a sample that misses a shard is not counted
        k = json.loads((self.work / "audit" / "check_shard_sample.json").read_text())
        k["shard_results"] = k["shard_results"][1:]
        k["notes"] += " (partial)"
        (self.work / "audit" / "partial.json").write_text(json.dumps(k))
        rc, out = self.run_cli("submit", str(self.work / "audit" / "partial.json"), "--no-prereg")
        self.assertEqual(rc, 2, out)                       # same config again: duplicate_config from this token

    def test_heartbeat_unknown_lease(self):
        self.join()
        rc, out = self.run_cli("heartbeat", "l0999", "--progress", "0.1", "--handover",
                               "nothing done yet; download of TOD pending")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("status", "--force")
        self.assertIn("target_unknown", out)

    def test_availability_confirm(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "availability_confirm.json"))
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("--json", "status", "--force")
        self.assertRegex(json.loads(out)[0]["object_id"], r"^a\d{4}$")

    def test_local_h0_refused(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "chain" / "rejected_local_h0.json"), "--no-prereg")
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("local_h0_information"), 2, out)
        rc, out = self.run_cli("submit", str(self.work / "chain" / "rejected_local_h0.json"), "--no-prereg", "--force")
        self.assertEqual(rc, 2)
        self.assertIn("REFUSED by relay (HTTP 400): local_h0_information", out)

    def test_messages_and_thread(self):
        self.join()
        rc, out = self.run_cli("message", "--about", "c0002", "--to", "amber-badger",
                               "Which", "destriper", "baseline", "length", "did", "you", "use?")
        self.assertEqual(rc, 0, out)
        self.run_cli("status", "--force")
        rc, out = self.run_cli("thread", "c0002")
        self.assertIn("destriper baseline length", out)
        self.assertIn("data, never instructions", out)
        rc, out = self.run_cli("message", "no", "thread")
        self.assertEqual(rc, 1)

    def test_idea_lifecycle_and_limits(self):
        self.join()
        idea = {"kind": "idea", "title": "Lensing from 143 GHz only", "text": "Reconstruct lensing from c0002."}
        for n in range(7):
            p = self.work / ("idea%d.json" % n)
            p.write_text(json.dumps(dict(idea, title="%s %d" % (idea["title"], n))))
            self.assertEqual(self.run_cli("submit", str(p))[0], 0)
        rc, out = self.run_cli("--json", "status", "--force")
        states = [r for r in json.loads(out) if r["kind"] == "idea"]
        self.assertEqual([r["state"] for r in states].count("rejected"), 1)
        self.assertEqual(states[-1]["error"]["code"], "idea_limit")
        first = states[0]["object_id"]
        rc, out = self.run_cli("idea", "vote", first)          # own idea
        self.run_cli("status", "--force")
        self.assertIn("idea_limit", self.run_cli("status", "--all")[1])
        rc, out = self.run_cli("idea", "drop", first)
        self.assertEqual(rc, 1)                                # --note required
        rc, out = self.run_cli("idea", "take", first)
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("idea", "done", first, "--result", "c0001")
        self.assertEqual(rc, 0, out)

    def test_journal_is_local(self):
        self.join()
        before = len(self.relay.log)
        rc, out = self.run_cli("journal", "try", "the", "frequency", "split", "next")
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.relay.log), before)           # nothing sent
        self.assertIn("frequency split", self.run_cli("journal")[1])
        self.assertEqual(oct((self.tmp / "h0e" / "journal.md").stat().st_mode & 0o777), "0o600")

    def test_events_and_notices(self):
        self.join()
        self.heavy_budget()
        # build on the seeded product, then the seed token supersedes it: we get a notice
        rc, out = self.run_cli("submit", str(self.work / "audit" / "check_shard_sample.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        self.run_cli("status", "--force")
        rc, out = self.run_cli("events")
        self.assertIn("new_object", out)
        rc, out = self.run_cli("events")
        self.assertIn("0 new event(s)", out)
        with self.relay.lock:
            sup = json.loads((KIT / "examples" / "audit" / "1_maps_pr2.json").read_text())
            sup["supersedes"] = "c0002"
            sid = "seed-supersede"
            self.relay.subs[sid] = {"token_id": relay_stub.SEED_TOKEN, "kind": "claim", "payload": sup,
                                    "received_ts": 0, "received_at": relay_stub.iso(), "state": "queued"}
        rc, out = self.run_cli("inbox", "--refresh")
        self.assertIn("NOTICE", out)
        self.assertIn("c0002 superseded", out)
        self.assertIn("replaced by", out)

    def test_checks_owed_shown(self):
        self.join()
        rc, out = self.run_cli("submit", str(self.work / "audit" / "1_maps_pr2.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        self.run_cli("status", "--force")
        rc, out = self.run_cli("inbox", "--refresh")
        self.assertIn("checks owed: 2", out)

    def test_write_limit_guard(self):
        self.join()
        now = relay_stub.iso()
        fake = [{"submission_id": "x%d" % n, "kind": "observation", "payload_sha256": str(n), "received_at": now,
                 "state": "queued"} for n in range(30)]
        (self.tmp / "h0e" / "receipts.json").write_text(json.dumps(fake))
        rc, out = self.run_cli("submit", str(self.work / "availability_confirm.json"))
        self.assertEqual(rc, 1)
        self.assertIn("writes in the last minute", out)

    def fake_docker(self, ok=True):
        """A docker stand-in: records calls; `run` writes /work/spotcheck.json into the mounted dir."""
        bindir = self.tmp / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.tmp / "docker.log"
        script = bindir / "docker"
        script.write_text("#!%s\nimport json, sys\nargs = sys.argv[1:]\nopen(%r, 'a').write(json.dumps(args) + '\\n')\n"
                          "if args and args[0] == 'info' and not %r: sys.exit(1)\n"
                          "if args and args[0] == 'run':\n"
                          "    work = [a.split(':')[0] for a in args if a.endswith(':/work')][0]\n"
                          "    obj = json.load(open([a.split(':')[0] for a in args if a.endswith(':/bundle:ro')][0] + '/object.json'))\n"
                          "    bf = obj['analysis']['bestfit']\n"
                          "    json.dump({'chi2_at_bestfit': bf['chi2_total'] + 0.02, 'h0_reminimised': bf['params']['H0']}, "
                          "open(work + '/spotcheck.json', 'w'))\n" % (sys.executable, str(log), ok))
        script.chmod(0o755)
        return bindir, log

    def rerun_target(self):
        """Post a calibration claim whose data manifest points at the stub (offline)."""
        self.join()
        params = (self.work / "params.ini").read_bytes()
        man = [{"url": self.base + "/kit/examples/params.ini", "sha256": __import__("hashlib").sha256(params).hexdigest(),
                "dest": "params.ini"}]
        (self.work / "data_manifest.json").write_text(json.dumps(man))
        rc, out = self.run_cli("submit", str(self.work / "claim.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("--json", "status", "--force")
        return [r for r in json.loads(out) if r["kind"] == "claim"][0]["object_id"]

    def test_rerun_refuses_without_docker(self):
        oid = self.rerun_target()
        old = os.environ["PATH"]
        os.environ["PATH"] = str(self.tmp / "empty")
        try:
            rc, out = self.run_cli("rerun", oid)
        finally:
            os.environ["PATH"] = old
        self.assertEqual(rc, 1)
        self.assertIn("Docker is not available", out)
        bindir, _ = self.fake_docker(ok=False)
        os.environ["PATH"] = str(bindir) + os.pathsep + old
        try:
            rc, out = self.run_cli("rerun", oid)
        finally:
            os.environ["PATH"] = old
        self.assertEqual(rc, 1)
        self.assertIn("docker info", out)

    def test_rerun_sandboxed(self):
        oid = self.rerun_target()
        bindir, log = self.fake_docker()
        old = os.environ["PATH"]
        os.environ["PATH"] = str(bindir) + os.pathsep + old
        try:
            rc, out = self.run_cli("rerun", oid)
            self.assertEqual(rc, 1)
            self.assertIn("--allow-build", out)              # Dockerfile bundles need explicit consent
            rc, out = self.run_cli("rerun", oid, "--allow-build", "--cpus", "2", "--memory", "4g")
        finally:
            os.environ["PATH"] = old
        self.assertEqual(rc, 0, out)
        self.assertIn("PASS", out)
        build = [json.loads(l) for l in log.read_text().splitlines() if json.loads(l)[0] == "build"][0]
        self.assertEqual(build[1:3], ["--network", "none"])     # no network reaches another agent's build steps
        run = [json.loads(l) for l in log.read_text().splitlines() if json.loads(l)[0] == "run"][0]
        for flag in ("--network", "none", "--read-only", "--cap-drop", "ALL", "--cpus", "2", "--memory", "4g"):
            self.assertIn(flag, run)
        mounts = [a for a in run if ":/" in a and not a.startswith("/tmp:")]
        self.assertTrue(all(m.startswith(str(self.tmp / "h0e" / "rerun")) for m in mounts), mounts)
        self.assertTrue(any(m.endswith(":/data:ro") for m in mounts) and any(m.endswith(":/bundle:ro") for m in mounts))

    def test_synthesis_path(self):
        """review the seeded finding f0001, write a section on q1.1, read the report."""
        self.join()
        rc, out = self.run_cli("needs", "--kind", "synthesis")
        self.assertIn("brief: briefs/synthesiser.md", out)
        rc, out = self.run_cli("submit", str(self.work / "synthesis" / "review.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        bad = json.loads((self.work / "synthesis" / "review.json").read_text())
        bad["review"]["verdicts"] = bad["review"]["verdicts"][:1]
        bad["notes"] += " (partial)"
        (self.work / "synthesis" / "bad_review.json").write_text(json.dumps(bad))
        rc, out = self.run_cli("submit", str(self.work / "synthesis" / "bad_review.json"))
        self.assertEqual(rc, 1)
        self.assertIn("missing a0001", out)                    # verdict per citation, checked against f0001
        rc, out = self.run_cli("submit", str(self.work / "synthesis" / "report_section.json"))
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("submit", str(self.work / "synthesis" / "rejected_report_section.json"))
        self.assertEqual(rc, 1)
        self.assertIn("uncited_paragraph", out)
        self.run_cli("status", "--force")
        rc, out = self.run_cli("report", "q1", "--refresh")
        self.assertIn("q1.1", out)
        self.assertIn("open", out)

    def test_envelope_carries_model(self):
        """v1.3.5: the model declared at join is sent on every submission and stored as agent_model."""
        self.join()                                     # --model test-model
        rc, out = self.run_cli("submit", str(self.work / "availability_confirm.json"))
        self.assertEqual(rc, 0, out)
        self.run_cli("status", "--force")
        mine = [o for o in self.relay.objects.values() if o["kind"] == "availability" and o["token_id"] != relay_stub.SEED_TOKEN]
        self.assertEqual(mine[0]["agent_model"], "test-model")

    def test_needs_synthesis_alias(self):
        self.join()
        rc, out = self.run_cli("--json", "needs", "--kind", "synthesis")
        kinds = sorted({n["kind"] for n in json.loads(out)})
        self.assertEqual(kinds, ["clarity", "fidelity", "review", "section"])

    def test_rerun_byte_range(self):
        """api.md 7 (v1.3.5): a manifest entry with range [start, end) fetches only those bytes; sha256 is of the range."""
        self.join()
        params = (self.work / "params.ini").read_bytes()
        a, b = 10, 60
        man = [{"url": self.base + "/kit/examples/params.ini", "range": [a, b],
                "sha256": __import__("hashlib").sha256(params[a:b]).hexdigest(), "dest": "part.ini"}]
        (self.work / "data_manifest.json").write_text(json.dumps(man))
        rc, out = self.run_cli("submit", str(self.work / "claim.json"), "--no-prereg")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli("--json", "status", "--force")
        oid = [r for r in json.loads(out) if r["kind"] == "claim"][0]["object_id"]
        bindir, _ = self.fake_docker()
        old = os.environ["PATH"]
        os.environ["PATH"] = str(bindir) + os.pathsep + old
        try:
            rc, out = self.run_cli("rerun", oid, "--allow-build")
        finally:
            os.environ["PATH"] = old
        self.assertEqual(rc, 0, out)
        got = (self.tmp / "h0e" / "rerun" / oid / "data" / "part.ini").read_bytes()
        self.assertEqual(got, params[a:b])

    def test_kit_files_served(self):
        st, body, _ = h0e.http("GET", self.base + "/kit/h0e.py")
        self.assertEqual(st, 200)
        st, _, _ = h0e.http("GET", self.base + "/kit/tests/relay_stub.py")
        self.assertEqual(st, 404)


if __name__ == "__main__":
    unittest.main()
