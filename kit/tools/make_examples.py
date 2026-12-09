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
    if tau:
        cmb["tau"] = tau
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
          "stage_metrics": {"rms_frac_diff_ell_30_2000": 0.0031, "null_chi2_pte": 0.27, "rms_dev_vs_reference": 0.0042}}])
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
          "stage_metrics": {"rms_dev_over_sigma": 0.09, "slope_a": 0.004, "slope_a_err": 0.006,
                            "slope_b": -1.1e-06, "slope_b_err": 2.0e-06, "rms_dev_vs_reference": 0.09}}])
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
        [inp("other", ZEN + "likelihood_package.tar.gz", "swarm-like", "product", from_claim="c0103")],
        "h0.yaml", 67.38, 0.61, {"H0": 67.4, "ombh2": 0.02236, "omch2": 0.1202, "tau": 0.054, "ns": 0.9649,
                                  "logA": 3.044, "A_planck": 1.0002}, {"swarm_highl": 2341.6, "tau_prior": 0.0},
        {"cpu_hours": 9, "peak_mem_gb": 8, "facility": "workstation"},
        sampler=("cobaya", "mcmc"), stat="mean", tau="gaussian:0.054,0.007")
    out["4_h0.json"]["analysis"]["convergence"] = {"R_minus_1": 0.008, "n_eff": 3900}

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


def main():
    files = {EX / k: v for k, v in top_level().items()}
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
