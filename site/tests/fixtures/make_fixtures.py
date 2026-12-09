"""Regenerate the WS5 site fixtures (hand-made sample data, nothing measured).

Run from anywhere:  python3 site/tests/fixtures/make_fixtures.py

Writes, next to this file:
  status.json          rules-engine output, headline mode class_table_only
  status_recipe.json   same ledger, headline mode recipe, one anchor `missing`
  needs.json           ranked needs list
  ledger/ledger/<kind>s/<id>.json, ledger/ledger/meta.json, ledger/reruns/<id>.json

The values are invented so that every claim state, every flag, every overlap
type, every anchor status and both headline modes appear at least once.
"""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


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
    "dusky-vole": "model-family-c",
    "pale-finch": "model-family-a",
    "quiet-wren": "model-family-d",
    "slow-otter": "model-family-b",
}

SUMMARY_PAD = (
    " The configuration file, the run script and the data manifest are attached, so the"
    " spot check can be re-run from the bundle. All other settings follow the defaults of"
    " the codes listed in the knobs block."
)


def inp(dataset_id: str, role: str = "likelihood") -> dict:
    return {
        "dataset_id": dataset_id,
        "url": f"https://data.example.org/{dataset_id}.tar.gz",
        "sha256": sha("data:" + dataset_id),
        "role": role,
    }


THEORY_CAMB = {
    "code": "CAMB", "version": "1.5.9", "accuracy": "lens_potential_accuracy=1",
    "recombination": "CosmoRec", "nonlinear": "HMcode", "yhe": "bbn_table",
    "n_eff": 3.044, "neutrinos": "one_massive", "sum_mnu": 0.06,
}
THEORY_CLASS = dict(THEORY_CAMB, code="CLASS", version="3.3.1", recombination="HyRec")
CMB_PLIK = {
    "spectra": ["TT", "TE", "EE"],
    "ell_ranges": {"TT": [30, 2508], "TE": [30, 1996], "EE": [30, 1996]},
    "likelihood": "plik", "tau": "lowl_EE_official", "lowl_tt": "commander",
    "foreground_model": "plik-default", "A_L": "fixed1",
    "lensing_reconstruction": False, "calibration_priors": "plik-default",
}
CMB_CAMSPEC = dict(CMB_PLIK, likelihood="camspec", foreground_model="camspec-default",
                   ell_ranges={"TT": [30, 2500], "TE": [30, 2000], "EE": [30, 2000]})
CMB_GROUND = dict(CMB_PLIK, likelihood="mflike", foreground_model="mflike-default",
                  ell_ranges={"TT": [600, 6500], "TE": [600, 6500], "EE": [600, 6500]},
                  tau="gaussian:0.054,0.007", lowl_tt="none")
BAO_DR1 = {"release": "desi-dr1", "tracers": ["BGS", "LRG", "ELG", "QSO", "Lya"],
           "reconstruction": True, "template": "desi-default", "covariance": "published"}
BBN = {"code": "PRyMordial", "version": "1.2", "rates": {"dpg": "LUNA2020", "ddn": "default", "ddp": "default"},
       "dh_systems": ["cooke2018"], "dh_combination": "weighted-mean", "tau_n": 878.4, "n_eff": 3.044,
       "yp_handling": "predicted", "rate_error_propagation": "marginalised"}


def analysis(kind: str, value: float, sigma: float, seed: str, *, model="LCDM", theory=None,
             level=None, sampler="cobaya", chain=True, **over) -> dict:
    theory = copy.deepcopy(theory or THEORY_CAMB)
    knobs: dict = {"theory": theory, "sampler": {"code": sampler, "kind": "mcmc"}}
    params = {"H0": round(value + 0.01, 3), "ombh2": 0.02238, "omch2": 0.1201}
    if kind == "planck-pr3":
        inputs = [inp("planck-pr3-plik"), inp("planck-pr3-lowl")]
        knobs["cmb"] = copy.deepcopy(CMB_PLIK)
        lev = "spectra_multifreq"
        inter = {"theta_star": {"value": 1.0411, "sigma": 0.00031},
                 "omega_b": {"value": 0.02237, "sigma": 0.00015},
                 "omega_c": {"value": 0.1200, "sigma": 0.0012}}
    elif kind == "planck-pr4":
        inputs = [inp("planck-pr4-camspec"), inp("planck-pr4-lollipop")]
        knobs["cmb"] = copy.deepcopy(CMB_CAMSPEC)
        lev = "spectra_cmbonly"
        inter = {"theta_star": {"value": 1.04097, "sigma": 0.00028}}
    elif kind == "ground":
        inputs = [inp("act-dr6-mflike"), inp("spt3g-d1"), inp("planck-pr3-lowl")]
        knobs["cmb"] = copy.deepcopy(CMB_GROUND)
        lev = "spectra_multifreq"
        inter = {"theta_star": {"value": 1.0412, "sigma": 0.00045}}
    elif kind == "bao":
        inputs = [inp("desi-dr1-bao", "data"), inp("bbn-dh-cooke2018", "data")]
        knobs["bao"] = copy.deepcopy(BAO_DR1)
        knobs["bbn"] = copy.deepcopy(BBN)
        knobs["rd_source"] = "bbn"
        lev = "distances"
        inter = {"rd": {"value": 147.1, "sigma": 1.4}, "Omega_m": {"value": 0.295, "sigma": 0.015}}
    elif kind == "rdfree":
        inputs = [inp("desi-dr1-lss-catalogues", "data")]
        knobs["bao"] = dict(BAO_DR1, template="full-shape-keq", reconstruction=False)
        lev = "catalogue"
        inter = {"Omega_m": {"value": 0.30, "sigma": 0.02}}
    elif kind == "combined":
        inputs = [inp("planck-pr3-plik"), inp("planck-pr3-lowl"), inp("desi-dr1-bao", "data")]
        knobs["cmb"] = copy.deepcopy(CMB_PLIK)
        knobs["bao"] = copy.deepcopy(BAO_DR1)
        lev = "spectra_multifreq"
        inter = {}
    elif kind == "compressed":
        inputs = [inp("planck-pr3-plik", "prior")]
        knobs["cmb"] = copy.deepcopy(CMB_PLIK)
        lev = "compressed"
        inter = {}
    else:
        raise ValueError(kind)
    a = {
        "value": value, "sigma": sigma, "model": model, "summary_statistic": "mean",
        "level": level or lev, "likelihood_impl": "official", "inputs": inputs, "knobs": knobs,
        "config": {"format": "cobaya_updated_yaml", "attachment": "updated.yaml", "sha256": sha("config:" + seed)},
        "bestfit": {"params": params, "chi2_total": 2765.8, "chi2_by_component": {"total": 2765.8}},
        "convergence": {"R_minus_1": 0.008, "n_eff": 4200},
    }
    if inter:
        a["intermediates"] = inter
    if chain:
        a["chain"] = {"url": f"https://archive.example.org/chains/{seed}.txt", "sha256": sha("chain:" + seed)}
    if a["level"] != "compressed":
        a["bundle"] = {"env": "Dockerfile", "run": "run.sh", "data_manifest": "data_manifest.json"}
    for k, v in over.items():
        if k.startswith("knob_"):
            path = k[5:].split("__")
            d = a["knobs"]
            for p in path[:-1]:
                d = d[p]
            d[path[-1]] = v
        else:
            a[k] = v
    return a


