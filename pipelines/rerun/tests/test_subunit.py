"""Sub-unit spot checks (rules.md section 8 item 4) with a toy TOD -> map bundle.

    python3.11 -m unittest discover -s pipelines/rerun/tests -v

A `product:cmb-maps` claim declares one detector-day. The runner rebuilds
that tile from raw TOD + an instrument-model gain file, then compares it with
the producer's posted tile: by sha256, or by the stage metric when the bytes
differ. Same engines as test_rerun.py (local sandbox; docker when available).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import rerun  # noqa: E402
import schema_check  # noqa: E402
import score  # noqa: E402
import subunit  # noqa: E402
from test_rerun import PY_IMAGE, RULES  # noqa: E402

BUNDLE = HERE / "bundles" / "toy_tod_map"
_spec = importlib.util.spec_from_file_location("toy_mapmaker", BUNDLE / "mapmaker.py")
mapmaker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mapmaker)

DET, DAY = "143-1a", "OD0500"  # PR2 audit detector-day (raw_roots.cmb_audit)
SUBUNIT_ID = f"{DET}/{DAY}"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def toy_raw() -> tuple[dict, dict]:
    r = random.Random(1001)
    npix = 64
    sky = [r.gauss(0, 100.0) for _ in range(npix)]  # uK
    gain = 1.02
    pix = [r.randrange(0, 60) for _ in range(6000)]  # pixels 60..63 never observed
    tod = [round(gain * sky[p] + r.gauss(0, 5.0), 6) for p in pix]
    return ({"detector": DET, "day": DAY, "npix_tile": npix, "pix": pix, "tod": tod},
            {DET: gain})


class ProductLedger:
    """Ledger with one product:cmb-maps claim (c0002) and a file:// server."""

    def __init__(self, root: Path, *, posted="exact", match="hash_or_metric", bundle=BUNDLE,
                 tamper_tod=False, tamper_tile=False, tile_in_manifest=False,
                 declare=True, undeclared_extra=False, raw_dataset="planck-pr2-tod-hfi",
                 of_product_ok=True):
        self.root = root
        self.ledger = root / "ledger_repo"
        store = self.ledger / "ledger" / "attachments"
        store.mkdir(parents=True)
        (self.ledger / "ledger" / "claims").mkdir()
        srv = root / "server"
        srv.mkdir()

        tod, gains = toy_raw()
        tod_b = json.dumps(tod).encode()
        gain_b = json.dumps(gains).encode()
        # The producer's posted tile.
        if posted == "exact":
            tile = mapmaker.make_tile(tod, gains[DET])
        elif posted == "rounding":  # different summation/precision on the producer's machine
            tile = [v if v == mapmaker.UNSEEN else v * (1 + 3e-7) for v in mapmaker.make_tile(tod, gains[DET])]
        elif posted == "wrong_gain":  # producer used a 1% different calibration
            tile = mapmaker.make_tile(tod, gains[DET] * 1.01)
        tile_b = mapmaker.npy_bytes(tile)
        full_product_b = b"full cmb-maps product: all detector-days" + tile_b

        (srv / "tod.json").write_bytes(tod_b.replace(DAY.encode(), b"OD0501", 1) if tamper_tod else tod_b)
        (srv / "gains.json").write_bytes(gain_b)
        (srv / "tile.npy").write_bytes(tile_b + (b"x" if tamper_tile else b""))
        extra_b = b"something not declared anywhere"
        (srv / "extra.bin").write_bytes(extra_b)

        manifest = [
            {"url": (srv / "tod.json").as_uri(), "sha256": sha(tod_b), "dest": f"tod/{DET}_{DAY}.json"},
            {"url": (srv / "gains.json").as_uri(), "sha256": sha(gain_b), "dest": "instrument/gains.json"},
        ]
        if tile_in_manifest:
            manifest.append({"url": (srv / "tile.npy").as_uri(), "sha256": sha(tile_b), "dest": "posted.npy"})
        if undeclared_extra:
            manifest.append({"url": (srv / "extra.bin").as_uri(), "sha256": sha(extra_b), "dest": "extra.bin"})

        decl = {
            "product_type": "cmb-maps", "kind": "detector-day", "id": SUBUNIT_ID,
            "raw": [{"dataset_id": raw_dataset, "url": (srv / "tod.json").as_uri(), "sha256": sha(tod_b)}],
            "tile": {"url": (srv / "tile.npy").as_uri(), "sha256": sha(tile_b),
                     "of_product": sha(full_product_b) if of_product_ok else "f" * 64},
            "output": "tile.npy", "match": match,
        }
        files = {p.name: p.read_bytes() for p in bundle.iterdir() if p.is_file()}
        files["data_manifest.json"] = json.dumps(manifest).encode()
        files["config.yaml"] = b"mapmaker: {binning: naive}\n"
        if declare:
            files["subunit.json"] = json.dumps(decl).encode()

        atts = []
        for name, b in sorted(files.items()):
            s = sha(b)
            (store / s).write_bytes(b)
            atts.append({"name": name, "media_type": "text/plain", "size": len(b),
                         "sha256": s, "path": f"ledger/attachments/{s}"})
        payload = {
            "kind": "claim", "quantity": "product:cmb-maps", "units": "uK", "class": "planck",
            "summary": "Toy PR2 map-making audit tile: one detector-day of PR2 timelines binned into a cmb-maps tile.",
            "analysis": {
                "value": 0.0, "sigma": 1.0, "model": "LCDM", "summary_statistic": "map",
                "level": "tod", "likelihood_impl": "own",
                "inputs": [
                    {"dataset_id": "planck-pr2-tod-hfi", "url": "https://example.invalid/tod-archive",
                     "sha256": "a" * 64, "role": "raw"},
                    {"dataset_id": "planck-pr2-tod-hfi", "url": (srv / "gains.json").as_uri(),
                     "sha256": sha(gain_b), "role": "instrument_model"},
                ],
                "knobs": {"theory": {"code": "none"}, "sampler": {"code": "none", "kind": "none"}},
                "config": {"format": "other", "attachment": "config.yaml", "sha256": sha(files["config.yaml"])},
                "bestfit": {"params": {}, "chi2_total": 0.0, "chi2_by_component": {}},
                "bundle": {"env": PY_IMAGE, "run": "run.sh", "data_manifest": "data_manifest.json"},
                "products": [{"product_type": "cmb-maps", "url": "https://example.invalid/maps.fits",
                              "sha256": sha(full_product_b), "size": len(full_product_b),
                              "format": "healpix-fits"}],
            },
        }
        rec = {"id": "c0002", "kind": "claim", "token_id": "0" * 26, "agent_name": "toy agent",
               "submission_id": "00000000-0000-4000-8000-000000000002",
               "received_at": "2026-12-01T00:00:00Z", "ingested_at": "2026-12-01T00:01:00Z",
               "content_sha256": sha(json.dumps(payload).encode()), "payload": payload,
               "attachments": atts}
        (self.ledger / "ledger" / "claims" / "c0002.json").write_text(json.dumps(rec, indent=1))
        self.tile_sha = sha(tile_b)

    def run(self, engine="local", timeout_s=None) -> dict:
        work, data, cache = self.root / "work", self.root / "data", self.root / "cache"
        rerun.prepare(self.ledger, "c0002", work, RULES, allow_file_urls=True)
        rerun.fetch(work, cache, data)
        rerun.run(work, data, engine=engine, cpus="1", memory="1g", timeout_s=timeout_s)
        return score.score_work(work, RULES)  # raises if schema-invalid


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-subunit-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ledger(self, **kw) -> ProductLedger:
        return ProductLedger(self.tmp, **kw)

    def assertValid(self, r):
        self.assertEqual(schema_check.validate_rerun_result(r, proposed=True), [])
        self.assertEqual(r.get("mode"), "subunit")


