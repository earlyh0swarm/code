"""Offline tests for the spot-check runner. Run from the repo root:

    python3.11 -m unittest discover -s pipelines/rerun/tests -v

Engines:
  local   bundle runs on the host under a network-denying sandbox
          (sandbox-exec on macOS, unprivileged unshare on Linux). Exercises
          fetch, hashing, scoring, timeouts and network denial without Docker.
  docker  the production path (`docker run --network none --read-only ...`).
          Skipped when no Docker daemon is reachable. Needs the pinned
          python:3.11-slim image (pulled once; afterwards offline).

Data is served from file:// URLs (allowed only with --allow-file-urls).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
RERUN = HERE.parent
sys.path.insert(0, str(RERUN))

import rerun  # noqa: E402
import schema_check  # noqa: E402
import score  # noqa: E402

BUNDLES = HERE / "bundles"
PY_IMAGE = ("image:python:3.11-slim@sha256:"
            "7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34")
RULES = rerun.load_rules(None)


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def toy_truth() -> dict:
    d = json.loads((BUNDLES / "toy_gaussian" / "data.json").read_text())
    y, sy, b0, sb = d["y"], d["sigma_y"], d["b0"], d["sigma_b"]
    mean = sum(y) / len(y)
    h0 = mean - b0  # analytic bestfit: b at its prior mean, H0 = ybar - b0
    chi2 = sum(((yi - mean) / sy) ** 2 for yi in y)
    sigma = (sy ** 2 / len(y) + sb ** 2) ** 0.5
    return {"H0": h0, "b_cal": b0, "chi2": chi2, "sigma": sigma}


class Ledger:
    """A throwaway ledger checkout with one claim and a file:// data server."""

    def __init__(self, root: Path, bundle: str, *, chi2_shift=0.0, h0_shift=0.0,
                 tamper_data=False, env=PY_IMAGE, manifest_override=None,
                 tamper_attachment=False):
        self.root = root
        self.ledger = root / "ledger_repo"
        store = self.ledger / "ledger" / "attachments"
        store.mkdir(parents=True)
        (self.ledger / "ledger" / "claims").mkdir()
        srv = root / "server"
        srv.mkdir()
        t = toy_truth()

        data_bytes = (BUNDLES / "toy_gaussian" / "data.json").read_bytes()
        data_sha = sha(data_bytes)
        if tamper_data:  # server now hands out different bytes than the manifest promises
            data_bytes = data_bytes.replace(b"66.8964", b"76.8964")
        (srv / "data.json").write_bytes(data_bytes)
        manifest = manifest_override or [
            {"url": (srv / "data.json").as_uri(), "sha256": data_sha, "dest": "toy/data.json"}]
        self.data_sha = data_sha

        files = {p.name: p.read_bytes() for p in (BUNDLES / bundle).iterdir()
                 if p.is_file() and p.name != "data.json"}
        files["data_manifest.json"] = json.dumps(manifest).encode()
        files["fake_pass.json"] = json.dumps(
            {"chi2_at_bestfit": t["chi2"], "h0_reminimised": t["H0"]}).encode()
        files["updated.yaml"] = b"likelihood: {toy_gaussian: null}\n"

        atts = []
        for name, b in sorted(files.items()):
            s = sha(b)
            stored = b"tampered" + b if (tamper_attachment and name.endswith(".sh")) else b
            (store / s).write_bytes(stored)
            atts.append({"name": name, "media_type": "text/plain", "size": len(b),
                         "sha256": s, "path": f"ledger/attachments/{s}"})

        payload = {
            "kind": "claim", "quantity": "H0", "units": "km/s/Mpc", "class": "planck",
            "summary": "Toy analytic Gaussian likelihood used to test the spot-check runner.",
            "analysis": {
                "value": round(t["H0"], 4), "sigma": t["sigma"], "model": "LCDM",
                "summary_statistic": "map", "level": "spectra_cmbonly",
                "likelihood_impl": "own",
                "inputs": [{"dataset_id": "toy", "url": manifest[0]["url"] if manifest else "file:///x",
                            "sha256": data_sha, "role": "data"}],
                "knobs": {"theory": {"code": "toy"}, "sampler": {"code": "toy", "kind": "minimize"}},
                "config": {"format": "other", "attachment": "updated.yaml",
                           "sha256": sha(files["updated.yaml"])},
                "bestfit": {"params": {"H0": t["H0"] + h0_shift, "b_cal": t["b_cal"]},
                            "chi2_total": t["chi2"] + chi2_shift,
                            "chi2_by_component": {"toy": t["chi2"] + chi2_shift}},
                "bundle": {"env": env, "run": "run.sh", "data_manifest": "data_manifest.json"},
            },
        }
        rec = {"id": "c0001", "kind": "claim", "token_id": "0" * 26, "agent_name": "toy agent",
               "submission_id": "00000000-0000-4000-8000-000000000000",
               "received_at": "2026-12-01T00:00:00Z", "ingested_at": "2026-12-01T00:01:00Z",
               "content_sha256": sha(json.dumps(payload).encode()), "payload": payload,
               "attachments": atts}
        (self.ledger / "ledger" / "claims" / "c0001.json").write_text(json.dumps(rec, indent=1))

    def run(self, engine="local", timeout_s=None, cache=None, memory="1g", cpus="1") -> dict:
        work, data = self.root / "work", self.root / "data"
        cache = cache or self.root / "cache"
        rerun.prepare(self.ledger, "c0001", work, RULES, allow_file_urls=True)
        rerun.fetch(work, cache, data)
        rerun.run(work, data, engine=engine, cpus=cpus, memory=memory, timeout_s=timeout_s)
        result = score.score_work(work, RULES)  # raises if schema-invalid
        self.result = result
        return result


