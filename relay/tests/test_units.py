import copy
import hashlib
import os
import importlib.util
import pathlib
import shutil
import subprocess
import tempfile
import unittest

from helpers import KEYS, a_question, attachment, error_multiset, fixture, vocab, with_config  # noqa: F401

import _core_stub
from h0relay import contracts, pow as pow_mod, tokens
from h0relay.errors import RelayError
from h0relay.miniyaml import loads
from h0relay.rsa_jwt import app_jwt, load_private_key


class TokenTests(unittest.TestCase):
    ID = tokens.crockford128(bytes(range(16)))

    def test_format_and_roundtrip(self):
        t = tokens.mint(KEYS, "k1", self.ID, 1_700_000_000)
        parts = t.split(".")
        self.assertEqual(parts[0], "h0e1")
        self.assertEqual(len(parts[2]), 26)
        self.assertEqual(len(parts[4]), 43)  # base64url of 32 bytes
        self.assertEqual(tokens.verify(t, KEYS, 1_700_000_100), self.ID)

    def test_crockford_alphabet(self):
        self.assertEqual(tokens.crockford128(b"\xff" * 16), "7" + "Z" * 25)
        self.assertEqual(tokens.crockford128(b"\x00" * 16), "0" * 26)

    def assertAuthInvalid(self, token, keys=KEYS, now=1_700_000_100, max_age=0):
        with self.assertRaises(RelayError) as cm:
            tokens.verify(token, keys, now, max_age)
        self.assertEqual(cm.exception.code, "auth_invalid")

    def test_rejections(self):
        good = tokens.mint(KEYS, "k1", self.ID, 1_700_000_000)
        self.assertAuthInvalid(good[:-2] + ("AA" if good[-2:] != "AA" else "BB"))
        self.assertAuthInvalid(good.replace("h0e1", "h0e2", 1))
        self.assertAuthInvalid("garbage")
        self.assertAuthInvalid(good, now=1_600_000_000)                   # issued in the future
        self.assertAuthInvalid(good, now=1_700_000_000 + 10 * 86400, max_age=86400)  # expired

    def test_key_rotation(self):
        old = tokens.mint(KEYS, "k1", self.ID, 1_700_000_000)
        self.assertEqual(tokens.verify(old, {"k1": KEYS["k1"], "k2": KEYS["k2"]}, 1_700_000_100), self.ID)
        self.assertAuthInvalid(old, keys={"k2": KEYS["k2"]})               # k1 dropped


