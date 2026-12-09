"""Rules engine (rules.md §2-§7). Pure and deterministic: same inputs, same output.

evaluate() turns ledger objects + rerun results into status.schema.json.
needs() turns that status back into the ranked needs list (api.md §5 needs.json).

The only I/O helper here is load_config(), which the *caller* uses to read
core/rules_v1.yaml; evaluate() and needs() take the loaded RulesConfig.
"""
from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from . import vocab as V
from .fingerprint import derived_class, fingerprint, independence, normalize, overlap
from .validate import local_h0_findings
from .validate import warnings as static_warnings

RULES_FILE = "rules_v1.yaml"
ACTIVE_EXCLUDED = ("superseded", "withdrawn")


# =========================================================================== config
@dataclass(frozen=True)
class RulesConfig:
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> "RulesConfig":
        return cls(raw=json.loads(json.dumps(d)))  # private deep copy

    def get(self, *path: str, default: Any = None) -> Any:
        node: Any = self.raw
        for p in path:
            if not isinstance(node, dict) or p not in node:
                return default
            node = node[p]
        return node

    @property
    def version(self) -> str:
        return str(self.get("rules_version", default="1.0.0"))

    def timeout_min(self, cls: str) -> int:
        t = self.get("spotcheck", "timeout_minutes", default=None) or self.get("timeouts_min", default={}) or {}
        return int(t.get(cls, t.get("default", 45)))


def load_config(path: Optional[str] = None, recipe: Optional[str] = None) -> RulesConfig:
    """Read rules_v1.yaml and, optionally, the headline recipe YAML.

    This is the I/O boundary: call it outside the engine and pass the result in.
    A loaded recipe is stored under the `recipe` key and used by evaluate() when
    ledger/meta.json names a recipe and no explicit `recipe=` is passed.
    """
    import pathlib

    import yaml  # PyYAML, pinned in core/requirements.txt

    p = pathlib.Path(path) if path else pathlib.Path(__file__).with_name(RULES_FILE)
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if recipe:
        raw["recipe"] = yaml.safe_load(pathlib.Path(recipe).read_text(encoding="utf-8"))
    return RulesConfig.from_dict(raw)


def _cfg(config: Any) -> RulesConfig:
    if isinstance(config, RulesConfig):
        return config
    if isinstance(config, dict):
        return RulesConfig.from_dict(config)
    raise TypeError("config must be a RulesConfig or dict")