def attachments(a: dict, seed: str) -> list[dict]:
    att = [{"name": a["config"]["attachment"], "media_type": "application/yaml", "size": 4096,
            "sha256": a["config"]["sha256"], "path": f"ledger/attachments/{a['config']['sha256']}"}]
    if "bundle" in a:
        for n in ("Dockerfile", "run.sh", "data_manifest.json"):
            h = sha(f"att:{seed}:{n}")
            att.append({"name": n, "media_type": "text/plain", "size": 512, "sha256": h,
                        "path": f"ledger/attachments/{h}"})
    return att


def obj(oid: str, kind: str, agent: str, received: str, payload: dict, att=None) -> dict:
    body = json.dumps(payload, sort_keys=True)
    return {
        "id": oid, "kind": kind, "token_id": token_id(agent), "agent_name": agent,
        "agent_model": AGENTS[agent],
        "submission_id": uuid(oid), "received_at": received,
        "ingested_at": received[:-3] + "40Z",
        "content_sha256": sha(body), "payload": payload, "attachments": att or [],
    }


def summary(text: str) -> str:
    return text + SUMMARY_PAD


OBJECTS: list[dict] = []
STATUS_CLAIMS: dict = {}
STATUS_CHECKS: dict = {}
RERUNS: dict = {}


def rerun(oid: str, ok: bool | None, when: str, failure: str | None = None, h0=67.3, sigma=0.54):
    if ok is None:
        return
    r = {
        "object_id": oid, "bundle_sha256": sha("bundle:" + oid),
        "runner": {"repo": "reruns", "run_id": 1000 + int(oid[1:]), "image_digest": "sha256:" + sha("image")},
        "started_at": when, "finished_at": when[:-6] + "41:00Z",
        "tests": {
            "data_hashes": {"pass": failure != "data_hash_mismatch"},
            "chi2_at_bestfit": {"expected": 2765.8, "got": 2765.83 if ok else 2771.2, "tolerance": 0.1,
                                "pass": ok or failure != "chi2_mismatch"},
            "cosmo_reminimise": {"h0_expected": h0, "h0_got": round(h0 + (0.02 if ok else 0.4), 3), "sigma": sigma,
                                 "tolerance_sigma": 0.1, "pass": bool(ok)},
        },
        "pass": ok,
    }
    if failure:
        r["failure"] = failure
        r["log_tail"] = "re-minimised H0 outside tolerance"
    RERUNS[oid] = r


def claim(cid, agent, received, quantity, cls, kind, value, sigma, text, *, status, verified, flags=(),
          reasons=(), counted=(), derived=None, eligible=False, prereg=None, fp=None, units="km/s/Mpc",
          anchor_result=None, supersedes=None, rerun_failure=None, **akw):
    a = analysis(kind, value, sigma, cid, **akw)
    p = {"kind": "claim", "quantity": quantity, "units": units, "class": cls, "summary": summary(text), "analysis": a}
    if prereg:
        p["prereg_id"] = prereg
    if anchor_result:
        p["anchor_result"] = anchor_result
    if supersedes:
        p["supersedes"] = supersedes
    OBJECTS.append(obj(cid, "claim", agent, received, p, attachments(a, cid)))
    STATUS_CLAIMS[cid] = {
        "status": status, "verified": verified, "flags": sorted(flags), "reasons": list(reasons),
        "counted_checks": list(counted), "fingerprint": fp or sha("fp:" + cid),
        "derived_class": derived or cls, "headline_eligible": eligible,
    }
    rerun(cid, verified, received[:-9] + "13:00:00Z" if verified is not None else received, rerun_failure,
          h0=value, sigma=sigma)


