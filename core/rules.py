"""Rules engine (rules.md v1.2.0, §2-§10). Pure and deterministic: same inputs, same output.

evaluate() turns ledger objects + rerun results (+ ingest-supplied mirror states and
sample commits) into status.schema.json. needs() turns that status back into the ranked
needs list (api.md §5 needs.json). lease_refusal() is the ingest-time lease decision (§9.3).

The only I/O helper is load_config(), which the *caller* uses to read core/rules_v1.yaml.
"""
from __future__ import annotations

import math
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from . import availability as A
from . import heavy as H
from . import vocab as V
from .agree import (agreement, criteria_pass, shard_sample_agreement, stage_agreement,  # noqa: F401
                    tension_agreement)
from .config import RulesConfig, as_config, dumps, iso, load_config, order_key, parse_ts  # noqa: F401
from .fingerprint import class_from_signals, fingerprint, independence, normalize, overlap
from .validate import local_h0_findings, need_stage, stage_need_id
from .validate import warnings as static_warnings

ACTIVE_EXCLUDED = ("superseded", "withdrawn")
BASELINE_QUANTITY = "calibration:planck-pr3-baseline"
lease_refusal = H.lease_refusal
_cfg = as_config
_order = order_key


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


def is_baseline(claim: dict, cfg: RulesConfig) -> bool:
    """§9.9: a calibration:planck-pr3-baseline within gate.baseline_tolerance_sigma of gate.baseline_h0."""
    p, a = _payload(claim), _analysis(claim)
    g = cfg.get("gate", default={})
    if p.get("quantity") != BASELINE_QUANTITY or a.get("model") != "LCDM":
        return False
    ids = {i.get("dataset_id") for i in a.get("inputs", []) if isinstance(i, dict)}
    if g.get("baseline_datasets") and ids != set(g["baseline_datasets"]):
        return False
    spectra = ((a.get("knobs") or {}).get("cmb") or {}).get("spectra")
    if g.get("baseline_spectra") and normalize(spectra) != normalize(list(g["baseline_spectra"])):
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
    mirrors: Optional[dict[str, dict]] = None,
    ingest_commits: Optional[dict[str, str]] = None,
) -> dict:
    """Compute status.schema.json.

    objects          ledger objects (api.md §4), any order
    reruns           object id -> latest rerun_result
    now              evaluation time (naive = UTC)
    config           RulesConfig (or dict) from load_config()
    ledger_commit    echoed into the status
    meta             ledger/meta.json (its `recipe` switches the headline to recipe mode)
    recipe           parsed headline recipe; defaults to config["recipe"] (load_config(recipe=...))
    previous_status  the previous status, for event history
    mirrors          product claim id -> {"state": pending|mirrored|failed, "locations"?, "error"?}
                     (rules.md §10; supplied by ingest; missing = pending)
    ingest_commits   object id -> ledger commit hash before that object's ingestion (the §9.5
                     sample seed; supplied by ingest; missing = sample not drawn yet)
    """
    cfg = as_config(config)
    reruns, mirrors, ingest_commits = reruns or {}, mirrors or {}, ingest_commits or {}
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=order_key)
    by_id = {o["id"]: o for o in objs}
    rank = {o["id"]: i for i, o in enumerate(objs)}
    of_kind = lambda k: [o for o in objs if o.get("kind") == k]  # noqa: E731
    claims, checks = of_kind("claim"), of_kind("check")
    claim_ids = {c["id"] for c in claims}

    def q_of(oid: str) -> Any:
        return _payload(by_id[oid]).get("quantity") if oid in by_id else None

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

    # ---- products and heavy slots (§5, §9)
    product_stage = {c["id"]: V.product_type(q_of(c["id"])) for c in claims
                     if V.product_type(q_of(c["id"])) in V.PRODUCT_TYPES}
    heavy_needs, admission = H.heavy_needs(objs, cfg, product_stage)
    samples = {cid: H.product_sample(by_id[cid], pt, ingest_commits.get(cid), cfg)
               for cid, pt in product_stage.items() if pt in V.HEAVY_STAGES}

    def heavy_product(cid: Optional[str]) -> bool:
        return product_stage.get(cid) in V.HEAVY_STAGES

    # ---- provenance chains (§1.8, §2, §6)
    memo: dict[str, tuple] = {}

    def chain(oid: str, stack: tuple = ()) -> tuple[list[dict], list[str], Optional[str], frozenset]:
        """(root inputs, upstream claim ids, reason it is not raw-rooted or None, class signals)."""
        if oid in memo:
            return memo[oid]
        o = by_id[oid]
        p, a = _payload(o), _analysis(o)
        roots: list[dict] = []
        ups: list[str] = []
        why: Optional[str] = None
        signals: set[str] = set()
        t = p.get("tension") if V.tension_id(p.get("quantity")) else None
        if o.get("kind") == "check":  # a check of a tension inherits its reference-only sides (§8)
            tgt = by_id.get(p.get("target"))
            tp = _payload(tgt) if tgt is not None else {}
            t = tp.get("tension") if V.tension_id(tp.get("quantity")) else None
        reference_only = {c.get("dataset_id") for c in (t or {}).get("compares", [])
                          if isinstance(c, dict) and c.get("reference_only") is True}

        def follow(cid: str, via: str) -> None:
            nonlocal why
            if cid in stack or cid == oid:
                why = why or f"chain cycle at {cid}"
                return
            sub_roots, sub_ups, sub_why, sub_sig = chain(cid, stack + (oid,))
            ups.extend([cid] + [x for x in sub_ups if x not in ups])
            if sub_why:
                why = why or f"{cid}: {sub_why}"
            pt = product_stage.get(cid)
            if via == "product" and pt is not None:
                sig = V.stage_signal(pt)
                if sig == "primary":
                    signals.update((sub_sig & {"planck", "ground"}) or {"planck"})
                elif sig:
                    signals.add(sig)  # lensing: the maps behind a reconstruction never decide the class
                roots.extend(sub_roots)
            else:
                roots.extend(sub_roots)
                signals.update(sub_sig)

        for inp in a.get("inputs", []):
            if not isinstance(inp, dict):
                continue
            role, ds = inp.get("role"), inp.get("dataset_id")
            if ds in reference_only:
                continue  # §8: a reference-only side never feeds the result
            if role == "product":
                fc = inp.get("from_claim")
                if fc not in claim_ids or product_stage.get(fc) is None:
                    why = why or f"product input from {fc!r}, which is not a product claim"
                    continue
                follow(fc, "product")
                continue
            roots.append(inp)
            if role in V.CLASS_ROLES and isinstance(ds, str) and V.dataset_signal(ds):
                signals.add(V.dataset_signal(ds))
            if role == "raw" and ds not in V.RAW_ROOTS:
                why = why or f"{ds!r} is not a raw root"
            elif role not in V.ROOTED_ROLES:
                why = why or f"input role {role!r} is a published reduced product"
        deps = p.get("depends_on") if o.get("kind") == "claim" else None
        for dep in deps if isinstance(deps, list) else []:
            if dep not in claim_ids:
                why = why or f"depends_on {dep!r}, which is not a known claim"
                continue
            follow(dep, "depends_on")
        res = (roots, sorted(set(ups), key=lambda x: rank[x]), why, frozenset(signals))
        memo[oid] = res
        return res

    chains = {o["id"]: chain(o["id"]) for o in claims + checks}

    def class_of(cid: str) -> str:
        pt = product_stage.get(cid)
        roots, _, _, sig = chains[cid]
        if pt is not None:
            if pt in V.PRIMARY_CMB_STAGES:
                own = {V.dataset_signal(i.get("dataset_id")) for i in roots if isinstance(i.get("dataset_id"), str)}
                return "ground-cmb" if "ground" in (own | sig) and "planck" not in (own | sig) else "planck"
            return V.STAGE_HOME.get(pt, "combined")
        return class_from_signals(set(sig), (_analysis(by_id[cid]).get("knobs") or {}).get("rd_source"))

    cls_of = {c["id"]: class_of(c["id"]) for c in claims}
    fp = {c["id"]: fingerprint(_analysis(c), b"") for c in claims}

    def verified(o: dict) -> Optional[bool]:
        p = _payload(o)
        if o.get("kind") == "claim" and _analysis(o).get("level") == "compressed":
            return False
        if o.get("kind") == "check" and p.get("check_type") == "critique":
            return False
        if heavy_product(o["id"]) or (o.get("kind") == "check" and heavy_product(p.get("target"))):
            return None  # §3: heavy stages are not rerun on CI; §9.5 replaces verification
        rr = reruns.get(o["id"])
        if not isinstance(rr, dict):
            return None
        return rr.get("pass") is True and rr.get("object_id", o["id"]) == o["id"]

    # ---- checks (§4)
    check_out: dict[str, dict] = {}
    counted_on: dict[str, list[str]] = {c["id"]: [] for c in claims}
    counted_fps: dict[str, set[str]] = {c["id"]: set() for c in claims}
    check_agrees: dict[str, bool] = {}
    for k in checks:
        p, ka = _payload(k), _analysis(k)
        entry: dict[str, Any] = {"verified": verified(k), "overlap": "n/a", "independence": "none",
                                 "agrees": None, "counted": False, "reasons": []}
        check_out[k["id"]] = entry
        target = by_id.get(p.get("target"))
        if target is None or target.get("kind") != "claim":
            entry["reasons"].append("target_unknown: target is not a known claim")
            continue
        if p.get("check_type") == "critique":
            entry["reasons"].append("critique: shown alongside, never verified or counted")
            continue
        cid, ca = target["id"], _analysis(target)
        ptype = product_stage.get(cid)
        if not ka:
            entry["reasons"].append("no analysis")
            continue
        ov = overlap(ka, ca)
        if V.tension_id(q_of(cid)) is not None:
            ok, tol, failures = tension_agreement(ka, ca, cfg)
        elif ptype is not None and p.get("check_type") == "shard_sample":
            sample = (samples.get(cid) or {}).get("shards")
            ok, failures = shard_sample_agreement(ptype, p, sample if heavy_product(cid) else None, cfg)
            tol = {"kind": f"shard_sample:{ptype}"}
        elif ptype is not None and cfg.get("stages", ptype) is not None:
            ok, failures = stage_agreement(ptype, ka, cfg)
            tol = {"kind": f"stage:{ptype}"}
        else:
            ok, tol, failures = agreement(ka, ca, ov, cfg)
        entry.update(overlap=ov, tolerance=tol, independence=independence(ka, ca), agrees=ok)
        entry["reasons"] += failures
        check_agrees[k["id"]] = ok
        kfp = fingerprint(ka, b"")

        blockers = []
        if k["id"] in withdrawn:
            blockers.append("withdrawn")
        if p.get("check_type") == "shard_sample" and not heavy_product(cid):
            blockers.append("shard_sample applies to heavy stages only")
        if not heavy_product(cid):
            if entry["verified"] is None:
                blockers.append("not verified: spot-check rerun pending")
            elif entry["verified"] is False:
                blockers.append("not verified: spot-check rerun failed")
        if k.get("token_id") == target.get("token_id"):
            blockers.append("same token as the claim (the producer)")
        if heavy_product(cid):
            need = heavy_needs[stage_need_id(ptype)]
            if any(ls.slot == "producer" and ls.token == k.get("token_id") for ls in need.leases):
                blockers.append("the token holds a producer lease on this need (a co-producer, not a reproduction)")
            adm = admission.get(k["id"])
            if adm and not adm["admitted"]:
                blockers.append("unleased_heavy: no reproduction slot was free when it was ingested")
            elif adm and adm["unleased"]:
                entry["reasons"].append("unleased_heavy: accepted into a free reproduction slot")
        if kfp == fp[cid]:
            blockers.append("duplicate_fingerprint: same fingerprint as the claim")
        elif kfp in counted_fps[cid]:
            blockers.append("duplicate_fingerprint: same fingerprint as an already-counted check")
        chain_k = (ka.get("chain") or {}).get("sha256")
        if p.get("check_type") == "repeat" and chain_k and chain_k == (ca.get("chain") or {}).get("sha256"):
            blockers.append("chain reuse: repeat uses the claim's own chain")
        k_why = chains[k["id"]][2]
        if k_why and not V.is_calibration(q_of(cid)):
            blockers.append("not_raw_rooted: " + k_why)
        entry["reasons"] += blockers
        if not blockers:
            entry["counted"] = True
            counted_on[cid].append(k["id"])
            counted_fps[cid].add(kfp)

    # ---- first-claim gate (§9.9)
    baseline_ok = {c["id"]: is_baseline(c, cfg) for c in claims}

    def gate_open(c: dict) -> bool:
        if V.is_calibration(q_of(c["id"])):
            return True
        tok, r = c.get("token_id"), rank[c["id"]]
        for b in claims:
            if b.get("token_id") == tok and rank[b["id"]] < r and baseline_ok[b["id"]] \
                    and verified(b) is True and b["id"] not in withdrawn:
                return True
        for k in checks:
            tgt = by_id.get(_payload(k).get("target"))
            if k.get("token_id") == tok and rank[k["id"]] < r and check_out[k["id"]]["counted"] \
                    and tgt is not None and not V.is_calibration(q_of(tgt["id"])):
                return True
        return False

    # ---- claim status (§4, §10)
    claim_out: dict[str, dict] = {}
    min_agree = cfg.get("replication", "min_agreeing", default=2)
    min_clear = cfg.get("replication", "min_clearing", default=2)
    for c in claims:
        cid, a = c["id"], _analysis(c)
        reasons: list[str] = []
        v = verified(c)
        heavy = heavy_product(cid)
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
        elif not heavy and v is not True:
            status = "pending_verification"
            reasons.append("own spot-check rerun " + ("pending" if v is None else "failed"))
        elif not gate_open(c):
            status = "pending_verification"
            reasons.append("first-claim gate: token holds no earlier verified baseline or counted check")
        else:
            standing = []
            for d in disagreeing:
                later = [k for k in agreeing if rank[k] > rank[d]]
                cleared = len(later) >= min_clear and any(
                    independence(_analysis(by_id[k]), _analysis(by_id[d])) == "analysis" for k in later)
                if not cleared:
                    standing.append(d)
            indep = [k for k in agreeing if check_out[k]["independence"] in ("implementation", "analysis")]
            if standing:
                status = "disputed"
                reasons.append("standing verified disagreement: " + ", ".join(standing))
            elif len(agreeing) >= min_agree and indep:
                status = "replicated"
                reasons.append(f"{len(agreeing)} counted agreeing checks besides the producer, {len(indep)} independent")
            else:
                status = "unchecked"
                reasons.append(f"{len(agreeing)} counted agreeing check(s) besides the producer; {min_agree} needed "
                               "with at least one independent")
        out = {"status": status, "verified": v, "flags": [], "reasons": reasons,
               "counted_checks": list(counted), "fingerprint": fp[cid], "derived_class": cls_of[cid]}
        if cid in product_stage:
            m = mirrors.get(cid) if isinstance(mirrors.get(cid), dict) else {"state": "pending"}
            out["mirror"] = {k: m[k] for k in ("state", "locations", "error") if k in m}
            if out["mirror"].get("state") != "mirrored" and status == "replicated":
                out["status"] = "unchecked"
                reasons.append(f"counts once the hub copy is complete (mirror state {out['mirror'].get('state')})")
            adm = admission.get(cid)
            if adm and not adm["admitted"] and out["status"] == "replicated":
                out["status"] = "unchecked"
            if adm and not adm["admitted"]:
                reasons.append("unleased_heavy: no producer slot was free when it was ingested; it does not count")
            if heavy:
                out["sample"] = samples.get(cid)
        claim_out[cid] = out

    def active(cid: str) -> bool:
        return claim_out[cid]["status"] not in ACTIVE_EXCLUDED

    # ---- flags and eligibility (§4, §6)
    preregs = {o["id"]: o for o in of_kind("prereg")}
    seen_fp: set[str] = set()
    for c in claims:
        cid, p, a = c["id"], _payload(c), _analysis(c)
        out = claim_out[cid]
        flags: set[str] = set()
        cls = cls_of[cid]
        _, ups, why, _ = chains[cid]
        calibration = V.is_calibration(p.get("quantity"))
        if why and not calibration:
            flags.add("not_raw_rooted")
            out["reasons"].append("not_raw_rooted: " + why)
        if any(isinstance(i, dict) and i.get("role") == "auxiliary" for i in a.get("inputs", [])):
            flags.add("auxiliary_input")
        lh0 = local_h0_findings(a)
        if lh0:
            flags.add("local_h0_information")
            out["reasons"].append("local_h0_information: " + lh0[0]["hint"])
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
        ph = _post_hoc_reason(c, preregs)
        if ph:
            flags.add("post_hoc")
            out["reasons"].append("post_hoc: " + ph)
        if cls == "bao-early-rd" and (a.get("knobs") or {}).get("rd_source") == "cmb":
            flags.add("rd_source_cmb")
        if "personal_host" in static_warnings("claim", p, []) or "personal_host" in (c.get("warnings") or []):
            flags.add("personal_host")
        if (admission.get(cid) or {}).get("unleased"):
            flags.add("unleased_heavy")
        unreplicated = [x for x in ups if claim_out[x]["status"] != "replicated"]
        out["chain"] = ups
        out["headline_eligible"] = (
            p.get("quantity") == "H0"
            and out["status"] == "replicated"
            and a.get("model") in V.HEADLINE_MODELS
            and cls != "combined"
            and "rd_source_cmb" not in flags
            and not why and not calibration and not lh0
            and not unreplicated
        )
        if unreplicated and out["status"] == "replicated" and p.get("quantity") == "H0":
            out["reasons"].append("chain claims not yet replicated: " + ", ".join(unreplicated))
        out["flags"] = sorted(flags)

    # ---- tensions (§8)
    tensions_out: dict[str, dict] = {}
    for c in claims:
        p = _payload(c)
        if V.tension_id(p.get("quantity")) is None or not isinstance(p.get("tension"), dict):
            continue
        t = p["tension"]
        classes = set(V.split_classes(t.get("split_id")))
        for side in t.get("compares", []):
            if isinstance(side, dict) and side.get("object_id") in cls_of:
                classes.add(cls_of[side["object_id"]])
        if not classes and cls_of[c["id"]] != "combined":
            classes.add(cls_of[c["id"]])
        label = t.get("split_id") or " vs ".join(str(s.get("label")) for s in t.get("compares", []) if isinstance(s, dict))
        tensions_out[c["id"]] = {"kind": t.get("kind"), "label": label,
                                 "significance_sigma": _analysis(c).get("value", t.get("significance_sigma")),
                                 "status": claim_out[c["id"]]["status"], "classes": sorted(classes - {"combined"}),
                                 **({"split_id": t["split_id"]} if t.get("split_id") else {})}
    warn_sigma = float(cfg.get("tensions", "warning_sigma", default=3.0))

    def consistency(cls: str) -> dict:
        tests = []
        for split in V.REQUIRED_SPLITS.get(cls) or []:
            cands = [tid for tid, e in tensions_out.items() if e.get("split_id") == split and e["kind"] == "internal"
                     and cls in e["classes"] and active(tid)]
            rep = [tid for tid in cands if claim_out[tid]["status"] == "replicated"]
            pick = (rep or cands or [None])[-1]
            if pick is None:
                tests.append({"split_id": split, "status": "missing"})
            else:
                tests.append({"split_id": split, "tension_claim": pick, "status": claim_out[pick]["status"],
                              "significance_sigma": tensions_out[pick]["significance_sigma"]})
        touching = [e["significance_sigma"] for tid, e in tensions_out.items()
                    if cls in e["classes"] and claim_out[tid]["status"] == "replicated" and _num(e["significance_sigma"])]
        worst = _r(max(touching)) if touching else None
        return {"tests": tests, "worst_sigma": worst, "warning": worst is not None and worst >= warn_sigma}

    consistency_by = {cls: consistency(cls) for cls in V.RESULT_CLASSES}
    for c in claims:
        out = claim_out[c["id"]]
        if out["headline_eligible"] and consistency_by.get(cls_of[c["id"]], {}).get("warning"):
            out["flags"] = sorted(set(out["flags"]) | {"consistency_warning"})

    # ---- availability (§7)
    avail_out, blocked_by, avail_summary = A.findings(objs)

    # ---- classes (§6)
    non_heavy_leases = active_leases(objs, now, cfg)

    def family_ok(cls: str, cid: str) -> bool:
        if product_stage.get(cid) not in V.PRIMARY_CMB_STAGES:
            return True
        return cls_of[cid] == ("ground-cmb" if cls == "ground-cmb" else "planck")

    def chain_depth(cls: str) -> list[dict]:
        rows = []
        for stage in V.CLASS_CHAINS.get(cls, ()):
            prods = [cid for cid, pt in product_stage.items() if pt == stage and active(cid) and family_ok(cls, cid)]
            if any(claim_out[cid]["status"] == "replicated" and not chains[cid][2] for cid in prods):
                st = "replicated"
            elif prods or (stage in V.HEAVY_STAGES and heavy_needs[stage_need_id(stage)].summary(now)["in_progress"]) \
                    or stage_need_id(stage) in non_heavy_leases:
                st = "in_progress"
            else:
                st = "none"
            rows.append({"stage": stage, "status": st})
        return rows

    classes_out: dict[str, dict] = {}
    reps: dict[str, Optional[dict]] = {}
    for cls in V.CLASSES:
        members = [c for c in claims if cls_of[c["id"]] == cls and V.is_result(q_of(c["id"]))]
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
        ext: dict[str, list[dict]] = {}
        for c in members:
            out, a = claim_out[c["id"]], _analysis(c)
            if q_of(c["id"]) == "H0" and out["status"] == "replicated" and a.get("model") not in V.HEADLINE_MODELS \
                    and not chains[c["id"]][2] and all(claim_out[x]["status"] == "replicated" for x in chains[c["id"]][1]):
                ext.setdefault(str(a.get("model")), []).append(a)
        entry: dict[str, Any] = {
            "representative": rep,
            "n_replicated": sum(1 for c in members if claim_out[c["id"]]["status"] == "replicated"
                                and q_of(c["id"]) == "H0"),
            "claims": [c["id"] for c in members],
            "spread": spread,
            "state": "blocked" if cls in blocked_by else ("active" if any(active(c["id"]) for c in members) else "empty"),
            "overlaps": sorted(V.CLASS_OVERLAPS.get(cls) or []),
            "extensions": {m: {"value": _r(statistics.median([x["value"] for x in xs])),
                               "sigma": _r(statistics.median([x["sigma"] for x in xs]))} for m, xs in sorted(ext.items())},
        }
        if cls in blocked_by:
            entry["blocked_by"] = blocked_by[cls]
        if cls != "combined":
            entry["chain_depth"] = chain_depth(cls)
            entry["consistency"] = consistency_by[cls]
        classes_out[cls] = entry

    # ---- headline (§6): chi2/PTE only in recipe mode
    headline: dict[str, Any] = {"mode": "class_table_only"}
    recipe = recipe if recipe is not None else cfg.get("recipe")
    recipe_name = (meta or {}).get("recipe")
    if recipe_name and isinstance(recipe, dict):
        combo = gls(reps, recipe)
        headline = {"mode": "recipe", "recipe": str(recipe_name)}
        if combo:
            headline.update(combo)

    # ---- slots (§9)
    slots_out: dict[str, dict] = {}
    for need_id, need in sorted(heavy_needs.items()):
        entry = need.summary(now)
        current = [cid for cid, pt in product_stage.items() if pt == need.ptype and active(cid)]
        current.sort(key=lambda x: rank[x])
        if current and samples.get(current[0]):
            entry["sample"] = samples[current[0]]
        slots_out[need_id] = entry

    # ---- level mix and counts
    level_mix = {lvl: 0 for lvl in V.VOCAB["levels"]}
    for c in claims:
        if active(c["id"]) and _analysis(c).get("level") in level_mix:
            level_mix[_analysis(c)["level"]] += 1
    act = [c for c in claims if active(c["id"])]
    counts = {
        "availability": len(of_kind("availability")),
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
        "heartbeats": len(of_kind("heartbeat")),
        "ideas": len(of_kind("idea")),
        "leases": len(of_kind("lease")),
        "observations": len(of_kind("observation")),
        "preregs": len(preregs),
        "tensions": len(tensions_out),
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
        "tensions": tensions_out,
        "availability": avail_out,
        "availability_summary": avail_summary,
        "slots": slots_out,
    }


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