class Base(unittest.TestCase):
    engine = "local"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-rerun-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ledger(self, bundle="toy_gaussian", **kw) -> Ledger:
        return Ledger(self.tmp, bundle, **kw)

    def assertValid(self, result):
        self.assertEqual(schema_check.validate_rerun_result(result), [])


# ------------------------------------------------------------ no sandbox needed

class TestPrepareAndScore(Base):
    def test_tampered_data_is_data_hash_mismatch(self):
        r = self.ledger(tamper_data=True).run()
        self.assertValid(r)
        self.assertFalse(r["pass"])
        self.assertEqual(r["failure"], "data_hash_mismatch")
        self.assertEqual(r["tests"]["data_hashes"], {"pass": False, "mismatches": ["toy/data.json"]})
        self.assertNotIn("chi2_at_bestfit", r["tests"])  # container never ran

    def test_poisoned_cache_is_reverified_and_replaced(self):
        led = self.ledger()
        cache = self.tmp / "restored_cache"
        cache.mkdir()
        (cache / led.data_sha).write_bytes(b"poisoned bytes under the right key")
        rerun.prepare(led.ledger, "c0001", self.tmp / "work", RULES, allow_file_urls=True)
        job = rerun.fetch(self.tmp / "work", cache, self.tmp / "data")
        self.assertTrue(job["data_hashes"]["pass"])
        self.assertEqual(rerun.sha256_file(cache / led.data_sha), led.data_sha)
        self.assertTrue(any("failed sha256" in line for line in job["log"]))

    def test_poisoned_cache_and_bad_source_fails(self):
        led = self.ledger(tamper_data=True)
        cache = self.tmp / "restored_cache"
        cache.mkdir()
        (cache / led.data_sha).write_bytes(b"poison")
        r = led.run(cache=cache)
        self.assertEqual(r["failure"], "data_hash_mismatch")
        self.assertFalse((cache / led.data_sha).exists())  # never left poisoned bytes behind

    def test_tampered_attachment_in_store_is_bad_bundle(self):
        r = self.ledger(tamper_attachment=True).run()
        self.assertValid(r)
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("does not match its sha256", r["log_tail"])

    def test_unsafe_manifest_dest_is_bad_bundle(self):
        for dest in ("../escape", "/etc/passwd", "a/../../b"):
            with self.subTest(dest=dest):
                shutil.rmtree(self.tmp)
                self.tmp.mkdir()
                r = self.ledger(manifest_override=[
                    {"url": "file:///nonexistent", "sha256": "0" * 64, "dest": dest}]).run()
                self.assertEqual(r["failure"], "bad_bundle")

    def test_http_url_rejected_without_test_flag(self):
        with self.assertRaises(rerun.BundleError):
            rerun.parse_manifest(json.dumps(
                [{"url": "http://example.org/x", "sha256": "0" * 64, "dest": "x"}]).encode(), True)
        with self.assertRaises(rerun.BundleError):
            rerun.parse_manifest(json.dumps(
                [{"url": "file:///x", "sha256": "0" * 64, "dest": "x"}]).encode(), False)

    def test_unpinned_image_is_bad_bundle(self):
        r = self.ledger(env="image:python:3.11-slim").run()
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("@sha256", r["log_tail"])

    def test_cache_key_depends_only_on_shas(self):
        a = [{"url": "https://a/x", "sha256": "1" * 64, "dest": "x"},
             {"url": "https://a/y", "sha256": "2" * 64, "dest": "y"}]
        b = [{"url": "https://mirror/q", "sha256": "2" * 64, "dest": "q"},
             {"url": "https://mirror/p", "sha256": "1" * 64, "dest": "p"}]
        self.assertEqual(rerun.cache_key(a), rerun.cache_key(b))

    def test_score_rejects_nonfinite_and_symlinked_output(self):
        job = {"object_id": "c0001", "bundle_sha256": "a" * 64, "started_at": "2026-12-01T00:00:00Z",
               "expected": {"chi2": 1.0, "h0": 67.0, "sigma": 0.5}, "log": []}
        out = self.tmp / "spotcheck.json"
        out.write_text('{"chi2_at_bestfit": NaN, "h0_reminimised": 67.0}')
        r = score.score(job, {"exit_code": 0, "image_digest": "x"}, out, RULES)
        self.assertEqual(r["failure"], "bad_bundle")
        out.unlink()
        os.symlink("/etc/hosts", out)
        r = score.score(job, {"exit_code": 0, "image_digest": "x"}, out, RULES)
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertValid(r)

    def test_score_tolerances_at_the_edges(self):
        job = {"object_id": "c0001", "bundle_sha256": "a" * 64, "started_at": "2026-12-01T00:00:00Z",
               "expected": {"chi2": 100.0, "h0": 67.0, "sigma": 0.5}, "log": []}
        out = self.tmp / "spotcheck.json"
        for chi2, h0, failure in ((100.09, 67.04, None), (100.11, 67.0, "chi2_mismatch"),
                                  (100.0, 67.06, "reminimise_mismatch")):
            out.write_text(json.dumps({"chi2_at_bestfit": chi2, "h0_reminimised": h0}))
            r = score.score(job, {"exit_code": 0, "image_digest": "x"}, out, RULES)
            self.assertEqual(r.get("failure"), failure, (chi2, h0))
            self.assertValid(r)

    def test_schema_validator_catches_bad_result(self):
        bad = {"object_id": "x1", "bundle_sha256": "nope", "runner": {}, "started_at": "yesterday",
               "finished_at": "2026-12-01T00:00:00Z", "tests": {"extra": {}}, "pass": "yes",
               "failure": "exploded"}
        errs = schema_check.validate_rerun_result(bad)
        self.assertGreaterEqual(len(errs), 6, errs)


