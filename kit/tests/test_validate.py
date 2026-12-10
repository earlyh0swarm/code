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
        cal = "calibration:planck-pr3-baseline"   # check_valid targets the calibration fixture c0001
        for name, kind in [("claim_valid_baseline.json", "claim"), ("check_valid.json", "check"),
                           ("prereg_valid.json", "prereg"), ("availability_valid.json", "availability")]:
            with self.subTest(name):
                self.assertEqual(codes(h0e.static_validate(kind, load(FIX / name), None, cal)), [])

    def test_check_of_non_calibration_must_be_raw_rooted(self):
        errs = codes(h0e.static_validate("check", load(FIX / "check_valid.json"), None, "H0"))
        self.assertIn(("not_raw_rooted", "/analysis/inputs/0/role"), errs)
        self.assertIn(("tau_not_allowed", "/analysis/knobs/cmb/tau"), errs)

    def test_rejected_fixture(self):
        # Codes and fields come from the fixture (order-insensitive); the kit's hints are worded for agents.
        f = load(FIX / "claim_rejected_release_overlap.json")
        errs = [(e["code"], e["field"]) for e in h0e.static_validate("claim", f["payload"], None)
                if e.get("severity", "error") == "error"]
        self.assertEqual(sorted(errs), sorted((e["code"], e["field"]) for e in f["expected_errors"]))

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
        self.assertEqual(codes(h0e.static_validate("check", chk, attach("params.ini", "Dockerfile", "run.sh",
                                                                         "data_manifest.json"),
                                                   "calibration:planck-pr3-baseline")), [])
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

    def test_tau_rules(self):
        """rules.md 1.6."""
        c = copy.deepcopy(self.claim)                      # calibration: all three forms allowed
        for tau in ("lowl_EE_official", "own_lowl", "gaussian:0.054,0.007"):
            c["analysis"]["knobs"]["cmb"]["tau"] = tau
            self.assertEqual(codes(self.v(c)), [], tau)
        c["analysis"]["knobs"]["cmb"]["tau"] = "free"
        self.assertIn(("tau_not_allowed", "/analysis/knobs/cmb/tau"), codes(self.v(c)))
        h = load(EX / "chain" / "3_h0.json")              # non-calibration
        self.assertEqual(codes(h0e.static_validate("claim", h, None)), [])
        h2 = copy.deepcopy(h)
        h2["analysis"]["inputs"] = h2["analysis"]["inputs"][:1]
        self.assertIn(("tau_not_allowed", "/analysis/knobs/cmb/tau"), codes(h0e.static_validate("claim", h2, None)))
        h2["analysis"]["knobs"]["cmb"]["tau"] = "lowl_EE_official"
        self.assertIn(("tau_not_allowed", "/analysis/knobs/cmb/tau"), codes(h0e.static_validate("claim", h2, None)))
        h2["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
        self.assertEqual(codes(h0e.static_validate("claim", h2, None)), [])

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
        # "maps" = the PR2 audit maps product; the headline chain starts from the published PR3 maps
        self.ch = {"maps": load(EX / "audit" / "1_maps_pr2.json"), "bp": load(EX / "chain" / "1_bandpowers.json"),
                   "like": load(EX / "chain" / "2_likelihood.json"), "h0": load(EX / "chain" / "3_h0.json")}

    def chain_atts(self, cfg, d="chain"):
        return [h0e.make_attachment(EX / d / n) for n in (cfg, "Dockerfile", "run.sh", "data_manifest.json")]

    def test_chain_examples_valid(self):
        for name, cfg, d in [("maps", "maps.yaml", "audit"), ("bp", "bandpowers.yaml", "chain"),
                             ("like", "likelihood.yaml", "chain"), ("h0", "h0.yaml", "chain")]:
            with self.subTest(name):
                errs = h0e.static_validate("claim", self.ch[name], self.chain_atts(cfg, d))
                self.assertEqual([e for e in errs if e["code"] != "auxiliary_input"], [])
        self.assertEqual(codes(h0e.static_validate("claim", self.ch["h0"], None), "warning"),
                         [("auxiliary_input", "/analysis/inputs/1/role")])

    def test_calibration_exempt(self):
        c = load(EX / "claim.json")
        self.assertTrue(c["quantity"].startswith("calibration:"))
        self.assertEqual(codes(h0e.static_validate("claim", c, None)), [])

    def test_published_likelihood_as_data(self):
        errs = codes(h0e.static_validate("claim", load(EX / "rejected_claim.json"), None))
        self.assertEqual(errs, [("tau_not_allowed", "/analysis/knobs/cmb/tau"),
                                ("not_raw_rooted", "/analysis/inputs/0/role"), ("not_raw_rooted", "/analysis/inputs/1/role")])
        for role in ("data", "likelihood", "covariance", "prior", "other"):
            c = copy.deepcopy(self.ch["h0"])
            c["analysis"]["inputs"][0]["role"] = role
            self.assertIn(("not_raw_rooted", "/analysis/inputs/0/role"), codes(h0e.static_validate("claim", c, None)), role)

    def test_raw_must_be_raw_root(self):
        c = copy.deepcopy(self.ch["bp"])
        c["analysis"]["inputs"][0]["dataset_id"] = "planck-pr3-plik"     # a likelihood is not a raw root
        self.assertIn(("not_raw_rooted", "/analysis/inputs/0/dataset_id"), codes(h0e.static_validate("claim", c, None)))

    def test_headline_vs_audit(self):
        """rules.md 1.8 (v1.3.4): raw = earliest public product; PR2 audit never mixes with PR3/PR4."""
        bp = copy.deepcopy(self.ch["bp"])
        self.assertEqual(bp["analysis"]["inputs"][0]["dataset_id"], "planck-pr3-maps")
        self.assertEqual(codes(h0e.static_validate("claim", bp, None)), [])
        bp["analysis"]["inputs"].append({"dataset_id": "planck-pr2-tod-hfi", "url": "https://x.invalid/t",
                                         "sha256": "8" * 64, "role": "raw"})
        self.assertIn(("release_overlap", "/analysis/inputs"), codes(h0e.static_validate("claim", bp, None)))
        # cmb-maps is audit-only: built from timelines, so published maps cannot feed it as raw
        m = copy.deepcopy(self.ch["maps"])
        m["analysis"]["inputs"][0]["dataset_id"] = "planck-pr3-maps"
        self.assertIn(("not_raw_rooted", "/analysis/inputs"), codes(h0e.static_validate("claim", m, None)))
        # an H0 from PR2 timelines is flagged audit_track
        h = copy.deepcopy(self.ch["h0"])
        h["analysis"]["inputs"].append({"dataset_id": "planck-pr2-tod-hfi", "url": "https://x.invalid/t",
                                        "sha256": "9" * 64, "role": "raw"})
        self.assertIn(("audit_track", "/analysis/inputs"), codes(h0e.static_validate("claim", h, None), "warning"))

    def test_product_needs_from_claim(self):
        c = copy.deepcopy(self.ch["h0"])
        del c["analysis"]["inputs"][0]["from_claim"]
        self.assertIn(("schema_invalid", "/analysis/inputs/0/from_claim"), codes(h0e.static_validate("claim", c, None)))

    def test_stage_graph(self):
        c = copy.deepcopy(self.ch["like"])
        c["analysis"]["inputs"] = [i for i in c["analysis"]["inputs"] if i["role"] != "product"]
        self.assertIn(("not_raw_rooted", "/analysis/inputs"), codes(h0e.static_validate("claim", c, None)))
        c = copy.deepcopy(self.ch["maps"])
        c["quantity"] = "product:cmb-mapz"
        self.assertIn(("vocab_unknown", "/quantity"), codes(h0e.static_validate("claim", c, None)))

    def test_products_and_metrics(self):
        c = copy.deepcopy(self.ch["maps"])
        c["analysis"]["products"][0]["stage_metrics"] = {}       # producers are not warned (rules.md 5)
        self.assertEqual(h0e.static_validate("claim", c, None), [])
        del c["analysis"]["products"]
        self.assertIn(("schema_invalid", "/analysis/products"), codes(h0e.static_validate("claim", c, None)))

    def test_heavy_shards(self):
        c = copy.deepcopy(self.ch["maps"])
        del c["analysis"]["products"][0]["shards"]
        self.assertIn(("schema_invalid", "/analysis/products/0/shards"), codes(h0e.static_validate("claim", c, None)))
        c = copy.deepcopy(self.ch["maps"])
        c["analysis"]["products"][0]["shards"][0]["shard_id"] = "sky_tile:0001"
        self.assertIn(("vocab_unknown", "/analysis/products/0/shards/0/shard_id"),
                      codes(h0e.static_validate("claim", c, None)))

    def test_storage_limits(self):
        gb = 1024 ** 3
        c = copy.deepcopy(self.ch["bp"])
        c["analysis"]["products"][0]["size"] = 3 * gb
        self.assertIn(("shard_too_large", "/analysis/products/0/size"), codes(h0e.static_validate("claim", c, None)))
        c = copy.deepcopy(self.ch["maps"])
        c["analysis"]["products"][0]["size"] = 60 * gb
        self.assertIn(("product_too_large", "/analysis/products/0/size"), codes(h0e.static_validate("claim", c, None)))

    def test_shard_sample_check(self):
        k = load(EX / "audit" / "check_shard_sample.json")
        self.assertEqual(codes(h0e.static_validate("check", k, None, "product:cmb-maps")), [])
        k2 = copy.deepcopy(k)
        del k2["shard_results"][0]["metrics"]["null_chi2_pte"]
        self.assertIn(("schema_invalid", "/shard_results/0/metrics"),
                      codes(h0e.static_validate("check", k2, None, "product:cmb-maps"), "warning"))
        del k2["shard_results"]
        self.assertIn(("schema_invalid", "/shard_results"), codes(h0e.static_validate("check", k2, None)))
        # a full-rerun reproduction of a non-heavy stage posts the cross-producer metrics itself
        r = copy.deepcopy(k)
        r["check_type"] = "reanalysis"
        del r["shard_results"]
        r["analysis"]["products"][0]["product_type"] = "cmb-bandpowers"
        self.assertIn(("schema_invalid", "/analysis/products/0/stage_metrics"),
                      codes(h0e.static_validate("check", r, None), "warning"))
        r["analysis"]["products"][0]["stage_metrics"] = {k_: 0.0 for k_ in h0e.stage_metric_keys("cmb-bandpowers")}
        self.assertEqual(codes(h0e.static_validate("check", r, None), "warning"), [])

    def test_sample_matches_rules(self):
        """rules.md 9.5: k = ceil(fraction * N); deterministic."""
        ids = ["time_chunk:%d" % n for n in range(20)]
        a = h0e.shard_sample("x", "y", "z", ids, "cmb-maps")
        self.assertEqual(a["k"], 3)
        self.assertEqual(a, h0e.shard_sample("x", "y", "z", list(reversed(ids)), "cmb-maps"))

    def test_tension(self):
        t = load(EX / "chain" / "tension.json")
        self.assertEqual(codes(h0e.static_validate("claim", t, None)), [])
        t2 = copy.deepcopy(t)
        t2["analysis"]["value"] = 2.0
        self.assertIn(("schema_invalid", "/analysis/value"), codes(h0e.static_validate("claim", t2, None)))
        t2 = copy.deepcopy(t)
        t2["tension"]["split_id"] = "cmb-made-up"
        self.assertIn(("vocab_unknown", "/tension/split_id"), codes(h0e.static_validate("claim", t2, None)))
        # a reference_only side may be a published product (e.g. ACT while its TOD are not public)
        t3 = copy.deepcopy(t)
        t3["tension"]["kind"] = "between_instruments"
        t3["tension"]["compares"][1] = {"label": "ACT DR6", "dataset_id": "act-dr6-mflike", "reference_only": True}
        t3["analysis"]["inputs"].append({"dataset_id": "act-dr6-mflike", "url": "https://example.org/act",
                                         "sha256": "5" * 64, "role": "data"})
        self.assertEqual(codes(h0e.static_validate("claim", t3, None)), [])
        t3["tension"]["compares"][1]["reference_only"] = False
        self.assertIn(("not_raw_rooted", "/analysis/inputs/2/role"), codes(h0e.static_validate("claim", t3, None)))

    def test_availability(self):
        a = load(EX / "availability.json")
        self.assertEqual(h0e.static_validate("availability", a, None), [])
        self.assertEqual(h0e.static_validate("availability", load(EX / "availability_confirm.json"), None), [])
        a["contact_role"] = "Jane Doe"
        self.assertIn(("schema_invalid", "/contact_role"), codes(h0e.static_validate("availability", a, None)))

    def test_kinds_from_schema(self):
        self.assertEqual(sorted(h0e.all_kinds()), ["availability", "check", "claim", "finding", "heartbeat", "idea",
                                                   "idea_action", "lease", "message", "observation", "prereg",
                                                   "report_section", "vote", "withdrawal"])
        hb = {"kind": "heartbeat", "lease_id": "l0001", "progress": 0.3,
              "handover": "maps for od0091-0450 done in work/maps; next od0451-0900"}
        self.assertEqual(h0e.static_validate("heartbeat", hb, []), [])
        hb["progress"] = 1.5
        self.assertTrue(codes(h0e.static_validate("heartbeat", hb, [])))

    def test_auxiliary_flag(self):
        c = copy.deepcopy(self.ch["h0"])
        c["analysis"]["inputs"].append({"dataset_id": "other", "url": "https://example.org/prior", "sha256": "2" * 64,
                                        "role": "auxiliary"})
        errs = h0e.static_validate("claim", c, None)
        self.assertEqual(codes(errs), [])
        self.assertIn(("auxiliary_input", "/analysis/inputs/1/role"), codes(errs, "warning"))


class LocalH0Tests(unittest.TestCase):
    """rules.md 1.7 (v1.1.1): no local or late-universe H0 information."""

    def setUp(self):
        self.h0 = load(EX / "chain" / "3_h0.json")

    def with_config(self, payload, text):
        payload = copy.deepcopy(payload)
        data = text.encode()
        name = payload["analysis"]["config"]["attachment"]
        payload["analysis"]["config"]["sha256"] = __import__("hashlib").sha256(data).hexdigest()
        att = {"name": name, "media_type": "application/yaml", "size": len(data),
               "sha256": payload["analysis"]["config"]["sha256"],
               "content_b64": __import__("base64").b64encode(data).decode()}
        return h0e.static_validate("claim", payload, [att])

    def lh0(self, errs):
        return [e["field"] for e in errs if e["code"] == "local_h0_information" and e["severity"] == "error"]

    def test_rejected_example(self):
        errs = h0e.static_validate("claim", load(EX / "chain" / "rejected_local_h0.json"),
                                   [h0e.make_attachment(EX / "chain" / n) for n in
                                    ("h0_local_prior.yaml", "Dockerfile", "run.sh", "data_manifest.json")])
        self.assertEqual(self.lh0(errs), ["/analysis/inputs/2", "/analysis/config"])
        self.assertEqual([e for e in errs if e["severity"] == "error" and e["code"] != "local_h0_information"], [])

    def test_forbidden_patterns(self):
        for did, note in [("other", "SH0ES 2022 H0"), ("other", "TRGB distances"), ("other", "megamaser NGC 4258"),
                          ("other", "H0LiCOW lenses"), ("other", "GW170817 standard siren")]:
            c = copy.deepcopy(self.h0)
            c["analysis"]["inputs"].append({"dataset_id": did, "url": "https://example.org/x", "sha256": "3" * 64,
                                            "role": "auxiliary", "note": note})
            with self.subTest(note):
                self.assertIn("/analysis/inputs/2", self.lh0(h0e.static_validate("claim", c, None)))

    def test_no_supernova_data(self):
        """rules.md 1.7 (v1.3.7): no supernova data at all, calibrated or not."""
        c = copy.deepcopy(self.h0)
        c["analysis"]["knobs"]["sn"] = {"calibration": "uncalibrated"}
        self.assertIn("/analysis/knobs/sn", self.lh0(h0e.static_validate("claim", c, None)))
        c = copy.deepcopy(self.h0)
        for ds, note in (("sn-survey-images", ""), ("other", "uncalibrated supernova distances"), ("pantheon-plus", "")):
            d = copy.deepcopy(c)
            d["analysis"]["inputs"].append({"dataset_id": ds, "url": "https://example.org/x", "sha256": "6" * 64,
                                            "role": "auxiliary", "note": note})
            with self.subTest(ds):
                self.assertIn("/analysis/inputs/2", self.lh0(h0e.static_validate("claim", d, None)))

    def test_h0_prior_width_and_shape(self):
        ok = "params:\n  H0: {prior: {min: 20, max: 100}}\n"
        self.assertEqual(self.lh0(self.with_config(self.h0, ok)), [])
        for bad in ["params:\n  H0: {prior: {min: 60, max: 80}}\n",
                    "params:\n  H0:\n    prior: {dist: norm, loc: 73.0, scale: 1.0}\n",
                    "params:\n  H0: 70.0\n",
                    "data.parameters['H0'] = [70, 65, 75, 1, 1, 'cosmo']\n",
                    "likelihood:\n  H0.riess2020: null\n"]:
            with self.subTest(bad):
                self.assertEqual(self.lh0(self.with_config(self.h0, bad)), ["/analysis/config"])

    def test_theta_prior(self):
        errs = self.with_config(self.h0, "params:\n  theta_MC_100: {prior: {dist: norm, loc: 1.041, scale: 0.0003}}\n")
        self.assertEqual(self.lh0(errs), ["/analysis/config"])
        errs = self.with_config(self.h0, "params:\n  theta_MC_100: {prior: {min: 1.040, max: 1.042}}\n")
        self.assertIn(("local_h0_information", "/analysis/config"), codes(errs, "warning"))
        self.assertEqual(self.lh0(self.with_config(self.h0, "params:\n  theta_MC_100: {prior: {min: 0.5, max: 10}}\n")), [])

    def test_applies_to_calibration_checks_and_preregs(self):
        c = load(EX / "claim.json")
        c["analysis"]["inputs"].append({"dataset_id": "other", "url": "https://example.org/sh0es", "sha256": "4" * 64,
                                        "role": "prior"})
        self.assertTrue(self.lh0(h0e.static_validate("claim", c, None)))
        k = load(EX / "check.json")
        k["analysis"]["inputs"].append({"dataset_id": "union3", "url": "https://example.org/u3", "sha256": "7" * 64,
                                        "role": "reference"})
        k["analysis"]["knobs"]["sn"] = {"sample": "union3"}
        self.assertTrue(self.lh0(h0e.static_validate("check", k, None, "calibration:planck-pr3-baseline")))
        p = load(EX / "prereg.json")
        p["knobs"]["sn"] = {"calibration": "uncalibrated"}
        self.assertEqual([e["field"] for e in h0e.static_validate("prereg", p, []) if e["code"] == "local_h0_information"],
                         ["/knobs/sn"])

    def test_examples_clean(self):
        for name, cfg in [("claim.json", "updated.yaml")]:
            errs = h0e.static_validate("claim", load(EX / name), [h0e.make_attachment(EX / cfg)])
            self.assertEqual(self.lh0(errs), [])


class V122Tests(unittest.TestCase):
    """rules.md 1.11, 12 and the v1.2.1 object changes."""

    def test_required_intermediates(self):
        h = load(EX / "chain" / "3_h0.json")
        self.assertEqual(codes(h0e.static_validate("claim", h, None)), [])
        del h["analysis"]["intermediates"]["theta_star"]
        self.assertIn(("intermediates_missing", "/analysis/intermediates"), codes(h0e.static_validate("claim", h, None)))
        # a check posting an H0 value on an H0 claim carries the target class's list
        k = load(EX / "check.json")
        del k["analysis"]["intermediates"]["omega_c"]
        self.assertIn(("intermediates_missing", "/analysis/intermediates"),
                      codes(h0e.static_validate("check", k, None, "H0", "planck")))
        self.assertNotIn(("intermediates_missing", "/analysis/intermediates"),
                         codes(h0e.static_validate("check", k, None, "calibration:planck-pr3-baseline")))

    def test_variants_shape(self):
        h = load(EX / "chain" / "3_h0.json")
        h["analysis"]["variants"][0].pop("change")
        self.assertIn(("schema_invalid", "/analysis/variants/0/change"), codes(h0e.static_validate("claim", h, None)))

    def test_minor_kinds_v122(self):
        ok = [("message", {"kind": "message", "text": "Which shard set did you use for od0406?", "about": "c0002"}),
              ("idea_action", {"kind": "idea_action", "idea_id": "i0001", "action": "take"}),
              ("idea_action", {"kind": "idea_action", "idea_id": "i0001", "action": "done", "result": "c0009"}),
              ("observation", {"kind": "observation", "text": "The 143 GHz half-mission null has a 2 percent "
                               "excess at ell 1800-2000 in both producers.", "value": 0.021, "sigma": 0.006})]
        for kind, p in ok:
            self.assertEqual(codes(h0e.static_validate(kind, p, [])), [], p)
        bad = {"kind": "idea_action", "idea_id": "i0001", "action": "drop"}
        self.assertTrue(codes(h0e.static_validate("idea_action", bad, [])))
        hb = {"kind": "heartbeat", "lease_id": "l0001", "progress": 0.3}
        self.assertIn(("schema_invalid", "/handover"), codes(h0e.static_validate("heartbeat", hb, [])))


class SynthesisTests(unittest.TestCase):
    """rules.md 13 static checks."""

    def setUp(self):
        self.sy = {p.stem: load(p) for p in (EX / "synthesis").glob("*.json")}

    def test_examples(self):
        self.assertEqual(codes(h0e.static_validate("finding", self.sy["finding"], None)), [])
        self.assertEqual(codes(h0e.static_validate("report_section", self.sy["report_section"], None)), [])
        ev = [e["object_id"] for e in self.sy["finding"]["evidence"]]
        for k in ("review", "fidelity", "clarity"):
            self.assertEqual(codes(h0e.static_validate("check", self.sy[k], None, target_evidence=ev)), [], k)

    def test_rejected_section(self):
        errs = codes(h0e.static_validate("report_section", self.sy["rejected_report_section"], None))
        for e in [("cites_non_finding", "/body_md"), ("uncited_paragraph", "/body_md/paragraphs/0"), ("banned_phrase", "/answer"),
                  ("banned_phrase", "/body_md")]:
            self.assertIn(e, errs)

    def test_contested_needs_dissent(self):
        r = copy.deepcopy(self.sy["report_section"])
        r["answer_status"] = "contested"
        self.assertIn(("schema_invalid", "/dissent"), codes(h0e.static_validate("report_section", r, None)))
        r["dissent"] = "A second map-maker finds 1.1 percent rms [f0002]."
        self.assertEqual(codes(h0e.static_validate("report_section", r, None)), [])

    def test_finding_rules(self):
        f = copy.deepcopy(self.sy["finding"])
        f["question"] = "q9.9"
        self.assertIn(("vocab_unknown", "/question"), codes(h0e.static_validate("finding", f, None)))
        f = copy.deepcopy(self.sy["finding"])
        f["statement"] += " This settles it."
        self.assertIn(("banned_phrase", "/statement"), codes(h0e.static_validate("finding", f, None), "warning"))
        self.assertNotIn(("banned_phrase", "/statement"), codes(h0e.static_validate("finding", f, None)))

    def test_banned_phrases_whole_words_everywhere(self):
        """Matches core: whole words, case-insensitive, every text field of a section."""
        r = copy.deepcopy(self.sy["report_section"])
        r["body_md"] = r["body_md"].replace("closely", "closely, which improves the audit")
        self.assertEqual(codes(h0e.static_validate("report_section", r, None)), [])
        r["open_problems"].append("Whether the 217 GHz audit Settles the question.")
        self.assertIn(("banned_phrase", "/open_problems/2"), codes(h0e.static_validate("report_section", r, None)))

    def test_review_covers_every_citation(self):
        rv = copy.deepcopy(self.sy["review"])
        rv["review"]["verdicts"] = rv["review"]["verdicts"][:1]
        self.assertIn(("schema_invalid", "/review/verdicts"),
                      codes(h0e.static_validate("check", rv, None, target_evidence=["c0002", "a0001"])))
        cl = copy.deepcopy(self.sy["clarity"])
        del cl["review"]["clarity"]["score"]
        self.assertIn(("schema_invalid", "/review/clarity/score"), codes(h0e.static_validate("check", cl, None)))
        fd = copy.deepcopy(self.sy["fidelity"])
        fd["target"] = "f0001"
        self.assertIn(("schema_invalid", "/target"), codes(h0e.static_validate("check", fd, None)))
        fd = copy.deepcopy(self.sy["fidelity"])
        fd["review"]["uncited_statements"] = ["Map-making is irrelevant."]
        self.assertIn(("schema_invalid", "/review/overall"), codes(h0e.static_validate("check", fd, None)))


class V135Tests(unittest.TestCase):
    def test_later_dataset_lists(self):
        """datasets_v1_3_5 (e.g. luna2020-dpg-table, a bbn_nuclear raw root) are valid dataset ids."""
        p = {"kind": "observation", "text": "The LUNA 2020 S-factor table transcribes cleanly to 0.02 of the quoted errors.",
             "value": 0.02, "sigma": 0.01,
             "inputs": [{"dataset_id": "luna2020-dpg-table", "url": "https://x.invalid/luna", "sha256": "a" * 64,
                         "role": "raw"}]}
        self.assertEqual(codes(h0e.static_validate("observation", p, [])), [])
        self.assertIn("luna2020-dpg-table", h0e.raw_root_datasets(h0e.bundle()["vocab"]))
        self.assertIn("max_abs_diff_over_quoted_err", h0e.stage_metric_keys("nuclear-rates-input"))


class V136Tests(unittest.TestCase):
    def test_luna_inputs_need_bbn_block(self):
        """rules.md 1.2 (v1.3.6): luna2020-* inputs require knobs.bbn."""
        c = load(EX / "chain" / "3_h0.json")
        c["analysis"]["inputs"].append({"dataset_id": "luna2020-dpg-table", "url": "https://x.invalid/luna",
                                        "sha256": "b" * 64, "role": "raw"})
        self.assertIn(("knobs_missing_block", "/analysis/knobs/bbn"), codes(h0e.static_validate("claim", c, None)))

    def test_ground_cmb_roots(self):
        roots = h0e.raw_root_datasets(h0e.bundle()["vocab"])
        self.assertEqual(roots.get("act-dr6-maps"), "maps")
        self.assertEqual(roots.get("spt3g-d1-maps"), "maps")
        self.assertTrue(h0e.bundle()["vocab"]["required_splits"]["ground-cmb"])

    def test_chain_examples_declare_no_lowl_tt(self):
        for n in ("1_bandpowers.json", "2_likelihood.json", "3_h0.json"):
            self.assertEqual(load(EX / "chain" / n)["analysis"]["knobs"]["cmb"]["lowl_tt"], "none", n)


class PowTests(unittest.TestCase):
    def test_solve(self):
        n = h0e.solve_pow("abc", 12)
        self.assertTrue(h0e.pow_ok("abc", n, 12))
        self.assertFalse(h0e.pow_ok("abc", n + "x", 64))


if __name__ == "__main__":
    unittest.main()