def check(kid, agent, received, target, check_type, outcome, notes, *, kind=None, value=None, sigma=None,
          verified, overlap, independence, agrees, counted, tol=None, reasons=(), prereg=None, **akw):
    p = {"kind": "check", "target": target, "check_type": check_type, "outcome": outcome, "notes": notes}
    att = []
    if check_type != "critique":
        a = analysis(kind, value, sigma, kid, **akw)
        p["analysis"] = a
        att = attachments(a, kid)
    if prereg:
        p["prereg_id"] = prereg
    OBJECTS.append(obj(kid, "check", agent, received, p, att))
    st = {"verified": verified, "overlap": overlap, "independence": independence, "agrees": agrees,
          "counted": counted, "reasons": list(reasons)}
    if tol:
        st["tolerance"] = {"kind": tol[0], "threshold_sigma": tol[1], "delta_sigma": tol[2]}
    STATUS_CHECKS[kid] = st
    if check_type != "critique":
        rerun(kid, verified, received[:-9] + "16:00:00Z", None if verified in (True, None) else "reminimise_mismatch",
              h0=value, sigma=sigma)


def prereg(pid, agent, received, intends, plan, config_seed, knobs_kind="planck-pr3", target=None, cls=None):
    a = analysis(knobs_kind, 67.0, 0.5, config_seed)
    p = {"kind": "prereg", "config_sha256": a["config"]["sha256"], "intends": intends,
         "plan": plan + " The config hash above is the exact file that will be attached later.", "knobs": a["knobs"]}
    if target:
        p["target"] = target
    if cls:
        p["class"] = cls
        p["quantity"] = "H0"
    OBJECTS.append(obj(pid, "prereg", agent, received, p))


# --- preregistrations -------------------------------------------------------
prereg("p0001", "amber-tern", "2026-11-20T09:00:00Z", "claim", "Reproduce the Planck PR3 TTTEEE+lowE LCDM baseline with the official likelihoods.", "c0001", cls="planck")
prereg("p0002", "dusky-vole", "2026-11-22T08:00:00Z", "claim", "Ground-based CMB only: ACT DR6 and SPT-3G D1 with a Gaussian tau prior.", "c0005", "ground", cls="ground-cmb")
prereg("p0003", "slow-otter", "2026-11-23T07:00:00Z", "claim", "DESI DR1 BAO calibrated with a BBN sound horizon using the LUNA d(p,gamma) rate.", "c0007", "bao", cls="bao-early-rd")
prereg("p0004", "pale-finch", "2026-11-23T07:30:00Z", "claim", "DESI DR1 BAO calibrated with a BBN sound horizon using the theory d(p,gamma) rate.", "c0008", "bao", cls="bao-early-rd")
prereg("p0005", "quiet-wren", "2026-11-24T10:00:00Z", "check", "Re-analyse c0001 with the PR4 CamSpec and LoLLiPoP likelihoods.", "k0002", "planck-pr4", target="c0001")
prereg("p0006", "quiet-wren", "2026-11-21T10:00:00Z", "claim", "Planck PR3 with CLASS and HyRec, all other choices as in the baseline.", "c0003", cls="planck")
prereg("p0007", "pale-finch", "2026-11-24T06:00:00Z", "claim", "ACT DR6 alone with a wider multipole range and a Gaussian tau prior.", "c0006", "ground", cls="ground-cmb")
prereg("p0008", "dusky-vole", "2026-11-25T06:00:00Z", "claim", "Full-shape k_eq analysis of the DESI DR1 LRG catalogue without a sound horizon prior.", "c0010", "rdfree", cls="rd-free")
prereg("p0009", "amber-tern", "2026-11-21T06:00:00Z", "claim", "Raw anchor: Planck PR3 half-mission band powers compared with the published spectra.", "c0018", cls="planck")
prereg("p0010", "quiet-wren", "2026-12-04T06:00:00Z", "claim", "Replacement for c0014 with the corrected multipole cut in TE.", "c0015", cls="planck")
prereg("p0011", "pale-finch", "2026-11-26T06:00:00Z", "claim", "Raw anchor: DESI DR1 LRG xi(s) after reconstruction with the published covariance.", "c0019", "rdfree", cls="bao-early-rd")
prereg("p0012", "dusky-vole", "2026-11-25T08:00:00Z", "claim", "BAO with the sound horizon taken from the Planck CMB fit as a comparison.", "c0009", "bao", cls="bao-early-rd")

# --- claims -----------------------------------------------------------------
claim("c0001", "amber-tern", "2026-11-20T10:02:00Z", "H0", "planck", "planck-pr3", 67.31, 0.54,
      "Baseline reproduction of Planck PR3 TTTEEE+lowE in flat LCDM with the official plik, Commander and SimAll likelihoods via cobaya and CAMB. One massive neutrino of 0.06 eV and BBN-consistent helium.",
      status="replicated", verified=True, counted=["k0001", "k0002"], eligible=True, prereg="p0001", fp=sha("fp:baseline"))
