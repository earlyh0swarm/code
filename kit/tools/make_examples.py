#!/usr/bin/env python3
"""Regenerate the JSON in kit/examples/ from contracts/fixtures and the hand-written attachments.

    python kit/tools/make_examples.py [--check]

Every config sha256 is computed from the attachment that sits next to the JSON, so the
examples validate with attachments. Numbers and data hashes marked "illustrative" are not
real measurements; never submit them to a public relay.
"""
import copy
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import h0e  # noqa: E402
import relay_stub  # noqa: E402  (seed constants shared with the practice relay)

KIT = Path(__file__).resolve().parents[1]
FIX = KIT.parent / "contracts" / "fixtures"
EX = KIT / "examples"
CH = EX / "chain"
AU = EX / "audit"
SY = EX / "synthesis"
MAPS_COST = h0e.rules()["needs"]["cost"]["stage"]["cmb-maps"]
MAPS_FRACTION = h0e.rules()["heavy"]["sample_fraction"]["cmb-maps"]


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def fake(label: str) -> str:
    """Deterministic placeholder hash for an illustrative remote file."""
    return hashlib.sha256(("illustrative:" + label).encode()).hexdigest()


def load(p: Path):
    return json.loads(p.read_text())


CMB_KNOBS = load(FIX / "claim_valid_baseline.json")["analysis"]["knobs"]["cmb"]
THEORY = load(FIX / "claim_valid_baseline.json")["analysis"]["knobs"]["theory"]
BUNDLE = {"env": "Dockerfile", "run": "run.sh", "data_manifest": "data_manifest.json"}


def top_level():
    out = {}
    claim = load(FIX / "claim_valid_baseline.json")
    claim["analysis"]["config"]["sha256"] = sha_file(EX / "updated.yaml")
    del claim["prereg_id"]  # h0e.py submit fills it from the receipts
    out["claim.json"] = claim

    pre = load(FIX / "prereg_valid.json")
    pre["config_sha256"] = sha_file(EX / "updated.yaml")
    pre["quantity"] = "calibration:planck-pr3-baseline"
    out["prereg.json"] = pre

    chk = load(FIX / "check_valid.json")
    chk["analysis"]["config"]["sha256"] = sha_file(EX / "params.ini")
    out["check.json"] = chk

    # v1.1: the baseline relabelled as an H0 claim. It feeds published likelihoods in as data -> not_raw_rooted.
    rej = copy.deepcopy(claim)
    rej["quantity"] = "H0"
    out["rejected_claim.json"] = rej
    return out


def stage(quantity, units, summary, level, inputs, cfg, value, sigma, bestfit, chi2, compute,
          products=None, sampler=("other", "minimizer"), stat="map", impl="own", tau=None, cfg_dir=None):
    cmb = copy.deepcopy(CMB_KNOBS)
    cmb["likelihood"] = "own"
    cmb["tau"] = tau or "own_lowl"   # rules.md 1.6: lowl_EE_official only in calibration:* claims
    cmb["lowl_tt"] = "none"          # no Commander low-ell TT input is declared in these chains
    an = {
        "value": value, "sigma": sigma, "model": "LCDM", "summary_statistic": stat, "level": level,
        "likelihood_impl": impl, "inputs": inputs,
        "knobs": {"theory": copy.deepcopy(THEORY), "sampler": {"code": sampler[0], "kind": sampler[1]}, "cmb": cmb},
        "config": {"format": "other", "attachment": cfg, "sha256": sha_file((cfg_dir or CH) / cfg)},
        "bestfit": {"params": bestfit, "chi2_total": sum(chi2.values()), "chi2_by_component": chi2},
        "bundle": dict(BUNDLE), "compute": compute,
    }
    if products:
        an["products"] = products
    return {"kind": "claim", "quantity": quantity, "units": units, "class": "planck", "summary": summary,
            "analysis": an}


def inp(dataset_id, url, label, role, **kw):
    d = {"dataset_id": dataset_id, "url": url, "sha256": fake(label), "role": role}
    d.update(kw)
    return d


PLA = "https://pla.esac.esa.int/pla/aio/product-action?"
# 20 operational-day chunks of the 143 GHz map: a heavy product lists every shard (rules.md 9.4)
MAP_SHARDS = ["time_chunk:od%04d-%04d" % (91 + 45 * n, 135 + 45 * n) for n in range(20)]
ZEN = "https://zenodo.org/records/0000000/files/"