# =========================================================================== needs (§9)
BRIEF = {"availability": "scout", "calibration": "baseline", "check": "checker", "claim": "explorer",
         "dispute": "sceptic", "idea": "explorer", "split": "sceptic", "stage": "producer"}
COST_KEY = {"availability": "idea", "calibration": "baseline", "check": "check", "claim": "claim",
            "dispute": "dispute", "idea": "idea", "split": "claim", "stage": "claim"}


def _cost(cfg: RulesConfig, kind: str, cls: str, heavy: bool) -> tuple[dict, str]:
    table = cfg.get("needs", "cost", COST_KEY.get(kind, kind), default={}) or {}
    row = dict(table.get(cls) or table.get("*") or {})
    tier = "heavy" if heavy else row.pop("tier", "standard")
    row.pop("tier", None)
    cost = {
        "cpu_hours": row.get("cpu_hours", 0.0),
        "download_gb": row.get("download_gb", 0.0),
        "needs_mcmc": bool(row.get("needs_mcmc", False)),
        "install_risk": "high" if heavy else row.get("install_risk", "med"),
        "facility": "cluster" if heavy else "workstation",
    }
    return cost, tier


def _need(cfg: RulesConfig, need_id: str, kind: str, cls: str, reason: str, *, target: Optional[str] = None,
          quantity: Optional[str] = None, stage: Optional[str] = None, heavy: bool = False) -> dict:
    cost, tier = _cost(cfg, kind, cls, heavy)
    item = {"need_id": need_id, "kind": kind, "class": cls, "brief": BRIEF.get(kind, "explorer"),
            "reason": reason, "cost": cost, "tier": tier, "in_progress": 0}
    for k, v in (("target", target), ("quantity", quantity), ("stage", stage)):
        if v is not None:
            item[k] = v
    return item


