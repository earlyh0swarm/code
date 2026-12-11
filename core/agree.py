"""Agreement tests: §2 (values and intermediates), §5 (product stages), §8 (tensions), §9.5 (shard samples). Pure."""
from __future__ import annotations

import math
from typing import Any, Optional

from .config import RulesConfig


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _r(x: float) -> float:
    return round(float(x), 6)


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
    """§2: the overlap-dependent test on the value and on every intermediate both posted."""
    eps = cfg.get("tolerances", "float_eps", default=1e-12)
    mc = _mc_factor(check_a, claim_a) if kind == "identical" else 0.0
    xa, sa = check_a.get("value"), check_a.get("sigma")
    xc, sc = claim_a.get("value"), claim_a.get("sigma")
    if not (_num(xa) and _num(sa) and _num(xc) and _num(sc) and sc > 0):
        return False, {"kind": kind}, ["value or sigma missing"]
    cap = bool(cfg.get("tolerances", "checker_sigma_cap", default=True))
    if cap:  # §2: the checker's sigma is min(sigma_K, sigma_C): a wider uncertainty cannot buy agreement
        sa = min(sa, sc)
    thr = _threshold(kind, sa, sc, mc, cfg)
    d = abs(xa - xc)
    ok = d <= thr + eps
    tol = {"kind": kind, "threshold_sigma": _r(thr / sc), "delta_sigma": _r(d / sc),
           "pull": _r(d / thr) if thr > 0 else None}
    failures = [] if ok else [f"value: |delta| = {_r(d / sc)} sigma > {_r(thr / sc)} sigma ({kind})"]
    ia, ic = check_a.get("intermediates") or {}, claim_a.get("intermediates") or {}
    for name in cfg.get("tolerances", "intermediates", default=[]):
        p, q = ia.get(name), ic.get(name)
        if not (isinstance(p, dict) and isinstance(q, dict)):
            continue
        if not all(_num(v) for v in (p.get("value"), p.get("sigma"), q.get("value"), q.get("sigma"))) \
                or q["sigma"] <= 0:
            continue
        sk = min(p["sigma"], q["sigma"]) if cap else p["sigma"]
        t2 = _threshold(kind, sk, q["sigma"], mc, cfg)
        d2 = abs(p["value"] - q["value"])
        if d2 > t2 + eps:
            failures.append(f"{name}: |delta| = {_r(d2 / q['sigma'])} sigma > {_r(t2 / q['sigma'])} sigma ({kind})")
    return not failures, tol, failures


def criteria_pass(crit: Any, result: Any) -> bool:
    """Do metrics meet a criteria block ({key: {lt|gt|abs_lt, ratio_with?, err_floor?}})?

    v1.3.23: with `err_floor`, the divisor is max(err, err_floor); a missing or negative err still fails."""
    if not isinstance(crit, dict) or not isinstance(result, dict):
        return False
    for fname, rule in crit.items():
        x = result.get(fname)
        if not _num(x):
            return False
        if "ratio_with" in rule:
            err = result.get(rule["ratio_with"])
            floor = rule.get("err_floor")
            if _num(floor) and floor > 0:
                if not _num(err) or err < 0:
                    return False
                err = max(err, floor)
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


def stage_agreement(ptype: str, check_a: dict, cfg: RulesConfig) -> tuple[bool, list[str]]:
    """§5: the reproducing check's analysis.products[].stage_metrics for the target's type."""
    crit = cfg.get("stages", ptype)
    prods = [x for x in (check_a.get("products") or []) if isinstance(x, dict) and x.get("product_type") == ptype]
    metrics = [x.get("stage_metrics") for x in prods if isinstance(x.get("stage_metrics"), dict)]
    if not metrics:
        return False, [f"stage_metrics for {ptype} missing"]
    failures = []
    for m in metrics:
        if criteria_pass(crit, m):
            continue
        bad = [k for k in sorted(crit) if not criteria_pass({k: crit[k]}, m)] if isinstance(crit, dict) else []
        failures.append(f"stage_metrics for {ptype} fail the stage tolerances ({', '.join(bad or sorted(crit))})")
    return not failures, failures


def shard_sample_agreement(ptype: str, payload: dict, sample: Optional[list[str]], cfg: RulesConfig) -> tuple[bool, list[str]]:
    """§9.5: covers every sampled shard, and every shard_results[] entry passes (flag and §5 metrics)."""
    if sample is None:
        return False, ["the hub has not drawn this product's shard sample yet"]
    results = [r for r in (payload.get("shard_results") or []) if isinstance(r, dict)]
    covered = {r.get("shard_id") for r in results}
    missing = [s for s in sample if s not in covered]
    failures = []
    if missing:
        failures.append(f"shard sample not covered: {', '.join(missing[:5])}{' ...' if len(missing) > 5 else ''}")
    crit = cfg.get("stages", ptype)
    bad = [r.get("shard_id") for r in results
           if r.get("pass") is not True or (crit is not None and not criteria_pass(crit, r.get("metrics")))]
    if bad:
        failures.append(f"shard results failing §5: {', '.join(str(b) for b in bad[:5])}{' ...' if len(bad) > 5 else ''}")
    if not results:
        failures.append("no shard_results")
    return not failures, failures


def tension_agreement(check_a: dict, claim_a: dict, cfg: RulesConfig) -> tuple[bool, dict, list[str]]:
    """§8: two significances agree when |delta sigma| <= tensions.agree_sigma."""
    lim = float(cfg.get("tensions", "agree_sigma", default=0.5))
    xa, xc = check_a.get("value"), claim_a.get("value")
    if not (_num(xa) and _num(xc)):
        return False, {"kind": "tension"}, ["significance missing"]
    d = abs(xa - xc)
    ok = d <= lim + cfg.get("tolerances", "float_eps", default=1e-12)
    tol = {"kind": "tension", "threshold_sigma": _r(lim), "delta_sigma": _r(d)}
    return ok, tol, [] if ok else [f"significances differ by {_r(d)} sigma > {_r(lim)}"]