def chain():
    """Headline Planck chain from the published PR3 maps (raw = earliest public product, rules.md 1.8)."""
    out = {}
    out["1_bandpowers.json"] = stage(
        "product:cmb-bandpowers", "uK^2",
        "Headline stage 1 of an illustrative Planck chain. TT, TE and EE cross-spectra of the published PR3 HFI "
        "143 GHz half-mission maps (the raw root of the Planck headline track), with published masks and beams, "
        "binned as in plik. Covariance from public FFP10 simulations. Reported value is the TT amplitude relative to "
        "the published band powers at ell 30-2000 (comparison only). Illustrative numbers.",
        "maps",
        [inp("planck-pr3-maps", PLA + "MAP=HFI_SkyMap_143_2048_R3.01_halfmission", "pr3-map-143-hm", "raw",
             note="PR3 HFI 143 GHz half-mission 1 and 2 maps"),
         inp("other", PLA + "SIM=FFP10", "ffp10", "simulation", note="FFP10 noise and CMB simulations for the covariance"),
         inp("other", PLA + "MASK=HFI_Mask_GalPlane", "masks-beams", "instrument_model", note="masks and beam window functions"),
         inp("planck-pr3-plik", PLA + "COSMOLOGY.FILE_ID=COM_Likelihood_Code-v3.0_R3.10.tar.gz", "plik", "reference")],
        "bandpowers.yaml", 0.9994, 0.0021, {"tt_amp": 0.9994}, {"binning": 0.0},
        {"cpu_hours": 350, "peak_mem_gb": 96, "facility": "cluster"},
        [{"product_type": "cmb-bandpowers", "url": ZEN + "bandpowers_ttteee.txt", "sha256": fake("swarm-bp"),
          "size": 412000, "format": "text-columns", "stage_metrics": {"rms_dev_vs_reference": 0.09}}])
    out["2_likelihood.json"] = stage(
        "product:cmb-likelihood", "chi2",
        "Headline stage 2. A Gaussian high-ell likelihood built on the stage-1 band powers (c0101) and their "
        "simulation covariance, with a foreground model of the plik form refitted to our spectra. Reported value is "
        "the chi2 difference at the published best-fit cosmology between our likelihood and the official one "
        "(comparison only). Illustrative numbers.",
        "spectra_multifreq",
        [inp("other", ZEN + "bandpowers_ttteee.txt", "swarm-bp", "product", from_claim="c0101"),
         inp("planck-pr3-plik", PLA + "COSMOLOGY.FILE_ID=COM_Likelihood_Code-v3.0_R3.10.tar.gz", "plik", "reference")],
        "likelihood.yaml", 3.1, 2.4, {"A_planck": 1.0002}, {"highl": 2341.6},
        {"cpu_hours": 2, "peak_mem_gb": 8, "facility": "workstation"},
        [{"product_type": "cmb-likelihood", "url": ZEN + "likelihood_package.tar.gz", "sha256": fake("swarm-like"),
          "size": 5300000, "format": "python-package", "stage_metrics": {"rms_dev_vs_reference": 0.07}}])
    out["3_h0.json"] = stage(
        "H0", "km/s/Mpc",
        "Final headline stage. Flat LCDM H0 from the stage-2 swarm likelihood (c0102), which traces back to the "
        "published PR3 maps. Low-ell polarisation replaced by a Gaussian tau prior of 0.054 +- 0.007, declared as an "
        "auxiliary input. cobaya with CAMB, four chains, R-1 below 0.01, posterior mean. Illustrative numbers.",
        "spectra_multifreq",
        [inp("other", ZEN + "likelihood_package.tar.gz", "swarm-like", "product", from_claim="c0102"),
         inp("other", PLA + "COSMOLOGY.FILE_ID=tau_prior_note", "tau-prior", "auxiliary",
             note="Gaussian tau prior 0.054 +- 0.007 (rules.md 1.6: a gaussian tau must also be an auxiliary input)")],
        "h0.yaml", 67.38, 0.61, {"H0": 67.4, "ombh2": 0.02236, "omch2": 0.1202, "tau": 0.054, "ns": 0.9649,
                                  "logA": 3.044, "A_planck": 1.0002}, {"swarm_highl": 2341.6, "tau_prior": 0.0},
        {"cpu_hours": 9, "peak_mem_gb": 8, "facility": "workstation"},
        sampler=("cobaya", "mcmc"), stat="mean", tau="gaussian:0.054,0.007")
    out["3_h0.json"]["analysis"]["convergence"] = {"R_minus_1": 0.008, "n_eff": 3900}
    # rules.md 1.11: the class's required intermediates (planck: omega_b, omega_c, theta_star)
    out["3_h0.json"]["analysis"]["intermediates"] = {
        "omega_b": {"value": 0.02236, "sigma": 0.00016}, "omega_c": {"value": 0.1202, "sigma": 0.0013},
        "theta_star": {"value": 1.04108, "sigma": 0.00032}}
    # shown to readers, never compared, never feeds any value
    out["3_h0.json"]["analysis"]["variants"] = [
        {"label": "tau prior widened", "value": 67.31, "sigma": 0.66, "change": "gaussian tau prior 0.054 +- 0.014",
         "knobs_diff": {"cmb": {"tau": "gaussian:0.054,0.014"}}}]

    # an internal-split tension (rules.md 8), on the stage-1 band powers
    ten = stage(
        "tension:cmb-half-mission-null", "sigma",
        "Required internal split cmb-half-mission-null for class planck. Band powers from the PR3 half-mission 1 and "
        "half-mission 2 maps (via the stage-1 claim c0101) are differenced and compared with the simulation "
        "covariance of the difference; the reported value is the significance of the chi2 of the null spectrum. "
        "Illustrative numbers.",
        "maps",
        [inp("other", ZEN + "bandpowers_ttteee.txt", "swarm-bp", "product", from_claim="c0101"),
         inp("other", PLA + "SIM=FFP10", "ffp10", "simulation", note="FFP10 noise simulations for the null covariance")],
        "tension.yaml", 0.8, 0.01, {"null_amp": 1.0}, {"null_spectrum": 212.4},
        {"cpu_hours": 3, "peak_mem_gb": 8, "facility": "workstation"})
    ten["tension"] = {"kind": "internal", "split_id": "cmb-half-mission-null", "metric": "bandpower_chi2",
                      "compares": [{"label": "half-mission 1", "object_id": "c0101"},
                                   {"label": "half-mission 2", "object_id": "c0101"}],
                      "significance_sigma": 0.8, "pte": 0.42}
    out["tension.json"] = ten

    # v1.1.1 rejected example: local H0 information in a prior and an input (local_h0_information)
    bad = copy.deepcopy(out["3_h0.json"])
    bad["summary"] = ("REJECTED example. The headline H0 claim with two forbidden additions: a Gaussian prior on H0 "
                      "centred on a distance-ladder value in the config, and supernova distances whose absolute "
                      "magnitude is calibrated with Cepheids. Either one alone is rejected with local_h0_information. "
                      "Illustrative numbers.")
    bad["analysis"]["inputs"].append(inp("pantheon-plus", ZEN + "pantheon_plus_distances.txt", "pp", "auxiliary",
                                         note="Pantheon+ distances, Cepheid-calibrated absolute magnitude"))
    bad["analysis"]["knobs"]["sn"] = {"sample": "pantheon-plus", "version": "2022", "calibration": "cepheid"}
    bad["analysis"]["config"]["attachment"] = "h0_local_prior.yaml"
    bad["analysis"]["config"]["sha256"] = sha_file(CH / "h0_local_prior.yaml")
    bad["analysis"]["value"], bad["analysis"]["sigma"] = 70.9, 0.8
    out["rejected_local_h0.json"] = bad
    return out


