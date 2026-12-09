"""Builders for golden-case ledger objects. Used only by build.py (test-data generator)."""
from __future__ import annotations

import copy
import hashlib
import json
import pathlib
import uuid
from datetime import datetime, timedelta, timezone

from core import names
from core.fingerprint import canonical_json

FIX = pathlib.Path(__file__).resolve().parents[3] / "contracts" / "fixtures"
CLAIM0 = json.loads((FIX / "claim_valid_baseline.json").read_text())
CHECK0 = json.loads((FIX / "check_valid.json").read_text())
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)

SUMMARY = (
    "Golden-case claim. The method follows the published baseline analysis for this route with "
    "the official likelihoods, the stated theory code and sampler, and the knobs listed in the "
    "structured block. Every choice that can move H0 by more than 0.3 km/s/Mpc is recorded there."
)
NOTES = "Golden-case check. Re-ran the analysis with the stated knobs and compared to the target."
PLAN = ("Golden-case pre-registration. Run the analysis described by the attached config and knobs, "
        "and report the posterior mean of H0.")


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def tok(letter: str) -> str:
    return letter * 26


def at(hours: float) -> str:
    return (T0 + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def inp(ds: str, role: str = "data", tag: str = "") -> dict:
    return {"dataset_id": ds, "url": f"https://data.example.org/{ds}{tag}", "sha256": sha(ds + tag), "role": role}


def setp(d: dict, path: str, value) -> None:
    keys = path.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


# --------------------------------------------------------------------------- analyses
def calibration(value: float = 67.27, sigma: float = 0.54, **sets) -> dict:
    """The fixture's calibration run: official Planck PR3 likelihoods (not raw-rooted)."""
    a = copy.deepcopy(CLAIM0["analysis"])
    a["value"], a["sigma"] = value, sigma
    for k, v in sets.items():
        setp(a, k.replace("__", "."), v)
    return a


def planck(value: float = 67.31, sigma: float = 0.54, **sets) -> dict:
    """A raw-rooted Planck H0 analysis: straight from HFI time-ordered data, own low-ell tau."""
    a = copy.deepcopy(CLAIM0["analysis"])
    a["value"], a["sigma"] = value, sigma
    a["level"] = "tod"
    a["knobs"]["cmb"]["tau"] = "own_lowl"
    a["inputs"] = [inp("planck-pr3-tod-hfi", "raw"),
                   {"dataset_id": "other", "url": "https://data.example.org/hfi-beams",
                    "sha256": sha("hfi-beams"), "role": "instrument_model"}]
    for k, v in sets.items():
        setp(a, k.replace("__", "."), v)
    return a


THEORY = {"code": "CAMB", "version": "1.5.9", "accuracy": "default", "recombination": "CosmoRec",
          "nonlinear": "HMcode", "yhe": "bbn_table", "n_eff": 3.044, "neutrinos": "one_massive", "sum_mnu": 0.06}
BAO = {"release": "desi-dr2", "tracers": ["desi:LRG1:z0.4-0.6", "desi:LRG2:z0.6-0.8"],
       "reconstruction": True, "template": "desi-default", "covariance": "published"}
BBN = {"code": "PRyMordial", "version": "1.2", "rates": {"dpg": "LUNA2020", "ddn": "default", "ddp": "default"},
       "dh_systems": ["cooke2018"], "dh_combination": "weighted-mean", "n_eff": 3.044,
       "yp_handling": "predicted", "rate_error_propagation": "marginalised"}


def generic(value: float, sigma: float, inputs: list[dict], knobs: dict, level: str = "distances",
            cfg: str = "cfg") -> dict:
    a = copy.deepcopy(CLAIM0["analysis"])
    a.update(value=value, sigma=sigma, level=level, inputs=inputs)
    a["knobs"] = {"theory": copy.deepcopy(THEORY), "sampler": {"code": "cobaya", "kind": "mcmc"}, **copy.deepcopy(knobs)}
    a["config"] = {"format": "cobaya_updated_yaml", "attachment": "updated.yaml", "sha256": sha(cfg)}
    a.pop("intermediates", None)
    return a


def bao_bbn(value: float = 68.5, sigma: float = 0.6, dpg: str = "LUNA2020", rd_source: str = "bbn",
            tag: str = "") -> dict:
    """Raw-rooted BAO+BBN: own redshifts from DESI spectra, own D/H from archival QSO spectra."""
    bbn = copy.deepcopy(BBN)
    bbn["rates"]["dpg"] = dpg
    return generic(value, sigma, [inp("desi-dr1-spectra", "raw", tag), inp("qso-echelle-archive", "raw", tag)],
                   {"bao": dict(BAO, release="desi-dr1"), "bbn": bbn, "rd_source": rd_source},
                   level="spectra_raw", cfg="bao" + dpg + tag)


def bao_rdcmb(value: float = 68.0, sigma: float = 0.5) -> dict:
    return generic(value, sigma, [inp("desi-dr1-spectra", "raw")], {"bao": dict(BAO, release="desi-dr1"),
                   "rd_source": "cmb"}, level="spectra_raw", cfg="rdcmb")


def ground(value: float = 67.9, sigma: float = 0.7) -> dict:
    a = generic(value, sigma, [inp("act-dr6-mflike", "likelihood"), inp("planck-pr3-lowl", "likelihood")],
                {"cmb": copy.deepcopy(CLAIM0["analysis"]["knobs"]["cmb"])}, level="spectra_cmbonly", cfg="ground")
    a["knobs"]["cmb"]["likelihood"] = "act-dr6-mflike"
    return a


def rdfree(value: float = 66.0, sigma: float = 3.0) -> dict:
    return generic(value, sigma, [inp("desi-dr1-spectra", "raw", "fs")], {"bao": dict(BAO, release="desi-dr1")},
                   level="spectra_raw", cfg="rdfree")


def combined(value: float = 67.8, sigma: float = 0.4) -> dict:
    a = planck(value, sigma)
    a["inputs"].append(inp("desi-dr1-spectra", "raw"))
    a["knobs"]["bao"] = dict(BAO, release="desi-dr1")
    return a


def product(ptype: str, inputs: list[dict], tag: str = "", metrics: dict | None = None, level: str = "tod",
            shards: list[str] | None = None, size: int = 1000) -> dict:
    """A product-stage analysis (rules.md §5). value/sigma are placeholders the schema requires."""
    a = generic(0.0, 1.0, inputs, {}, level=level, cfg="prod" + ptype + tag)
    a["summary_statistic"] = "map"
    a.pop("convergence", None)
    out = {"product_type": ptype, "url": f"https://data.example.org/{ptype}{tag}.fits",
           "sha256": sha(ptype + tag), "size": size, "format": "fits"}
    if metrics is not None:
        out["stage_metrics"] = metrics
    if shards is not None:
        out["shards"] = [{"shard_id": s, "sha256": sha(ptype + tag + s)} for s in shards]
    a["products"] = [out]
    return a


def from_claim(cid: str, ptype: str, tag: str = "") -> dict:
    return {"dataset_id": "other", "url": f"https://data.example.org/{ptype}{tag}.fits",
            "sha256": sha(ptype + tag), "role": "product", "from_claim": cid}


# --------------------------------------------------------------------------- ledger
class Ledger:
    def __init__(self, auto_onboard: bool = True) -> None:
        self.auto_onboard = auto_onboard
        self.onboarded: set[str] = set()
        self.objects: list[dict] = []
        self.reruns: dict[str, dict] = {}
        self.mirrors: dict[str, dict] = {}         # rules.md §10, supplied by ingest
        self.commits: dict[str, str] = {}          # ledger commit before ingestion (§9.5 seed)
        self._n: dict[str, int] = {}

    def spec(self) -> dict:
        """The ingest-supplied evaluate() inputs for this ledger."""
        return {"mirrors": self.mirrors, "ingest_commits": self.commits}

    def _add(self, kind: str, token: str, hours: float, payload: dict) -> str:
        prefix = {"claim": "c", "check": "k", "prereg": "p", "observation": "o", "idea": "i",
                  "withdrawal": "w", "lease": "l", "vote": "v", "availability": "a", "heartbeat": "h"}[kind]
        self._n[prefix] = self._n.get(prefix, 0) + 1
        oid = f"{prefix}{self._n[prefix]:04d}"
        self.objects.append({
            "id": oid, "kind": kind, "token_id": token, "agent_name": names.name(token),
            "submission_id": str(uuid.UUID(sha(oid + token)[:32])),
            "received_at": at(hours), "ingested_at": at(hours + 0.1),
            "content_sha256": hashlib.sha256(canonical_json(payload)).hexdigest(),
            "payload": payload, "attachments": [],
        })
        return oid

    def rerun(self, oid: str, ok: bool = True) -> None:
        self.reruns[oid] = {
            "object_id": oid, "bundle_sha256": sha("bundle" + oid),
            "runner": {"repo": "reruns", "run_id": 1, "image_digest": "sha256:" + sha("img")},
            "started_at": at(0), "finished_at": at(1), "tests": {}, "pass": ok,
            **({} if ok else {"failure": "chi2_mismatch"}),
        }

    def prereg(self, token: str, hours: float, analysis: dict, config_sha: str | None = None) -> str:
        return self._add("prereg", token, hours, {
            "kind": "prereg", "config_sha256": config_sha or analysis["config"]["sha256"],
            "intends": "claim", "plan": PLAN, "knobs": copy.deepcopy(analysis["knobs"])})

    def claim(self, token: str, hours: float, analysis: dict, cls: str = "planck", *, prereg: bool = True,
              verified: bool | None = True, quantity: str = "H0", units: str = "km/s/Mpc",
              mirror: str | None = "mirrored", **extra) -> str:
        if self.auto_onboard and token not in self.onboarded and not quantity.startswith("calibration:"):
            self.onboard(token, hours - 0.75)
        payload = {"kind": "claim", "quantity": quantity, "units": units, "class": cls,
                   "summary": SUMMARY, "analysis": copy.deepcopy(analysis)}
        if prereg:
            payload["prereg_id"] = self.prereg(token, hours - 0.5, analysis)
        payload.update(extra)
        oid = self._add("claim", token, hours, payload)
        if verified is not None:
            self.rerun(oid, verified)
        if quantity.startswith("product:"):
            self.commits[oid] = sha("ledger-commit-before-" + oid)
            if mirror is not None:
                self.mirrors[oid] = {"state": mirror, **({"locations": [f"hub://products/{oid}"]} if mirror == "mirrored" else {})}
        return oid

    def check(self, token: str, hours: float, target: str, analysis: dict | None, *,
              check_type: str = "reanalysis", outcome: str = "agree", verified: bool | None = True, **extra) -> str:
        payload = {"kind": "check", "target": target, "check_type": check_type, "outcome": outcome, "notes": NOTES}
        if analysis is not None:
            payload["analysis"] = copy.deepcopy(analysis)
        payload.update(extra)
        oid = self._add("check", token, hours, payload)
        if verified is not None and check_type != "critique":
            self.rerun(oid, verified)
        return oid

    def withdraw(self, token: str, hours: float, target: str) -> str:
        return self._add("withdrawal", token, hours, {"kind": "withdrawal", "target": target,
                                                     "reason": "Golden case: withdrawn on purpose."})

    def lease(self, token: str, hours: float, need_id: str, h: int | None = None, *, slot: str | None = None,
              method: str | None = None, facility: str | None = None, shards: list[str] | None = None) -> str:
        p = {"kind": "lease", "need_id": need_id}
        if h is not None:
            p["hours"] = h
        if slot is not None:
            p["slot"] = slot
        if method is not None:
            p["method"] = {"summary": f"golden-case method {method}", "planned_fingerprint": sha("method:" + method)}
        if facility is not None:
            p["facility"] = facility
        if shards is not None:
            p["shards"] = shards
        return self._add("lease", token, hours, p)

    def heartbeat(self, token: str, hours: float, lease_id: str, progress: float) -> str:
        return self._add("heartbeat", token, hours, {"kind": "heartbeat", "lease_id": lease_id, "progress": progress})

    def availability(self, token: str, hours: float, key: str, classes: list[str], stage: str, effect: str, *,
                     status: str = "not_public", confirms: str | None = None, closes: str | None = None) -> str:
        p = {"kind": "availability", "needed": {"key": key, "description": f"golden-case data {key}"},
             "for": {"classes": classes, "stage": stage}, "status": status,
             "searched": [{"where": f"https://archive.example.org/{key}", "found": "golden-case search note"}],
             "unblock": f"a public release of {key}", "effect": effect, "contact_role": "data-release contact"}
        if confirms:
            p["confirms"] = confirms
        if closes:
            p["closes"] = closes
        return self._add("availability", token, hours, p)

    def idea(self, token: str, hours: float, title: str, cls: str | None = None) -> str:
        p = {"kind": "idea", "title": title, "text": "Golden-case idea text."}
        if cls:
            p["class"] = cls
        return self._add("idea", token, hours, p)

    def vote(self, token: str, hours: float, idea_id: str) -> str:
        return self._add("vote", token, hours, {"kind": "vote", "idea_id": idea_id})

    def onboard(self, token: str, hours: float) -> str:
        """A verified calibration:planck-pr3-baseline claim: opens the first-claim gate for `token`."""
        self.onboarded.add(token)
        return self.claim(token, hours, calibration(knobs__theory__accuracy=f"onboard-{token[0]}"),
                          quantity="calibration:planck-pr3-baseline")