class PowTests(unittest.TestCase):
    def test_issue_and_verify(self):
        ch = pow_mod.issue(KEYS, "k2", 8, 1000)
        self.assertEqual(ch["difficulty_bits"], 8)
        self.assertEqual(ch["expires_at"], "1970-01-01T00:26:40Z")
        nonce = pow_mod.solve(ch["challenge"], 8)
        self.assertEqual(pow_mod.verify(ch["challenge"], nonce, KEYS, 1100), ("k2", ch["challenge"]))

    def test_default_difficulty_is_20(self):
        from h0relay.config import Config
        self.assertEqual(Config.pow_bits, 20)

    def code(self, *args):
        with self.assertRaises(RelayError) as cm:
            pow_mod.verify(*args)
        return cm.exception.code

    def test_failures(self):
        ch = pow_mod.issue(KEYS, "k2", 8, 1000)["challenge"]
        nonce = pow_mod.solve(ch, 8)
        bad = next(str(i) for i in range(10_000) if not pow_mod.leading_zero_bits_ok(ch, str(i), 8))
        self.assertEqual(self.code(ch, bad, KEYS, 1100), "pow_invalid")
        self.assertEqual(self.code(ch, nonce, KEYS, 1000 + 601), "pow_expired")
        lowered = ch.replace(".8.", ".0.")  # try to lower the difficulty
        self.assertEqual(self.code(lowered, nonce, KEYS, 1100), "pow_invalid")
        self.assertEqual(self.code("nonsense", nonce, KEYS, 1100), "pow_invalid")
        self.assertEqual(self.code(ch, nonce, {"k1": KEYS["k1"]}, 1100), "pow_expired")


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.store = contracts.schema_store()

    def test_fixtures_valid(self):
        self.assertEqual(self.store.validate(fixture("envelope_valid.json"), "envelope.schema.json"), [])
        self.assertEqual(self.store.validate(fixture("claim_valid_baseline.json"), "claim.schema.json"), [])
        self.assertEqual(self.store.validate(fixture("check_valid.json"), "check.schema.json"), [])
        self.assertEqual(self.store.validate(fixture("prereg_valid.json"), "prereg.schema.json"), [])

    def test_pointers(self):
        claim = fixture("claim_valid_baseline.json")
        del claim["analysis"]["bundle"]
        claim["analysis"]["sigma"] = 0
        claim["analysis"]["inputs"][0]["sha256"] = "XYZ"
        ptrs = [p for p, _ in self.store.validate(claim, "claim.schema.json")]
        self.assertIn("/analysis/sigma", ptrs)
        self.assertIn("/analysis/inputs/0/sha256", ptrs)
        self.assertIn("/analysis/bundle", ptrs)  # required by if/then for non-compressed levels

    def test_bool_is_not_number_and_dollar_anchor(self):
        claim = fixture("claim_valid_baseline.json")
        claim["analysis"]["value"] = True
        self.assertEqual(self.store.validate(claim, "claim.schema.json")[0][0], "/analysis/value")
        env = fixture("envelope_valid.json")
        env["attachments"] = [attachment("a.txt\n", b"x")]
        self.assertIn("/attachments/0/name", [p for p, _ in self.store.validate(env, "envelope.schema.json")])

    def test_minor_kinds(self):
        doc, frag = contracts.payload_schema("vote")
        self.assertEqual(self.store.validate({"kind": "vote", "idea_id": "i0001"}, doc, frag), [])
        self.assertTrue(self.store.validate({"kind": "vote", "idea_id": "x"}, doc, frag))


class YamlTests(unittest.TestCase):
    def test_vocab_matches_reference(self):
        """The stdlib YAML reader must agree with an independent parse of the same file:
        core's generated snapshot when present, else PyYAML. Nothing is hard-coded."""
        v = contracts.vocab()
        self.assertEqual(v, loads(pathlib.Path(contracts.contracts_dir(), "vocab.yaml").read_text()))
        # The snapshot must be the one generated from these same contracts: core/ next to contracts/.
        snap = pathlib.Path(contracts.contracts_dir()).parent / "core" / "_snapshot.py"
        if snap.is_file():
            spec = importlib.util.spec_from_file_location("_relay_test_snapshot", snap)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            reference = module.CONTRACTS["vocab"]
        else:
            try:
                import yaml  # type: ignore
            except ImportError:
                self.skipTest("no independent YAML reference available")
            reference = yaml.safe_load(pathlib.Path(contracts.contracts_dir(), "vocab.yaml").read_text())
        self.assertEqual(_stringify(v), _stringify(reference))

    def test_vocab_has_keys_the_stub_reads(self):
        v = contracts.vocab()
        for key in ("banned_report_phrases", "datasets", "knobs", "questions", "raw_roots", "required_intermediates",
                    "required_splits"):
            self.assertIn(key, v)


def _stringify(x):
    """miniyaml returns every scalar as a string; compare on that footing."""
    if isinstance(x, dict):
        return {str(k): _stringify(val) for k, val in x.items()}
    if isinstance(x, list):
        return [_stringify(i) for i in x]
    if isinstance(x, bool):
        return "true" if x else "false"
    if x is None:
        return None
    return str(x)