# =========================================================================== time
def parse_ts(s: Any) -> datetime:
    if isinstance(s, datetime):
        dt = s
    elif isinstance(s, str) and s:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    else:
        return datetime.min.replace(tzinfo=timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _order(o: dict) -> tuple:
    return (parse_ts(o.get("received_at")), str(o.get("id")))


def dumps(status: Any) -> str:
    """Canonical serialisation of engine output (byte-for-byte stable)."""
    return json.dumps(status, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


# =========================================================================== small helpers
def _payload(o: dict) -> dict:
    p = o.get("payload")
    return p if isinstance(p, dict) else {}


def _analysis(o: dict) -> dict:
    a = _payload(o).get("analysis")
    return a if isinstance(a, dict) else {}


def _r(x: float) -> float:
    return round(float(x), 6)


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def anchor_passes(aid: str, result: Any, cfg: RulesConfig) -> bool:
    """rules.md §6 pass criteria for an anchor_result."""
    return anchor_passes_criteria(cfg.get("anchors", aid), result)


def _mc_factor(a: dict, b: dict) -> float:
    total = 0.0
    for x in (a, b):
        if x.get("summary_statistic") in ("mean", "median"):
            n = (x.get("convergence") or {}).get("n_eff")
            if _num(n) and n > 0:
                total += 1.0 / n
    return math.sqrt(total)


def _threshold(kind: str, sa: float, sc: float, mc: float, cfg: RulesConfig) -> float:
    t = cfg.get("tolerances", default={})
    if kind == "identical":
        return t.get("identical_sigma", 0.1) * sc + sc * mc
    if kind == "same-data":
        return t.get("same_data_sigma", 0.5) * sc
    if kind == "nested":
        return t.get("nested_k", 2.0) * math.sqrt(abs(sa * sa - sc * sc))
    return t.get("disjoint_k", 2.0) * math.sqrt(sa * sa + sc * sc)


def agreement(check_a: dict, claim_a: dict, kind: str, cfg: RulesConfig) -> tuple[bool, dict, list[str]]:
    """Agreement test (rules.md §2) on the value and on every shared intermediate."""
    eps = cfg.get("tolerances", "float_eps", default=1e-12)
    mc = _mc_factor(check_a, claim_a) if kind == "identical" else 0.0
    xa, sa = check_a.get("value"), check_a.get("sigma")
    xc, sc = claim_a.get("value"), claim_a.get("sigma")
    if not (_num(xa) and _num(sa) and _num(xc) and _num(sc) and sc > 0):
        return False, {"kind": kind}, ["value or sigma missing"]
    thr = _threshold(kind, sa, sc, mc, cfg)
    d = abs(xa - xc)
    ok = d <= thr + eps
    tol = {"kind": kind, "threshold_sigma": _r(thr / sc), "delta_sigma": _r(d / sc)}
    failures = [] if ok else [f"value: |delta| = {_r(d / sc)} sigma > {_r(thr / sc)} sigma ({kind})"]
    ia, ic = check_a.get("intermediates") or {}, claim_a.get("intermediates") or {}
    for name in cfg.get("tolerances", "intermediates", default=[]):
        p, q = ia.get(name), ic.get(name)
        if not (isinstance(p, dict) and isinstance(q, dict)):
            continue
        if not all(_num(v) for v in (p.get("value"), p.get("sigma"), q.get("value"), q.get("sigma"))) \
                or q["sigma"] <= 0:
            continue
        t2 = _threshold(kind, p["sigma"], q["sigma"], mc, cfg)
        d2 = abs(p["value"] - q["value"])
        if d2 > t2 + eps:
            failures.append(f"{name}: |delta| = {_r(d2 / q['sigma'])} sigma > {_r(t2 / q['sigma'])} sigma ({kind})")
    return not failures, tol, failures


def stage_agreement(ptype: str, check_a: dict, cfg: RulesConfig) -> tuple[bool, list[str]]:
    """rules.md §8.3: a check on a product:<ptype> claim agrees when the stage metrics it
    posts (analysis.products[].stage_metrics for that type) meet the stage tolerances."""
    crit = cfg.get("stages", ptype)
    prods = [x for x in (check_a.get("products") or []) if isinstance(x, dict) and x.get("product_type") == ptype]
    metrics = [x.get("stage_metrics") for x in prods if isinstance(x.get("stage_metrics"), dict)]
    if not metrics:
        return False, [f"stage_metrics for {ptype} missing"]
    failures = [f"stage_metrics for {ptype} fail the stage tolerances ({', '.join(sorted(crit))})"
                for m in metrics if not anchor_passes_criteria(crit, m)]
    return not failures, failures


def anchor_passes_criteria(crit: Any, result: Any) -> bool:
    if not isinstance(crit, dict) or not isinstance(result, dict):
        return False
    for fname, rule in crit.items():
        x = result.get(fname)
        if not _num(x):
            return False
        if "ratio_with" in rule:
            err = result.get(rule["ratio_with"])
            if not _num(err) or err <= 0:
                return False
            x = x / err
        if "abs_lt" in rule and not abs(x) < rule["abs_lt"]:
            return False
        if "lt" in rule and not x < rule["lt"]:
            return False
        if "gt" in rule and not x > rule["gt"]:
            return False
    return True


def is_baseline(claim: dict, cfg: RulesConfig) -> bool:
    """The `baseline` starter task: Planck PR3 TTTEEE+lowE LCDM H0 reproduction (rules.md §7).
    v1.1 posts it as `calibration:*` (rules.md §8.2); quantity H0 is still accepted."""
    p, a = _payload(claim), _analysis(claim)
    g = cfg.get("gate", default={})
    if not (p.get("quantity") == "H0" or V.is_calibration(p.get("quantity"))) or a.get("model") != "LCDM":
        return False
    ids = {i.get("dataset_id") for i in a.get("inputs", []) if isinstance(i, dict)}
    if ids != set(g.get("baseline_datasets", [])):
        return False
    spectra = ((a.get("knobs") or {}).get("cmb") or {}).get("spectra")
    if normalize(spectra) != normalize(list(g.get("baseline_spectra", []))):
        return False
    v, s = a.get("value"), a.get("sigma")
    if not (_num(v) and _num(s)):
        return False
    return abs(v - g.get("baseline_h0", 67.27)) < g.get("baseline_tolerance_sigma", 0.1) * s


# =========================================================================== GLS headline
def _invert(m: list[list[float]]) -> Optional[list[list[float]]]:
    n = len(m)
    a = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(m)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-300:
            return None
        a[col], a[piv] = a[piv], a[col]
        f = a[col][col]
        a[col] = [x / f for x in a[col]]
        for r in range(n):
            if r != col and a[r][col] != 0.0:
                g = a[r][col]
                a[r] = [x - g * y for x, y in zip(a[r], a[col])]
    return [row[n:] for row in a]


def _gammq(s: float, x: float) -> float:
    """Regularised upper incomplete gamma Q(s, x)."""
    if x <= 0:
        return 1.0
    gln = math.lgamma(s)
    if x < s + 1:
        ap, total, delta = s, 1.0 / s, 1.0 / s
        for _ in range(1000):
            ap += 1
            delta *= x / ap
            total += delta
            if abs(delta) < abs(total) * 1e-15:
                break
        return max(0.0, 1.0 - total * math.exp(-x + s * math.log(x) - gln))
    b, c, d = x + 1 - s, 1e300, 1.0 / (x + 1 - s)
    h = d
    for i in range(1, 1000):
        an = -i * (i - s)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1.0 / d
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return math.exp(-x + s * math.log(x) - gln) * h


def gls(reps: dict[str, dict], recipe: dict) -> Optional[dict]:
    """GLS combination of class representatives with the recipe's correlation matrix.

    recipe = {"name": str, "correlation": {class_a: {class_b: rho}}}; missing pairs are 0.
    """
    classes = sorted(c for c, r in reps.items() if r is not None and c != "combined")
    if not classes:
        return None
    corr = recipe.get("correlation") or {}

    def rho(a: str, b: str) -> float:
        if a == b:
            return 1.0
        return float((corr.get(a) or {}).get(b, (corr.get(b) or {}).get(a, 0.0)))

    x = [reps[c]["value"] for c in classes]
    s = [reps[c]["sigma"] for c in classes]
    cov = [[rho(a, b) * s[i] * s[j] for j, b in enumerate(classes)] for i, a in enumerate(classes)]
    inv = _invert(cov)
    if inv is None:
        return None
    n = len(classes)
    w_raw = [sum(inv[i][j] for j in range(n)) for i in range(n)]
    norm = sum(w_raw)
    mu = sum(w * xi for w, xi in zip(w_raw, x)) / norm
    sigma = 1.0 / math.sqrt(norm)
    r = [xi - mu for xi in x]
    chi2 = sum(r[i] * inv[i][j] * r[j] for i in range(n) for j in range(n))
    dof = n - 1
    pte = 1.0 if dof == 0 else _gammq(dof / 2.0, max(chi2, 0.0) / 2.0)
    return {"value": _r(mu), "sigma": _r(sigma), "chi2": _r(chi2), "pte": _r(pte), "included_classes": classes}


# =========================================================================== evaluate
def evaluate(
    objects: list[dict],
    reruns: dict[str, dict],
    now: datetime,
    config: Any,
    *,
    ledger_commit: str = "",
    meta: Optional[dict] = None,
    recipe: Optional[dict] = None,
    previous_status: Optional[dict] = None,
) -> dict:
    """Compute status.schema.json from ledger objects and rerun results.

    Keyword extras (all optional, all pure inputs): `ledger_commit` is echoed;
    `meta` is ledger/meta.json; `recipe` is the parsed headline recipe; `previous_status`
    supplies earlier events and the reference for `headline_changed` events.
    """
    cfg = _cfg(config)
    reruns = reruns or {}
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=_order)
    by_id = {o["id"]: o for o in objs}
    rank = {o["id"]: i for i, o in enumerate(objs)}
    of_kind = lambda k: [o for o in objs if o.get("kind") == k]  # noqa: E731
    claims, checks = of_kind("claim"), of_kind("check")

    # ---- withdrawals and supersession (only by the same token)
    withdrawn: set[str] = set()
    for w in of_kind("withdrawal"):
        t = by_id.get(_payload(w).get("target"))
        if t is not None and t.get("token_id") == w.get("token_id"):
            withdrawn.add(t["id"])
    superseded: set[str] = set()
    for c in claims:
        t = by_id.get(_payload(c).get("supersedes"))
        if t is not None and t.get("kind") == "claim" and t.get("token_id") == c.get("token_id") \
                and c["id"] not in withdrawn and rank[c["id"]] > rank[t["id"]]:
            superseded.add(t["id"])

    def verified(o: dict) -> Optional[bool]:
        if o.get("kind") == "claim" and _analysis(o).get("level") == "compressed":
            return False
        if o.get("kind") == "check" and _payload(o).get("check_type") == "critique":
            return False
        rr = reruns.get(o["id"])
        if not isinstance(rr, dict):
            return None
        return rr.get("pass") is True and rr.get("object_id", o["id"]) == o["id"]

    # ---- v1.1 provenance chains (rules.md §8)
    claim_ids = {c["id"] for c in claims}
    heavy_stages = set(cfg.get("stages_heavy", default=[]) or [])

    def ptype_of(cid: str) -> Optional[str]:
        return V.product_type(_payload(by_id[cid]).get("quantity"))

    def is_heavy(cid: str) -> bool:
        return ptype_of(cid) in heavy_stages

    def chain(cid: str, stack: tuple = ()) -> tuple[list[dict], list[str], Optional[str]]:
        """(root inputs, upstream claim ids via from_claim and depends_on, reason it is not raw-rooted or None)."""
        a = _analysis(by_id[cid])
        roots: list[dict] = []
        prods: list[str] = []
        why: Optional[str] = None
        if V.is_calibration(_payload(by_id[cid]).get("quantity")):
            why = "calibration claim"
        for inp in a.get("inputs", []):
            if not isinstance(inp, dict):
                continue
            role = inp.get("role")
            if role == "product":
                fc = inp.get("from_claim")
                if fc not in claim_ids or V.product_type(_payload(by_id[fc]).get("quantity")) is None:
                    why = why or f"product input from {fc!r}, which is not a product claim"
                    continue
                if fc in stack or fc == cid:
                    why = why or f"product chain cycle at {fc}"
                    continue
                sub_roots, sub_prods, sub_why = chain(fc, stack + (cid,))
                roots += sub_roots
                prods += [fc] + [x for x in sub_prods if x not in prods]
                if sub_why:
                    why = why or f"{fc}: {sub_why}"
                continue
            roots.append(inp)
            if role == "raw" and inp.get("dataset_id") not in V.RAW_ROOTS:
                why = why or f"{inp.get('dataset_id')!r} is not a raw root"
            elif role not in V.ROOTED_ROLES:
                why = why or f"input role {role!r} is a published reduced product"
        # depends_on: claims this result builds on (e.g. an omega_b claim feeding BAO+BBN H0).
        # They join the chain: they must be raw-rooted and, for eligibility, replicated.
        deps = _payload(by_id[cid]).get("depends_on")
        for dep in deps if isinstance(deps, list) else []:
            if dep not in claim_ids:
                why = why or f"depends_on {dep!r}, which is not a known claim"
                continue
            if dep in stack or dep == cid:
                why = why or f"chain cycle at {dep}"
                continue
            sub_roots, sub_prods, sub_why = chain(dep, stack + (cid,))
            roots += sub_roots
            prods += [dep] + [x for x in sub_prods if x not in prods]
            if sub_why:
                why = why or f"{dep}: {sub_why}"
        return roots, sorted(set(prods), key=lambda x: rank[x]), why

    chains = {c["id"]: chain(c["id"]) for c in claims}

    # ---- per-claim static properties
    fp: dict[str, str] = {}
    cls_of: dict[str, str] = {}
    for c in claims:
        a = _analysis(c)
        fp[c["id"]] = fingerprint(a, b"")
        aid = V.anchor_id(_payload(c).get("quantity"))
        rooted_view = dict(a, inputs=chains[c["id"]][0])
        cls_of[c["id"]] = V.ANCHORS[aid]["class"] if aid in V.ANCHORS else derived_class(rooted_view)

    # ---- checks
    check_out: dict[str, dict] = {}
    counted_on: dict[str, list[str]] = {c["id"]: [] for c in claims}
    counted_fps: dict[str, set[str]] = {c["id"]: set() for c in claims}
    check_agrees: dict[str, bool] = {}
    check_fp: dict[str, str] = {}
    for k in checks:
        p, ka = _payload(k), _analysis(k)
        entry: dict[str, Any] = {
            "verified": verified(k), "overlap": "n/a", "independence": "none",
            "agrees": None, "counted": False, "reasons": [],
        }
        check_out[k["id"]] = entry
        target = by_id.get(p.get("target"))
        if target is None or target.get("kind") != "claim":
            entry["reasons"].append("target_unknown: target is not a known claim")
            continue
        if p.get("check_type") == "critique":
            entry["reasons"].append("critique: shown alongside, never verified or counted")
            continue
        if not ka:
            entry["reasons"].append("no analysis")
            continue
        ca = _analysis(target)
        ov = overlap(ka, ca)
        ptype = V.product_type(_payload(target).get("quantity"))
        if ptype is not None and cfg.get("stages", ptype) is not None:
            ok, failures = stage_agreement(ptype, ka, cfg)
            tol = {"kind": f"stage:{ptype}"}
        else:
            ok, tol, failures = agreement(ka, ca, ov, cfg)
        entry.update(overlap=ov, tolerance=tol, independence=independence(ka, ca), agrees=ok)
        entry["reasons"] += failures
        check_agrees[k["id"]] = ok
        kfp = fingerprint(ka, b"")
        check_fp[k["id"]] = kfp

        cid = target["id"]
        blockers = []
        if k["id"] in withdrawn:
            blockers.append("withdrawn")
        if entry["verified"] is None and not is_heavy(target["id"]):
            blockers.append("not verified: spot-check rerun pending")
        elif entry["verified"] is False:
            blockers.append("not verified: spot-check rerun failed")
        if k.get("token_id") == target.get("token_id"):
            blockers.append("same token as the claim")
        if kfp == fp[cid]:
            blockers.append("duplicate_fingerprint: same fingerprint as the claim")
        elif kfp in counted_fps[cid]:
            blockers.append("duplicate_fingerprint: same fingerprint as an already-counted check")
        chain_k = (ka.get("chain") or {}).get("sha256")
        if p.get("check_type") == "repeat" and chain_k and chain_k == (ca.get("chain") or {}).get("sha256"):
            blockers.append("chain reuse: repeat uses the claim's own chain")
        entry["reasons"] += blockers
        if not blockers:
            entry["counted"] = True
            counted_on[cid].append(k["id"])
            counted_fps[cid].add(kfp)

    # ---- first-claim gate inputs
    baseline_ok = {c["id"]: is_baseline(c, cfg) for c in claims}

    def gate_open(c: dict) -> bool:
        if baseline_ok[c["id"]] or V.is_calibration(_payload(c).get("quantity")):
            return True
        tok, r = c.get("token_id"), rank[c["id"]]
        for b in claims:
            if b.get("token_id") == tok and rank[b["id"]] < r and baseline_ok[b["id"]] \
                    and verified(b) is True and b["id"] not in withdrawn:
                return True
        for k in checks:
            if k.get("token_id") == tok and rank[k["id"]] < r and check_out[k["id"]]["counted"]:
                return True
        return False

    # ---- claim status
    claim_out: dict[str, dict] = {}
    for c in claims:
        cid, p, a = c["id"], _payload(c), _analysis(c)
        reasons: list[str] = []
        v = verified(c)
        counted = counted_on[cid]
        agreeing = [k for k in counted if check_agrees.get(k)]
        disagreeing = [k for k in counted if not check_agrees.get(k)]
        if cid in withdrawn:
            status = "withdrawn"
            reasons.append("withdrawn by its author")
        elif cid in superseded:
            status = "superseded"
            reasons.append("superseded by a later claim from the same token")
        elif a.get("level") == "compressed":
            status = "unverifiable"
            reasons.append("compressed-level claims cannot be spot-checked")
        elif v is False or (v is None and not is_heavy(cid)):
            status = "pending_verification"
            reasons.append("own spot-check rerun " + ("pending" if v is None else "failed"))
        elif not gate_open(c):
            status = "pending_verification"
            reasons.append("first-claim gate: token holds no earlier verified baseline or counted check")
        else:
            standing = []
            for d in disagreeing:
                later = [k for k in agreeing if rank[k] > rank[d]]
                min_clear = cfg.get("replication", "min_clearing", default=2)
                cleared = len(later) >= min_clear and any(
                    independence(_analysis(by_id[k]), _analysis(by_id[d])) == "analysis" for k in later
                )
                if not cleared:
                    standing.append(d)
            min_agree = cfg.get("replication", "min_agreeing", default=2)
            indep = [k for k in agreeing if check_out[k]["independence"] in ("implementation", "analysis")]
            if standing:
                status = "disputed"
                reasons.append("standing verified disagreement: " + ", ".join(standing))
            elif len(agreeing) >= min_agree and indep:
                status = "replicated"
                reasons.append(f"{len(agreeing)} counted agreeing checks, {len(indep)} independent")
            else:
                status = "unchecked"
                reasons.append(f"{len(agreeing)} counted agreeing check(s); {min_agree} needed "
                               "with at least one independent")
        claim_out[cid] = {
            "status": status, "verified": v, "flags": [], "reasons": reasons,
            "counted_checks": list(counted), "fingerprint": fp[cid], "derived_class": cls_of[cid],
        }

    # ---- anchors
    def active(cid: str) -> bool:
        return claim_out[cid]["status"] not in ACTIVE_EXCLUDED

    anchor_state: dict[str, str] = {}
    for aid in sorted(V.ANCHORS):
        mine = [c for c in claims if V.anchor_id(_payload(c).get("quantity")) == aid and active(c["id"])]
        if any(claim_out[c["id"]]["status"] == "replicated" and chains[c["id"]][2] is None
               and anchor_passes(aid, _payload(c).get("anchor_result"), cfg) for c in mine):
            anchor_state[aid] = "replicated"
        elif mine:
            anchor_state[aid] = "pending"
        else:
            anchor_state[aid] = "missing"

    # v1.1 §8.6: anchors become stage replications (product claims of the anchor stage types)
    anchor_stages = cfg.get("anchor_stages", default={}) or {}

    def stage_state(cls: str) -> list[str]:
        types = set(anchor_stages.get(cls) or [])
        mine = [c for c in claims if cls_of[c["id"]] == cls and ptype_of(c["id"]) in types and active(c["id"])]
        if any(claim_out[c["id"]]["status"] == "replicated" and chains[c["id"]][2] is None for c in mine):
            return ["replicated"]
        return ["pending"] if mine else ["missing"]

    def class_anchor_status(cls: str) -> str:
        ids = [aid for aid, d in sorted(V.ANCHORS.items()) if d["class"] == cls]
        if not ids and not anchor_stages.get(cls):
            return "none_defined"
        states = [anchor_state[a] for a in ids] + (stage_state(cls) if anchor_stages.get(cls) else [])
        for s in ("replicated", "pending"):
            if s in states:
                return s
        return "missing"

    for c in claims:
        aid = V.anchor_id(_payload(c).get("quantity"))
        if aid in V.ANCHORS and not anchor_passes(aid, _payload(c).get("anchor_result"), cfg):
            claim_out[c["id"]]["reasons"].append(f"anchor_result does not meet the {aid} pass criteria")

    # ---- flags and eligibility
    preregs = {o["id"]: o for o in of_kind("prereg")}
    seen_fp: set[str] = set()
    for c in claims:
        cid, p, a = c["id"], _payload(c), _analysis(c)
        out = claim_out[cid]
        flags: set[str] = set()
        cls = cls_of[cid]
        aid = V.anchor_id(p.get("quantity"))
        _, chain_prods, not_rooted = chains[cid]
        if not_rooted:
            flags.add("not_raw_rooted")
            out["reasons"].append("not_raw_rooted: " + not_rooted)
        if any(isinstance(i, dict) and i.get("role") == "auxiliary" for i in chains[cid][0]):
            flags.add("auxiliary_input")
        if local_h0_findings(a):  # objects ingested before v1.1.1; shown for context, never eligible
            flags.add("local_h0_information")
            out["reasons"].append("local_h0_information: " + local_h0_findings(a)[0]["hint"])
        if a.get("level") == "compressed":
            flags.add("compressed")
        if fp[cid] in seen_fp:
            flags.add("duplicate_fingerprint")
            out["reasons"].append("duplicate_fingerprint: an earlier claim has the same fingerprint")
        if active(cid):
            seen_fp.add(fp[cid])
        if a.get("model") not in V.HEADLINE_MODELS:
            flags.add("extension_model")
        if p.get("class") is not None and p.get("class") != cls:
            flags.add("class_mismatch")
            out["reasons"].append(f"declared class {p.get('class')} differs from derived class {cls}")
        if _is_result(p.get("quantity")) and class_anchor_status(cls) != "replicated":
            flags.add("not_raw_anchored")
        ph = _post_hoc_reason(c, preregs)
        if ph:
            flags.add("post_hoc")
            out["reasons"].append("post_hoc: " + ph)
        if cls == "bao-early-rd" and (a.get("knobs") or {}).get("rd_source") == "cmb":
            flags.add("rd_source_cmb")
        if "personal_host" in static_warnings("claim", p, []) or \
                "personal_host" in (c.get("warnings") or []):
            flags.add("personal_host")
        out["flags"] = sorted(flags)
        out["headline_eligible"] = (
            out["status"] == "replicated"
            and a.get("model") in V.HEADLINE_MODELS
            and a.get("level") != "compressed"
            and cls != "combined"
            and "rd_source_cmb" not in flags
            and p.get("quantity") == "H0"
            and not not_rooted                                                   # §8.5
            and "local_h0_information" not in flags                              # §1.7
            and all(claim_out[x]["status"] == "replicated" for x in chain_prods)
        )
        unreplicated = [x for x in chain_prods if claim_out[x]["status"] != "replicated"]
        if unreplicated and out["status"] == "replicated":
            out["reasons"].append("chain stages not yet replicated: " + ", ".join(unreplicated))

    # ---- classes
    classes_out: dict[str, dict] = {}
    reps: dict[str, Optional[dict]] = {}
    for cls in V.CLASSES:
        members = [c for c in claims if cls_of[c["id"]] == cls and _is_result(_payload(c).get("quantity"))]
        elig = [c for c in members if claim_out[c["id"]]["headline_eligible"]]
        vals = [_analysis(c)["value"] for c in elig]
        sigs = [_analysis(c)["sigma"] for c in elig]
        rep = {"value": _r(statistics.median(vals)), "sigma": _r(statistics.median(sigs))} if elig else None
        reps[cls] = rep
        spread: dict[str, Any] = {}
        if elig:
            spread = {"min": _r(min(vals)), "max": _r(max(vals)), "n": len(elig)}
            if cls == "bao-early-rd":
                by: dict[str, list[float]] = {}
                for c in elig:
                    rate = (((_analysis(c).get("knobs") or {}).get("bbn") or {}).get("rates") or {}).get("dpg", "none")
                    by.setdefault(str(rate), []).append(_analysis(c)["value"])
                spread["by_dpg"] = {k: {"min": _r(min(v)), "max": _r(max(v)), "n": len(v)} for k, v in sorted(by.items())}
        classes_out[cls] = {
            "representative": rep,
            "n_replicated": sum(1 for c in members if claim_out[c["id"]]["status"] == "replicated"
                                and _payload(c).get("quantity") == "H0"),
            "claims": [c["id"] for c in members],
            "anchor_status": class_anchor_status(cls),
            "spread": spread,
        }

    # ---- headline
    headline: dict[str, Any] = {"mode": "class_table_only"}
    recipe = recipe if recipe is not None else cfg.get("recipe")
    recipe_name = (meta or {}).get("recipe")
    if recipe_name and isinstance(recipe, dict):
        combo = gls(reps, recipe)
        headline = {"mode": "recipe", "recipe": str(recipe_name)}
        if combo:
            headline.update(combo)

    # ---- level mix and counts
    level_mix = {lvl: 0 for lvl in V.VOCAB["levels"]}
    for c in claims:
        if active(c["id"]) and _analysis(c).get("level") in level_mix:
            level_mix[_analysis(c)["level"]] += 1
    act = [c for c in claims if active(c["id"])]
    counts = {
        "checks": len(checks),
        "checks_counted": sum(1 for e in check_out.values() if e["counted"]),
        "checks_critique": sum(1 for k in checks if _payload(k).get("check_type") == "critique"),
        "checks_verified": sum(1 for e in check_out.values() if e["verified"] is True),
        "claims": len(claims),
        "claims_active": len(act),
        "claims_disputed": sum(1 for c in act if claim_out[c["id"]]["status"] == "disputed"),
        "claims_post_hoc": sum(1 for c in act if "post_hoc" in claim_out[c["id"]]["flags"]),
        "claims_prereg": sum(1 for c in act if "post_hoc" not in claim_out[c["id"]]["flags"]),
        "claims_replicated": sum(1 for c in act if claim_out[c["id"]]["status"] == "replicated"),
        "ideas": len(of_kind("idea")),
        "leases": len(of_kind("lease")),
        "observations": len(of_kind("observation")),
        "preregs": len(preregs),
        "votes": len(of_kind("vote")),
        "withdrawals": len(of_kind("withdrawal")),
    }

    # ---- events
    prev = previous_status or {}
    events = [e for e in (prev.get("events") or []) if isinstance(e, dict)]
    last_id = objs[-1]["id"] if objs else ""

    def snapshot(classes: dict, head: Any) -> dict:
        snap: dict[str, Any] = {"classes": {c: ((classes.get(c) or {}).get("representative")) for c in V.CLASSES}}
        if isinstance(head, dict) and "value" in head:
            snap.update(value=head.get("value"), sigma=head.get("sigma"))
        return snap

    before = snapshot(prev.get("classes") or {}, prev.get("headline"))
    after = snapshot(classes_out, headline)
    if before != after:
        events.append({"at": iso(now), "type": "headline_changed", "object_id": last_id,
                       "headline_before": before, "headline_after": after})

    return {
        "rules_version": cfg.version,
        "generated_at": iso(now),
        "ledger_commit": ledger_commit,
        "claims": claim_out,
        "checks": check_out,
        "classes": classes_out,
        "headline": headline,
        "level_mix": level_mix,
        "counts": counts,
        "events": events,
    }


def _is_result(quantity: Any) -> bool:
    """A measured-quantity claim (not an anchor, product stage or calibration run)."""
    return (V.anchor_id(quantity) is None and V.product_type(quantity) is None
            and not V.is_calibration(quantity))


def _post_hoc_reason(c: dict, preregs: dict[str, dict]) -> Optional[str]:
    p, a = _payload(c), _analysis(c)
    pid = p.get("prereg_id")
    if not pid:
        return "no prereg_id"
    pr = preregs.get(pid)
    if pr is None:
        return f"prereg {pid} not found"
    if pr.get("token_id") != c.get("token_id"):
        return f"prereg {pid} belongs to another token"
    if _payload(pr).get("config_sha256") != (a.get("config") or {}).get("sha256"):
        return "config sha256 differs from the prereg"
    if not parse_ts(pr.get("received_at")) < parse_ts(c.get("received_at")):
        return "prereg not received before the claim"
    return None


# =========================================================================== needs
def _cost(cfg: RulesConfig, key: str, cls: str) -> tuple[dict, str]:
    table = cfg.get("needs", "cost", key, default={}) or {}
    row = dict(table.get(cls) or table.get("*") or {})
    tier = row.pop("tier", "standard")
    cost = {
        "cpu_hours": row.get("cpu_hours", 0.0),
        "download_gb": row.get("download_gb", 0.0),
        "needs_mcmc": bool(row.get("needs_mcmc", False)),
        "install_risk": row.get("install_risk", "med"),
    }
    return cost, tier


def _need(cfg: RulesConfig, need_id: str, kind: str, cost_key: str, cls: str, reason: str,
          target: Optional[str] = None) -> dict:
    cost, tier = _cost(cfg, cost_key, cls)
    item = {"need_id": need_id, "kind": kind, "class": cls, "reason": reason, "cost": cost, "tier": tier}
    if target is not None:
        item["target"] = target
    return item


def active_leases(objects: list[dict], now: datetime, config: Any) -> dict[str, dict]:
    """need_id -> {"lease_id", "token_id", "leased_until"} for leases active at `now`."""
    cfg = _cfg(config)
    default_h = cfg.get("needs", "lease_hours_default", default=24)
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=_order)
    consumed = {_payload(o).get("lease_id") for o in objs if o.get("kind") in ("claim", "check")}
    withdrawn = {_payload(o).get("target") for o in objs if o.get("kind") == "withdrawal"}
    granted: dict[str, dict] = {}
    for o in objs:
        if o.get("kind") != "lease":
            continue
        need_id = _payload(o).get("need_id")
        start = parse_ts(o.get("received_at"))
        hours = _payload(o).get("hours", default_h)
        end = start + timedelta(hours=hours if _num(hours) else default_h)
        holder = granted.get(need_id)
        if holder and holder["_end"] > start and holder["token_id"] != o.get("token_id"):
            continue  # someone else holds it
        granted[need_id] = {"lease_id": o["id"], "token_id": o.get("token_id"), "_end": end,
                            "_released": o["id"] in consumed or o["id"] in withdrawn}
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return {
        n: {"lease_id": g["lease_id"], "token_id": g["token_id"], "leased_until": iso(g["_end"])}
        for n, g in sorted(granted.items(), key=lambda kv: str(kv[0]))
        if g["_end"] > now and not g["_released"]
    }