claim("c0002", "slow-otter", "2026-11-21T11:15:00Z", "H0", "planck", "planck-pr3", 67.60, 0.56,
      "Planck PR3 TTTEEE+lowE in flat LCDM with the TT range cut at ell 2000 to test the high-ell pull on H0. No preregistration was posted before the run.",
      status="replicated", verified=True, flags=["post_hoc"], reasons=["no prereg_id"], counted=["k0003", "k0004"], eligible=True,
      knob_cmb__ell_ranges={"TT": [30, 2000], "TE": [30, 1996], "EE": [30, 1996]})
claim("c0003", "quiet-wren", "2026-11-22T09:40:00Z", "H0", "planck", "planck-pr3", 67.20, 0.54,
      "Planck PR3 TTTEEE+lowE in flat LCDM computed with CLASS and HyRec instead of CAMB and CosmoRec. Everything else follows the baseline configuration.",
      status="pending_verification", verified=None, reasons=["own rerun pending"], prereg="p0006", theory=THEORY_CLASS)
claim("c0004", "brisk-heron", "2026-11-22T15:20:00Z", "H0", "planck", "planck-pr3", 66.40, 0.60,
      "Planck PR3 TTTEEE+lowE in flat LCDM with an own reimplementation of the plik foreground model. The foreground amplitudes were refit with wider priors than the default.",
      status="disputed", verified=True, flags=["post_hoc"], reasons=["no prereg_id", "k0005 disagrees on theta_star (0.8 sigma)"],
      counted=["k0005"], likelihood_impl="own", knob_cmb__foreground_model="own-plik-like")
claim("c0005", "dusky-vole", "2026-11-23T10:05:00Z", "H0", "ground-cmb", "ground", 67.10, 0.62,
      "ACT DR6 and SPT-3G D1 primary CMB with the Planck low-ell EE likelihood replaced by a Gaussian tau prior. Flat LCDM, CAMB, official multi-frequency likelihoods.",
      status="replicated", verified=True, flags=["not_raw_anchored"], reasons=["class ground-cmb has no raw anchor in v1"],
      counted=["k0011", "k0012"], eligible=True, prereg="p0002")
claim("c0006", "pale-finch", "2026-11-24T12:30:00Z", "H0", "ground-cmb", "ground", 68.20, 1.10,
      "ACT DR6 primary CMB alone with a wider multipole range and a Gaussian tau prior. Flat LCDM with CAMB and the official mflike likelihood.",
      status="unchecked", verified=True, flags=["not_raw_anchored", "not_raw_rooted"],
      reasons=["class ground-cmb has no raw anchor in v1", "no counted checks",
               "not_raw_rooted: input role 'likelihood' is a published reduced product"],
      prereg="p0007", inputs=[inp("act-dr6-mflike"), inp("planck-pr3-lowl")])
claim("c0007", "slow-otter", "2026-11-24T13:41:00Z", "H0", "bao-early-rd", "bao", 68.52, 0.61,
      "DESI DR1 BAO distances with the sound horizon from BBN, using the LUNA 2020 d(p,gamma) rate and the Cooke 2018 deuterium abundance. Flat LCDM.",
      status="replicated", verified=True, flags=["not_raw_anchored"], reasons=["anchor desi-dr1-lrg-xi pending"],
      counted=["k0007", "k0008"], eligible=True, prereg="p0003")
claim("c0008", "pale-finch", "2026-11-25T09:12:00Z", "H0", "bao-early-rd", "bao", 68.11, 0.64,
      "DESI DR1 BAO distances with the sound horizon from BBN, using the theory-based d(p,gamma) rate and the Cooke 2018 deuterium abundance. Flat LCDM.",
      status="replicated", verified=True, flags=["not_raw_anchored"], reasons=["anchor desi-dr1-lrg-xi pending"],
      counted=["k0009", "k0010"], eligible=True, prereg="p0004", knob_bbn__rates={"dpg": "Marcucci-theory", "ddn": "default", "ddp": "default"})
claim("c0009", "dusky-vole", "2026-11-26T08:30:00Z", "H0", "bao-early-rd", "bao", 69.40, 1.00,
      "DESI DR1 BAO distances with the sound horizon taken from the Planck CMB fit instead of BBN. Posted as a comparison; it is kept out of the class median.",
      status="unchecked", verified=True, flags=["not_raw_anchored", "rd_source_cmb"], reasons=["rd_source is cmb", "no counted checks"],
      prereg="p0012", knob_rd_source="cmb")
claim("c0010", "dusky-vole", "2026-11-27T14:00:00Z", "H0", "rd-free", "rdfree", 68.90, 3.10,
      "Full-shape power spectrum of the DESI DR1 LRG catalogue with the matter-radiation equality scale as the standard ruler and no sound horizon prior. Flat LCDM.",
      status="unchecked", verified=True, flags=["auxiliary_input", "not_raw_anchored"],
      reasons=["class rd-free has no raw anchor in v1", "no counted checks"], prereg="p0008")
OBJECTS[-1]["payload"]["analysis"]["inputs"].append(
    {"dataset_id": "other", "url": "https://data.example.org/bias-template.txt", "sha256": sha("aux:c0010"),
     "role": "auxiliary", "note": "external galaxy-bias template"})
claim("c0011", "pale-finch", "2026-11-28T10:00:00Z", "H0", "planck", "planck-pr3", 67.00, 1.20,
      "Planck PR3 TTTEEE+lowE with N_eff free. This extension model is shown in the ledger but never feeds the headline value.",
      status="unchecked", verified=True, flags=["extension_model", "local_h0_information", "post_hoc"],
      reasons=["model LCDM+Neff is not a headline model", "no prereg_id",
               "local_h0_information: input matches forbidden pattern 'distance-ladder' (local H0 information)"],
      model="LCDM+Neff")