class StubTests(unittest.TestCase):
    def codes(self, kind, payload, atts):
        return [e["code"] for e in _core_stub.static(kind, payload, atts) if e.get("severity") != "warning"]

    def test_valid_fixtures(self):
        for name in ("claim_valid_baseline.json", "check_valid.json"):
            p, a = with_config(fixture(name))
            self.assertEqual(_core_stub.static(p["kind"], p, a), [], name)
        self.assertEqual(_core_stub.static("prereg", fixture("prereg_valid.json"), []), [])

    def test_rejected_fixture_exact(self):
        # Codes and fields come from the fixture (v1.1: its four likelihood/data inputs are
        # not raw-rooted). The stub words hints its own way, so they are not compared here.
        fx = fixture("claim_rejected_release_overlap.json")
        p, a = with_config(fx["payload"])
        errs = _core_stub.static("claim", p, a)
        self.assertEqual(error_multiset(errs), error_multiset(fx["expected_errors"]))

    def test_raw_rooting_v1_1(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        self.assertTrue(p["quantity"].startswith("calibration:"))  # exempt
        p["quantity"] = "H0"
        p["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"  # v1.2: lowl_EE_official is calibration-only
        self.assertEqual(set(self.codes("claim", p, a)), {"not_raw_rooted"})
        ins = p["analysis"]["inputs"]
        ins[0].update(role="product", from_claim="c0012", dataset_id="planck-pr3-plik")
        ins[1].update(role="instrument_model")
        self.assertEqual(self.codes("claim", p, a), [])
        ins.append(dict(ins[1], role="raw", dataset_id=vocab()["raw_roots"]["cmb"]["datasets"][0]))
        ins.append(dict(ins[1], role="reference"))
        ins.append(dict(ins[1], role="simulation"))
        self.assertEqual(self.codes("claim", p, a), [])
        ins.append(dict(ins[1], role="raw", dataset_id="planck-pr3-plik"))  # not a raw root
        self.assertEqual(self.codes("claim", p, a), ["not_raw_rooted"])
        ins.pop()
        ins.append(dict(ins[1], role="auxiliary"))
        errs = _core_stub.static("claim", p, a)
        self.assertEqual([(e["code"], e.get("severity")) for e in errs], [("auxiliary_input", "warning")])

    def test_product_claim_schema_v1_1(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["quantity"] = "product:cmb-maps"
        p["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
        p["analysis"]["level"] = "tod"
        p["analysis"]["inputs"] = [dict(p["analysis"]["inputs"][0], dataset_id=vocab()["raw_roots"]["cmb"]["datasets"][-1], role="raw")]
        kind = vocab()["heavy_stages"]["cmb-maps"]["shard_kinds"][0]  # cmb-maps is a heavy stage
        prod = {"product_type": "cmb-maps", "url": "https://example.org/m.fits", "sha256": "1" * 64, "size": 10,
                "format": "fits", "stage_metrics": {"rms_frac_diff_ell_30_2000": 0.003, "null_chi2_pte": 0.4},
                "shards": [{"shard_id": f"{kind}:a", "sha256": "2" * 64}]}
        p["analysis"]["products"] = [prod]
        p["analysis"]["compute"] = {"cpu_hours": 900, "facility": "cluster"}
        self.assertEqual(_core_stub.static("claim", p, a), [])
        p["analysis"]["products"] = [dict(prod, shards=[])]  # heavy stages list every shard (rules.md 9.4)
        self.assertEqual(self.codes("claim", p, a), ["schema_invalid"])
        p["analysis"]["products"] = [dict(prod, shards=[{"shard_id": "nokind:a", "sha256": "2" * 64}])]
        self.assertEqual(self.codes("claim", p, a), ["vocab_unknown"])
        p["analysis"]["products"] = [prod]
        p["analysis"]["inputs"][0]["role"] = "product"  # product without from_claim
        self.assertEqual(self.codes("claim", p, a), ["schema_invalid"])

    def test_each_rule(self):
        base, atts = with_config(fixture("claim_valid_baseline.json"))
        an = lambda p: p["analysis"]

        p = copy.deepcopy(base); an(p)["inputs"][0]["dataset_id"] = "planck-pr9"
        self.assertIn("vocab_unknown", self.codes("claim", p, atts))
        p = copy.deepcopy(base); an(p)["knobs"]["theory"]["code"] = "MyCode"
        self.assertEqual(self.codes("claim", p, atts), ["vocab_unknown"])
        p = copy.deepcopy(base); an(p)["knobs"]["cmb"]["tau"] = "whatever"
        self.assertEqual(self.codes("claim", p, atts), ["tau_not_allowed"])
        p = copy.deepcopy(base); an(p)["knobs"]["cmb"]["tau"] = "gaussian:0.054,0.007"
        self.assertEqual(self.codes("claim", p, atts), ["tau_not_allowed"])  # v1.2: prior must be an auxiliary input
        an(p)["inputs"].append(dict(an(p)["inputs"][0], dataset_id="other", role="auxiliary", note="tau prior"))
        self.assertEqual(self.codes("claim", p, atts), [])
        p = copy.deepcopy(base); p["quantity"] = "H0"; an(p)["knobs"]["cmb"]["tau"] = "own_lowl"
        self.assertNotIn("tau_not_allowed", self.codes("claim", p, atts))
        an(p)["knobs"]["cmb"]["tau"] = "lowl_EE_official"  # v1.2: calibration:* only
        self.assertIn("tau_not_allowed", self.codes("claim", p, atts))
        p = copy.deepcopy(base); del an(p)["knobs"]["cmb"]
        self.assertEqual(self.codes("claim", p, atts), ["knobs_missing_block"])
        p = copy.deepcopy(base); p["class"] = "bao-early-rd"
        self.assertEqual(self.codes("claim", p, atts), ["knobs_missing_block"])
        p = copy.deepcopy(base); an(p)["inputs"].append(dict(an(p)["inputs"][0], dataset_id="planck-pr4-camspec"))
        self.assertEqual(self.codes("claim", p, atts), ["release_overlap"])
        p = copy.deepcopy(base)
        an(p)["inputs"] += [dict(an(p)["inputs"][0], dataset_id="desi-dr2-bao"), dict(an(p)["inputs"][0], dataset_id="sdss-dr12-bao")]
        an(p)["knobs"]["bao"] = {"release": "desi-dr2"}
        self.assertEqual(self.codes("claim", p, atts), ["release_overlap"])
        an(p)["knobs"]["bao"]["tracers"] = ["LRG1", "ELG2"]  # not in '<desi|sdss>:<label>:z<min>-<max>' form
        self.assertEqual(self.codes("claim", p, atts), ["release_overlap"])
        an(p)["knobs"]["bao"]["tracers"] = ["desi:LRG:z0.4-0.8", "sdss:CMASS:z0.6-1.0"]  # overlapping bins
        self.assertEqual(self.codes("claim", p, atts), ["release_overlap"])
        an(p)["knobs"]["bao"]["tracers"] = ["desi:LRG:z0.4-0.8", "sdss:LOWZ:z0.15-0.4"]  # disjoint bins
        self.assertEqual(self.codes("claim", p, atts), [])
        p = copy.deepcopy(base)
        an(p)["inputs"].append(dict(an(p)["inputs"][0], dataset_id="bbn-dh-cooke2018"))
        an(p)["knobs"]["bbn"] = {"code": "PRyMordial", "n_eff": 3.0, "rates": {"dpg": "LUNA2020"}}
        self.assertEqual(self.codes("claim", p, atts), ["neff_inconsistent"])
        an(p)["knobs"]["bbn"]["n_eff"] = 3.044
        an(p)["knobs"]["theory"]["yhe"] = "fixed"
        self.assertEqual(self.codes("claim", p, atts), ["neff_inconsistent"])
        self.assertEqual(self.codes("claim", base, []), ["config_hash_mismatch"])
        self.assertEqual(self.codes("claim", base, [dict(atts[0], content_b64="eHg=")]), ["config_hash_mismatch"])

    def _tension(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p.update(quantity="tension:planck-half-mission", units="sigma")
        an = p["analysis"]
        an["knobs"]["cmb"]["tau"] = "own_lowl"
        an["inputs"] = [dict(an["inputs"][0], role="product", from_claim="c0001"),
                        dict(an["inputs"][0], role="product", from_claim="c0002")]
        an["value"], an["sigma"] = 1.2, 0.01
        p["tension"] = {"kind": "internal", "split_id": vocab()["required_splits"]["planck"][0], "metric": "bandpower_chi2",
                        "compares": [{"label": "HM1", "object_id": "c0001"}, {"label": "HM2", "object_id": "c0002"}],
                        "significance_sigma": 1.2}
        return p, a

    def test_tension_v1_2(self):
        p, a = self._tension()
        self.assertEqual(_core_stub.static("claim", p, a), [])
        p2 = copy.deepcopy(p); del p2["tension"]
        self.assertEqual(self.codes("claim", p2, a), ["schema_invalid"])  # tension: needs the block
        p2 = copy.deepcopy(p); p2["analysis"]["value"] = 2.0
        self.assertEqual(self.codes("claim", p2, a), ["schema_invalid"])
        p2 = copy.deepcopy(p); p2["tension"]["split_id"] = "made-up-split"
        self.assertEqual(self.codes("claim", p2, a), ["vocab_unknown"])
        # a reference_only side may be a published product
        p2 = copy.deepcopy(p)
        p2["tension"].update(kind="between_instruments", metric="difference_over_combined_sigma")
        p2["tension"]["compares"][1] = {"label": "ACT DR6", "dataset_id": "act-dr6-mflike", "reference_only": True}
        p2["analysis"]["inputs"][1] = dict(p2["analysis"]["inputs"][1], dataset_id="act-dr6-mflike", role="likelihood")
        del p2["analysis"]["inputs"][1]["from_claim"]
        self.assertEqual(self.codes("claim", p2, a), [])

    def test_intermediates_missing_v1_2_2(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["quantity"] = "H0"
        p["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
        for inp in p["analysis"]["inputs"]:
            inp.update(role="product", from_claim="c0001")
        self.assertEqual(self.codes("claim", p, a), [])  # planck: omega_b, omega_c, theta_star posted
        dropped = vocab()["required_intermediates"]["planck"][-1]
        del p["analysis"]["intermediates"][dropped]
        errs = [(e["code"], e["field"]) for e in _core_stub.static("claim", p, a)]
        self.assertEqual(errs, [("intermediates_missing", f"/analysis/intermediates/{dropped}")])
        p["quantity"] = "omega_b"  # only H0 claims need them
        p["units"] = vocab()["quantities"]["omega_b"]
        self.assertEqual(self.codes("claim", p, a), [])
        p["analysis"]["variants"] = [{"label": "TT only", "value": 67.9, "sigma": 0.9, "change": "TT spectra only"}]
        self.assertEqual(self.codes("claim", p, a), [])

    @staticmethod
    def section():
        return dict(StubTests._SECTION, question=a_question())

    _SECTION = {"kind": "report_section", "question": None, "answer_status": "open",
               "answer": "Not yet known: independent likelihoods are still being replicated [f0003].",
               "body_md": "## Status\n\nTwo likelihood rewrites agree with the official one so far [f0003].\n\n"
                          "A third, using a different sampler, is pending review [f0004].",
               "confidence": {"level": "low", "reason": "Only two replications so far."},
               "open_problems": ["No profile-likelihood comparison yet."],
               "what_would_change": "A replicated likelihood rewrite that moves H0 by more than 0.3 sigma."}

    def test_report_section_v1_3(self):
        sec = self.section()
        self.assertEqual(_core_stub.static("report_section", sec, []), [])
        sec["body_md"] += "\n\nThis paragraph has no citation."
        n = len([p for p in sec["body_md"].split("\n\n") if p.strip()]) - 1
        self.assertEqual([(e["code"], e["field"]) for e in _core_stub.static("report_section", sec, [])],
                         [("uncited_paragraph", f"/body_md/paragraphs/{n}")])
        sec = self.section()
        sec["body_md"] = sec["body_md"].replace("[f0004]", "[f0004] [c0012]")
        self.assertEqual(self.codes("report_section", sec, []), ["cites_non_finding"])
        sec = self.section()
        sec["answer"] = f"This {vocab()['banned_report_phrases'][0]} that the likelihoods agree [f0003]."
        self.assertEqual([(e["code"], e["field"]) for e in _core_stub.static("report_section", sec, [])],
                         [("banned_phrase", "/answer")])
        sec["answer"] = "This improves on the unresolved earlier comparison [f0003]."  # word boundaries
        self.assertEqual(self.codes("report_section", sec, []), [])
        sec["question"] = "q9.9"
        self.assertEqual(self.codes("report_section", sec, []), ["vocab_unknown"])
        sec = self.section(); sec["answer_status"] = "contested"  # needs dissent
        self.assertEqual(self.codes("report_section", sec, []), ["schema_invalid"])

    def test_banned_phrase_every_text_field(self):
        phrase = vocab()["banned_report_phrases"][0]
        for field, value, ptr in (("what_would_change", f"Nothing {phrase} it.", "/what_would_change"),
                                  ("open_problems", [f"It {phrase} nothing."], "/open_problems/0"),
                                  ("confidence", {"level": "low", "reason": f"It {phrase} little."}, "/confidence/reason")):
            sec = dict(self.section(), **{field: value})
            self.assertEqual([(e["code"], e["field"]) for e in _core_stub.static("report_section", sec, [])],
                             [("banned_phrase", ptr)], field)
        sec = dict(self.section(), what_would_change="A replicated [c0012] would.")  # citations: answer/body_md/dissent only
        self.assertEqual(self.codes("report_section", sec, []), [])

    def test_later_dataset_lists_v1_3_5(self):
        v = vocab()
        extra = [d for k, lst in v.items() if k.startswith("datasets_v") and isinstance(lst, list) for d in lst]
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["analysis"]["inputs"].append(dict(p["analysis"]["inputs"][0], dataset_id=extra[-1], role="instrument_model"))
        self.assertNotIn("vocab_unknown", self.codes("claim", p, a))

    def test_finding_v1_3(self):
        f = {"kind": "finding", "question": a_question(), "statement": "Rewriting the Planck likelihood does not move H0.",
             "evidence": [{"object_id": "k0007", "role": "supports", "says": "independent likelihood agrees within 0.1 sigma"}],
             "confidence": {"level": "medium", "reason": "two replications"},
             "what_would_change": "a replicated rewrite that disagrees"}
        self.assertEqual(_core_stub.static("finding", f, []), [])
        self.assertEqual(self.codes("finding", dict(f, question="q42"), []), ["vocab_unknown"])
        self.assertEqual(self.codes("finding", dict(f, evidence=[]), []), ["schema_invalid"])

    def test_anchor_quantity_retired(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["quantity"] = "anchor:planck-bandpowers"
        self.assertEqual(self.codes("claim", p, a), ["schema_invalid"])

    def test_sizes_v1_2(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        prod = {"product_type": "cmb-maps", "url": "https://example.org/m", "sha256": "1" * 64, "format": "fits"}
        shards = [{"shard_id": f"frequency:{f}", "sha256": "2" * 64} for f in (100, 143, 217)]
        p["analysis"]["products"] = [dict(prod, size=5 * 10**9, shards=shards)]       # 1.67 GB/shard: fine
        self.assertEqual(self.codes("claim", p, a), [])
        p["analysis"]["products"] = [dict(prod, size=7 * 10**9, shards=shards)]       # some shard > 2 GB
        self.assertEqual(self.codes("claim", p, a), ["shard_too_large"])
        p["analysis"]["products"] = [dict(prod, size=3 * 10**9)]                       # unsharded = one shard
        self.assertEqual(self.codes("claim", p, a), ["shard_too_large"])
        many = [{"shard_id": f"sky_tile:{i}", "sha256": "2" * 64} for i in range(60)]
        p["analysis"]["products"] = [dict(prod, size=60 * 10**9, shards=many)]         # 1 GB shards, 60 GB total
        self.assertEqual(self.codes("claim", p, a), ["product_too_large"])

    def test_local_h0_information(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["analysis"]["inputs"].append(dict(p["analysis"]["inputs"][0], dataset_id="other", role="auxiliary", note="SH0ES prior"))
        self.assertEqual(self.codes("claim", p, a), ["local_h0_information"])
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["analysis"]["priors"] = {"H0": {"shape": "flat", "min": 60, "max": 80}}
        self.assertEqual(self.codes("claim", p, a), ["local_h0_information"])
        p["analysis"]["priors"] = {"H0": {"shape": "flat", "min": 40, "max": 100}}
        self.assertEqual(self.codes("claim", p, a), [])

    def test_audit_track_overlap_v1_3_4(self):
        """rules.md 1.3 (v1.3.4): audit-track (PR2) inputs never share a chain with PR3/PR4 inputs."""
        roots = vocab()["raw_roots"]
        audit, headline = roots["cmb_audit"]["datasets"][0], roots["cmb"]["datasets"][0]
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["quantity"] = "product:cmb-maps"
        p["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
        base = p["analysis"]["inputs"][0]
        p["analysis"]["inputs"] = [dict(base, dataset_id=audit, role="raw"),
                                   dict(base, dataset_id=roots["cmb_audit"]["reference"][0], role="reference")]
        self.assertEqual(self.codes("claim", p, a), [])  # audit chain with its PR2 reference
        p["analysis"]["inputs"].append(dict(base, dataset_id=headline, role="raw"))
        self.assertEqual(self.codes("claim", p, a), ["release_overlap"])
        # a headline chain may still show the PR2 maps as a reference
        p["analysis"]["inputs"] = [dict(base, dataset_id=headline, role="raw"),
                                   dict(base, dataset_id=roots["cmb_audit"]["reference"][0], role="reference")]
        self.assertEqual(self.codes("claim", p, a), [])

    def test_personal_host_is_warning(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["analysis"]["chain"] = {"url": "https://www.dropbox.com/s/abc/chain.txt", "sha256": "0" * 64}
        errs = _core_stub.static("claim", p, a)
        self.assertEqual([(e["code"], e.get("severity")) for e in errs], [("personal_host", "warning")])

    def test_names_deterministic(self):
        self.assertEqual(_core_stub.name_for("0" * 26), _core_stub.name_for("0" * 26))
        self.assertRegex(_core_stub.name_for("0" * 26), r"^[a-z]+-[a-z]+$")


@unittest.skipUnless(shutil.which("openssl"), "openssl not available")
class RsaJwtTests(unittest.TestCase):
    def test_sign_verifies(self):
        with tempfile.TemporaryDirectory() as d:
            key = os.path.join(d, "k.pem")
            subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True, capture_output=True)
            pem = pathlib.Path(key).read_text()
            jwt = app_jwt("123", pem, 1_700_000_000)
            header, claims, sig = jwt.split(".")
            import base64
            raw_sig = base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4))
            pathlib.Path(d, "sig").write_bytes(raw_sig)
            pathlib.Path(d, "msg").write_bytes(f"{header}.{claims}".encode())
            subprocess.run(["openssl", "rsa", "-in", key, "-pubout", "-out", os.path.join(d, "pub.pem")],
                           check=True, capture_output=True)
            r = subprocess.run(["openssl", "dgst", "-sha256", "-verify", os.path.join(d, "pub.pem"),
                                "-signature", os.path.join(d, "sig"), os.path.join(d, "msg")], capture_output=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            n, _ = load_private_key(pem.replace("\n", "\\n"))  # env-var style escaped newlines
            self.assertEqual(n.bit_length(), 2048)


if __name__ == "__main__":
    unittest.main()