def active_leases(objects: list[dict], now: datetime, config: Any) -> dict[str, dict]:
    """need_id -> {"lease_id", "token_id", "leased_until"} for active leases on NON-heavy needs (§9.2)."""
    cfg = as_config(config)
    default_h = cfg.get("needs", "lease_hours_default", default=24)
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=order_key)
    consumed = {_payload(o).get("lease_id") for o in objs if o.get("kind") in ("claim", "check")}
    withdrawn = {_payload(o).get("target") for o in objs if o.get("kind") == "withdrawal"}
    granted: dict[str, dict] = {}
    for o in objs:
        if o.get("kind") != "lease" or need_stage(_payload(o).get("need_id")) in V.HEAVY_STAGES:
            continue
        need_id = _payload(o).get("need_id")
        start = parse_ts(o.get("received_at"))
        hours = _payload(o).get("hours", default_h)
        end = start + timedelta(hours=min(hours, 72) if _num(hours) else default_h)
        holder = granted.get(need_id)
        if holder and holder["_end"] > start and not holder["_released"] and holder["token_id"] != o.get("token_id"):
            continue  # one holder at a time
        granted[need_id] = {"lease_id": o["id"], "token_id": o.get("token_id"), "_end": end,
                            "_released": o["id"] in consumed or o["id"] in withdrawn}
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return {n: {"lease_id": g["lease_id"], "token_id": g["token_id"], "leased_until": iso(g["_end"])}
            for n, g in sorted(granted.items(), key=lambda kv: str(kv[0])) if g["_end"] > now and not g["_released"]}