# ------------------------------------------------------------ no sandbox needed

class TestDeclarationAndFetch(Base):
    def bad(self, **kw):
        r = self.ledger(**kw).run()
        self.assertValid(r)
        self.assertFalse(r["pass"])
        return r

    def test_heavy_stage_without_declaration_is_bad_bundle(self):
        r = self.ledger(declare=False).run()
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("needs a sub-unit declaration", r["log_tail"])

    def test_posted_tile_as_input_is_bad_bundle(self):
        r = self.bad(tile_in_manifest=True)
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("must not be an input", r["log_tail"])

    def test_undeclared_manifest_entry_is_bad_bundle(self):
        r = self.bad(undeclared_extra=True)
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("neither a declared raw file", r["log_tail"])

    def test_raw_must_be_a_raw_root_dataset(self):
        r = self.bad(raw_dataset="planck-pr3-plik")
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("not a raw root", r["log_tail"])

    def test_cmb_maps_subunit_needs_a_timeline_root(self):
        # planck-pr3-maps is a raw root (cmb headline, level maps) but a
        # cmb-maps sub-unit must rebuild from timelines (raw_roots.cmb_audit).
        r = self.bad(raw_dataset="planck-pr3-maps")
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("tod-level cmb raw root", r["log_tail"])

    def test_stage_raw_roots_from_vocab(self):
        self.assertEqual(subunit.stage_raw_roots("cmb-maps"),
                         {"planck-pr2-tod-hfi", "planck-pr2-tod-lfi"})
        # BBN quasar spectra are also spectra_raw but not a bao root.
        self.assertEqual(subunit.stage_raw_roots("bao-redshifts"), {"desi-dr1-spectra"})

    def test_tile_must_belong_to_a_posted_product(self):
        r = self.bad(of_product_ok=False)
        self.assertEqual(r["failure"], "bad_bundle")
        self.assertIn("of_product", r["log_tail"])

    def test_tampered_raw_tod_is_data_hash_mismatch(self):
        r = self.bad(tamper_tod=True)
        self.assertEqual(r["failure"], "data_hash_mismatch")
        self.assertEqual(r["tests"]["data_hashes"]["mismatches"], [f"tod/{DET}_{DAY}.json"])

    def test_tampered_posted_tile_is_data_hash_mismatch(self):
        r = self.bad(tamper_tile=True)
        self.assertEqual(r["failure"], "data_hash_mismatch")
        self.assertEqual(r["tests"]["data_hashes"]["mismatches"], ["posted-tile"])

    def test_posted_tile_is_not_mounted(self):
        led = self.ledger()
        rerun.prepare(led.ledger, "c0002", self.tmp / "work", RULES, allow_file_urls=True)
        rerun.fetch(self.tmp / "work", self.tmp / "cache", self.tmp / "data")
        data_files = [p for p in (self.tmp / "data").rglob("*") if p.is_file()]
        self.assertTrue(all(rerun.sha256_file(p) != led.tile_sha for p in data_files))
        self.assertTrue(all(rerun.sha256_file(p) != led.tile_sha
                            for p in (self.tmp / "work" / "bundle").iterdir()))
        self.assertEqual(rerun.sha256_file(self.tmp / "work" / "expected" / "posted.npy"), led.tile_sha)

    def test_subunit_timeout_capped_at_45_minutes(self):
        led = self.ledger()
        job = rerun.prepare(led.ledger, "c0002", self.tmp / "work",
                            {**RULES, "timeout_minutes": {"default": 120}}, allow_file_urls=True)
        self.assertEqual(job["timeout_s"], 45 * 60)