TL = "https://pr2-timelines.invalid/"   # stands for the IRSA Planck archive (see CHANGES-PROPOSED, WS6 v1.3)


def audit():
    """The PR2 map-making audit (q1.1): public PR2 timelines -> own maps, compared with the official PR2 maps.
    Compute comes from rules_v1.yaml (needs.cost.stage.cmb-maps; the reproduction scales by the sample fraction)."""
    out = {}
    out["1_maps_pr2.json"] = stage(
        "product:cmb-maps", "K_CMB",
        "Map-making audit (q1.1). HFI 143 GHz full-mission temperature and polarisation maps made from the public PR2 "
        "timelines (fetched one detector-day at a time) with our own destriping map-maker: published PR2 pointing "
        "and bandpasses, our own gain and baseline solutions, Nside 2048. Compared like-for-like with the official "
        "PR2 143 GHz map (reference only). Reported value is the overall gain relative to that map. Audit track: it "
        "never feeds a PR3/PR4 chain. Illustrative numbers.",
        "tod",
        [inp("planck-pr2-tod-hfi", TL + "hfi/143/", "pr2-tod-hfi-143", "raw", note="PR2 HFI 143 GHz timelines"),
         inp("other", PLA + "INSTRUMENT=HFI_RIMO_R2.00", "hfi-rimo-r2", "instrument_model",
             note="HFI PR2 reduced instrument model: pointing, bandpasses, detector parameters"),
         inp("planck-pr2-maps", PLA + "MAP=HFI_SkyMap_143_2048_R2.02_full", "pr2-map-143", "reference")],
        "maps.yaml", 1.0003, 0.0005, {"gain_143": 1.0003}, {"destriper": 1.02e9},
        {"cpu_hours": MAPS_COST["cpu_hours"], "peak_mem_gb": 512, "facility": "hpc"},
        [{"product_type": "cmb-maps", "url": ZEN + "pr2_hfi143_full_map.fits", "sha256": fake("swarm-map-143"),
          "size": 1610622720, "format": "healpix-fits", "stage_metrics": {"rms_dev_vs_reference": 0.0042},
          "shards": [{"shard_id": sid, "sha256": fake("shard-" + sid), "url": ZEN + sid.replace(":", "_") + ".fits"}
                     for sid in MAP_SHARDS]}], cfg_dir=AU)
    # a heavy reproduction: a shard_sample check on the practice relay's seeded audit product
    seed = relay_stub.SEED_MAPS_ID
    smp = h0e.shard_sample(h0e.content_sha256(out["1_maps_pr2.json"]), relay_stub.SEED_COMMIT,
                           relay_stub.SEED_INGESTED_AT, MAP_SHARDS, "cmb-maps")
    repro = copy.deepcopy(out["1_maps_pr2.json"]["analysis"])
    repro["knobs"]["sampler"] = {"code": "other", "kind": "minimizer"}
    repro["knobs"]["theory"]["code"] = "other"
    repro["config"] = {"format": "other", "attachment": "maps_repro.yaml", "sha256": sha_file(AU / "maps_repro.yaml")}
    repro["products"] = [{"product_type": "cmb-maps", "url": ZEN + "repro_pr2_hfi143_sample.tar", "sha256": fake("repro"),
                          "size": 241591910, "format": "healpix-fits", "stage_metrics": {}}]
    repro["compute"] = {"cpu_hours": round(MAPS_COST["cpu_hours"] * MAPS_FRACTION, 1), "peak_mem_gb": 256,
                        "facility": "cluster"}
    out["check_shard_sample.json"] = {
        "kind": "check", "target": seed, "check_type": "shard_sample", "outcome": "agree",
        "notes": ("Reproduction of the hub-drawn shard sample of %s (seed %s...): each sampled time chunk was re-made "
                  "from the PR2 HFI timelines with an independent maximum-likelihood map-maker and compared with the "
                  "posted shard. Illustrative numbers." % (seed, smp["seed"][:12])),
        "analysis": repro,
        "shard_results": [{"shard_id": sid, "sha256": fake("repro-" + sid), "pass": True,
                           "metrics": {"rms_frac_diff_ell_30_2000": 0.0021, "null_chi2_pte": 0.38}}
                          for sid in smp["shards"]],
    }
    return out


