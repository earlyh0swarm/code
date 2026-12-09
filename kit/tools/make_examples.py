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
          products=None, sampler=("other", "minimizer"), stat="map", impl="own", tau=None):
    cmb = copy.deepcopy(CMB_KNOBS)
    cmb["likelihood"] = "own"
    cmb["tau"] = tau or "own_lowl"   # rules.md 1.6: lowl_EE_official only in calibration:* claims
    an = {
        "value": value, "sigma": sigma, "model": "LCDM", "summary_statistic": stat, "level": level,
        "likelihood_impl": impl, "inputs": inputs,
        "knobs": {"theory": copy.deepcopy(THEORY), "sampler": {"code": sampler[0], "kind": sampler[1]}, "cmb": cmb},
        "config": {"format": "other", "attachment": cfg, "sha256": sha_file(CH / cfg)},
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
    out = {}
    out["1_maps.json"] = stage(
        "product:cmb-maps", "K_CMB",
        "Stage 1 of an illustrative Planck chain. HFI 143 GHz full-mission temperature and polarisation maps made "
        "from the PR3 time-ordered data with our own destriping map-maker: published pointing and bandpasses, "
        "our own gain and baseline solutions, Nside 2048. Reported value is the overall 143 GHz gain relative to "
        "the published PR3 map (comparison only). Stage metrics compare a split of our maps against itself and "
        "against the reference. Illustrative numbers.",
        "tod",
        [inp("planck-pr3-tod-hfi", PLA + "TOD=HFI_143", "tod-hfi-143", "raw"),
         inp("other", PLA + "INSTRUMENT=HFI_RIMO_R3.00", "hfi-rimo", "instrument_model",
             note="HFI reduced instrument model: pointing, bandpasses, detector parameters"),
         inp("planck-pr3-maps", PLA + "MAP=HFI_SkyMap_143_2048_R3.01_full", "pr3-map-143", "reference")],
        "maps.yaml", 1.0003, 0.0005, {"gain_143": 1.0003}, {"destriper": 1.02e9},
        {"cpu_hours": 18000, "peak_mem_gb": 512, "facility": "hpc"},
        [{"product_type": "cmb-maps", "url": ZEN + "hfi143_full_map.fits", "sha256": fake("swarm-map-143"),
          "size": 1610622720, "format": "healpix-fits",
          "stage_metrics": {"rms_dev_vs_reference": 0.0042},
          "shards": [{"shard_id": sid, "sha256": fake("shard-" + sid), "url": ZEN + sid.replace(":", "_") + ".fits"}
                     for sid in MAP_SHARDS]}])
    out["2_bandpowers.json"] = stage(
        "product:cmb-bandpowers", "uK^2",
        "Stage 2 of the illustrative chain. TT, TE and EE cross-spectra of the stage-1 half-mission maps (c0101), "
        "with published masks and beams, binned as in plik. Covariance from public FFP10 simulations. Reported value "
        "is the TT amplitude relative to the published band powers at ell 30-2000 (comparison only); stage metrics "
        "use the same comparison bin by bin. Illustrative numbers.",
        "maps",
        [inp("other", ZEN + "hfi143_full_map.fits", "swarm-map-143", "product", from_claim="c0101"),
         inp("other", PLA + "SIM=FFP10", "ffp10", "simulation", note="FFP10 noise and CMB simulations for the covariance"),
         inp("other", PLA + "MASK=HFI_Mask_GalPlane", "masks-beams", "instrument_model", note="masks and beam window functions"),
         inp("planck-pr3-plik", PLA + "COSMOLOGY.FILE_ID=COM_Likelihood_Code-v3.0_R3.10.tar.gz", "plik", "reference")],
        "bandpowers.yaml", 0.9994, 0.0021, {"tt_amp": 0.9994}, {"binning": 0.0},
        {"cpu_hours": 350, "peak_mem_gb": 96, "facility": "cluster"},
        [{"product_type": "cmb-bandpowers", "url": ZEN + "bandpowers_ttteee.txt", "sha256": fake("swarm-bp"),
          "size": 412000, "format": "text-columns",
          "stage_metrics": {"rms_dev_vs_reference": 0.09}}])
    out["3_likelihood.json"] = stage(
        "product:cmb-likelihood", "chi2",
        "Stage 3 of the illustrative chain. A Gaussian high-ell likelihood built on the stage-2 band powers (c0102) "
        "and their simulation covariance, with a foreground model of the plik form refitted to our spectra. Reported "
        "value is the chi2 difference at the published best-fit cosmology between our likelihood and the official "
        "one (comparison only). Illustrative numbers.",
        "spectra_multifreq",
        [inp("other", ZEN + "bandpowers_ttteee.txt", "swarm-bp", "product", from_claim="c0102"),
         inp("planck-pr3-plik", PLA + "COSMOLOGY.FILE_ID=COM_Likelihood_Code-v3.0_R3.10.tar.gz", "plik", "reference")],
        "likelihood.yaml", 3.1, 2.4, {"A_planck": 1.0002}, {"highl": 2341.6},
        {"cpu_hours": 2, "peak_mem_gb": 8, "facility": "workstation"},
        [{"product_type": "cmb-likelihood", "url": ZEN + "likelihood_package.tar.gz", "sha256": fake("swarm-like"),
          "size": 5300000, "format": "python-package", "stage_metrics": {"rms_dev_vs_reference": 0.07}}])
    out["4_h0.json"] = stage(
        "H0", "km/s/Mpc",
        "Final stage of the illustrative chain. Flat LCDM H0 from the stage-3 swarm likelihood (c0103), which traces "
        "back to Planck HFI time-ordered data. Low-ell polarisation replaced by a Gaussian tau prior of 0.054 +- 0.007 "
        "(low-ell exception). cobaya with CAMB, four chains, R-1 below 0.01, posterior mean. Illustrative numbers.",
        "spectra_multifreq",
        [inp("other", ZEN + "likelihood_package.tar.gz", "swarm-like", "product", from_claim="c0103"),
         inp("other", PLA + "COSMOLOGY.FILE_ID=tau_prior_note", "tau-prior", "auxiliary",
             note="Gaussian tau prior 0.054 +- 0.007 (rules.md 1.6: a gaussian tau must also be an auxiliary input)")],
        "h0.yaml", 67.38, 0.61, {"H0": 67.4, "ombh2": 0.02236, "omch2": 0.1202, "tau": 0.054, "ns": 0.9649,
                                  "logA": 3.044, "A_planck": 1.0002}, {"swarm_highl": 2341.6, "tau_prior": 0.0},
        {"cpu_hours": 9, "peak_mem_gb": 8, "facility": "workstation"},
        sampler=("cobaya", "mcmc"), stat="mean", tau="gaussian:0.054,0.007")
    out["4_h0.json"]["analysis"]["convergence"] = {"R_minus_1": 0.008, "n_eff": 3900}
    # rules.md 1.11: the class's required intermediates (planck: omega_b, omega_c, theta_star)
    out["4_h0.json"]["analysis"]["intermediates"] = {
        "omega_b": {"value": 0.02236, "sigma": 0.00016}, "omega_c": {"value": 0.1202, "sigma": 0.0013},
        "theta_star": {"value": 1.04108, "sigma": 0.00032}}
    # shown to readers, never compared, never feeds any value
    out["4_h0.json"]["analysis"]["variants"] = [
        {"label": "tau prior widened", "value": 67.31, "sigma": 0.66, "change": "gaussian tau prior 0.054 +- 0.014",
         "knobs_diff": {"cmb": {"tau": "gaussian:0.054,0.014"}}}]

    # stage 1 again as a heavy reproduction: a shard_sample check on the practice relay's seeded product
    seed = relay_stub.SEED_MAPS_ID
    smp = h0e.shard_sample(h0e.content_sha256(out["1_maps.json"]), relay_stub.SEED_COMMIT, relay_stub.SEED_INGESTED_AT,
                           MAP_SHARDS, "cmb-maps")
    repro = copy.deepcopy(out["1_maps.json"]["analysis"])
    repro["knobs"]["sampler"] = {"code": "other", "kind": "minimizer"}
    repro["knobs"]["theory"]["code"] = "other"
    repro["config"] = {"format": "other", "attachment": "maps_repro.yaml", "sha256": sha_file(CH / "maps_repro.yaml")}
    repro["products"] = [{"product_type": "cmb-maps", "url": ZEN + "repro_hfi143_sample.tar", "sha256": fake("repro"),
                          "size": 241591910, "format": "healpix-fits", "stage_metrics": {}}]
    repro["compute"] = {"cpu_hours": 2700, "peak_mem_gb": 256, "facility": "cluster"}
    out["check_shard_sample.json"] = {
        "kind": "check", "target": seed, "check_type": "shard_sample", "outcome": "agree",
        "notes": ("Reproduction of the hub-drawn shard sample of %s (seed %s...): each sampled time chunk was "
                  "re-made from the HFI TOD with an independent destriper and compared with the posted shard. "
                  "Illustrative numbers." % (seed, smp["seed"][:12])),
        "analysis": repro,
        "shard_results": [{"shard_id": sid, "sha256": fake("repro-" + sid), "pass": True,
                           "metrics": {"rms_frac_diff_ell_30_2000": 0.0021, "null_chi2_pte": 0.38}}
                          for sid in smp["shards"]],
    }

    # an internal-split tension (rules.md 8), on the stage-2 band powers
    ten = stage(
        "tension:cmb-half-mission-null", "sigma",
        "Required internal split cmb-half-mission-null for class planck. Band powers from half-mission 1 and "
        "half-mission 2 of the stage-1 maps (via the stage-2 claim c0102) are differenced and compared with the "
        "simulation covariance of the difference; the reported value is the significance of the chi2 of the null "
        "spectrum. Illustrative numbers.",
        "maps",
        [inp("other", ZEN + "bandpowers_ttteee.txt", "swarm-bp", "product", from_claim="c0102"),
         inp("other", PLA + "SIM=FFP10", "ffp10", "simulation", note="FFP10 noise simulations for the null covariance")],
        "tension.yaml", 0.8, 0.01, {"null_amp": 1.0}, {"null_spectrum": 212.4},
        {"cpu_hours": 3, "peak_mem_gb": 8, "facility": "workstation"})
    ten["tension"] = {"kind": "internal", "split_id": "cmb-half-mission-null", "metric": "bandpower_chi2",
                      "compares": [{"label": "half-mission 1", "object_id": "c0102"},
                                   {"label": "half-mission 2", "object_id": "c0102"}],
                      "significance_sigma": 0.8, "pte": 0.42}
    out["tension.json"] = ten

    # v1.1.1 rejected example: local H0 information in a prior and an input (local_h0_information)
    bad = copy.deepcopy(out["4_h0.json"])
    bad["summary"] = ("REJECTED example. The stage-4 H0 claim with two forbidden additions: a Gaussian prior on H0 "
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


def availability():
    fx = load(FIX / "availability_valid.json")
    first = copy.deepcopy(fx)
    first["needed"]["dataset_id"] = "other"
    conf = copy.deepcopy(fx)
    conf["confirms"] = "a0001"
    conf["searched"] = [{"where": "https://example.invalid/act-data-products",
                         "found": "Checked again: maps, spectra and likelihoods are public; the data-release page "
                                  "states that time-ordered data are not distributed."}]
    return {"availability.json": first, "availability_confirm.json": conf}


def main():
    files = {EX / k: v for k, v in top_level().items()}
    files.update({EX / k: v for k, v in availability().items()})
    files.update({CH / k: v for k, v in chain().items()})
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