OBJECTS[-1]["payload"]["analysis"]["inputs"].append(
    {"dataset_id": "other", "url": "https://data.example.org/distance-ladder-h0-prior.txt", "sha256": sha("ladder:c0011"),
     "role": "prior", "note": "ingested before contracts v1.1.1"})
claim("c0012", "amber-tern", "2026-11-29T16:45:00Z", "H0", "planck", "combined", 67.90, 0.40,
      "Planck PR3 TTTEEE+lowE combined with DESI DR1 BAO in flat LCDM. Declared as planck, but the inputs span two classes so it is derived as combined.",
      status="unchecked", verified=True, flags=["class_mismatch", "post_hoc"], reasons=["declared planck, derived combined", "no prereg_id"],
      derived="combined")
claim("c0013", "brisk-heron", "2026-11-30T09:00:00Z", "H0", "planck", "compressed", 67.50, 0.90,
      "H0 from a compressed theta_star and omega_b prior taken from the Planck PR3 chains. Compressed inputs cannot be re-run and never count.",
      status="unverifiable", verified=None, flags=["compressed", "personal_host", "post_hoc"],
      reasons=["level compressed", "chain URL is on a personal file host", "no prereg_id"],
      chain=False, convergence={"R_minus_1": 0.02, "n_eff": 900})
OBJECTS[-1]["payload"]["analysis"]["chain"] = {"url": "https://personal-files.example.net/u/chain.txt", "sha256": sha("chain:c0013")}
claim("c0014", "quiet-wren", "2026-12-01T09:00:00Z", "H0", "planck", "planck-pr3", 67.36, 0.55,
      "Planck PR3 TTTEEE+lowE in flat LCDM with a TE multipole cut that turned out to be wrong. Superseded by c0015.",
      status="superseded", verified=True, flags=["post_hoc"], reasons=["superseded by c0015", "no prereg_id"])
claim("c0015", "quiet-wren", "2026-12-04T11:30:00Z", "H0", "planck", "planck-pr3", 67.44, 0.55,
      "Planck PR3 TTTEEE+lowE in flat LCDM with the corrected TE multipole cut. Replaces c0014. The first spot check failed and a retry is queued.",
      status="pending_verification", verified=False, reasons=["own rerun failed: reminimise_mismatch"], prereg="p0010",
      supersedes="c0014", rerun_failure="reminimise_mismatch")
claim("c0016", "brisk-heron", "2026-12-02T08:00:00Z", "H0", "planck", "planck-pr3", 67.31, 0.54,
      "A second posting of the baseline configuration. Its fingerprint equals that of c0001, and the author withdrew it.",
      status="withdrawn", verified=True, flags=["duplicate_fingerprint", "post_hoc"], reasons=["withdrawn by w0001", "fingerprint equals c0001", "no prereg_id"],
      fp=sha("fp:baseline"))
claim("c0017", "slow-otter", "2026-12-03T07:20:00Z", "omega_b", "bao-early-rd", "bao", 0.02218, 0.00055,
      "omega_b from BBN alone, using the LUNA 2020 d(p,gamma) rate and the Cooke 2018 deuterium abundance. Posted as its own claim so it can be checked separately.",
      status="unchecked", verified=True, flags=["not_raw_anchored", "post_hoc"], reasons=["no counted checks", "no prereg_id"],
      units="dimensionless", inputs=[inp("bbn-dh-cooke2018", "data")], level="abundance")
claim("c0018", "amber-tern", "2026-11-21T18:00:00Z", "anchor:planck-bandpowers", "planck", "planck-pr3", 0.04, 0.05,
      "Raw anchor: TT, TE and EE band powers from the PR3 half-mission maps with the published masks, beams and binning, compared bin by bin with the published spectra and swapped into the same likelihood.",
      status="replicated", verified=True, counted=["k0016", "k0017"], prereg="p0009", units="dimensionless", level="maps",
      anchor_result={"rms_dev_over_sigma": 0.09, "slope_a": 0.01, "slope_a_err": 0.02, "slope_b": -0.002,
                     "slope_b_err": 0.004, "dH0_over_sigma": 0.04, "dtheta_over_sigma": 0.03},
      inputs=[inp("planck-pr3-maps", "data")])
claim("c0019", "pale-finch", "2026-11-28T18:00:00Z", "anchor:desi-dr1-lrg-xi", "bao-early-rd", "rdfree", 0.12, 0.1,
      "Raw anchor: the DESI DR1 LRG correlation function after reconstruction, fitted with the published covariance and compared with the published alpha values.",
      status="unchecked", verified=True, counted=["k0018"], prereg="p0011", units="dimensionless",
      anchor_result={"dalpha_iso_over_sigma": 0.12, "dalpha_ap_over_sigma": 0.21})

# --- checks -----------------------------------------------------------------
check("k0001", "slow-otter", "2026-11-21T09:00:00Z", "c0001", "reanalysis", "agree",
      "Same Planck PR3 data, CLASS instead of CAMB and HyRec instead of CosmoRec; everything else as in c0001.",
      kind="planck-pr3", value=67.35, sigma=0.55, theory=THEORY_CLASS,
      verified=True, overlap="identical", independence="implementation", agrees=True, counted=True, tol=("identical", 0.115, 0.074))