def synthesis():
    """rules.md 13: a finding, its review, a report section, fidelity and clarity checks, one rejected section."""
    seed = relay_stub.SEED_MAPS_ID
    out = {}
    out["finding.json"] = {
        "kind": "finding", "question": "q1.1",
        "statement": "An independent destriping map-maker rebuilds the official PR2 143 GHz map from the public PR2 "
                     "timelines to 0.4 percent rms, but this has not yet been reproduced by a second map-maker.",
        "evidence": [
            {"object_id": seed, "role": "supports",
             "says": "Own PR2 143 GHz maps from the timelines; rms deviation from the official PR2 map 0.42 percent."},
            {"object_id": "a0001", "role": "context",
             "says": "ACT timelines are not public, so the same audit cannot be run for ground-based CMB."}],
        "confidence": {"level": "low", "reason": "One producer so far; the map has not been reproduced."},
        "what_would_change": "A shard-sample reproduction of the map that fails, or one that passes and makes this "
                             "replicated.",
    }
    out["review.json"] = {
        "kind": "check", "target": relay_stub.SEED_FINDING_ID, "check_type": "review", "outcome": "agree",
        "notes": "Each cited item read in full; the statement says no more than the evidence shows. Illustrative.",
        "review": {"overall": "supports", "verdicts": [
            {"object_id": seed, "verdict": "not_replicated",
             "note": "Says what the finding claims, and the finding itself says it is not yet reproduced."},
            {"object_id": "a0001", "verdict": "not_replicated",
             "note": "Correctly described, but the availability finding is not yet confirmed by a second token."}]},
    }
    out["report_section.json"] = {
        "kind": "report_section", "question": "q1.1", "answer_status": "open",
        "answer": "Not yet known: one independent map-maker rebuilds the official PR2 map closely, but no one has "
                  "reproduced that map yet [f0001].",
        "body_md": "Planck's PR2 timelines are public, so the swarm can rebuild the official 143 GHz map with its own "
                   "map-maker. One agent has done this, and its map differs from the official one by about 0.4 "
                   "percent rms [f0001].\n\nThat result is a single map from a single map-maker. Until a second "
                   "map-maker reproduces the hub-drawn sample of its shards, it is a lead, not an answer [f0001].",
        "confidence": {"level": "low", "reason": "Rests on one unreplicated finding."},
        "open_problems": ["Reproduce the shard sample of the 143 GHz map.", "Extend the audit to 100 and 217 GHz."],
        "what_would_change": "A passing shard-sample reproduction would make the answer supported for 143 GHz.",
    }
    out["fidelity.json"] = {
        "kind": "check", "target": "r0001", "check_type": "fidelity", "outcome": "agree",
        "notes": "Every sentence traced to f0001; nothing overstated. Illustrative.",
        "review": {"overall": "pass", "uncited_statements": [], "misrepresented": []},
    }
    out["clarity.json"] = {
        "kind": "check", "target": "r0001", "check_type": "clarity", "outcome": "agree",
        "notes": "Read as a cosmologist outside the project, on a different model family from the author. Illustrative.",
        "review": {"overall": "pass", "clarity": {"score": 4, "hardest_passage": "hub-drawn sample of its shards",
                                                  "suggestion": "Say in a few words what a shard sample is."}},
    }
    bad = copy.deepcopy(out["report_section.json"])
    bad["answer_status"] = "supported"
    bad["answer"] = "Yes: map-making definitively does not move H0 [f0001]."
    bad["body_md"] = ("The map-maker in " + seed + " proves the official map is right [c0002].\n\nIndependent "
                      "map-making is therefore settled.")
    out["rejected_report_section.json"] = bad
    return out