class TestComparators(unittest.TestCase):
    def test_npy_roundtrip(self):
        vals = [1.5, -2.0, mapmaker.UNSEEN, 3.25]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.npy"
            p.write_bytes(mapmaker.npy_bytes(vals))
            self.assertEqual(subunit.read_npy(p), vals)

    def test_cmb_metric_masks(self):
        u = mapmaker.UNSEEN
        m = subunit.cmb_map_metrics([1.0, 2.0, u, 4.0], [1.0, 2.0, u, 4.0])
        self.assertEqual((m["rms_frac_diff"], m["mask_agreement"], m["n_pix"]), (0.0, 1.0, 3))
        m = subunit.cmb_map_metrics([1.0, 2.0, 3.0, 4.0], [1.0, 2.0, u, 4.0])
        self.assertEqual(m["mask_agreement"], 0.75)

    def test_bao_redshift_metric(self):
        ref = {str(i): 0.5 + i * 0.001 for i in range(1000)}
        got = dict(ref)
        got["0"] += 0.002 * 1.5     # within 0.0033(1+z): still a match
        got["1"] += 0.5             # catastrophic
        got["2"] = None             # no redshift on rerun: catastrophic
        del got["3"]                # missing target: catastrophic
        m = subunit.bao_redshift_metrics(got, ref, 0.0033, 0.01)
        self.assertAlmostEqual(m["match_fraction"], 0.997)
        self.assertAlmostEqual(m["catastrophic_fraction"], 0.003)

    def test_bao_compare_thresholds(self):
        with tempfile.TemporaryDirectory() as d:
            ref = {"targets": [{"id": i, "z": 1.0} for i in range(1000)]}
            got = {"targets": [{"id": i, "z": 1.0 if i >= 6 else 2.0} for i in range(1000)]}
            (Path(d) / "ref.json").write_text(json.dumps(ref))
            (Path(d) / "got.json").write_text(json.dumps(got))
            m, tols, ok = subunit.compare("bao-redshifts", Path(d) / "got.json", Path(d) / "ref.json", RULES)
            self.assertFalse(ok)  # 0.6% catastrophic > 0.5%
            self.assertAlmostEqual(m["catastrophic_fraction"], 0.006)

    def test_v1_results_still_valid_under_proposed_schema(self):
        r = {"object_id": "c0001", "bundle_sha256": "a" * 64,
             "runner": {"repo": "local", "run_id": 0, "image_digest": "x"},
             "started_at": "2026-12-01T00:00:00Z", "finished_at": "2026-12-01T00:01:00Z",
             "tests": {"chi2_at_bestfit": {"expected": 1.0, "got": 1.0, "tolerance": 0.1, "pass": True}},
             "pass": True}
        self.assertEqual(schema_check.validate_rerun_result(r), [])
        self.assertEqual(schema_check.validate_rerun_result(r, proposed=True), [])
        bad = dict(r, mode="subunit", failure="subunit_mismatch")
        self.assertNotEqual(schema_check.validate_rerun_result(bad), [])  # not in frozen v1
        self.assertEqual(schema_check.validate_rerun_result(bad, proposed=True), [])