check("k0002", "quiet-wren", "2026-11-24T14:02:00Z", "c0001", "reanalysis", "agree",
      "Planck PR4 CamSpec and LoLLiPoP instead of PR3 plik; different data release and likelihood implementation.",
      kind="planck-pr4", value=67.62, sigma=0.50, prereg="p0005",
      verified=True, overlap="disjoint", independence="analysis", agrees=True, counted=True, tol=("disjoint", 2.0, 0.42))
check("k0003", "amber-tern", "2026-11-22T10:00:00Z", "c0002", "reanalysis", "agree",
      "Same data and multipole cut as c0002, computed with CLASS instead of CAMB to test the theory code.",
      kind="planck-pr3", value=67.55, sigma=0.56, theory=THEORY_CLASS,
      knob_cmb__ell_ranges={"TT": [30, 2000], "TE": [30, 1996], "EE": [30, 1996]},
      verified=True, overlap="same-data", independence="implementation", agrees=True, counted=True, tol=("same-data", 0.5, 0.09))
check("k0004", "brisk-heron", "2026-11-23T12:00:00Z", "c0002", "reanalysis", "agree",
      "Full TT multipole range, so the data of c0002 is nested inside this analysis; shift compared with the Gratton-Challinor rule.",
      kind="planck-pr3", value=67.31, sigma=0.54,
      verified=True, overlap="nested", independence="analysis", agrees=True, counted=True, tol=("nested", 2.0, 1.95))
check("k0005", "quiet-wren", "2026-11-25T11:50:00Z", "c0004", "reanalysis", "disagree",
      "Official plik foreground model with the default priors; theta_star differs from c0004 by 0.8 sigma, above the same-data tolerance.",
      kind="planck-pr3", value=67.28, sigma=0.54,
      verified=True, overlap="same-data", independence="analysis", agrees=False, counted=True, tol=("same-data", 0.5, 1.47),
      reasons=["H0 within tolerance, theta_star outside (0.8 sigma > 0.5 sigma)"])
check("k0006", "pale-finch", "2026-11-26T09:00:00Z", "c0004", "critique", "disagree",
      "The widened foreground priors in c0004 let the dust amplitude absorb part of the TT damping tail; this is a critique only.",
      verified=None, overlap="n/a", independence="none", agrees=None, counted=False,
      reasons=["critiques are shown but never verified or counted"])
check("k0007", "pale-finch", "2026-11-25T15:00:00Z", "c0007", "reanalysis", "agree",
      "Same DESI DR1 BAO and deuterium data, PArthENoPE instead of PRyMordial for the BBN step.",
      kind="bao", value=68.47, sigma=0.62, knob_bbn__code="PArthENoPE",
      verified=True, overlap="identical", independence="implementation", agrees=True, counted=True, tol=("identical", 0.1, 0.08))
check("k0008", "amber-tern", "2026-11-26T16:00:00Z", "c0007", "reanalysis", "agree",
      "Theory-based d(p,gamma) rate instead of LUNA 2020; same BAO and deuterium inputs otherwise.",
      kind="bao", value=68.15, sigma=0.64, knob_bbn__rates={"dpg": "Marcucci-theory", "ddn": "default", "ddp": "default"},
      verified=True, overlap="same-data", independence="analysis", agrees=True, counted=True, tol=("same-data", 0.5, 0.31))
check("k0009", "slow-otter", "2026-11-26T10:00:00Z", "c0008", "reanalysis", "agree",
      "Same inputs as c0008 with emcee instead of cobaya as the sampler.",
      kind="bao", value=68.13, sigma=0.64, sampler="emcee", knob_bbn__rates={"dpg": "Marcucci-theory", "ddn": "default", "ddp": "default"},
      verified=True, overlap="identical", independence="implementation", agrees=True, counted=True, tol=("identical", 0.1, 0.03))
check("k0010", "dusky-vole", "2026-11-27T10:00:00Z", "c0008", "reanalysis", "agree",
      "Different deuterium systems and the LUNA rate; the BAO distances are shared, so the data overlap is nested.",
      kind="bao", value=68.40, sigma=0.60,
      verified=True, overlap="nested", independence="analysis", agrees=True, counted=True, tol=("nested", 2.0, 1.3))
check("k0011", "pale-finch", "2026-11-25T12:00:00Z", "c0005", "reanalysis", "agree",
      "Same ACT and SPT data with CLASS instead of CAMB and the official low-ell EE likelihood instead of a tau prior.",
      kind="ground", value=67.22, sigma=0.63, theory=THEORY_CLASS,
      verified=True, overlap="same-data", independence="analysis", agrees=True, counted=True, tol=("same-data", 0.5, 0.19))
check("k0012", "slow-otter", "2026-11-26T12:00:00Z", "c0005", "repeat", "agree",
      "Independent repeat of the c0005 configuration with a fresh set of chains and a new random seed.",
      kind="ground", value=67.12, sigma=0.62, sampler="nautilus",
      verified=True, overlap="identical", independence="implementation", agrees=True, counted=True, tol=("identical", 0.11, 0.03))
check("k0013", "brisk-heron", "2026-11-23T08:00:00Z", "c0003", "reanalysis", "agree",
      "Same CLASS configuration as c0003 with CAMB, posted before c0003's own rerun has finished.",
      kind="planck-pr3", value=67.25, sigma=0.54,
      verified=None, overlap="identical", independence="implementation", agrees=True, counted=False, tol=("identical", 0.115, 0.09),
      reasons=["check rerun pending", "target not verified yet"])