def needs(status: dict, objects: list[dict], now: datetime, config: Any, *, token_id: Optional[str] = None) -> list[dict]:
    """Ranked needs list (rules.md §9.1).

    token_id: the token being served. When given, heavy needs come first for tokens whose
    latest lease declares a facility in vocab heavy_facilities and last (before leased items)
    for everyone else (§9.8). Without it, the global order is returned.
    """
    cfg = as_config(config)
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=order_key)
    by_id = {o["id"]: o for o in objs}
    claims_st = status.get("claims") or {}
    classes_st = status.get("classes") or {}
    slots_st = status.get("slots") or {}
    max_counted = cfg.get("needs", "max_counted_for_check_need", default=1)
    blocked = {c for c, e in classes_st.items() if e.get("state") == "blocked"}

    def q(oid: str) -> Any:
        return _payload(by_id[oid]).get("quantity") if oid in by_id else None

    main: list[dict] = []
    # 1. checks on claims with 0-1 counted checks, oldest first (results and tensions)
    for o in objs:
        st = claims_st.get(o["id"]) if o.get("kind") == "claim" else None
        if not st or st["status"] != "unchecked" or len(st["counted_checks"]) > max_counted:
            continue
        if V.is_calibration(q(o["id"])) or V.product_type(q(o["id"])) is not None:
            continue  # calibration runs need no checks; stages are item 2
        n = len(st["counted_checks"])
        main.append(_need(cfg, f"check:{o['id']}", "check", st["derived_class"], f"claim has {n} counted check(s)",
                          target=o["id"], quantity=q(o["id"])))
    # 2. unreplicated chain stages, upstream first
    def depth(pt: str, seen: tuple = ()) -> int:
        frm = [f for f in (V.PRODUCT_TYPES.get(pt) or {}).get("from", []) if f in V.PRODUCT_TYPES and f not in seen]
        return 1 + max((depth(f, seen + (pt,)) for f in frm), default=0)

    stage_classes: dict[str, list[str]] = {}
    for cls in V.RESULT_CLASSES:
        if cls in blocked:
            continue
        for row in classes_st.get(cls, {}).get("chain_depth", []):
            if row["status"] != "replicated":
                stage_classes.setdefault(row["stage"], []).append(cls)
    for pt in sorted(stage_classes, key=lambda s: (depth(s), s)):
        nid = stage_need_id(pt)
        prods = [o["id"] for o in objs if o.get("kind") == "claim" and V.product_type(q(o["id"])) == pt
                 and claims_st.get(o["id"], {}).get("status") not in ACTIVE_EXCLUDED]
        home = V.STAGE_HOME.get(pt) if V.STAGE_HOME.get(pt) in stage_classes[pt] else stage_classes[pt][0]
        heavy = pt in V.HEAVY_STAGES
        if prods:
            reason = f"stage {pt}: product {prods[0]} needs reproductions ({len(claims_st[prods[0]]['counted_checks'])} counted)"
        else:
            reason = f"stage {pt} has no product yet (classes: {', '.join(stage_classes[pt])})"
        item = _need(cfg, nid, "stage", home, reason, target=prods[0] if prods else None, stage=pt, heavy=heavy,
                     quantity=f"product:{pt}")
        if heavy and nid in slots_st:
            s = slots_st[nid]
            item["slots"] = {"free_producer": s.get("free_producer", 0), "free_reproduction": s.get("free_reproduction", 0)}
            item["in_progress"] = s.get("in_progress", 0)
        main.append(item)
    # 3. classes with no eligible claim
    for cls in V.RESULT_CLASSES:
        if cls not in blocked and classes_st.get(cls, {}).get("representative") is None:
            main.append(_need(cfg, f"claim:{cls}", "claim", cls, f"class {cls} has no eligible claim", quantity="H0"))
    # 4. disputes needing analysis-independent checks
    for o in objs:
        st = claims_st.get(o["id"]) if o.get("kind") == "claim" else None
        if st and st["status"] == "disputed":
            main.append(_need(cfg, f"dispute:{o['id']}", "dispute", st["derived_class"],
                              "disputed; needs analysis-independent agreeing checks", target=o["id"], quantity=q(o["id"])))
    # 5. missing required splits
    for cls in V.RESULT_CLASSES:
        if cls in blocked:
            continue
        for test in (classes_st.get(cls, {}).get("consistency") or {}).get("tests", []):
            if test.get("status") == "missing":
                main.append(_need(cfg, f"split:{cls}:{test['split_id']}", "split", cls,
                                  f"required split {test['split_id']} has no tension claim",
                                  quantity=f"tension:{test['split_id']}"))
    # 6. unconfirmed availability findings
    for fid, f in sorted((status.get("availability") or {}).items()):
        if f.get("state") == "unconfirmed":
            cls = (f.get("classes") or ["combined"])[0]
            main.append(_need(cfg, f"availability:{f.get('key')}", "availability", cls,
                              f"finding {fid} ({f.get('status')}) awaits an independent confirmation", target=fid))
    # the onboarding calibration is always available
    main.append(_need(cfg, f"calibration:{BASELINE_QUANTITY.split(':', 1)[1]}", "calibration", "planck",
                      "onboarding: reproduce Planck PR3 TTTEEE+lowE LCDM H0 with the official likelihood",
                      quantity=BASELINE_QUANTITY))

    # 7. ideas by votes (exploration items)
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
        item = _need(cfg, f"idea:{o['id']}", "idea", _payload(o).get("class") or "combined",
                     f"idea with {len(voters.get(o['id'], ()))} vote(s); exploration, never feeds the headline",
                     target=o["id"])
        item["exploration"] = True
        explore.append(item)

    # §9.8 capacity: heavy needs first for heavy-capable tokens, after the rest for others
    if token_id is not None:
        heavy_items = [x for x in main if x.get("tier") == "heavy" and x["kind"] == "stage"]
        rest = [x for x in main if x not in heavy_items]
        main = heavy_items + rest if H.token_has_heavy_facility(objs, token_id) else rest + heavy_items

    every = cfg.get("needs", "exploration_every", default=4)
    ranked: list[dict] = []
    pending_main, pending_exp = list(main), list(explore)
    while pending_main or pending_exp:
        pos = len(ranked) + 1
        if pending_exp and (pos % every == 0 or not pending_main):
            ranked.append(pending_exp.pop(0))
        else:
            ranked.append(pending_main.pop(0))

    # non-heavy leases (§9.2): annotate and move leased items after unleased ones (stable)
    leases = active_leases(objs, now, cfg)
    free, held = [], []
    for item in ranked:
        lease = leases.get(item["need_id"])
        if lease:
            item["leased_until"] = lease["leased_until"]
            item["in_progress"] = 1
            held.append(item)
        else:
            free.append(item)
    return free + held