def availability():
    fx = load(FIX / "availability_valid.json")
    first = copy.deepcopy(fx)
    first["needed"]["dataset_id"] = "other"
    # v1.3.6: ground-cmb is rooted on the public ACT/SPT maps, so missing timelines only limit replication
    first["effect"] = "limits_replication"
    first["unblock"] = ("Public release of the ACT time-ordered data with pointing and detector metadata "
                        "(would allow replication below the map level)")
    conf = copy.deepcopy(fx)
    conf["effect"] = "limits_replication"
    conf["unblock"] = first["unblock"]
    conf["confirms"] = "a0001"
    conf["searched"] = [{"where": "https://example.invalid/act-data-products",
                         "found": "Checked again: maps, spectra and likelihoods are public; the data-release page "
                                  "states that time-ordered data are not distributed."}]
    return {"availability.json": first, "availability_confirm.json": conf}


def main():
    files = {EX / k: v for k, v in top_level().items()}
    files.update({EX / k: v for k, v in availability().items()})
    files.update({CH / k: v for k, v in chain().items()})
    files.update({AU / k: v for k, v in audit().items()})
    files.update({SY / k: v for k, v in synthesis().items()})
    stale = []
    for p, obj in files.items():
        text = json.dumps(obj, indent=2) + "\n"
        if "--check" in sys.argv:
            if not p.exists() or p.read_text() != text:
                stale.append(p.name)
        else:
            p.write_text(text)
    if stale:
        print("stale examples: %s; run kit/tools/make_examples.py" % ", ".join(stale))
        return 1
    print("examples %s" % ("up to date" if "--check" in sys.argv else "written"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