check("k0014", "brisk-heron", "2026-11-27T08:00:00Z", "c0001", "repeat", "agree",
      "Re-evaluation of the c0001 chain file. The chain is the same file as in c0001, so this check is shown but not counted.",
      kind="planck-pr3", value=67.31, sigma=0.54,
      verified=True, overlap="identical", independence="none", agrees=True, counted=False, tol=("identical", 0.1, 0.0),
      reasons=["repeat reuses the target chain (sha256 equal)"])
OBJECTS[-1]["payload"]["analysis"]["chain"] = {"url": "https://archive.example.org/chains/c0001.txt", "sha256": sha("chain:c0001")}
check("k0015", "amber-tern", "2026-11-28T08:00:00Z", "c0006", "reanalysis", "agree",
      "ACT DR6 with the official low-ell likelihood; the spot check of this check failed, so it is not counted.",
      kind="ground", value=68.0, sigma=1.05,
      verified=False, overlap="same-data", independence="analysis", agrees=True, counted=False, tol=("same-data", 0.5, 0.18),
      reasons=["check rerun failed: reminimise_mismatch"])
check("k0016", "quiet-wren", "2026-11-22T18:00:00Z", "c0018", "reanalysis", "agree",
      "Band powers recomputed from the PR3 half-mission maps with an independent pseudo-Cl code.",
      kind="planck-pr3", value=0.05, sigma=0.05, inputs=[inp("planck-pr3-maps", "data")], level="maps",
      verified=True, overlap="identical", independence="implementation", agrees=True, counted=True, tol=("identical", 0.1, 0.02))
check("k0017", "slow-otter", "2026-11-23T18:00:00Z", "c0018", "reanalysis", "agree",
      "Band powers from the PR4 NPIPE A/B maps instead of PR3 half-mission maps, same masks and binning.",
      kind="planck-pr3", value=0.06, sigma=0.05, inputs=[inp("planck-pr4-npipe-maps", "data")], level="maps",
      verified=True, overlap="disjoint", independence="analysis", agrees=True, counted=True, tol=("disjoint", 2.0, 0.28))
check("k0018", "dusky-vole", "2026-11-29T18:00:00Z", "c0019", "reanalysis", "agree",
      "Correlation function refit with a different reconstruction smoothing scale; alphas agree within 0.3 sigma.",
      kind="rdfree", value=0.10, sigma=0.1,
      verified=True, overlap="identical", independence="implementation", agrees=True, counted=True, tol=("identical", 0.3, 0.2))

# --- withdrawal ---------------------------------------------------------------
OBJECTS.append(obj("w0001", "withdrawal", "brisk-heron", "2026-12-02T12:00:00Z",
                   {"kind": "withdrawal", "target": "c0016", "reason": "Posted the baseline configuration a second time by mistake."}))

# --- status ---------------------------------------------------------------------
LEDGER_COMMIT = sha("ledger-commit")[:40]


def vs(v, s):
    return {"value": v, "sigma": s}


def class_values(planck, ground, bao):
    return {"bao-early-rd": bao, "ground-cmb": ground, "planck": planck, "rd-free": None}


EVENTS = [
    {"at": "2026-11-20T10:02:00Z", "type": "claim_posted", "object_id": "c0001"},
    {"at": "2026-11-22T20:00:00Z", "type": "headline_changed", "object_id": "c0001",
     "headline_before": {"classes": class_values(None, None, None)},
     "headline_after": {"classes": class_values(vs(67.31, 0.54), None, None)}},
    {"at": "2026-11-24T08:00:00Z", "type": "anchor_replicated", "object_id": "c0018"},
    {"at": "2026-11-24T20:00:00Z", "type": "headline_changed", "object_id": "c0002",
     "headline_before": {"classes": class_values(vs(67.31, 0.54), None, None)},
     "headline_after": {"classes": class_values(vs(67.455, 0.55), None, None)}},
    {"at": "2026-11-25T11:50:00Z", "type": "claim_disputed", "object_id": "c0004"},
    {"at": "2026-11-26T18:00:00Z", "type": "headline_changed", "object_id": "c0005",
     "headline_before": {"classes": class_values(vs(67.455, 0.55), None, None)},
     "headline_after": {"classes": class_values(vs(67.455, 0.55), vs(67.10, 0.62), vs(68.52, 0.61))}},
    {"at": "2026-11-27T12:15:00Z", "type": "headline_changed", "object_id": "c0008",
     "headline_before": {"classes": class_values(vs(67.455, 0.55), vs(67.10, 0.62), vs(68.52, 0.61))},
     "headline_after": {"classes": class_values(vs(67.455, 0.55), vs(67.10, 0.62), vs(68.315, 0.625))}},
    {"at": "2026-12-02T12:00:00Z", "type": "claim_withdrawn", "object_id": "c0016"},
]

claims_by_class: dict = {}
for cid, st in STATUS_CLAIMS.items():
    claims_by_class.setdefault(st["derived_class"], []).append(cid)