# ------------------------------------------------------------ end to end

class EndToEnd:
    engine = "local"

    def test_hash_match_passes(self):
        r = self.ledger(posted="exact").run(engine=self.engine)
        self.assertValid(r)
        self.assertTrue(r["pass"], r.get("log_tail"))
        su = r["tests"]["subunit"]
        self.assertEqual(su["match_by"], "hash")
        self.assertEqual(su["got_sha256"], su["expected_sha256"])
        self.assertEqual((su["subunit_kind"], su["subunit_id"]), ("detector-day", SUBUNIT_ID))

    def test_metric_match_passes_when_bytes_differ(self):
        r = self.ledger(posted="rounding").run(engine=self.engine)
        self.assertValid(r)
        self.assertTrue(r["pass"], r.get("log_tail"))
        su = r["tests"]["subunit"]
        self.assertEqual(su["match_by"], "metric")
        self.assertNotEqual(su["got_sha256"], su["expected_sha256"])
        self.assertLess(su["metrics"]["rms_frac_diff"], 1e-5)
        self.assertEqual(su["metrics"]["mask_agreement"], 1.0)

    def test_hash_only_policy_rejects_rounding(self):
        r = self.ledger(posted="rounding", match="hash").run(engine=self.engine)
        self.assertValid(r)
        self.assertEqual(r["failure"], "subunit_mismatch")
        self.assertEqual(r["tests"]["subunit"]["match_by"], "none")

    def test_wrong_calibration_is_subunit_mismatch(self):
        r = self.ledger(posted="wrong_gain").run(engine=self.engine)
        self.assertValid(r)
        self.assertFalse(r["pass"])
        self.assertEqual(r["failure"], "subunit_mismatch")
        su = r["tests"]["subunit"]
        self.assertEqual(su["match_by"], "metric")
        self.assertGreater(su["metrics"]["rms_frac_diff"], su["tolerances"]["rms_frac_diff_max"])

    def test_timeout(self):
        r = self.ledger(bundle=HERE / "bundles" / "sleeper").run(engine=self.engine, timeout_s=3)
        self.assertValid(r)
        self.assertEqual(r["failure"], "timeout")


@unittest.skipUnless(rerun.local_sandbox_available(), "no sandbox-exec / unprivileged unshare")
class TestSubunitLocal(EndToEnd, Base):
    engine = "local"


@unittest.skipUnless(rerun.docker_available(), "Docker daemon not reachable")
class TestSubunitDocker(EndToEnd, Base):
    engine = "docker"


if __name__ == "__main__":
    unittest.main()
