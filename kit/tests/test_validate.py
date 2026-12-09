"""Offline tests of the bundled validator against contracts/fixtures and kit/examples."""
import copy
import json
import sys
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
CONTRACTS = KIT.parent / "contracts"
sys.path.insert(0, str(KIT))
import h0e  # noqa: E402

FIX = CONTRACTS / "fixtures"
EX = KIT / "examples"


def load(p):
    return json.loads(Path(p).read_text())


def codes(errs, severity="error"):
    return [(e["code"], e["field"]) for e in errs if e["severity"] == severity]


def attach(*names):
    return [h0e.make_attachment(EX / n) for n in names]


class BundleTests(unittest.TestCase):
    def test_schemas_match_contracts(self):
        b = h0e.bundle()
        on_disk = {p.name: load(p) for p in (CONTRACTS / "schemas").glob("*.schema.json")}
        self.assertEqual(b["schemas"], on_disk)

    def test_vocab_matches_contracts(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        self.assertEqual(h0e.bundle()["vocab"], yaml.safe_load((CONTRACTS / "vocab.yaml").read_text()))


class FixtureTests(unittest.TestCase):
    def test_valid_fixtures(self):
        for name, kind in [("claim_valid_baseline.json", "claim"), ("check_valid.json", "check"),
                           ("prereg_valid.json", "prereg")]:
            with self.subTest(name):
                self.assertEqual(codes(h0e.static_validate(kind, load(FIX / name), None)), [])

    def test_rejected_fixture(self):
        # v1 expected_errors are reproduced exactly; v1.1 adds not_raw_rooted (the fixture predates it)
        f = load(FIX / "claim_rejected_release_overlap.json")
        errs = h0e.static_validate("claim", f["payload"], None)
        got = [{k: e[k] for k in ("code", "field", "hint")} for e in errs]
        self.assertEqual(got[:len(f["expected_errors"])], f["expected_errors"])
        self.assertTrue(all(e["code"] == "not_raw_rooted" for e in errs[len(f["expected_errors"]):]))
        self.assertIn("not_raw_rooted", [e["code"] for e in errs])

    def test_envelope_fixture(self):
        env = load(FIX / "envelope_valid.json")
        b = h0e.bundle()
        self.assertEqual(h0e.SchemaValidator(b["schemas"]).errors(
            env, b["schemas"]["envelope.schema.json"], "envelope.schema.json"), [])
        self.assertEqual(codes(h0e.static_validate("prereg", env["payload"], None)), [])


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.claim = load(EX / "claim.json")
        self.atts = attach("updated.yaml", "Dockerfile", "run.sh", "data_manifest.json")

    def v(self, payload, atts=None, kind="claim"):
        return h0e.static_validate(kind, payload, self.atts if atts is None else atts)

    def test_examples_valid_with_attachments(self):
        self.assertEqual(self.v(self.claim), [])
        chk = load(EX / "check.json")
        self.assertEqual(codes(self.v(chk, attach("params.ini", "Dockerfile", "run.sh", "data_manifest.json"), "check")), [])
        self.assertEqual(self.v(load(EX / "prereg.json"), [], "prereg"), [])

    def test_missing_required_gives_pointer(self):
        c = copy.deepcopy(self.claim)
        del c["analysis"]["bestfit"]
        self.assertIn(("schema_invalid", "/analysis/bestfit"), codes(self.v(c)))

    def test_short_summary(self):
        c = copy.deepcopy(self.claim)
        c["summary"] = "too short"
        self.assertIn(("schema_invalid", "/summary"), codes(self.v(c)))

    def test_unknown_dataset(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["inputs"][0]["dataset_id"] = "planck-pr5"
        self.assertIn(("vocab_unknown", "/analysis/inputs/0/dataset_id"), codes(self.v(c)))

    def test_knob_vocab(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["knobs"]["theory"]["code"] = "CAMBish"
        self.assertIn(("vocab_unknown", "/analysis/knobs/theory/code"), codes(self.v(c)))
        c = copy.deepcopy(self.claim)
        c["analysis"]["knobs"]["cmb"]["spectra"] = ["TT", "BB"]
        self.assertIn(("vocab_unknown", "/analysis/knobs/cmb/spectra"), codes(self.v(c)))

    def test_tau_exception(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["knobs"]["cmb"]["tau"] = "gaussian:0.054,0.007"
        self.assertEqual(codes(self.v(c)), [])
        c["analysis"]["knobs"]["cmb"]["tau"] = "free"
        self.assertIn(("vocab_unknown", "/analysis/knobs/cmb/tau"), codes(self.v(c)))

    def test_neff_inconsistent(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["knobs"]["bbn"] = {"code": "PRyMordial", "n_eff": 3.0, "rates": {"dpg": "LUNA2020"}}
        self.assertIn(("neff_inconsistent", "/analysis/knobs/bbn/n_eff"), codes(self.v(c)))

    def test_bbn_needs_block_and_rate(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["inputs"].append({"dataset_id": "bbn-dh-cooke2018", "url": "https://example.org/dh",
                                        "sha256": "0" * 64, "role": "data"})
        self.assertIn(("knobs_missing_block", "/analysis/knobs/bbn"), codes(self.v(c)))
        c["analysis"]["knobs"]["bbn"] = {"code": "PRyMordial", "n_eff": 3.044}
        self.assertIn(("knobs_missing_block", "/analysis/knobs/bbn/rates/dpg"), codes(self.v(c)))

    def test_rd_source_required(self):
        c = copy.deepcopy(self.claim)
        c["class"] = "bao-early-rd"
        self.assertIn(("knobs_missing_block", "/analysis/knobs/rd_source"), codes(self.v(c)))

    def test_pr3_pr4_overlap(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["inputs"].append({"dataset_id": "planck-pr4-camspec", "url": "https://example.org/x",
                                        "sha256": "1" * 64, "role": "likelihood"})
        self.assertIn(("release_overlap", "/analysis/inputs"), codes(self.v(c)))

    def test_config_hash(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["config"]["sha256"] = "f" * 64
        self.assertIn(("config_hash_mismatch", "/analysis/config/sha256"), codes(self.v(c)))
        self.assertIn(("config_hash_mismatch", "/analysis/config/attachment"),
                      codes(self.v(self.claim, attach("Dockerfile"))))

    def test_personal_host_is_warning(self):
        c = copy.deepcopy(self.claim)
        c["analysis"]["inputs"][0]["url"] = "https://www.dropbox.com/s/abc/plik.tgz"
        errs = self.v(c)
        self.assertEqual(codes(errs), [])
        self.assertIn(("personal_host", "/analysis/inputs/0/url"), codes(errs, "warning"))

    def test_critique_needs_no_analysis(self):
        k = {"kind": "check", "target": "c0001", "check_type": "critique", "outcome": "inconclusive",
             "notes": "The quoted sigma looks too small for four chains with R-1 of 0.008; please post n_eff."}
        self.assertEqual(codes(h0e.static_validate("check", k, [])), [])
        k["check_type"] = "repeat"
        self.assertIn(("schema_invalid", "/analysis"), codes(h0e.static_validate("check", k, [])))

    def test_minor_kinds(self):
        self.assertEqual(h0e.static_validate("lease", {"kind": "lease", "need_id": "n0001", "hours": 24}, []), [])
        self.assertTrue(codes(h0e.static_validate("lease", {"kind": "lease", "need_id": "n1", "hours": 99}, [])))
        obs = {"kind": "observation", "text": "Install of clik failed on arm64 with gfortran 14; x86 image works fine."}
        self.assertEqual(h0e.static_validate("observation", obs, []), [])

    def test_opsec_scan(self):
        c = copy.deepcopy(self.claim)
        c["summary"] += " Chains in /" + "Users/someone/runs."
        found = h0e.opsec_scan(c, [])
        self.assertTrue(any(f["code"] == "opsec" for f in found))
        self.assertEqual(h0e.opsec_scan(self.claim, self.atts), [])


class RawRootedTests(unittest.TestCase):
    """rules.md section 8 (v1.1)."""

    def setUp(self):
        self.ch = {n: load(EX / "chain" / n) for n in ("1_maps.json", "2_bandpowers.json", "3_likelihood.json", "4_h0.json")}

    def chain_atts(self, cfg):
        return [h0e.make_attachment(EX / "chain" / n) for n in (cfg, "Dockerfile", "run.sh", "data_manifest.json")]

    def test_chain_examples_valid(self):
        for name, cfg in [("1_maps.json", "maps.yaml"), ("2_bandpowers.json", "bandpowers.yaml"),
                          ("3_likelihood.json", "likelihood.yaml"), ("4_h0.json", "h0.yaml")]:
            with self.subTest(name):
                self.assertEqual(h0e.static_validate("claim", self.ch[name], self.chain_atts(cfg)), [])

    def test_calibration_exempt(self):
        c = load(EX / "claim.json")
        self.assertTrue(c["quantity"].startswith("calibration:"))
        self.assertEqual(codes(h0e.static_validate("claim", c, None)), [])

    def test_published_likelihood_as_data(self):
        errs = codes(h0e.static_validate("claim", load(EX / "rejected_claim.json"), None))
        self.assertEqual(errs, [("not_raw_rooted", "/analysis/inputs/0/role"), ("not_raw_rooted", "/analysis/inputs/1/role")])

    def test_raw_must_be_raw_root(self):
        c = copy.deepcopy(self.ch["1_maps.json"])
        c["analysis"]["inputs"][0]["dataset_id"] = "planck-pr3-maps"
        self.assertIn(("not_raw_rooted", "/analysis/inputs/0/dataset_id"), codes(h0e.static_validate("claim", c, None)))

    def test_product_needs_from_claim(self):
        c = copy.deepcopy(self.ch["4_h0.json"])
        del c["analysis"]["inputs"][0]["from_claim"]
        self.assertIn(("schema_invalid", "/analysis/inputs/0/from_claim"), codes(h0e.static_validate("claim", c, None)))

    def test_stage_graph(self):
        c = copy.deepcopy(self.ch["2_bandpowers.json"])
        c["analysis"]["inputs"] = [i for i in c["analysis"]["inputs"] if i["role"] != "product"]
        self.assertIn(("not_raw_rooted", "/analysis/inputs"), codes(h0e.static_validate("claim", c, None)))
        c = copy.deepcopy(self.ch["1_maps.json"])
        c["quantity"] = "product:cmb-mapz"
        self.assertIn(("vocab_unknown", "/quantity"), codes(h0e.static_validate("claim", c, None)))

    def test_products_and_metrics(self):
        c = copy.deepcopy(self.ch["1_maps.json"])
        del c["analysis"]["products"][0]["stage_metrics"]["null_chi2_pte"]
        self.assertIn(("schema_invalid", "/analysis/products/0/stage_metrics"),
                      codes(h0e.static_validate("claim", c, None), "warning"))
        del c["analysis"]["products"]
        self.assertIn(("schema_invalid", "/analysis/products"), codes(h0e.static_validate("claim", c, None)))

    def test_auxiliary_flag(self):
        c = copy.deepcopy(self.ch["4_h0.json"])
        c["analysis"]["inputs"].append({"dataset_id": "other", "url": "https://example.org/prior", "sha256": "2" * 64,
                                        "role": "auxiliary"})
        errs = h0e.static_validate("claim", c, None)
        self.assertEqual(codes(errs), [])
        self.assertIn(("auxiliary_input", "/analysis/inputs/1/role"), codes(errs, "warning"))


class PowTests(unittest.TestCase):
    def test_solve(self):
        n = h0e.solve_pow("abc", 12)
        self.assertTrue(h0e.pow_ok("abc", n, 12))
        self.assertFalse(h0e.pow_ok("abc", n + "x", 64))


if __name__ == "__main__":
    unittest.main()