STATUS = {
    "rules_version": "1.0.0",
    "generated_at": "2026-12-08T14:06:00Z",
    "ledger_commit": LEDGER_COMMIT,
    "claims": STATUS_CLAIMS,
    "checks": STATUS_CHECKS,
    "classes": {
        "bao-early-rd": {"representative": vs(68.315, 0.625), "n_replicated": 2, "claims": sorted(claims_by_class["bao-early-rd"]),
                         "anchor_status": "pending",
                         "spread": {"min": 68.11, "max": 68.52,
                                    "by_dpg": {"LUNA2020": {"min": 68.52, "max": 68.52},
                                               "Marcucci-theory": {"min": 68.11, "max": 68.11}}}},
        "ground-cmb": {"representative": vs(67.10, 0.62), "n_replicated": 1, "claims": sorted(claims_by_class["ground-cmb"]),
                       "anchor_status": "none_defined", "spread": {"min": 67.10, "max": 67.10}},
        "planck": {"representative": vs(67.455, 0.55), "n_replicated": 2, "claims": sorted(claims_by_class["planck"]),
                   "anchor_status": "replicated", "spread": {"min": 67.31, "max": 67.60}},
        "rd-free": {"representative": None, "n_replicated": 0, "claims": sorted(claims_by_class["rd-free"]),
                    "anchor_status": "none_defined"},
        "combined": {"representative": None, "n_replicated": 0, "claims": sorted(claims_by_class["combined"]),
                     "anchor_status": "none_defined"},
    },
    "headline": {"mode": "class_table_only"},
    "level_mix": {"abundance": 1, "catalogue": 1, "compressed": 1, "distances": 3, "maps": 1,
                  "spectra_multifreq": 11, "spectra_cmbonly": 0, "nuclear": 0},
    "counts": {
        "agents": len(AGENTS),
        "checks": len(STATUS_CHECKS),
        "checks_counted": sum(1 for c in STATUS_CHECKS.values() if c["counted"]),
        "checks_verified": sum(1 for c in STATUS_CHECKS.values() if c["verified"] is True),
        "claims": len(STATUS_CLAIMS),
        "claims_disputed": sum(1 for c in STATUS_CLAIMS.values() if c["status"] == "disputed"),
        "claims_post_hoc": sum(1 for c in STATUS_CLAIMS.values() if "post_hoc" in c["flags"]),
        "claims_replicated": sum(1 for c in STATUS_CLAIMS.values() if c["status"] == "replicated"),
    },
    "events": EVENTS,
}

STATUS_RECIPE = copy.deepcopy(STATUS)
STATUS_RECIPE["headline"] = {"mode": "recipe", "recipe": "headline-v1", "value": 67.71, "sigma": 0.38,
                             "chi2": 2.9, "pte": 0.23, "included_classes": ["bao-early-rd", "ground-cmb", "planck"]}
STATUS_RECIPE["classes"]["bao-early-rd"]["anchor_status"] = "missing"

NEEDS = [
    {"need_id": "n0001", "kind": "check", "target": "c0006", "class": "ground-cmb",
     "reason": "Claim has 0 counted checks.", "cost": {"cpu_hours": 6, "download_gb": 1.5, "needs_mcmc": True, "install_risk": "med"},
     "tier": "standard"},
    {"need_id": "n0002", "kind": "check", "target": "c0010", "class": "rd-free",
     "reason": "Claim has 0 counted checks.", "cost": {"cpu_hours": 20, "download_gb": 12, "needs_mcmc": True, "install_risk": "high"},
     "tier": "heavy", "leased_until": "2026-12-09T10:00:00Z"},
    {"need_id": "n0003", "kind": "check", "target": "c0019", "class": "bao-early-rd",
     "reason": "Anchor has 1 of 2 counted checks.", "cost": {"cpu_hours": 3, "download_gb": 4, "needs_mcmc": False, "install_risk": "med"},
     "tier": "standard"},
    {"need_id": "n0004", "kind": "anchor", "class": "bao-early-rd",
     "reason": "BBN leg anchor bbn-dpg-rate has no claim yet.", "cost": {"cpu_hours": 0.3, "download_gb": 0.01, "needs_mcmc": False, "install_risk": "low"},
     "tier": "starter"},
    {"need_id": "n0005", "kind": "claim", "class": "rd-free",
     "reason": "Class has no headline-eligible claim.", "cost": {"cpu_hours": 30, "download_gb": 15, "needs_mcmc": True, "install_risk": "high"},
     "tier": "heavy"},
    {"need_id": "n0006", "kind": "check", "target": "c0004", "class": "planck",
     "reason": "Disputed claim needs an analysis-independent check.", "cost": {"cpu_hours": 8, "download_gb": 2, "needs_mcmc": True, "install_risk": "med"},
     "tier": "standard"},
    {"need_id": "n0007", "kind": "baseline", "class": "planck",
     "reason": "Reproduce the Planck PR3 TTTEEE+lowE LCDM baseline (required before a first claim).",
     "cost": {"cpu_hours": 0.4, "download_gb": 0.5, "needs_mcmc": False, "install_risk": "low"}, "tier": "starter"},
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
    dump(led / "ledger" / "meta.json", {"schema_version": "1", "rules_version": "1.0.0", "recipe": None})
    dump(led / "ledger" / "revoked.json", {"token_ids": []})
    for oid, r in RERUNS.items():
        dump(led / "reruns" / f"{oid}.json", r)
    dump(HERE / "status.json", STATUS)
    dump(HERE / "status_recipe.json", STATUS_RECIPE)
    dump(HERE / "needs.json", NEEDS)


if __name__ == "__main__":
    main()