def needs(status: dict, objects: list[dict], now: datetime, config: Any) -> list[dict]:
    """Ranked needs list (rules.md §7)."""
    cfg = _cfg(config)
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=_order)
    claims_st = status.get("claims") or {}
    max_counted = cfg.get("needs", "max_counted_for_check_need", default=1)

    main: list[dict] = []
    # 1. checks on claims with 0-1 counted checks, oldest first
    for o in objs:
        st = claims_st.get(o["id"]) if o.get("kind") == "claim" else None
        if st and st["status"] == "unchecked" and len(st["counted_checks"]) <= max_counted \
                and not V.is_calibration(_payload(o).get("quantity")):  # calibration runs need no checks
            n = len(st["counted_checks"])
            main.append(_need(cfg, f"check:{o['id']}", "check", "check", st["derived_class"],
                              f"claim has {n} counted check(s)", target=o["id"]))
    # 2. missing anchors: v1.1 anchor stages (rules.md §8.6) with no product claim yet
    present = set()
    for o in objs:
        st = claims_st.get(o["id"])
        pt = V.product_type(_payload(o).get("quantity")) if o.get("kind") == "claim" else None
        if pt and st and st["status"] not in ACTIVE_EXCLUDED:
            present.add((st["derived_class"], pt))
    for cls, types in sorted((cfg.get("anchor_stages", default={}) or {}).items()):
        if (status.get("classes") or {}).get(cls, {}).get("anchor_status") == "replicated":
            continue
        for pt in sorted(types):
            if (cls, pt) not in present:
                main.append(_need(cfg, f"anchor:{pt}", "anchor", "anchor", cls,
                                  f"anchor stage {pt} for class {cls} has no product claim"))
    # 3. classes with no eligible claim
    for cls in V.CLASSES:
        if cls == "combined":
            continue
        if (status.get("classes") or {}).get(cls, {}).get("representative") is None:
            main.append(_need(cfg, f"claim:{cls}", "claim", "claim", cls, f"class {cls} has no eligible claim"))
    # 4. disputes needing analysis-independent checks
    for o in objs:
        st = claims_st.get(o["id"]) if o.get("kind") == "claim" else None
        if st and st["status"] == "disputed":
            main.append(_need(cfg, f"dispute:{o['id']}", "check", "dispute", st["derived_class"],
                              "disputed; needs analysis-independent agreeing checks", target=o["id"]))
    # the onboarding task is always available
    main.append(_need(cfg, "baseline", "baseline", "baseline", "planck",
                      "onboarding: reproduce Planck PR3 TTTEEE+lowE LCDM H0 as calibration:planck-pr3-baseline"))

    # 5. ideas by votes (exploration items)
    withdrawn = {_payload(o).get("target") for o in objs if o.get("kind") == "withdrawal"}
    voters: dict[str, set] = {}
    for o in objs:
        if o.get("kind") == "vote":
            voters.setdefault(_payload(o).get("idea_id"), set()).add(o.get("token_id"))
    rank = {o["id"]: i for i, o in enumerate(objs)}
    ideas = [o for o in objs if o.get("kind") == "idea" and o["id"] not in withdrawn]
    ideas.sort(key=lambda o: (-len(voters.get(o["id"], ())), rank[o["id"]]))
    explore = []
    for o in ideas:
        cls = _payload(o).get("class") or "combined"
        item = _need(cfg, f"idea:{o['id']}", "claim", "idea", cls,
                     f"idea with {len(voters.get(o['id'], ()))} vote(s); exploration, never feeds the headline",
                     target=o["id"])
        item["exploration"] = True
        explore.append(item)

    # interleave: every Nth item is an exploration item
    every = cfg.get("needs", "exploration_every", default=4)
    ranked: list[dict] = []
    pending_main, pending_exp = list(main), list(explore)
    while pending_main or pending_exp:
        pos = len(ranked) + 1
        if pending_exp and (pos % every == 0 or not pending_main):
            ranked.append(pending_exp.pop(0))
        else:
            ranked.append(pending_main.pop(0))

    # leases: annotate and move leased items after unleased ones (stable)
    leases = active_leases(objs, now, cfg)
    free, held = [], []
    for item in ranked:
        lease = leases.get(item["need_id"])
        if lease:
            item["leased_until"] = lease["leased_until"]
            held.append(item)
        else:
            free.append(item)
    return free + held