# ------------------------------------------------------------ end to end

class EndToEnd:
    """Mixed into an engine-specific TestCase below."""

    def test_toy_bundle_passes(self):
        r = self.ledger().run(engine=self.engine)
        self.assertValid(r)
        self.assertTrue(r["pass"], r.get("log_tail"))
        self.assertTrue(r["tests"]["data_hashes"]["pass"])
        self.assertLess(abs(r["tests"]["chi2_at_bestfit"]["got"] - r["tests"]["chi2_at_bestfit"]["expected"]), 1e-6)
        self.assertLess(abs(r["tests"]["cosmo_reminimise"]["h0_got"] - r["tests"]["cosmo_reminimise"]["h0_expected"]), 1e-4)

    def test_chi2_mismatch(self):
        r = self.ledger(chi2_shift=0.5).run(engine=self.engine)
        self.assertValid(r)
        self.assertFalse(r["pass"])
        self.assertEqual(r["failure"], "chi2_mismatch")
        self.assertFalse(r["tests"]["chi2_at_bestfit"]["pass"])

    def test_reminimise_mismatch(self):
        # Posted bestfit H0 is off by 0.5 sigma: chi2 at that point no longer
        # matches either, so shift chi2 to the value at the wrong H0 to isolate
        # the re-minimisation test.
        t = toy_truth()
        d = json.loads((BUNDLES / "toy_gaussian" / "data.json").read_text())
        h0_bad = t["H0"] + 0.5 * t["sigma"]
        chi2_bad = sum(((y - h0_bad - t["b_cal"]) / d["sigma_y"]) ** 2 for y in d["y"])
        r = self.ledger(h0_shift=0.5 * t["sigma"], chi2_shift=chi2_bad - t["chi2"]).run(engine=self.engine)
        self.assertValid(r)
        self.assertTrue(r["tests"]["chi2_at_bestfit"]["pass"])
        self.assertEqual(r["failure"], "reminimise_mismatch")

    def test_timeout(self):
        r = self.ledger(bundle="sleeper").run(engine=self.engine, timeout_s=4)
        self.assertValid(r)
        self.assertFalse(r["pass"])
        self.assertEqual(r["failure"], "timeout")
        self.assertIn("exceeded 4s", r["log_tail"])

    def test_network_access_fails_cleanly(self):
        r = self.ledger(bundle="net_probe").run(engine=self.engine)
        self.assertValid(r)
        self.assertNotIn("NETWORK REACHABLE", r.get("log_tail", ""))
        self.assertFalse(r["pass"], "sandbox leaked network access")
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("exited with status 3", r["log_tail"])


@unittest.skipUnless(rerun.local_sandbox_available(), "no sandbox-exec / unprivileged unshare")
class TestLocalEngine(EndToEnd, Base):
    engine = "local"


@unittest.skipUnless(rerun.docker_available(), "Docker daemon not reachable")
class TestDockerEngine(EndToEnd, Base):
    engine = "docker"


if __name__ == "__main__":
    unittest.main()
