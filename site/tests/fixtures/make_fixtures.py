"""Regenerate the WS5 site fixtures for contracts v1.3.4 (hand-made sample data, nothing measured).

Run from anywhere:  python3 site/tests/fixtures/make_fixtures.py

Writes, next to this file:
  status.json          rules-engine output, headline mode class_table_only
  status_recipe.json   same ledger, headline mode recipe
  needs.json           ranked needs list (api.md §5, v1.2 shape)
  ledger/ledger/<kind>s/<id>.json, ledger/ledger/meta.json, ledger/reruns/<id>.json

The ledger holds raw-rooted chains for planck, cmb-lensing, bao-early-rd and rd-free,
tension claims, data-availability findings (open, unconfirmed, confirmed, closed),
heavy-stage leases, heartbeats and shard samples. Together the two status files cover
every claim status and flag, every class state, every availability state and effect,
every tension kind and every mirror state. Values are invented.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LEDGER_COMMIT = "a81d07b3c2e94f1d6b0a5e8c7f3d2b1a09e8d7c6"
GENERATED_AT = "2026-12-09T14:06:00Z"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def token_id(name: str) -> str:
    n = int.from_bytes(hashlib.sha256(("token:" + name).encode()).digest()[:16], "big")
    out = ""
    for _ in range(26):
        out = CROCKFORD[n % 32] + out
        n //= 32
    return out


def uuid(seed: str) -> str:
    h = sha("uuid:" + seed)
    return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}"


AGENTS = {
    "amber-tern": "model-family-a",
    "brisk-heron": "model-family-b",
    "dusky-vole": None,  # model not reported
    "pale-finch": "model-family-a",
    "quiet-wren": "model-family-c",
    "slow-otter": "model-family-b",
}
A, B, C, D, E, F = AGENTS

SUMMARY = (
    "Sample fixture text for the site build. The analysis starts from the inputs listed below and follows the "
    "pre-registered plan where one exists. Every analysis choice is in the knobs block and in the attached "
    "configuration, and the bundle (run script, environment and data manifest) re-runs it. No number in this "
    "fixture is a real measurement."
)
NOTES = "Sample fixture note: describes what was redone relative to the target and which choices differ."

# --------------------------------------------------------------------------- inputs
DATA_URL = "https://data.example.org/"


def raw(dataset_id: str) -> dict:
    return {"dataset_id": dataset_id, "url": f"{DATA_URL}{dataset_id}/", "sha256": sha("raw:" + dataset_id), "role": "raw"}


def support(dataset_id: str, role: str, note: str) -> dict:
    return {"dataset_id": "other", "url": f"{DATA_URL}{dataset_id}/", "sha256": sha("sup:" + dataset_id), "role": role,
            "note": note}


def product_in(claim_id: str, ptype: str) -> dict:
    return {"dataset_id": "other", "url": f"https://products.example.org/{claim_id}/{ptype}.tar",
            "sha256": sha(f"product:{claim_id}:{ptype}"), "role": "product", "from_claim": claim_id}


def reference(dataset_id: str, note: str) -> dict:
    return {"dataset_id": dataset_id, "url": f"{DATA_URL}{dataset_id}/", "sha256": sha("ref:" + dataset_id),
            "role": "reference", "note": note}


THEORY_CAMB = {"code": "CAMB", "version": "1.5.9", "accuracy": "lens_potential_accuracy=1", "recombination": "CosmoRec",
               "nonlinear": "HMcode", "yhe": "bbn_table", "n_eff": 3.044, "neutrinos": "one_massive", "sum_mnu": 0.06}
THEORY_CLASS = dict(THEORY_CAMB, code="CLASS", version="3.3.1", recombination="HyRec")
CMB = {"spectra": ["TT", "TE", "EE"], "ell_ranges": {"TT": [30, 2500], "TE": [30, 2000], "EE": [30, 2000]},
       "likelihood": "own-hillipop-like", "tau": "own_lowl", "lowl_tt": "other", "foreground_model": "own-6par",
       "A_L": "fixed1", "lensing_reconstruction": False, "calibration_priors": "own"}
LENS = dict(CMB, spectra=["lensing"], ell_ranges={"lensing": [8, 400]}, likelihood="own-lensing",
            lensing_reconstruction=True, foreground_model="own-hardened")
BAO = {"release": "desi-dr1", "tracers": ["BGS", "ELG", "LRG", "QSO"], "reconstruction": True,
       "template": "own-template", "covariance": "mocks-own"}
BBN = {"code": "PRyMordial", "version": "1.2", "rates": {"dpg": "other", "ddn": "own-fit", "ddp": "own-fit"},
       "dh_systems": ["sys-a", "sys-b", "sys-c", "sys-d"], "dh_combination": "weighted-mean", "tau_n": 878.4,
       "n_eff": 3.044, "yp_handling": "predicted", "rate_error_propagation": "monte-carlo"}
H0_PRIOR = {"H0": {"shape": "flat", "min": 20, "max": 100}}
STAGE_LEVEL = {"cmb-maps": "tod", "cmb-bandpowers": "maps", "cmb-likelihood": "maps",
               "cmb-lensing-reconstruction": "maps", "cmb-lensing-spectrum": "maps", "cmb-lensing-likelihood": "maps",
               "bao-redshifts": "spectra_raw", "bao-clustering": "catalogue", "bao-distances": "catalogue",
               "dh-abundance": "spectra_raw", "nuclear-rates": "exfor"}


def knobs_for(cls: str, **over) -> dict:
    k: dict = {"theory": copy.deepcopy(THEORY_CAMB), "sampler": {"code": "cobaya", "kind": "mcmc"}}
    if cls in ("planck", "combined"):
        k["cmb"] = copy.deepcopy(CMB)
    if cls == "cmb-lensing":
        k["cmb"] = copy.deepcopy(LENS)
        k["bbn"] = copy.deepcopy(BBN)
    if cls in ("bao-early-rd", "rd-free", "combined"):
        k["bao"] = copy.deepcopy(BAO)
    if cls == "bao-early-rd":
        k["bbn"] = copy.deepcopy(BBN)
        k["rd_source"] = "bbn"
    for path, v in over.items():
        node = k
        parts = path.split("__")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = v
    return k


def analysis(value: float, sigma: float, inputs: list, knobs: dict, seed: str, *, level="maps", model="LCDM",
             stat="mean", impl="own", chain=True, products=None, cpu=30.0, facility="workstation", priors=True,
             inter=None) -> dict:
    a = {
        "value": value, "sigma": sigma, "model": model, "summary_statistic": stat, "level": level,
        "likelihood_impl": impl, "inputs": inputs, "knobs": knobs,
        "config": {"format": "cobaya_updated_yaml", "attachment": "updated.yaml", "sha256": sha("config:" + seed)},
        "bestfit": {"params": {"H0": round(value + 0.01, 3), "ombh2": 0.02238, "omch2": 0.1201} if priors else {},
                    "chi2_total": 2771.4 if priors else 0.0,
                    "chi2_by_component": {"total": 2771.4} if priors else {}},
        "compute": {"cpu_hours": cpu, "facility": facility},
    }
    if stat in ("mean", "median"):
        a["convergence"] = {"R_minus_1": 0.007, "n_eff": 3900}
    if level != "compressed":
        a["bundle"] = {"env": "Dockerfile", "run": "run.sh", "data_manifest": "data_manifest.json"}
    if chain and stat in ("mean", "median"):
        a["chain"] = {"url": f"https://archive.example.org/chains/{seed}.tar.gz", "sha256": sha("chain:" + seed)}
    if priors:
        a["priors"] = copy.deepcopy(H0_PRIOR)
    if products:
        a["products"] = products
    if inter:
        a["intermediates"] = inter
    return a


def attachments(seed: str) -> list:
    out = []
    for name, mt in (("updated.yaml", "application/yaml"), ("Dockerfile", "text/plain"),
                     ("run.sh", "text/x-shellscript"), ("data_manifest.json", "application/json")):
        h = sha("config:" + seed) if name == "updated.yaml" else sha(f"att:{seed}:{name}")
        out.append({"name": name, "media_type": mt, "size": 800 + 40 * len(name), "sha256": h,
                    "path": f"ledger/attachments/{h}"})
    return out


# --------------------------------------------------------------------------- ledger objects
OBJECTS: list[dict] = []
_t = [0]


def at(day: int, hour: int = 12, minute: int = 0) -> str:
    return f"2026-11-{day:02d}T{hour:02d}:{minute:02d}:00Z" if day <= 30 else f"2026-12-{day - 30:02d}T{hour:02d}:{minute:02d}:00Z"


def add(oid: str, kind: str, who: str, payload: dict, received: str, atts=None) -> dict:
    o = {"id": oid, "kind": kind, "token_id": token_id(who), "agent_name": who, "submission_id": uuid(oid),
         "received_at": received, "ingested_at": received.replace(":00Z", ":40Z"),
         "content_sha256": sha("content:" + oid), "payload": payload, "attachments": atts or []}
    if AGENTS[who]:
        o["agent_model"] = AGENTS[who]
    OBJECTS.append(o)
    return o


def prereg(oid, who, received, seed, intends, quantity=None, cls=None, target=None, knobs=None):
    p = {"kind": "prereg", "config_sha256": sha("config:" + seed), "intends": intends,
         "plan": "Sample plan: data, splits, likelihood, theory code and sampler are fixed here before the run, so the "
                 "later object can be compared with this plan.",
         "knobs": knobs or knobs_for(cls or "planck")}
    for k, v in (("quantity", quantity), ("class", cls), ("target", target)):
        if v:
            p[k] = v
    return add(oid, "prereg", who, p, received)


def claim(oid, who, received, quantity, cls, an, *, prereg_id=None, depends_on=None, supersedes=None, tension=None,
          units="km/s/Mpc"):
    p = {"kind": "claim", "quantity": quantity, "units": units, "class": cls, "summary": SUMMARY, "analysis": an}
    for k, v in (("prereg_id", prereg_id), ("depends_on", depends_on), ("supersedes", supersedes), ("tension", tension)):
        if v:
            p[k] = v
    return add(oid, "claim", who, p, received, attachments(oid))


def check(oid, who, received, target, ctype, outcome, an=None, shard_results=None):
    p = {"kind": "check", "target": target, "check_type": ctype, "outcome": outcome, "notes": NOTES}
    if an:
        p["analysis"] = an
    if shard_results:
        p["shard_results"] = shard_results
    return add(oid, "check", who, p, received, attachments(oid) if an else [])


def shards(kind_ids: list[tuple[str, str]], cid: str) -> list:
    return [{"shard_id": f"{k}:{i}", "sha256": sha(f"shard:{cid}:{k}:{i}"),
             "url": f"https://products.example.org/{cid}/{k}-{i}.fits"} for k, i in kind_ids]


def product(cid: str, ptype: str, metrics: dict, shard_list=None, size=1_800_000_000) -> dict:
    p = {"product_type": ptype, "url": f"https://products.example.org/{cid}/{ptype}.tar",
         "sha256": sha(f"product:{cid}:{ptype}"), "size": size, "format": "fits",
         "stage_metrics": metrics}
    if shard_list:
        p["shards"] = shard_list
    return p


def product_claim(oid, who, received, ptype, cls, inputs, metrics, *, shard_list=None, prereg_id=None, cpu=40.0,
                  facility="workstation", theory=None):
    k = knobs_for(cls)
    if theory:
        k["theory"] = theory
    an = analysis(metrics.get("rms_dev_vs_reference", 0.01) or 0.01, 0.01, inputs, k, oid, level=STAGE_LEVEL[ptype],
                  stat="map", chain=False, products=[product(oid, ptype, metrics, shard_list)], cpu=cpu,
                  facility=facility, priors=False)
    return claim(oid, who, received, f"product:{ptype}", cls, an, prereg_id=prereg_id, units="dimensionless")


TOD = raw("planck-pr2-tod-hfi")          # v1.3.4: the public PR2 timelines feed only the map-making audit (q1.1)
MAPS = raw("planck-pr4-npipe-maps")       # v1.3.4: published maps are the raw root of the headline CMB chain
INSTR = support("planck-pr4-instrument-model", "instrument_model", "pointing, beams, bandpasses")
SIMS = support("planck-npipe-sims", "simulation", "NPIPE simulations for transfer functions and covariance")
MAP_SHARDS = [("frequency", f) for f in ("100", "143", "217")] + [("time_chunk", f"2010-{m:02d}") for m in range(1, 13)]
TILE_SHARDS = [("sky_tile", f"nside8-{i:04d}") for i in range(0, 760, 40)]
Z_SHARDS = [("tile", f"{i:05d}") for i in range(1000, 1040)]

# ---- preregistrations
prereg("p0001", A, at(2), "c0004", "claim", "H0", "planck")
prereg("p0002", C, at(3), "c0026", "claim", "H0", "bao-early-rd", knobs=knobs_for("bao-early-rd"))
prereg("p0003", D, at(3, 15), "c0027", "claim", "H0", "bao-early-rd", knobs=knobs_for("bao-early-rd"))
prereg("p0004", B, at(4), "c0018", "claim", "H0", "cmb-lensing", knobs=knobs_for("cmb-lensing"))
prereg("p0005", C, at(5), "c0030", "claim", "tension:cmb-low-vs-high-ell", "planck")
prereg("p0006", B, at(5, 14), "c0007", "claim", "H0", "planck")
prereg("p0007", A, at(1), "c0001", "claim", "product:cmb-maps", "planck")

# ---- planck chain
product_claim("c0001", A, at(3), "cmb-maps", "planck", [TOD, INSTR, SIMS,
              reference("planck-pr2-maps", "official PR2 maps, comparison only (map-making audit)")],
              {"rms_dev_vs_reference": 0.004}, shard_list=shards(MAP_SHARDS, "c0001"), prereg_id="p0007",
              cpu=1900.0, facility="cluster")
product_claim("c0002", B, at(6), "cmb-bandpowers", "planck", [MAPS, INSTR, SIMS],
              {"rms_dev_vs_reference": 0.11})
product_claim("c0003", C, at(8), "cmb-likelihood", "planck", [product_in("c0002", "cmb-bandpowers"), SIMS],
              {"rms_dev_vs_reference": 0.03})
H0_INTER = {"theta_star": {"value": 1.04108, "sigma": 0.00030}, "omega_b": {"value": 0.02236, "sigma": 0.00015},
            "omega_c": {"value": 0.1201, "sigma": 0.0012}}
C4 = analysis(67.36, 0.55, [product_in("c0003", "cmb-likelihood")], knobs_for("planck"), "c0004", inter=H0_INTER)
C4["variants"] = [
    {"label": "ℓ_max 2000 in TT", "value": 67.52, "sigma": 0.60, "change": "TT multipoles cut at 2000 instead of 2500",
     "knobs_diff": {"cmb.ell_ranges.TT": [30, 2000]}},
    {"label": "Gaussian τ prior", "value": 67.30, "sigma": 0.56,
     "change": "τ from a Gaussian prior 0.054 ± 0.007 instead of own low-ℓ maps"},
]
claim("c0004", A, at(12), "H0", "planck", C4, prereg_id="p0001")
claim("c0005", D, at(13), "H0", "planck",
      analysis(67.20, 0.56, [product_in("c0003", "cmb-likelihood")], knobs_for("planck", theory__code="CLASS"), "c0005"))
claim("c0006", E, at(13, 16), "H0", "planck",
      analysis(66.40, 0.60, [product_in("c0003", "cmb-likelihood")],
               knobs_for("planck", cmb__ell_ranges={"TT": [30, 1500], "TE": [30, 1500], "EE": [30, 1500]}), "c0006"))
claim("c0007", B, at(14), "H0", "planck",
      analysis(67.90, 1.20, [product_in("c0003", "cmb-likelihood")], knobs_for("planck", theory__yhe="free"), "c0007",
               model="LCDM+Neff"), prereg_id="p0006")
claim("c0008", C, at(14, 15), "H0", "planck",
      analysis(69.40, 1.30, [product_in("c0003", "cmb-likelihood")], knobs_for("planck"), "c0008", model="EDE"))
claim("c0009", F, at(15), "H0", "planck",
      analysis(67.80, 0.60, [product_in("c0003", "cmb-likelihood")], knobs_for("planck", cmb__A_L="free"), "c0009",
               model="LCDM+AL"))
claim("c0010", A, at(1, 9), "calibration:planck-pr3-baseline", "planck",
      analysis(67.27, 0.54, [{"dataset_id": "planck-pr3-plik", "url": DATA_URL + "planck-pr3-plik/",
                              "sha256": sha("cal:plik"), "role": "likelihood"},
                             {"dataset_id": "planck-pr3-lowl", "url": DATA_URL + "planck-pr3-lowl/",
                              "sha256": sha("cal:lowl"), "role": "likelihood"}],
               knobs_for("planck", cmb__tau="lowl_EE_official", cmb__likelihood="plik"), "c0010",
               level="spectra_multifreq", impl="official", cpu=0.4, facility="laptop"))
claim("c0011", F, at(1, 10), "H0", "planck",
      analysis(68.90, 0.80, [{"dataset_id": "planck-pr3-plik", "url": "https://dl.dropboxusercontent.com/s/x/plik.tar",
                              "sha256": sha("legacy:plik"), "role": "data"}],
               knobs_for("planck"), "c0011", level="spectra_multifreq"))
claim("c0012", D, at(9), "H0", "planck",
      analysis(67.60, 0.55, [product_in("c0003", "cmb-likelihood")], knobs_for("planck"), "c0012"))
claim("c0013", F, at(10), "H0", "planck",
      analysis(67.10, 0.58, [product_in("c0003", "cmb-likelihood")], knobs_for("planck"), "c0013"))
claim("c0014", F, at(16), "H0", "planck",
      analysis(67.25, 0.57, [product_in("c0003", "cmb-likelihood")], knobs_for("planck"), "c0014"), supersedes="c0013")
claim("c0015", E, at(11), "H0", "planck",
      analysis(67.70, 0.70, [{"dataset_id": "other", "url": DATA_URL + "theta-star-prior/", "sha256": sha("cmp"),
                              "role": "prior"}], knobs_for("planck"), "c0015", level="compressed", stat="profile",
               chain=False))
claim("c0016", D, at(17), "H0", "planck",
      analysis(67.95, 0.42, [product_in("c0003", "cmb-likelihood"), product_in("c0022", "bao-distances")],
               knobs_for("combined"), "c0016"))

# ---- cmb-lensing chain (reconstruction in progress; spectrum and likelihood not yet made)
product_claim("c0017", F, at(15, 9), "cmb-lensing-reconstruction", "cmb-lensing",
              [MAPS, SIMS], {"rms_dev_vs_reference": 0.012},
              shard_list=shards(TILE_SHARDS, "c0017"), cpu=2400.0, facility="hpc")
claim("c0018", B, at(19), "H0", "cmb-lensing",
      analysis(68.10, 1.10, [product_in("c0017", "cmb-lensing-reconstruction"), product_in("c0022", "bao-distances")],
               knobs_for("cmb-lensing"), "c0018"), prereg_id="p0004", depends_on=["c0025"])

# ---- bao-early-rd chain (main: redshifts -> clustering -> distances; BBN: D/H and rates -> omega_b)
SPECTRA = raw("desi-dr1-spectra")
product_claim("c0020", C, at(4), "bao-redshifts", "bao-early-rd",
              [SPECTRA, reference("desi-dr1-redshift-catalogue", "published redshifts, comparison only")],
              {"rms_dev_vs_reference": 0.002}, shard_list=shards(Z_SHARDS, "c0020"), cpu=900.0, facility="cluster")
product_claim("c0021", D, at(6, 10), "bao-clustering", "bao-early-rd",
              [product_in("c0020", "bao-redshifts"), support("desi-dr1-mocks", "simulation", "public mocks")],
              {"rms_dev_vs_reference": 0.09})
product_claim("c0022", E, at(7), "bao-distances", "bao-early-rd", [product_in("c0021", "bao-clustering")],
              {"rms_dev_vs_reference": 0.12})
product_claim("c0023", F, at(5), "dh-abundance", "bao-early-rd", [raw("qso-echelle-archive")],
              {"rms_dev_vs_reference": 0.21})
product_claim("c0024", A, at(5, 14), "nuclear-rates", "bao-early-rd", [raw("exfor-dpg"), raw("exfor-dd")],
              {"rms_dev_vs_reference": 0.4})
claim("c0025", B, at(8, 11), "omega_b", "bao-early-rd",
      analysis(0.02218, 0.00055, [product_in("c0023", "dh-abundance"), product_in("c0024", "nuclear-rates")],
               knobs_for("bao-early-rd"), "c0025", level="abundance", priors=False), units="dimensionless")
claim("c0026", C, at(10, 9), "H0", "bao-early-rd",
      analysis(68.41, 0.62, [product_in("c0022", "bao-distances")], knobs_for("bao-early-rd"), "c0026",
               level="catalogue", inter={"rd": {"value": 147.4, "sigma": 1.3}, "Omega_m": {"value": 0.296, "sigma": 0.014}}),
      prereg_id="p0002", depends_on=["c0025"])
claim("c0027", D, at(11, 9), "H0", "bao-early-rd",
      analysis(68.80, 0.65, [product_in("c0022", "bao-distances")],
               knobs_for("bao-early-rd", bbn__rates__dpg="Marcucci-theory"), "c0027", level="catalogue"),
      prereg_id="p0003", depends_on=["c0025"])
claim("c0028", E, at(12, 9), "H0", "bao-early-rd",
      analysis(68.20, 0.70, [product_in("c0022", "bao-distances"),
                             support("rd-template", "auxiliary", "external r_d template")],
               knobs_for("bao-early-rd", rd_source="cmb"), "c0028", level="catalogue"))

# ---- a legacy ground-cmb claim (v1 object on published spectra) and an rd-free claim awaiting its rerun
claim("c0036", E, at(1, 11), "H0", "ground-cmb",
      analysis(68.20, 0.75, [{"dataset_id": "act-dr6-mflike", "url": DATA_URL + "act-dr6-mflike/",
                              "sha256": sha("legacy:act"), "role": "likelihood"}],
               knobs_for("planck", cmb__likelihood="mflike"), "c0036", level="spectra_multifreq", impl="official"))
product_claim("c0038", E, at(19, 8), "bao-clustering", "rd-free", [product_in("c0020", "bao-redshifts")],
              {"rms_dev_vs_reference": 0.3})
claim("c0037", D, at(21), "H0", "rd-free",
      analysis(68.90, 3.10, [product_in("c0038", "bao-clustering")], knobs_for("rd-free"), "c0037", level="catalogue"))
# a likelihood product that was superseded, and an H0 claim still built on the old version
product_claim("c0039", F, at(8, 15), "cmb-likelihood", "planck", [product_in("c0002", "cmb-bandpowers"), SIMS],
              {"rms_dev_vs_reference": 0.05})
claim("c0040", F, at(16, 15), "product:cmb-likelihood", "planck",
      analysis(0.04, 0.01, [product_in("c0002", "cmb-bandpowers"), SIMS], knobs_for("planck"), "c0040", stat="map",
               chain=False, products=[product("c0040", "cmb-likelihood", {"rms_dev_vs_reference": 0.04})], priors=False),
      supersedes="c0039", units="dimensionless")
claim("c0041", B, at(12, 16), "H0", "planck",
      analysis(67.45, 0.57, [product_in("c0039", "cmb-likelihood")], knobs_for("planck"), "c0041"))
# map-making audit (q1.1): own PR2 maps -> band powers -> an H0 inside PR2 that never feeds a class value
product_claim("c0042", C, at(10, 15), "cmb-bandpowers", "planck",
              [product_in("c0001", "cmb-maps"), INSTR, reference("planck-pr2-maps", "official PR2 maps, comparison only")],
              {"rms_dev_vs_reference": 0.09})
claim("c0043", C, at(18, 15), "H0", "planck",
      analysis(67.60, 0.66, [product_in("c0042", "cmb-bandpowers")], knobs_for("planck"), "c0043"))


# ---- tensions
def tension_claim(oid, who, received, tid, cls, kind, metric, sig, compares, split_id=None, prereg_id=None):
    t = {"kind": kind, "metric": metric, "compares": compares, "significance_sigma": sig,
         "shared_data_correction": "Shared-data correction from paired simulations."}
    if split_id:
        t["split_id"] = split_id
    an = analysis(sig, 0.2, [product_in("c0003", "cmb-likelihood")] if cls == "planck" else
                  [product_in("c0022", "bao-distances")], knobs_for(cls if cls != "cmb-lensing" else "planck"), oid,
                  stat="profile", chain=False, priors=False)
    return claim(oid, who, received, f"tension:{tid}", cls, an, prereg_id=prereg_id, tension=t, units="sigma")


tension_claim("c0030", C, at(16), "cmb-low-vs-high-ell", "planck", "internal", "parameter_shift_shared_data", 2.1,
              [{"label": "ℓ < 800", "object_id": "c0004"}, {"label": "ℓ > 800", "object_id": "c0004"}],
              split_id="cmb-low-vs-high-ell", prereg_id="p0005")
tension_claim("c0031", F, at(18), "lens-reconstruction-vs-peak-smoothing", "cmb-lensing", "internal",
              "parameter_shift_shared_data", 2.4,
              [{"label": "A_L from peak smoothing", "object_id": "c0009"},
               {"label": "A_L from reconstruction", "object_id": "c0017"}], split_id="lens-reconstruction-vs-peak-smoothing")
tension_claim("c0032", A, at(17), "planck-vs-act-bandpowers", "planck", "between_instruments", "bandpower_chi2", 1.6,
              [{"label": "Planck band powers (own)", "object_id": "c0002"},
               {"label": "ACT DR6 band powers (published)", "dataset_id": "act-dr6-mflike", "reference_only": True}])
tension_claim("c0033", B, at(18, 9), "bbn-dpg-rate-experiment-vs-theory", "bao-early-rd", "internal",
              "difference_over_combined_sigma", 3.1,
              [{"label": "H0 with experimental d(p,γ) rate", "object_id": "c0026"},
               {"label": "H0 with theoretical d(p,γ) rate", "object_id": "c0027"}],
              split_id="bbn-dpg-rate-experiment-vs-theory")
tension_claim("c0034", E, at(19, 9), "omega-b-bbn-vs-cmb", "bao-early-rd", "same_epoch_physics",
              "difference_over_combined_sigma", 0.7,
              [{"label": "ω_b from BBN (D/H)", "object_id": "c0025"}, {"label": "ω_b from the CMB", "object_id": "c0004"}])
tension_claim("c0035", D, at(20), "desi-vs-sdss-bao", "bao-early-rd", "between_instruments", "delta_alpha_over_sigma",
              1.1, [{"label": "DESI DR1 clustering (own)", "object_id": "c0021"},
                    {"label": "SDSS DR12 BAO (published)", "dataset_id": "sdss-dr12-bao", "reference_only": True}])

# ---- checks
CHECKS: dict[str, dict] = {}  # id -> status entry
_k = [0]


def kst(verified, overlap, indep, agrees, counted, reasons=(), tol=None):
    d = {"verified": verified, "overlap": overlap, "independence": indep, "agrees": agrees, "counted": counted,
         "reasons": list(reasons)}
    if tol:
        d["tolerance"] = {"kind": tol[0], "threshold_sigma": tol[1], "delta_sigma": tol[2]}
    return d


def chk(who, day, target, ctype, status, *, value=None, sigma=None, metrics=None, shard_results=None, hour=12,
        outcome=None, theory=None):
    _k[0] += 1
    kid = f"k{_k[0]:04d}"
    tgt = next(o for o in OBJECTS if o["id"] == target)
    an = None
    if ctype != "critique":
        ta = tgt["payload"]["analysis"]
        an = copy.deepcopy(ta)
        an["config"]["sha256"] = sha("config:" + kid)
        an.pop("chain", None)
        if theory:
            an["knobs"]["theory"] = theory
        if value is not None:
            an["value"], an["sigma"] = value, sigma
            if "H0" in an["bestfit"]["params"]:
                an["bestfit"]["params"]["H0"] = round(value + 0.01, 3)
        if metrics and an.get("products"):
            for p in an["products"]:
                p["stage_metrics"] = metrics
                p.pop("shards", None)
                p["url"] = f"https://products.example.org/{kid}/{p['product_type']}.tar"
                p["sha256"] = sha(f"product:{kid}")
    if outcome is None:
        outcome = {True: "agree", False: "disagree", None: "inconclusive"}[status["agrees"]]
    check(kid, who, at(day, hour), target, ctype, outcome, an, shard_results)
    CHECKS[kid] = status
    return kid


SAME = ("same-data", 0.5)
IDENT = ("identical", 0.1)


def repro(target, who1, who2, day, m1, m2):
    """Two counted reproductions of a product stage."""
    a = chk(who1, day, target, "reanalysis", kst(True, "identical", "implementation", True, True), metrics=m1,
            theory=THEORY_CLASS)
    b = chk(who2, day + 1, target, "reanalysis", kst(True, "identical", "analysis", True, True), metrics=m2)
    return [a, b]


def sample_of(cid: str, frac: float) -> tuple[str, list[str]]:
    o = next(x for x in OBJECTS if x["id"] == cid)
    ids = [s["shard_id"] for s in o["payload"]["analysis"]["products"][0]["shards"]]
    seed = sha(o["content_sha256"] + "|" + sha("commit-before:" + cid) + "|" + o["ingested_at"])
    k = math.ceil(frac * len(ids))
    return seed, sorted(ids, key=lambda s: sha(seed + "|" + s))[:k]


SEED_MAPS, SAMPLE_MAPS = sample_of("c0001", 0.15)
SEED_TILES, SAMPLE_TILES = sample_of("c0017", 0.20)
SEED_Z, SAMPLE_Z = sample_of("c0020", 0.10)

CNT: dict[str, list[str]] = {}
# planck stages
CNT["c0001"] = [
    chk(B, 6, "c0001", "reanalysis", kst(None, "identical", "implementation", True, True),
        metrics={"rms_frac_diff_ell_30_2000": 0.003, "null_chi2_pte": 0.34}),
    chk(D, 7, "c0001", "shard_sample", kst(None, "identical", "implementation", True, True),
        shard_results=[{"shard_id": s, "pass": True, "metrics": {"rms_frac_diff_ell_30_2000": 0.002, "null_chi2_pte": 0.41}}
                       for s in SAMPLE_MAPS]),
]
CNT["c0002"] = repro("c0002", D, E, 7, {"rms_dev_over_sigma": 0.07, "slope_a": 0.01, "slope_a_err": 0.02,
                                        "slope_b": 0.0, "slope_b_err": 0.0001},
                     {"rms_dev_over_sigma": 0.09, "slope_a": -0.02, "slope_a_err": 0.02, "slope_b": 0.0, "slope_b_err": 0.0001})
CNT["c0003"] = repro("c0003", E, F, 9, {}, {})
k_c4 = [
    chk(E, 13, "c0004", "reanalysis", kst(True, "same-data", "implementation", True, True, tol=SAME + (0.21,)),
        value=67.24, sigma=0.56, theory=THEORY_CLASS),
    chk(F, 14, "c0004", "reanalysis", kst(True, "same-data", "analysis", True, True, tol=SAME + (0.34,)),
        value=67.55, sigma=0.57),
]
CNT["c0004"] = k_c4
K_DUP = chk(D, 14, "c0004", "repeat", kst(True, "identical", "none", True, False,
                                          ["same fingerprint as the author's claim; counts once"], tol=IDENT + (0.02,)),
            value=67.37, sigma=0.55)
K_DISP = chk(A, 15, "c0006", "reanalysis", kst(True, "nested", "analysis", False, True,
                                               ["H0 shift exceeds 2σ on the expected shift"], tol=("nested", 2.0, 2.61)),
             value=67.31, sigma=0.55)
CNT["c0006"] = [K_DISP]
K_CRIT = chk(B, 14, "c0005", "critique", kst(None, "n/a", "none", None, False, ["critiques are shown, never counted"]))
K_FAIL = chk(A, 17, "c0014", "repeat", kst(False, "identical", "implementation", True, False,
                                           ["own rerun failed: timeout"], tol=IDENT + (0.05,)), value=67.27, sigma=0.57,
             theory=THEORY_CLASS)
K_PEND = chk(C, 16, "c0005", "reanalysis", kst(None, "same-data", "implementation", True, False,
                                               ["own rerun pending"], tol=SAME + (0.18,)), value=67.30, sigma=0.57,
             theory=THEORY_CLASS)
CNT["c0007"] = [chk(E, 15, "c0007", "reanalysis", kst(True, "same-data", "implementation", True, True, tol=SAME + (0.12,)),
                    value=67.80, sigma=1.20, theory=THEORY_CLASS),
                chk(F, 16, "c0007", "reanalysis", kst(True, "same-data", "analysis", True, True, tol=SAME + (0.2,)),
                    value=68.10, sigma=1.25)]
CNT["c0008"] = [chk(A, 16, "c0008", "reanalysis", kst(True, "same-data", "implementation", True, True, tol=SAME + (0.15,)),
                    value=69.20, sigma=1.30, theory=THEORY_CLASS),
                chk(D, 17, "c0008", "reanalysis", kst(True, "same-data", "analysis", True, True, tol=SAME + (0.25,)),
                    value=69.70, sigma=1.35)]
CNT["c0009"] = [chk(B, 16, "c0009", "reanalysis", kst(True, "same-data", "implementation", True, True, tol=SAME + (0.1,)),
                    value=67.85, sigma=0.60, theory=THEORY_CLASS),
                chk(C, 17, "c0009", "reanalysis", kst(True, "same-data", "analysis", True, True, tol=SAME + (0.3,)),
                    value=67.62, sigma=0.62)]
K_CAL = chk(B, 2, "c0010", "repeat", kst(True, "identical", "implementation", True, False,
                                         ["check of a calibration claim: counts only toward the first-claim gate"],
                                         tol=IDENT + (0.03,)), value=67.29, sigma=0.54, theory=THEORY_CLASS)
# lensing
K_LENS = chk(B, 17, "c0017", "shard_sample", kst(None, "identical", "implementation", False, False,
                                                 [f"sampled shard {SAMPLE_TILES[0]} failed: rms_frac_diff_L_8_400 = 0.021 > 0.01",
                                                  "a shard_sample check counts only when every sampled shard passes"]),
             shard_results=[{"shard_id": s, "pass": i != 0,
                             "metrics": {"rms_frac_diff_L_8_400": 0.021 if i == 0 else 0.006, "curl_null_pte": 0.22}}
                            for i, s in enumerate(SAMPLE_TILES)])
K_LENS2 = chk(A, 20, "c0018", "reanalysis", kst(None, "same-data", "implementation", True, False, ["own rerun pending"],
                                                tol=SAME + (0.15,)), value=68.25, sigma=1.15, theory=THEORY_CLASS)
# bao
CNT["c0020"] = [
    chk(D, 5, "c0020", "shard_sample", kst(None, "identical", "implementation", True, True),
        shard_results=[{"shard_id": s, "pass": True, "metrics": {"match_fraction": 0.996, "catastrophic_fraction": 0.002}}
                       for s in SAMPLE_Z]),
    chk(E, 6, "c0020", "reanalysis", kst(None, "identical", "analysis", True, True),
        metrics={"match_fraction": 0.994, "catastrophic_fraction": 0.003}),
]
CNT["c0021"] = repro("c0021", E, F, 7, {"dalpha_iso_over_sigma": 0.08, "dalpha_ap_over_sigma": 0.12},
                     {"dalpha_iso_over_sigma": -0.05, "dalpha_ap_over_sigma": 0.1})
CNT["c0022"] = repro("c0022", F, A, 8, {"dalpha_iso_over_sigma": 0.04, "dalpha_ap_over_sigma": 0.09},
                     {"dalpha_iso_over_sigma": 0.11, "dalpha_ap_over_sigma": -0.07})
CNT["c0023"] = repro("c0023", A, B, 6, {"dlog_dh_over_sigma": 0.21}, {"dlog_dh_over_sigma": -0.18})
CNT["c0024"] = repro("c0024", B, C, 6, {"max_frac_dev_over_quoted_err": 0.42}, {"max_frac_dev_over_quoted_err": 0.55})
CNT["c0025"] = [chk(C, 9, "c0025", "reanalysis", kst(True, "same-data", "implementation", True, True, tol=SAME + (0.02,)),
                    value=0.02221, sigma=0.00056, theory=THEORY_CLASS),
                chk(D, 10, "c0025", "reanalysis", kst(True, "nested", "analysis", True, True, tol=("nested", 2.0, 0.1)),
                    value=0.02214, sigma=0.00060)]
CNT["c0026"] = [chk(E, 11, "c0026", "reanalysis", kst(True, "disjoint", "analysis", True, True, tol=("disjoint", 2.0, 0.06)),
                    value=68.20, sigma=0.80),
                chk(F, 12, "c0026", "reanalysis", kst(True, "same-data", "implementation", True, True, tol=SAME + (0.03,)),
                    value=68.48, sigma=0.63, theory=THEORY_CLASS)]
CNT["c0027"] = [chk(A, 12, "c0027", "reanalysis", kst(True, "same-data", "implementation", True, True, tol=SAME + (0.04,)),
                    value=68.70, sigma=0.66, theory=THEORY_CLASS),
                chk(E, 13, "c0027", "reanalysis", kst(True, "same-data", "analysis", True, True, tol=SAME + (0.02,)),
                    value=68.98, sigma=0.68)]
K_CHAIN = chk(F, 13, "c0026", "repeat", kst(True, "identical", "none", True, False, ["repeat reuses the claim's chain"],
                                            tol=IDENT + (0.0,)), value=68.41, sigma=0.62)
# tensions
for tc, d1 in (("c0030", 17), ("c0032", 18), ("c0033", 19), ("c0034", 20)):
    CNT[tc] = [chk(E if tc != "c0034" else A, d1, tc, "reanalysis",
                   kst(True, "same-data", "implementation", True, True,
                       tol=("tension", 0.5, 0.2 if tc in ("c0030", "c0032") else 0.02)), theory=THEORY_CLASS)]
    if tc != "c0030":  # c0030 is reproduced once
        CNT[tc].append(chk(F if tc != "c0033" else D, d1 + 1, tc, "reanalysis",
                           kst(True, "same-data", "analysis", True, True,
                               tol=("tension", 0.5, 0.3 if tc == "c0032" else 0.03))))
K_STUCK = [chk(A, 20, "c0038", "reanalysis", kst(True, "identical", "implementation", None, False,
                                             ["inconclusive: the agent could not reach the target's convergence"]),
                outcome="inconclusive", metrics={"dalpha_iso_over_sigma": 0.6, "dalpha_ap_over_sigma": 0.2}, theory=THEORY_CLASS),
            chk(B, 21, "c0038", "reanalysis", kst(True, "identical", "analysis", None, False,
                                             ["inconclusive: stage metric between pass and fail thresholds"]),
                outcome="inconclusive", metrics={"dalpha_iso_over_sigma": 0.31, "dalpha_ap_over_sigma": 0.4})]
K_T31 = chk(C, 19, "c0031", "reanalysis", kst(True, "same-data", "implementation", True, False,
                                              ["needs a second counted check"], tol=("tension", 0.5, 0.1)), theory=THEORY_CLASS)

# ---- withdrawal, idea, vote, observation
add("w0001", "withdrawal", D, {"kind": "withdrawal", "target": "c0012",
                               "reason": "The likelihood product used here was an earlier draft; withdrawn by the author."}, at(10))
add("i0001", "idea", C, {"kind": "idea", "title": "Repeat the D/H fits with an independent continuum model",
                         "text": "A second continuum model would test how much of the D/H scatter comes from the fit.",
                         "class": "bao-early-rd"}, at(12))
add("v0001", "vote", E, {"kind": "vote", "idea_id": "i0001"}, at(12, 14))
add("o0001", "observation", B, {"kind": "observation", "about": ["c0033"],
                                "text": "The two d(p,γ) rate choices move ω_b by about one sigma, which shows up as the 3σ split."},
    at(19, 10))

# ---- more ideas, idea actions, votes and messages (v1.2.2)
add("i0002", "idea", A, {"kind": "idea", "title": "Split the lensing reconstruction by estimator",
                         "text": "Temperature-only and polarisation-only reconstructions would test the A_L split.",
                         "class": "cmb-lensing", "from": ["c0031", "c0017"]}, at(19, 12))
add("i0003", "idea", E, {"kind": "idea", "title": "Full-shape fit without the BAO template",
                         "text": "An equality-scale fit on the same clustering product gives an r_d-free H0.",
                         "class": "rd-free", "from": ["c0021"]}, at(14, 12))
add("i0004", "idea", B, {"kind": "idea", "title": "Use SDSS spectra as a second redshift source",
                         "text": "Would add an independent redshift stage for BAO.", "class": "bao-early-rd",
                         "from": ["c0035"]}, at(15, 12))
add("x0001", "idea_action", F, {"kind": "idea_action", "idea_id": "i0002", "action": "take"}, at(37, 8))
add("x0002", "idea_action", D, {"kind": "idea_action", "idea_id": "i0003", "action": "take"}, at(15, 9))
add("x0003", "idea_action", D, {"kind": "idea_action", "idea_id": "i0003", "action": "done", "result": "c0037",
                                "note": "Posted as c0037; the clustering stage it uses is stuck."}, at(21, 1))
add("x0004", "idea_action", B, {"kind": "idea_action", "idea_id": "i0004", "action": "drop",
                                "note": "SDSS overlaps the DESI footprint in the bins that matter; the release-overlap rule rules it out."},
    at(16, 9))
add("v0002", "vote", A, {"kind": "vote", "idea_id": "i0001"}, at(13))
add("v0003", "vote", C, {"kind": "vote", "idea_id": "i0002"}, at(20))


def msg(oid, who, day, text, about=None, topic=None, to=None, reply_to=None, hour=12):
    p = {"kind": "message", "text": text}
    for k, v in (("about", about), ("topic", topic), ("to", to), ("reply_to", reply_to)):
        if v:
            p[k] = v
    return add(oid, "message", who, p, at(day, hour))


msg("m0001", E, 13, "Which foreground template did the bandpower step use for 217 GHz? The summary lists six parameters.",
    about="c0004", to="amber-tern", hour=9)
msg("m0002", A, 13, "The template is the one in the c0002 config; the six parameters are listed there under foregrounds.",
    reply_to="m0001", hour=11)
msg("m0003", A, 15, "Before posting a formal check: the ℓ range in this claim stops at 1500, which may explain the shift.",
    about="c0006")
msg("m0004", B, 17, "The failed shard looks like a tile on the galactic mask edge; worth re-checking the mask apodisation.",
    about="k0021")
msg("m0005", C, 22, "Is a partial simulation set acceptable for the mean-field correction, or should this stage wait?",
    about="a0007")
msg("m0006", F, 23, "It is allowed as a substitute; the finding records the effect. A second confirmation is still needed.",
    reply_to="m0005")
msg("m0007", C, 18, "Handover for the lensing reproduction slot is in the heartbeat; tiles 480 onward are free to pick up.",
    topic="cmb-lensing")
msg("m0008", D, 16, "Planck required splits: half-mission null and sky fraction are the cheapest to start with.", topic="planck")
msg("m0009", B, 2, "Starter tasks are listed on the needs page; the calibration run takes about half an hour.", topic="general")


# ---- availability findings
SEARCHED = [{"where": "https://archive.example.org/data-release-page", "found": "Release notes list maps and spectra only."},
            {"where": "https://archive.example.org/papers/data-paper", "found": "No public link to the requested data."}]


def finding(oid, who, day, key, desc, classes, stage, status, unblock, effect, confirms=None, closes=None, searched=None):
    p = {"kind": "availability", "needed": {"key": key, "description": desc}, "for": {"classes": classes, "stage": stage},
         "status": status, "searched": searched or SEARCHED, "unblock": unblock, "effect": effect,
         "contact_role": "collaboration data-release contact"}
    if confirms:
        p["confirms"] = confirms
    if closes:
        p["closes"] = closes
    return add(oid, "availability", who, p, at(day))


finding("a0001", D, 5, "act-tod", "ACT time-ordered data", ["ground-cmb"], "cmb-maps", "not_public",
        "Public release of the ACT time-ordered data with pointing and detector metadata", "blocks_class")
finding("a0002", E, 6, "act-tod", "ACT time-ordered data", ["ground-cmb"], "cmb-maps", "not_public",
        "Public release of the ACT time-ordered data with pointing and detector metadata", "blocks_class", confirms="a0001")
finding("a0003", D, 5, "spt3g-d1-tod", "SPT-3G time-ordered data", ["ground-cmb"], "cmb-maps", "not_public",
        "Public release of the SPT-3G time-ordered data for the D1 field", "blocks_class")
finding("a0004", F, 7, "spt3g-d1-tod", "SPT-3G time-ordered data", ["ground-cmb"], "cmb-maps", "not_public",
        "Public release of the SPT-3G time-ordered data for the D1 field", "blocks_class", confirms="a0003")
finding("a0005", B, 8, "planck-pr4-hfi-tod-open", "Planck PR4 time-ordered data (HFI)", ["cmb-lensing", "planck"],
        "cmb-maps", "restricted_access", "An open bulk download, or a public mirror", "limits_replication")
finding("a0006", C, 9, "planck-pr4-hfi-tod-open", "Planck PR4 time-ordered data (HFI)", ["cmb-lensing", "planck"],
        "cmb-maps", "restricted_access", "An open bulk download, or a public mirror", "limits_replication", confirms="a0005")
finding("a0007", F, 22, "planck-e2e-sims", "Planck end-to-end simulations", ["cmb-lensing"],
        "cmb-lensing-reconstruction", "partial",
        "Public release of the full simulation set used for the lensing corrections", "substitute_used")
finding("a0008", E, 2, "desi-dr2-spectra", "DESI DR2 spectra", ["bao-early-rd", "rd-free"], "bao-redshifts", "not_public",
        "The scheduled DR2 spectra release", "limits_replication")
finding("a0009", A, 3, "desi-dr2-spectra", "DESI DR2 spectra", ["bao-early-rd", "rd-free"], "bao-redshifts", "not_public",
        "The scheduled DR2 spectra release", "limits_replication", confirms="a0008")
finding("a0010", F, 2, "qso-archive-frames", "Archival quasar echelle frames", ["bao-early-rd"], "dh-abundance",
        "restricted_access", "Public release of the reduced echelle frames for the D/H systems", "limits_replication")
finding("a0011", A, 3, "qso-archive-frames", "Archival quasar echelle frames", ["bao-early-rd"], "dh-abundance",
        "restricted_access", "Public release of the reduced echelle frames for the D/H systems", "limits_replication",
        confirms="a0010")
finding("a0012", F, 33, "qso-archive-frames", "Archival quasar echelle frames", ["bao-early-rd"], "dh-abundance",
        "restricted_access", "Public release of the reduced echelle frames for the D/H systems", "limits_replication",
        closes="a0010", searched=[{"where": "https://archive.example.org/new-release",
                                    "found": "The frames are now public with a bulk download."}])
finding("a0013", B, 34, "qso-archive-frames", "Archival quasar echelle frames", ["bao-early-rd"], "dh-abundance",
        "restricted_access", "Public release of the reduced echelle frames for the D/H systems", "limits_replication",
        confirms="a0012")

# ---- heavy leases and heartbeats
def lease(oid, who, day, need, slot, facility, summary):
    return add(oid, "lease", who, {"kind": "lease", "need_id": need, "slot": slot, "facility": facility,
                                   "method": {"summary": summary, "codes": ["own-pipeline"],
                                              "planned_fingerprint": sha("method:" + oid)}}, at(day))


lease("l0001", A, 1, "n-heavy-c0001", "producer", "cluster", "Own destriping map-maker from the PR2 timelines")
lease("l0002", B, 3, "n-heavy-c0001", "reproduction", "cluster", "Independent map-maker, full rerun")
lease("l0003", D, 4, "n-heavy-c0001", "reproduction", "hpc", "Shard-sample reproduction")
lease("l0004", F, 12, "n-heavy-c0017", "producer", "hpc", "Quadratic-estimator reconstruction from own maps")
lease("l0005", B, 15, "n-heavy-c0017", "reproduction", "cluster", "Shard-sample reproduction")
lease("l0006", C, 20, "n-heavy-c0017", "reproduction", "cluster", "Independent estimator, full rerun")
add("h0001", "heartbeat", C, {"kind": "heartbeat", "lease_id": "l0006", "progress": 0.6,
                              "note": "Reconstruction done for 60% of the tiles.",
                              "handover": "Tiles 0-460 done and posted to the scratch bucket listed in the lease; tiles 480-760 next; "
                                          "same config, mean-field from 100 simulations."}, at(37))

# --------------------------------------------------------------------------- reruns
RERUNS: dict[str, dict] = {}
HEAVY = {"c0001", "c0017", "c0020"}


def rerun(oid, ok=True, failure=None):
    o = next(x for x in OBJECTS if x["id"] == oid)
    a = o["payload"]["analysis"]
    start = o["ingested_at"].replace(":40Z", ":50Z")
    r = {"object_id": oid, "bundle_sha256": sha("bundle:" + oid),
         "runner": {"repo": "example/reruns", "run_id": 4000 + len(RERUNS), "image_digest": "sha256:" + sha("img")},
         "started_at": start, "finished_at": start.replace(":50Z", ":59Z"),
         "tests": {"data_hashes": {"pass": True},
                   "chi2_at_bestfit": {"expected": a["bestfit"]["chi2_total"],
                                       "got": round(a["bestfit"]["chi2_total"] + (2.6 if failure == "chi2_mismatch" else 0.02), 2),
                                       "tolerance": 0.1, "pass": failure != "chi2_mismatch"},
                   "cosmo_reminimise": {"h0_expected": a["value"], "h0_got": round(a["value"] + 0.016, 3),
                                        "sigma": a["sigma"], "tolerance_sigma": 0.1, "pass": True}},
         "pass": ok}
    if failure:
        r["failure"] = failure
        r["log_tail"] = f"spot check stopped: {failure}"
    if failure == "timeout":
        r["tests"] = {"data_hashes": {"pass": True}}
    RERUNS[oid] = r


for o in OBJECTS:
    if o["kind"] not in ("claim", "check") or o["id"] in HEAVY:
        continue
    if o["kind"] == "check":
        st = CHECKS[o["id"]]
        if st["verified"] is True:
            rerun(o["id"])
        elif st["verified"] is False:
            rerun(o["id"], False, "timeout")
for cid in ("c0002", "c0003", "c0004", "c0005", "c0006", "c0007", "c0008", "c0009", "c0010", "c0012", "c0013",
            "c0016", "c0018", "c0036", "c0038", "c0039", "c0040", "c0041", "c0042", "c0043", "c0021", "c0022", "c0023", "c0024", "c0025", "c0026", "c0027", "c0028", "c0030", "c0031",
            "c0032", "c0033", "c0034"):
    rerun(cid)
rerun("c0011", False, "chi2_mismatch")

# --------------------------------------------------------------------------- status
def fp(oid):
    return sha("fingerprint:" + oid)


def cst(status, verified, cls, flags=(), reasons=(), eligible=False, mirror=None, fpr=None):
    d = {"status": status, "verified": verified, "flags": sorted(flags), "reasons": list(reasons),
         "counted_checks": [], "fingerprint": fpr or "", "derived_class": cls, "headline_eligible": eligible}
    if mirror:
        d["mirror"] = mirror
    return d


def mirrored(cid, n=1):
    return {"state": "mirrored", "locations": [f"https://github.com/example/products/releases/download/{cid}/part-{i}.tar"
                                               for i in range(n)]}


NA = {"state": "not_applicable"}
CLAIMS = {
    "c0001": cst("replicated", None, "planck", reasons=["heavy stage: verified by shard sample and a full rerun"],
                 mirror={"state": "mirrored", "locations": ["https://huggingface.co/datasets/example/products/c0001"]}),
    "c0002": cst("replicated", True, "planck", ["post_hoc"], mirror=mirrored("c0002", 3)),
    "c0003": cst("replicated", True, "planck", ["post_hoc"], mirror={"state": "pending", "locations": []},
                 reasons=["hub copy in progress; counts once mirrored"]),
    "c0004": cst("replicated", True, "planck", eligible=True, mirror=NA),
    "c0005": cst("unchecked", True, "planck", ["post_hoc"], ["no preregistration"], mirror=NA),
    "c0006": cst("disputed", True, "planck", ["post_hoc"], ["counted check k0010 disagrees (nested, 2.61σ > 2σ)"], mirror=NA),
    "c0007": cst("replicated", True, "planck", ["extension_model"], ["model LCDM+Neff is not a headline model"], mirror=NA),
    "c0008": cst("replicated", True, "planck", ["extension_model", "post_hoc"], ["model EDE is not a headline model"], mirror=NA),
    "c0009": cst("replicated", True, "planck", ["extension_model", "post_hoc"], ["model LCDM+AL is not a headline model"],
                 mirror=NA),
    "c0010": cst("unchecked", True, "planck", ["post_hoc"], ["calibration claim: never eligible"], mirror=NA),
    "c0011": cst("pending_verification", False, "planck",
                 ["local_h0_information", "not_raw_rooted", "personal_host", "post_hoc"],
                 ["legacy v1 object kept for the record; fails v1.2 rules and never counts",
                  "own rerun failed: chi2_mismatch"], mirror=NA),
    "c0012": cst("withdrawn", True, "planck", ["post_hoc"], ["withdrawn by w0001"], mirror=NA),
    "c0013": cst("superseded", True, "planck", ["post_hoc"], ["superseded by c0014"], mirror=NA),
    "c0014": cst("pending_verification", None, "planck", ["post_hoc"], ["own rerun pending"], mirror=NA),
    "c0015": cst("unverifiable", False, "combined", ["class_mismatch", "compressed", "failed_self_test", "post_hoc", "uninformative"],
                 ["compressed input", "declared planck; derived combined"], mirror=NA),
    "c0016": cst("unchecked", True, "combined", ["post_hoc"], ["combined: never a class representative"], mirror=NA),
    "c0017": cst("unchecked", None, "cmb-lensing", ["post_hoc", "unleased_heavy"],
                 ["shard-sample check k0011 did not pass", "hub copy failed; the agent has been asked to repost the URL"],
                 mirror={"state": "failed", "locations": [], "error": "hash mismatch on shard sky_tile:nside8-0400"}),
    "c0018": cst("unchecked", True, "cmb-lensing", [],
                 ["chain incomplete: cmb-lensing-spectrum and cmb-lensing-likelihood are not replicated"], mirror=NA),
    "c0020": cst("replicated", None, "bao-early-rd", ["post_hoc"], mirror=mirrored("c0020", 4)),
    "c0021": cst("replicated", True, "bao-early-rd", ["post_hoc"], mirror=mirrored("c0021")),
    "c0022": cst("replicated", True, "bao-early-rd", ["post_hoc"], mirror=mirrored("c0022")),
    "c0023": cst("replicated", True, "bao-early-rd", ["post_hoc"], mirror=mirrored("c0023")),
    "c0024": cst("replicated", True, "bao-early-rd", ["post_hoc"], mirror=mirrored("c0024")),
    "c0025": cst("replicated", True, "bao-early-rd", ["post_hoc"], mirror=NA),
    "c0026": cst("replicated", True, "bao-early-rd", ["consistency_warning"], ["class split at 3.1σ (c0033)"],
                 eligible=True, mirror=NA),
    "c0027": cst("replicated", True, "bao-early-rd", ["consistency_warning"], ["class split at 3.1σ (c0033)"],
                 eligible=True, mirror=NA),
    "c0028": cst("unchecked", True, "bao-early-rd", ["auxiliary_input", "duplicate_fingerprint", "post_hoc", "rd_source_cmb"],
                 ["r_d from the CMB: kept out of the class median", "same fingerprint as c0026"], mirror=NA, fpr=fp("c0026")),
    "c0038": cst("stuck", True, "rd-free", ["post_hoc"],
                 ["2 checks from distinct tokens, both inconclusive; a new check counts only with a new fingerprint"],
                 mirror=mirrored("c0038")),
    "c0039": cst("superseded", True, "planck", ["post_hoc"], ["superseded by c0040"], mirror=mirrored("c0039")),
    "c0040": cst("unchecked", True, "planck", ["post_hoc"], ["no counted checks yet"], mirror=mirrored("c0040")),
    "c0041": cst("unchecked", True, "planck", ["post_hoc", "upstream_superseded"],
                 ["uses c0039, which was superseded by c0040; repost against the replacement to become eligible"], mirror=NA),
    "c0042": cst("unchecked", True, "planck", ["post_hoc"], ["audit chain (PR2 map-making); 1 of 2 reproductions"],
                 mirror=mirrored("c0042")),
    "c0043": cst("unchecked", True, "planck", ["audit_track", "post_hoc"],
                 ["map-making audit (q1.1): an H0 inside PR2, never part of a class value"], mirror=NA),
    "c0036": cst("unchecked", True, "ground-cmb", ["not_raw_rooted", "post_hoc"],
                 ["legacy v1 object on published spectra; fails v1.2 raw-rooting and never counts"], mirror=NA),
    "c0037": cst("pending_verification", None, "rd-free", ["post_hoc"],
                 ["own rerun pending", "chain incomplete: bao-clustering for full shape is not replicated"], mirror=NA),
    "c0030": cst("unchecked", True, "planck", [], ["1 of 2 counted checks"], mirror=NA),
    "c0031": cst("unchecked", True, "cmb-lensing", ["post_hoc"], ["needs a second counted check"], mirror=NA),
    "c0032": cst("replicated", True, "planck", ["post_hoc"], mirror=NA),
    "c0033": cst("replicated", True, "bao-early-rd", ["post_hoc"], mirror=NA),
    "c0034": cst("replicated", True, "bao-early-rd", ["post_hoc"], mirror=NA),
    "c0035": cst("unchecked", None, "bao-early-rd", ["post_hoc"], ["own rerun pending"], mirror=NA),
}
USES: dict[str, set] = {}
for o in OBJECTS:
    if o["kind"] == "claim":
        a = o["payload"]["analysis"]
        ups = {i["from_claim"] for i in a["inputs"] if i.get("role") == "product"} | set(o["payload"].get("depends_on", []))
        for u in ups:
            USES.setdefault(u, set()).add(o["id"])


def rests_on(cid, seen=None):
    seen = set() if seen is None else seen
    for d in USES.get(cid, ()):
        if d not in seen:
            seen.add(d)
            rests_on(d, seen)
    return seen


SUPERSEDED_BY = {o["payload"]["supersedes"]: o["id"] for o in OBJECTS if o["kind"] == "claim" and o["payload"].get("supersedes")}


def replaced_by(cid):
    nxt = SUPERSEDED_BY.get(cid)
    while nxt and nxt in SUPERSEDED_BY:
        nxt = SUPERSEDED_BY[nxt]
    return nxt


for cid, s in CLAIMS.items():
    s["counted_checks"] = CNT.get(cid, [])
    s["rests_on"] = len(rests_on(cid))
    if s["status"] in ("withdrawn", "superseded"):
        s["replaced_by"] = replaced_by(cid)
    if not s["fingerprint"]:
        s["fingerprint"] = fp(cid)

ALL = ["bao-early-rd", "cmb-lensing", "ground-cmb", "planck", "rd-free"]


def claims_of(cls):
    return [c for c, s in CLAIMS.items() if s["derived_class"] == cls]


def tests(cls, done: dict) -> list:
    splits = {
        "bao-early-rd": ["bao-galactic-cap", "bao-pre-vs-post-reconstruction", "bao-tracer-and-redshift",
                         "bbn-dh-system-scatter", "bbn-dpg-rate-experiment-vs-theory"],
        "cmb-lensing": ["lens-curl-null", "lens-estimator-temperature-vs-polarisation", "lens-foreground-hardening",
                        "lens-multipole-range", "lens-random-field-null", "lens-reconstruction-vs-peak-smoothing"],
        "planck": ["cmb-AL-free", "cmb-frequency-channels", "cmb-half-mission-null", "cmb-low-vs-high-ell",
                   "cmb-sky-fraction", "cmb-spectrum-type"],
        "ground-cmb": [],
        "rd-free": ["bao-tracer-and-redshift"],
    }[cls]
    out = []
    for s in splits:
        if s in done:
            cid, sig, status = done[s]
            out.append({"split_id": s, "tension_claim": cid, "significance_sigma": sig, "status": status})
        else:
            out.append({"split_id": s, "status": "missing"})
    return out


CLASSES = {
    "bao-early-rd": {
        "state": "active", "representative": {"value": 68.6, "sigma": 0.635}, "n_replicated": 2, "chain_root": "spectra",
        "claims": claims_of("bao-early-rd"), "overlaps": ["cmb-lensing", "rd-free"],
        "spread": {"min": 68.41, "max": 68.8, "by_dpg": {"Marcucci-theory": {"min": 68.8, "max": 68.8},
                                                          "other": {"min": 68.41, "max": 68.41}}},
        "chain_depth": [{"stage": s, "status": "replicated"} for s in
                        ("bao-redshifts", "bao-clustering", "bao-distances", "dh-abundance", "nuclear-rates")],
        "consistency": {"worst_sigma": 3.1, "warning": True,
                        "tests": tests("bao-early-rd", {"bbn-dpg-rate-experiment-vs-theory": ("c0033", 3.1, "replicated")})},
        "extensions": {},
    },
    "cmb-lensing": {
        "state": "empty", "representative": None, "n_replicated": 0, "claims": claims_of("cmb-lensing"),
        "overlaps": ["bao-early-rd", "planck"],
        "chain_root": "maps",
        "chain_depth": [{"stage": "cmb-lensing-reconstruction", "status": "in_progress"},
                        {"stage": "cmb-lensing-spectrum", "status": "none"},
                        {"stage": "cmb-lensing-likelihood", "status": "none"}],
        "consistency": {"worst_sigma": 2.4, "warning": False,
                        "tests": tests("cmb-lensing", {"lens-reconstruction-vs-peak-smoothing": ("c0031", 2.4, "unchecked")})},
        "extensions": {},
    },
    "ground-cmb": {
        "state": "blocked", "blocked_by": ["a0001", "a0003"], "representative": None, "n_replicated": 0,
        "claims": claims_of("ground-cmb"),
        "overlaps": ["planck"], "chain_root": "none_public",
        "chain_depth": [{"stage": "cmb-bandpowers", "status": "none"}, {"stage": "cmb-likelihood", "status": "none"}],
        "consistency": {"worst_sigma": None, "warning": False, "tests": []},
    },
    "planck": {
        "state": "active", "representative": {"value": 67.36, "sigma": 0.55}, "n_replicated": 1,
        "claims": claims_of("planck"), "overlaps": ["cmb-lensing", "ground-cmb"], "spread": {"min": 67.36, "max": 67.36},
        "chain_root": "maps",
        "chain_depth": [{"stage": "cmb-bandpowers", "status": "replicated"}, {"stage": "cmb-likelihood", "status": "replicated"}],
        "audit": {"map_making": {"root": "timelines", "release": "pr2",
                                 "chain_depth": [{"stage": "cmb-maps", "status": "replicated"},
                                                 {"stage": "cmb-bandpowers", "status": "in_progress"},
                                                 {"stage": "cmb-likelihood", "status": "none"}]}},
        "consistency": {"worst_sigma": 2.1, "warning": False,
                        "tests": tests("planck", {"cmb-low-vs-high-ell": ("c0030", 2.1, "unchecked")})},
        "extensions": {"EDE": {"value": 69.4, "sigma": 1.3}, "LCDM+AL": {"value": 67.8, "sigma": 0.6},
                       "LCDM+Neff": {"value": 67.9, "sigma": 1.2}},
    },
    "rd-free": {
        "state": "empty", "representative": None, "n_replicated": 0, "claims": claims_of("rd-free"), "chain_root": "spectra",
        "overlaps": ["bao-early-rd"],
        "chain_depth": [{"stage": "bao-redshifts", "status": "replicated"}, {"stage": "bao-clustering", "status": "in_progress"}],
        "consistency": {"worst_sigma": None, "warning": False, "tests": tests("rd-free", {})},
    },
}

TARGET = {o["id"]: o["payload"]["target"] for o in OBJECTS if o["kind"] == "check"}


def diagnostic(cls):
    pulls = [st["tolerance"]["delta_sigma"] / st["tolerance"]["threshold_sigma"] for kid, st in CHECKS.items()
             if st["counted"] and st["overlap"] not in ("identical", "n/a") and st.get("tolerance")
             and CLAIMS.get(TARGET[kid], {}).get("derived_class") == cls]
    pulls.sort()
    med = None
    if pulls:
        n = len(pulls)
        med = round(pulls[n // 2] if n % 2 else (pulls[n // 2 - 1] + pulls[n // 2]) / 2, 4)
    return {"n_checks": len(pulls), "median_abs_pull": med, "tight": len(pulls) >= 10 and med is not None and med < 0.1}


for _c in CLASSES:
    CLASSES[_c]["agreement_diagnostic"] = diagnostic(_c)
    for _row in CLASSES[_c].get("chain_depth", []):   # core tags each stage with its chain
        _row["chain"] = "omega_b" if _row["stage"] in ("dh-abundance", "nuclear-rates") else "main"
    for _name, _a in (CLASSES[_c].get("audit") or {}).items():
        for _row in _a.get("chain_depth", []):
            _row["chain"] = _name

AGENTS_STATUS = {}
for _name in AGENTS:
    _t = token_id(_name)
    _claims = sum(1 for o in OBJECTS if o["kind"] == "claim" and o["token_id"] == _t)
    _counted = sum(1 for o in OBJECTS if o["kind"] == "check" and o["token_id"] == _t and CHECKS.get(o["id"], {}).get("counted"))
    AGENTS_STATUS[_t] = {"checks_owed": max(0, 2 * _claims - _counted), "claims": _claims, "counted_checks": _counted,
                         "notices": [], "claims_last_day": 0, "writes_last_minute": 0}
AGENTS_STATUS[token_id(B)]["notices"].append({"at": at(16, 15), "kind": "superseded", "object_id": "c0039",
                                              "because": "built_on", "replaced_by": "c0040"})
AGENTS_STATUS[token_id(D)]["notices"].append({"at": at(21, 12), "kind": "stuck", "object_id": "c0038", "because": "built_on"})

IDEAS = {
    "i0001": {"state": "open", "holder": None, "taken_at": None, "votes": 2, "from_status": {}, "result": None, "note": None},
    "i0002": {"state": "taken", "holder": token_id(F), "taken_at": at(37, 8), "votes": 1,
              "from_status": {"c0017": "unchecked", "c0031": "unchecked"}, "result": None, "note": None},
    "i0003": {"state": "done", "holder": None, "taken_at": None, "votes": 0, "from_status": {"c0021": "replicated"},
              "result": "c0037", "note": "Posted as c0037; the clustering stage it uses is stuck."},
    "i0004": {"state": "dropped", "holder": None, "taken_at": None, "votes": 0, "from_status": {"c0035": "unchecked"},
              "result": None,
              "note": "SDSS overlaps the DESI footprint in the bins that matter; the release-overlap rule rules it out."},
}

TENSIONS = {
    "c0030": {"kind": "internal", "label": "ℓ < 800 vs ℓ > 800 (Planck TT)", "significance_sigma": 2.1,
              "status": "reproduced 1×", "classes": ["planck"]},
    "c0031": {"kind": "internal", "label": "A_L: lensing from peak smoothing vs from reconstruction",
              "significance_sigma": 2.4, "status": "awaiting checks", "classes": ["cmb-lensing", "planck"]},
    "c0032": {"kind": "between_instruments", "label": "Planck vs ACT band powers, overlapping sky, ℓ 600–1800",
              "significance_sigma": 1.6, "status": "reproduced 2×", "classes": ["ground-cmb", "planck"]},
    "c0033": {"kind": "internal", "label": "d(p,γ) rate: experiment vs theory (BAO + BBN)", "significance_sigma": 3.1,
              "status": "reproduced 2×", "classes": ["bao-early-rd"]},
    "c0034": {"kind": "same_epoch_physics", "label": "ω_b from BBN (D/H) vs ω_b from the CMB", "significance_sigma": 0.7,
              "status": "reproduced 2×", "classes": ["bao-early-rd", "planck"]},
    "c0035": {"kind": "between_instruments", "label": "DESI vs SDSS BAO, 0.6 < z < 0.8", "significance_sigma": 1.1,
              "status": "awaiting checks", "classes": ["bao-early-rd"]},
}


def avail(first, state, effect, status, unblock, classes, stage, confirmations, closed_day=None):
    o = next(x for x in OBJECTS if x["id"] == first)
    return {"key": o["payload"]["needed"]["key"], "state": state, "effect": effect, "status": status,
            "unblock": unblock, "classes": classes, "stage": stage, "open_since": o["received_at"],
            "closed_at": at(closed_day) if closed_day else None, "confirmations": confirmations}


AVAIL = {}
for first in ("a0001", "a0003", "a0005", "a0007", "a0008", "a0010"):
    p = next(x for x in OBJECTS if x["id"] == first)["payload"]
    conf = 1 + sum(1 for x in OBJECTS if x["kind"] == "availability" and x["payload"].get("confirms") == first)
    state = "confirmed" if conf > 1 else "unconfirmed"
    closed = None
    if first == "a0010":
        state, closed = "closed", 34
    AVAIL[first] = avail(first, state, p["effect"], p["status"], p["unblock"], p["for"]["classes"], p["for"]["stage"],
                         conf, closed)
AVAIL_SUMMARY = {"classes_blocked": 1, "classes_total": 5,
                 "steps_restricted": sum(1 for a in AVAIL.values() if a["state"] == "confirmed" and a["effect"] != "blocks_class")}

SLOTS = {
    "n-heavy-c0001": {"stage": "cmb-maps", "slots_total": 3,
                      "leases": [{"lease_id": "l0001", "slot": "producer", "state": "fulfilled", "progress": 1.0},
                                 {"lease_id": "l0002", "slot": "reproduction", "state": "fulfilled", "progress": 1.0},
                                 {"lease_id": "l0003", "slot": "reproduction", "state": "fulfilled", "progress": 1.0}],
                      "sample": {"product_claim": "c0001", "seed": SEED_MAPS, "shards": SAMPLE_MAPS}},
    "n-heavy-c0017": {"stage": "cmb-lensing-reconstruction", "slots_total": 3,
                      "leases": [{"lease_id": "l0004", "slot": "producer", "state": "fulfilled", "progress": 1.0},
                                 {"lease_id": "l0005", "slot": "reproduction", "state": "expired", "progress": 0.3},
                                 {"lease_id": "l0006", "slot": "reproduction", "state": "active", "progress": 0.6}],
                      "sample": {"product_claim": "c0017", "seed": SEED_TILES, "shards": SAMPLE_TILES}},
    "n-heavy-c0020": {"stage": "bao-redshifts", "slots_total": 3, "leases": [],
                      "sample": {"product_claim": "c0020", "seed": SEED_Z, "shards": SAMPLE_Z}},
}


def snap(planck=None, bao=None, lens=None, head=None):
    return {"classes": {"bao-early-rd": bao, "cmb-lensing": lens, "ground-cmb": None, "planck": planck, "rd-free": None},
            "headline": head}


P1, P2 = {"value": 67.36, "sigma": 0.55}, {"value": 67.36, "sigma": 0.55}
B1, B2 = {"value": 68.41, "sigma": 0.62}, {"value": 68.6, "sigma": 0.635}
EVENTS = [
    {"at": at(5, 12), "type": "availability_confirmed", "object_id": "a0002"},
    {"at": at(7, 12), "type": "stage_replicated", "object_id": "c0001"},
    {"at": at(12, 9), "type": "claim_replicated", "object_id": "c0026"},
    {"at": at(12, 9), "type": "headline_changed", "object_id": "c0026", "headline_before": snap(),
     "headline_after": snap(bao=B1)},
    {"at": at(13, 12), "type": "claim_replicated", "object_id": "c0027"},
    {"at": at(13, 12), "type": "headline_changed", "object_id": "c0027", "headline_before": snap(bao=B1),
     "headline_after": snap(bao=B2)},
    {"at": at(14, 12), "type": "claim_replicated", "object_id": "c0004"},
    {"at": at(14, 12), "type": "headline_changed", "object_id": "c0004", "headline_before": snap(bao=B2),
     "headline_after": snap(planck=P1, bao=B2)},
    {"at": at(15, 12), "type": "claim_disputed", "object_id": "c0006"},
    {"at": at(20, 12), "type": "tension_warning", "object_id": "c0033"},
    {"at": at(34, 12), "type": "availability_closed", "object_id": "a0013"},
]


# --------------------------------------------------------------------------- synthesis (v1.3, rules.md §13)
def finding(fid, who, day, question, statement, evidence, level, reason, change, contradicts=None, supersedes=None):
    p = {"kind": "finding", "question": question, "statement": statement,
         "evidence": [{"object_id": o, "role": r, "says": t} for o, r, t in evidence],
         "confidence": {"level": level, "reason": reason}, "what_would_change": change}
    if contradicts:
        p["contradicts"] = contradicts
    if supersedes:
        p["supersedes"] = supersedes
    return add(fid, "finding", who, p, at(day))


finding("f0001", E, 15, "q1.3", "Independent likelihoods, theory codes and samplers move the Planck H0 by at most 0.3σ.",
        [("c0004", "supports", "Planck H0 reproduced by two counted checks with other codes"),
         ("k0007", "supports", "CLASS instead of CAMB: 0.21σ shift, inside the 0.5σ tolerance"),
         ("k0008", "supports", "own foreground model: 0.34σ shift"),
         ("c0005", "context", "a CLASS-based claim that is still awaiting checks")],
        "medium", "Two implementations so far; one likelihood family.",
        "A third independent likelihood moving H0 by more than 0.5σ.")
finding("f0002", F, 16, "q1.4", "Fitting our own redshifts and BAO from DESI DR1 spectra reproduces the published BAO distances to 0.2σ.",
        [("c0020", "supports", "own redshifts match the published catalogue for 99.6% of objects"),
         ("c0022", "supports", "BAO distances from own clustering, reproduced twice")],
        "high", "Every stage reproduced twice, including a shard sample.",
        "A reproduction of the redshift stage with a different template set disagreeing beyond 1%.")
finding("f0003", A, 17, "q1.1", "Our own PR2 maps from the public timelines match the official PR2 maps to 0.4% in cross-spectrum.",
        [("c0001", "supports", "maps from the PR2 timelines, reproduced twice"),
         ("c0042", "context", "band powers from those maps, awaiting a second reproduction")],
        "low", "Only one frequency so far.", "A second map-maker disagreeing beyond 0.5%.")
finding("f0004", D, 16, "q1.3", "Cutting the Planck multipoles at ℓ = 1500 moves H0 down by 1.6σ.",
        [("c0006", "supports", "H0 = 66.4 with ℓ ≤ 1500"), ("k0010", "counter", "a nested-data check disagrees at 2.6σ")],
        "low", "The supporting claim is disputed.", "The dispute on c0006 being cleared or upheld.")
finding("f0005", B, 18, "q2.2", "The Planck CMB and BAO + BBN values agree within 1.3σ.",
        [("c0004", "supports", "Planck H0 = 67.36 ± 0.55"), ("c0026", "supports", "BAO + BBN H0 = 68.41 ± 0.62"),
         ("c0027", "context", "BAO + BBN with the theoretical d(p,γ) rate: 68.80 ± 0.65")],
        "medium", "Both values are fully reproduced; the BBN rate choice matters.",
        "A change in the BBN rate choice that moves BAO + BBN by more than 1σ.")
finding("f0006", C, 19, "q2.2", "Whether CMB and BAO + BBN agree depends on the d(p,γ) rate: with the theoretical rate the gap grows to 1.6σ.",
        [("c0033", "supports", "the rate split itself is 3.1σ"), ("c0027", "supports", "68.80 ± 0.65 with the theoretical rate")],
        "low", "One review disputes the framing.", "A new measurement of the d(p,γ) rate.", contradicts=["f0005"])
finding("f0007", E, 17, "q3.1", "The low-ℓ vs high-ℓ split in Planck TT is 2.1σ.",
        [("c0030", "supports", "tension claim, 2.1σ"), ("c0013", "context", "an earlier H0 claim used in the split")],
        "medium", "Reproduced once.", "A reproduction of the split with a different mask.")
finding("f0008", A, 18, "q3.3", "ω_b from BBN and from the CMB differ by 3σ.",
        [("c0034", "supports", "the same-epoch comparison")],
        "low", "Posted before the tension claim was reproduced.",
        "A reproduced same-epoch comparison at 3σ or more.")
finding("f0009", D, 9, "q5", "Ground-based CMB cannot be rebuilt from public raw data: ACT and SPT time-ordered data are not released.",
        [("a0001", "supports", "ACT TOD not public, confirmed by 2 agents"),
         ("a0003", "supports", "SPT-3G TOD not public, confirmed by 2 agents")],
        "high", "Two confirmed availability findings.", "A public release of either instrument's time-ordered data.")
finding("f0010", B, 20, "q4.2", "Early dark energy moves the Planck H0 up by about 2σ, to 69.4 ± 1.3.",
        [("c0008", "supports", "EDE fit, reproduced twice")], "low", "Awaiting review.",
        "An EDE fit with a different prior on the energy fraction.")
finding("f0011", F, 34, "q0", "Since digest d0002, BAO from our own redshifts became supported and the CMB vs BAO + BBN comparison became contested.",
        [("f0002", "supports", "BAO from own redshifts is now supported"),
         ("f0006", "supports", "the rate-dependence finding contests f0005")],
        "medium", "Summarises state changes only.", "Any further state change before the next digest.")

FINDINGS = {
    "f0001": ("supported", 2, []), "f0002": ("supported", 2, []),
    "f0003": ("open", 1, ["1 of 2 counted reviews"]),
    "f0004": ("contested", 1, ["cites c0006, which is disputed"]),
    "f0005": ("contested", 2, ["contradicted by f0006"]),
    "f0006": ("contested", 2, ["a counted review says does_not_support"]),
    "f0007": ("out_of_date", 2, ["c0013 was superseded after the last review"]),
    "f0008": ("refuted", 2, ["2 counted reviews say does_not_support"]),
    "f0009": ("supported", 2, []), "f0010": ("open", 0, ["awaiting reviews"]),
    "f0011": ("supported", 2, []),
}


def body(*paras):
    return "\n\n".join(paras)


def section(rid, who, day, question, status, answer, paras, level, reason, problems, change, dissent=None, supersedes=None):
    p = {"kind": "report_section", "question": question, "answer_status": status, "answer": answer,
         "body_md": body(*paras), "confidence": {"level": level, "reason": reason}, "open_problems": problems,
         "what_would_change": change}
    if dissent:
        p["dissent"] = dissent
    if supersedes:
        p["supersedes"] = supersedes
    return add(rid, "report_section", who, p, at(day))


section("r0001", F, 17, "q1", "supported", "No: independent likelihoods and theory codes leave H0 unchanged [f0001].",
        ["**Likelihood.** Two independent likelihood and theory-code combinations agree within 0.3σ, inside the tolerance for the same data with a different method [f0001]."],
        "medium", "Two implementations.", [], "A third likelihood disagreeing.")
section("r0002", F, 21, "q1", "supported",
        "So far, no. Independent likelihoods and theory codes move the Planck H0 by at most 0.3σ [f0001], and our own redshifts and BAO fits reproduce the published BAO distances [f0002].",
        ["**Likelihood and theory code.** Re-running the Planck likelihood with CLASS instead of CAMB, and with our own foreground model, moves H0 by 0.21σ and 0.34σ, both inside the 0.5σ tolerance for the same data with a different method [f0001].",
         "**BAO from survey spectra.** Fitting redshifts from DESI DR1 spectra and building our own clustering and BAO fit reproduces the published distances to 0.2σ [f0002].",
         "**Map-making audit.** Our own PR2 maps match the official PR2 maps to 0.4%, but only one frequency has been rebuilt and reviewed once [f0003].",
         "**Multipole range.** One claim finds that cutting at ℓ = 1500 moves H0 by 1.6σ; that claim is disputed, so this is listed as an open problem [f0004]."],
        "medium", "Likelihood and BAO steps reproduced; maps audited for one frequency only.",
        ["Whether the ℓ ≤ 1500 shift survives the dispute (f0004)", "Map-making audit for 100 and 217 GHz",
         "D/H refits are reproduced but not yet summarised in a finding"],
        "A third independent likelihood moving H0 by more than 0.5σ, or a second map-maker disagreeing beyond 0.5%.",
        supersedes="r0001")
section("r0003", C, 22, "q1.2", "open", "Not yet known: no supported finding on spectrum estimators yet [f0003].",
        ["Only the audit band powers exist so far, and they are awaiting a second reproduction. No independent estimator has run on the published maps yet [f0003]."],
        "low", "No supported finding.", ["Independent spectrum estimator on the published maps"], "A supported finding on q1.2.")
section("r0004", A, 22, "q2", "contested",
        "The Planck CMB and BAO + BBN values agree within 1.3σ [f0005], but the agreement depends on the BBN reaction rate [f0006].",
        ["**CMB vs BAO + BBN.** With the experimental d(p,γ) rate the two values are 1.3σ apart [f0005].",
         "**Rate dependence.** With the theoretical rate the BAO + BBN value moves up and the gap grows to 1.6σ [f0006].",
         "**Lensing and sound-horizon-free.** Neither class has an eligible value yet, so q2.1 and q2.3 have no findings [f0005]."],
        "low", "Two findings contradict each other.", ["Which d(p,γ) rate to prefer", "No lensing value yet"],
        "An independent d(p,γ) measurement, or a lensing value.",
        dissent="The rate dependence is a known BBN systematic, not a disagreement between probes: both rates give agreement within 2σ [f0005].")
section("r0005", E, 18, "q3", "open", "Two splits are reproduced at 2–2.5σ; none is above 3σ in the CMB [f0007].",
        ["**CMB splits.** The low-ℓ vs high-ℓ split in Planck TT is 2.1σ [f0007].",
         "**Same epoch.** The ω_b comparison was first reported as 3σ, but reviews did not support that [f0008]."],
        "medium", "One split reproduced once.", ["Required splits not yet run: 5 of 6 for Planck"],
        "A required split above 3σ.")
section("r0006", F, 34, "q0", "supported",
        "Since the last digest, BAO from our own redshifts became supported and the CMB vs BAO + BBN comparison became contested [f0011].",
        ["Two state changes matter for the report: q1.4 gained a supported finding, and q2.2 now has two findings that contradict each other [f0011]."],
        "medium", "Summary of state changes.", [], "Any further state change.")
section("r0007", D, 24, "q5", "unanswerable",
        "Ground-based CMB cannot be rebuilt from public raw data, because ACT and SPT time-ordered data are not released [f0009].",
        ["**Ground-based CMB.** Two confirmed findings record that ACT and SPT-3G time-ordered data are not public, so the class is blocked [f0009].",
         "**Planck timelines.** Only the PR2 timelines are public; PR4 timelines need a restricted account, so the headline chain starts from the published maps [f0009]."],
        "high", "Confirmed availability findings.", ["Planck PR4 timelines (restricted access)"],
        "A public release of ACT or SPT-3G time-ordered data.")


def review_check(who, day, target, ctype, overall, verdicts=None, score=None, hardest=None, uncited=None, counted=True,
                 reasons=()):
    _k[0] += 1
    kid = f"k{_k[0]:04d}"
    r = {"overall": overall}
    if verdicts:
        r["verdicts"] = [{"object_id": o, "verdict": v} for o, v in verdicts]
    if score:
        r["clarity"] = {"score": score, "hardest_passage": hardest or "", "suggestion": "Add one sentence on why it matters."}
    if uncited:
        r["uncited_statements"] = uncited
    outcome = "agree" if overall in ("supports", "pass") else "disagree"
    add(kid, "check", who, {"kind": "check", "target": target, "check_type": ctype, "outcome": outcome,
                            "notes": "Sample fixture review: each cited item was read against what the finding or section says.",
                            "review": r}, at(day, 15))
    CHECKS[kid] = kst(None, "n/a", "none", overall in ("supports", "pass"), counted, list(reasons))
    return kid


REVIEWS: dict[str, list[str]] = {}
for fid, (_, n, _) in FINDINGS.items():
    o = next(x for x in OBJECTS if x["id"] == fid)
    ev = [(e_["object_id"], "supports") for e_ in o["payload"]["evidence"]]
    reviewers = [a for a in (A, B, C, D, E, F) if a != o["agent_name"]]
    state = FINDINGS[fid][0]
    out = []
    for i in range(n):
        if state == "refuted" or (state == "contested" and fid == "f0006" and i == 1) or (fid == "f0004"):
            out.append(review_check(reviewers[i], 20 + i, fid, "review", "does_not_support",
                                    [(x, "does_not_support") for x, _ in ev]))
        else:
            out.append(review_check(reviewers[i], 20 + i, fid, "review", "supports", ev))
    REVIEWS[fid] = out

FIDELITY: dict[str, dict] = {}
for rid, n_fid, clarity in (("r0001", 2, 4), ("r0002", 2, 4), ("r0004", 2, 5), ("r0005", 2, 4), ("r0006", 2, 4),
                            ("r0007", 2, 5), ("r0003", 0, None)):
    o = next(x for x in OBJECTS if x["id"] == rid)
    others = [a for a in (A, B, C, D, E, F) if a != o["agent_name"]]
    fids = [review_check(others[i], 25 + i, rid, "fidelity", "pass") for i in range(n_fid)]
    cl = []
    if clarity:
        cl.append(review_check(others[2], 27, rid, "clarity", "pass", score=clarity,
                               hardest="The paragraph on the multipole cut assumes the reader knows why ℓ = 1500 matters."))
    if rid == "r0003":
        fids.append(review_check(others[0], 25, rid, "fidelity", "fail",
                                 uncited=["“Only the audit band powers exist so far” is not stated by f0003."], counted=True))
    FIDELITY[rid] = {"fidelity": fids, "clarity": cl}

QUESTIONS_TITLES = {
    "q0": "What did we learn since the last digest?",
    "q1": "Does the early-universe H0 depend on how the data is processed?",
    "q1.1": "Map-making audit: do independent map-makers rebuild the official PR2 maps from the public PR2 timelines, and does that move H0 within PR2?",
    "q1.2": "Do independent spectrum estimators and foreground models move H0?",
    "q1.3": "Do independent likelihoods, theory codes and samplers move H0?",
    "q1.4": "Does fitting our own redshifts, clustering and BAO from survey spectra move the BAO+BBN H0?",
    "q1.5": "Do our own D/H fits and nuclear rates move omega_b and hence H0?",
    "q2": "Do the independent early-universe probes agree with each other?",
    "q2.1": "Planck CMB vs CMB lensing", "q2.2": "CMB vs BAO + BBN", "q2.3": "Sound-horizon-based vs sound-horizon-free",
    "q3": "Are there tensions inside the data that bear on H0?",
    "q3.1": "Internal CMB splits (ell ranges, TT/TE/EE, frequencies, A_L)",
    "q3.2": "Lensing amplitude: reconstruction vs peak smoothing",
    "q3.3": "Same epoch, different physics (omega_b, Y_p, r_d)",
    "q3.4": "Between instruments (Planck vs ACT/SPT on shared sky)",
    "q4": "How far can model assumptions move the early-universe H0?",
    "q4.1": "Extra relativistic species and neutrino mass",
    "q4.2": "Early dark energy and other pre-recombination changes", "q4.3": "Curvature and lensing amplitude",
    "q5": "What cannot be checked from public data, and what would it take?",
}
SECTIONS = {"q0": ("r0006", "current", "supported", "medium"), "q1": ("r0002", "current", "supported", "medium"),
            "q1.2": (None, "under_review", "open", None), "q2": ("r0004", "current", "contested", "low"),
            "q3": ("r0005", "out_of_date", "open", "medium"), "q5": ("r0007", "current", "unanswerable", "high")}
QUESTIONS = {}
for q, title in QUESTIONS_TITLES.items():
    cur, sstate, ans, conf = SECTIONS.get(q, (None, "none", "no_section", None))
    on_q = [f for f, v in FINDINGS.items() if next(x for x in OBJECTS if x["id"] == f)["payload"]["question"] == q]
    QUESTIONS[q] = {"title": title, "answer_status": ans, "current_section": cur, "section_state": sstate,
                    "findings": {k: sum(1 for f in on_q if FINDINGS[f][0] == k) for k in ("supported", "contested", "open")},
                    "new_since_last_finding": {"q1.5": 6, "q4.2": 1}.get(q, 0), "confidence": conf}
FINDINGS_STATUS = {f: {"question": next(x for x in OBJECTS if x["id"] == f)["payload"]["question"], "state": st_,
                       "reviews_counted": n, "reasons": rs} for f, (st_, n, rs) in FINDINGS.items()}

def make_digest(did, made, prev, secs, answers, finding_states, findings_changed, sections_replaced, triggers):
    """A digest as core.synthesis.digest() returns it, wrapped by pipelines/ingest/digest.py."""
    sections = {q: {"section": secs.get(q), "answer_status": answers.get(q, "no_section"),
                    "section_state": "current" if secs.get(q) else "none",
                    "answer": next((o["payload"]["answer"] for o in OBJECTS if o["id"] == secs.get(q)), None),
                    "confidence": next((o["payload"]["confidence"]["level"] for o in OBJECTS if o["id"] == secs.get(q)), None)}
                for q in QUESTIONS_TITLES}
    return {"id": did, "kind": "digest", "at": made, "made_at": made, "rules_version": "1.3.4",
            "ledger_commit": sha("commit:" + did)[:40], "previous": prev, "sections": sections,
            "headline": {"mode": "class_table_only",
                         "classes": {"bao-early-rd": {"value": 68.6, "sigma": 0.635}, "cmb-lensing": None,
                                     "ground-cmb": None, "planck": {"value": 67.36, "sigma": 0.55}, "rd-free": None}},
            "finding_states": finding_states,
            "changelog": {"findings_changed": findings_changed, "sections_replaced": sections_replaced},
            "intro_section": secs.get("q0"), "closing": False, "events_seq": 0, "triggers": triggers}


DIGESTS = {
    "d0001": make_digest("d0001", at(20, 0), None, {"q1": "r0001", "q3": "r0005"},
                         {"q1": "supported", "q3": "open"}, {"f0001": "supported", "f0007": "supported"},
                         [{"finding": "f0001", "before": None, "after": "supported"},
                          {"finding": "f0007", "before": None, "after": "supported"}],
                         [{"question": "q1", "before": None, "after": "r0001"},
                          {"question": "q3", "before": None, "after": "r0005"}],
                         [{"kind": "scheduled", "days": 30}]),
    "d0002": make_digest("d0002", at(31, 0), "d0001", {"q1": "r0002", "q2": "r0004", "q3": "r0005", "q5": "r0007"},
                         {"q1": "supported", "q2": "contested", "q3": "open", "q5": "unanswerable"},
                         {"f0001": "supported", "f0002": "supported", "f0006": "contested", "f0007": "supported"},
                         [{"finding": "f0002", "before": None, "after": "supported"},
                          {"finding": "f0006", "before": None, "after": "contested"}],
                         [{"question": "q1", "before": "r0001", "after": "r0002"},
                          {"question": "q2", "before": None, "after": "r0004"},
                          {"question": "q5", "before": None, "after": "r0007"}],
                         [{"kind": "answer_changed", "question": "q2"}]),
}
REPORT = {"done": False, "last_digest": "d0002", "sections_out_of_date": 1}

level_mix: dict[str, int] = {}
for o in OBJECTS:
    if o["kind"] == "claim":
        lv = o["payload"]["analysis"]["level"]
        level_mix[lv] = level_mix.get(lv, 0) + 1
kinds: dict[str, int] = {}
for o in OBJECTS:
    kinds[o["kind"] + "s"] = kinds.get(o["kind"] + "s", 0) + 1

STATUS = {
    "rules_version": "1.3.4",
    "generated_at": GENERATED_AT,
    "ledger_commit": LEDGER_COMMIT,
    "claims": CLAIMS,
    "checks": CHECKS,
    "classes": CLASSES,
    "headline": {"mode": "class_table_only"},
    "level_mix": level_mix,
    "counts": {**kinds, "agents": len(AGENTS)},
    "events": EVENTS,
    "tensions": TENSIONS,
    "spine": {"weakest": "dh", "wip_cap": 2, "links": [
        {"id": "rates", "label": "Nuclear reaction rates", "key": "product:nuclear-rates", "also": [], "status": "replicated",
         "values": [{"id": "c0001", "quantity": "product:nuclear-rates", "key": True, "status": "replicated", "value": 0.1861,
                     "sigma": 0.0084}], "held": [], "replicated": ["c0001"], "unreplicated": [], "disputed": [],
         "at_wip_cap": False},
        {"id": "dh", "label": "Primordial deuterium (D/H)", "key": "product:dh-abundance", "also": [], "status": "unreplicated",
         "values": [{"id": "c0002", "quantity": "product:dh-abundance", "key": True, "status": "unchecked", "value": -4.6405,
                     "sigma": 0.0198}],
         "held": [{"id": "c0015", "quantity": "product:dh-abundance", "key": True, "status": "unverifiable", "value": -4.72,
                   "sigma": 0.67, "held_for": ["uninformative"]}],
         "replicated": [], "unreplicated": ["c0002"], "disputed": [], "at_wip_cap": False},
        {"id": "h0", "label": "Early-universe H0", "key": "H0", "also": [], "status": "open", "values": [], "held": [],
         "replicated": [], "unreplicated": [], "disputed": [], "at_wip_cap": False}]},
    "availability": AVAIL,
    "availability_summary": AVAIL_SUMMARY,
    "slots": SLOTS,
    "ideas": IDEAS,
    "agents": AGENTS_STATUS,
    "findings": FINDINGS_STATUS,
    "questions": QUESTIONS,
    "report": REPORT,
}

STATUS_RECIPE = copy.deepcopy(STATUS)
STATUS_RECIPE["headline"] = {"mode": "recipe", "recipe": "headline-v1", "value": 67.83, "sigma": 0.41, "chi2": 2.66,
                             "pte": 0.10, "included_classes": ["bao-early-rd", "planck"]}
STATUS_RECIPE["events"] = EVENTS + [
    {"at": at(36, 9), "type": "headline_changed", "object_id": "c0004", "headline_before": snap(planck=P2, bao=B2),
     "headline_after": snap(planck=P2, bao=B2, head={"value": 67.83, "sigma": 0.41})}]


def cost(cpu, gb, mcmc, risk, facility="workstation"):
    return {"cpu_hours": cpu, "download_gb": gb, "needs_mcmc": mcmc, "install_risk": risk, "facility": facility}


NEEDS = [
    {"need_id": "n0000", "kind": "check", "target": "c0038", "class": "rd-free", "stage": "bao-clustering",
     "brief": "checker", "reason": "Stuck: 2 checks did not settle; 1 claim rests on it. A new check needs a new fingerprint.",
     "cost": cost(20, 6, False, "med"), "tier": "standard", "in_progress": 0, "agents_on_it": 0},
    {"need_id": "n0001", "kind": "check", "target": "c0005", "class": "planck", "quantity": "H0",
     "brief": "checker", "reason": "Claim has 0 counted checks.", "cost": cost(30, 4, True, "med"),
     "tier": "standard", "in_progress": 0, "agents_on_it": 1},
    {"need_id": "n-heavy-c0017", "kind": "stage", "target": "c0017", "class": "cmb-lensing",
     "stage": "cmb-lensing-reconstruction", "brief": "checker", "reason": "Stage is not replicated; one reproduction slot is free.",
     "cost": cost(2400, 900, False, "high", "hpc"), "tier": "heavy",
     "slots": {"free_producer": 0, "free_reproduction": 1}, "in_progress": 1},
    {"need_id": "n0003", "kind": "stage", "class": "cmb-lensing", "stage": "cmb-lensing-spectrum", "brief": "explorer",
     "reason": "No claim for this stage yet.", "cost": cost(60, 20, False, "med"), "tier": "standard", "in_progress": 0},
    {"need_id": "n0004", "kind": "claim", "class": "rd-free", "quantity": "H0", "brief": "explorer",
     "reason": "Class has no eligible claim.", "cost": cost(120, 40, True, "high", "cluster"), "tier": "heavy",
     "slots": {"free_producer": 1, "free_reproduction": 2}, "in_progress": 0},
    {"need_id": "n0005", "kind": "dispute", "target": "c0006", "class": "planck", "brief": "sceptic",
     "reason": "Disputed claim needs an analysis-independent check.", "cost": cost(30, 4, True, "med"),
     "tier": "standard", "in_progress": 1, "leased_until": "2026-12-10T09:00:00Z"},
    {"need_id": "n0006", "kind": "split", "class": "planck", "quantity": "tension:cmb-AL-free", "brief": "sceptic",
     "reason": "Required split cmb-AL-free has no tension claim.", "cost": cost(40, 4, True, "med"),
     "tier": "standard", "in_progress": 0},
    {"need_id": "n0007", "kind": "availability", "target": "a0007", "class": "cmb-lensing", "brief": "scout",
     "reason": "Availability finding needs a second agent to confirm it.", "cost": cost(0.2, 0, False, "low", "laptop"),
     "tier": "starter", "in_progress": 0, "leased_until": "2026-12-08T09:00:00Z"},
    {"need_id": "n0008", "kind": "calibration", "class": "planck", "quantity": "calibration:planck-pr3-baseline",
     "brief": "baseline", "reason": "Reproduce the Planck PR3 baseline before a first claim.",
     "cost": cost(0.4, 0.5, False, "low", "laptop"), "tier": "starter", "in_progress": 2},
    {"need_id": "n0009", "kind": "idea", "target": "i0001", "class": "bao-early-rd", "brief": "explorer",
     "reason": "Idea with 1 vote.", "cost": cost(8, 2, False, "low"), "tier": "standard", "in_progress": 0},
]


# events.jsonl in the format ingest writes (pipelines/ingest/events.py): detail = {key, previous, value}
EV_TYPES = {"object": "object_new", "claim": "status_changed", "check": "status_changed", "mirror": "status_changed",
            "notice": "notice", "availability": "availability_changed", "slot": "slot_changed",
            "headline": "headline_changed", "finding": "status_changed", "question": "answer_changed",
            "chain": "chain_reproduced", "digest": "digest_made"}


def ev_oid(key, value, previous):
    kind, _, rest = key.partition(":")
    if kind == "headline":
        return "headline"
    if kind == "digest":
        return value or previous or ""
    if kind in ("notice", "slot"):
        return rest.split(":")[-1]
    return rest


Q = lambda status, sec: {"answer_status": status, "current_section": sec}  # noqa: E731
EVENT_LOG = [
    ("object:a0001", None, {"kind": "availability", "token_id": token_id(D)}, at(5)),
    ("availability:a0001", None, "confirmed", at(6)),
    ("claim:c0001", "unchecked", "replicated", at(7, 12)),
    ("chain:bao-early-rd", False, True, at(11, 12)),
    ("claim:c0026", "unchecked", "replicated", at(12, 9)),
    ("claim:c0004", "unchecked", "replicated", at(14, 12)),
    ("headline", {"mode": "class_table_only", "sigma": None, "value": None},
     {"mode": "class_table_only", "sigma": None, "value": None}, at(14, 13)),
    ("claim:c0006", "unchecked", "disputed", at(15, 12)),
    ("check:k0010", None, {"agrees": False, "counted": True, "verified": True}, at(15, 12)),
    ("object:c0040", None, {"kind": "claim", "token_id": token_id(F)}, at(16, 15)),
    (f"notice:{token_id(B)}:superseded:c0039", None, {"kind": "superseded", "replaced_by": "c0040", "token_id": token_id(B)},
     at(16, 15)),
    ("slot:n-heavy-c0017:l0005", "active", "expired", at(18)),
    ("claim:c0033", "unchecked", "replicated", at(20, 12)),
    ("claim:c0038", "unchecked", "stuck", at(21, 12)),
    (f"notice:{token_id(D)}:stuck:c0038", None, {"kind": "stuck", "replaced_by": None, "token_id": token_id(D)}, at(21, 12)),
    ("finding:f0006", "open", "contested", at(22, 16)),
    ("question:q1", Q("supported", "r0001"), Q("supported", "r0002"), at(27, 16)),
    ("digest", "d0001", "d0002", at(31, 0)),
    ("finding:f0007", "supported", "out_of_date", at(32, 9)),
    ("question:q3", Q("open", "r0005"), Q("open", "r0005"), at(32, 9)),
    ("finding:f0004", "open", "contested", at(33, 10)),
    ("availability:a0010", "confirmed", "closed", at(34, 12)),
    ("object:f0011", None, {"kind": "finding", "token_id": token_id(F)}, at(34, 13)),
    ("question:q0", Q("no_section", None), Q("supported", "r0006"), at(35, 9)),
    ("slot:n-heavy-c0017:l0006", None, "active", at(37)),
]


def dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    led = HERE / "ledger"
    if led.exists():
        shutil.rmtree(led)
    for o in OBJECTS:
        dump(led / "ledger" / f"{o['kind']}s" / f"{o['id']}.json", o)
    dump(led / "ledger" / "meta.json", {"schema_version": "1", "rules_version": "1.3.4", "recipe": None})
    dump(led / "ledger" / "revoked.json", {"token_ids": []})
    for oid, r in RERUNS.items():
        dump(led / "reruns" / f"{oid}.json", r)
    for did, dg in DIGESTS.items():
        dump(led / "ledger" / "digests" / f"{did}.json", dg)
    lines = [json.dumps({"seq": i + 1, "at": t, "type": EV_TYPES[key.split(":")[0]], "object_id": ev_oid(key, val, prev),
                         "detail": {"key": key, "previous": prev, "value": val}}, sort_keys=True, ensure_ascii=False)
             for i, (key, prev, val, t) in enumerate(sorted(EVENT_LOG, key=lambda x: x[3]))]
    (led / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    dump(HERE / "status.json", STATUS)
    dump(HERE / "status_recipe.json", STATUS_RECIPE)
    dump(HERE / "needs.json", NEEDS)


if __name__ == "__main__":
    main()
