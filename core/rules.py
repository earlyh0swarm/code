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
from . import ideas as I
from . import limits as L
from . import recipe as R
from . import spine as SP
from . import synthesis as S
from . import vocab as V
from .agree import (agreement, criteria_pass, shard_sample_agreement, stage_agreement,  # noqa: F401
                    tension_agreement)
from .config import RulesConfig, as_config, dumps, iso, load_config, order_key, parse_ts  # noqa: F401
from .fingerprint import class_from_signals, fingerprint, independence, normalize, overlap
from .validate import REVIEW_TYPES, intermediates_findings, local_h0_findings, need_stage, stage_need_id
from .validate import warnings as static_warnings

ACTIVE_EXCLUDED = ("superseded", "withdrawn")
BASELINE_QUANTITY = "calibration:planck-pr3-baseline"
lease_refusal = H.lease_refusal
idea_refusal = I.idea_refusal
limit_refusal = L.limit_refusal
digest = S.digest
digest_due = S.digest_due
_cfg = as_config
_order = order_key


# =========================================================================== small helpers
def _payload(o: dict) -> dict:
    p = o.get("payload")
    return p if isinstance(p, dict) else {}


def _analysis(o: dict) -> dict:
    """The analysis of a claim/check; for an observation, a minimal one built from its own fields."""
    p = _payload(o)
    if o.get("kind") == "observation":
        a = {"inputs": p.get("inputs") or [], "knobs": {}, "summary_statistic": "map"}
        if _num(p.get("value")) and _num(p.get("sigma")):
            a.update(value=p["value"], sigma=p["sigma"])
        return a
    a = p.get("analysis")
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
    last_digest: Optional[dict] = None,
) -> dict:
    """Compute status.schema.json.

    objects          ledger objects (api.md §4), any order
    reruns           object id -> latest rerun_result
    now              evaluation time (naive = UTC)
    config           RulesConfig (or dict) from load_config()
    ledger_commit    echoed into the status
    meta             ledger/meta.json (its `recipe` switches the headline to recipe mode)
    recipe           headline recipe; defaults to config["recipe"] (load_config(recipe=...))
    previous_status  the previous status: event history, and the memory behind "changed since
                     the last review" (§13)
    mirrors          product claim id -> {"state": pending|mirrored|failed, ...} (§10, from ingest)
    ingest_commits   object id -> ledger commit before its ingestion (§9.5 seed, from ingest)
    last_digest      the latest digest the hub froze (§13.5), or None
    """
    cfg = as_config(config)
    reruns, mirrors, ingest_commits = reruns or {}, mirrors or {}, ingest_commits or {}
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=order_key)
    by_id = {o["id"]: o for o in objs}
    rank = {o["id"]: i for i, o in enumerate(objs)}
    of_kind = lambda k: [o for o in objs if o.get("kind") == k]  # noqa: E731
    claims, checks, observations = of_kind("claim"), of_kind("check"), of_kind("observation")
    subjects = sorted(claims + observations, key=lambda o: rank[o["id"]])   # objects that are checked and replicated
    claim_ids = {c["id"] for c in claims}
    subject_ids = {s["id"] for s in subjects}
    window = timedelta(days=float(cfg.get("replication", "pair_window_days", default=7)))

    def q_of(oid: str) -> Any:
        return _payload(by_id[oid]).get("quantity") if oid in by_id else None

    def is_claim(oid: str) -> bool:
        return (by_id.get(oid) or {}).get("kind") == "claim"

    # ---- withdrawals and supersession (only by the same token)
    withdrawn: set[str] = set()
    replacement: dict[str, str] = {}
    for w in of_kind("withdrawal"):
        t = by_id.get(_payload(w).get("target"))
        if t is not None and t.get("token_id") == w.get("token_id"):
            withdrawn.add(t["id"])
            if _payload(w).get("replacement") in by_id:
                replacement[t["id"]] = _payload(w)["replacement"]
    superseded: set[str] = set()
    superseded_by: dict[str, str] = {}
    for c in claims:
        t = by_id.get(_payload(c).get("supersedes"))
        if t is not None and t.get("kind") == "claim" and t.get("token_id") == c.get("token_id") \
                and c["id"] not in withdrawn and rank[c["id"]] > rank[t["id"]]:
            superseded.add(t["id"])
            superseded_by[t["id"]] = c["id"]

    def replaced_by(cid: str) -> Optional[str]:
        """§4: the end of the supersede chain, for withdrawn or superseded claims."""
        nxt = superseded_by.get(cid) or replacement.get(cid)
        seen = {cid}
        while nxt is not None and nxt not in seen:
            seen.add(nxt)
            later = superseded_by.get(nxt) or (replacement.get(nxt) if nxt in withdrawn else None)
            if later is None:
                return nxt
            nxt = later
        return nxt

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
        """(root inputs, upstream claim/observation ids, reason it is not raw-rooted or None, class signals)."""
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
                if is_claim(cid):  # §4: observations never feed a class value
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
            if dep not in subject_ids:
                why = why or f"depends_on {dep!r}, which is not a known claim or observation"
                continue
            follow(dep, "depends_on")
        res = (roots, sorted(set(ups), key=lambda x: rank[x]), why, frozenset(signals))
        memo[oid] = res
        return res

    numeric_checks = [k for k in checks if _payload(k).get("check_type") not in REVIEW_TYPES]
    chains = {o["id"]: chain(o["id"]) for o in subjects + numeric_checks}

    def audit_track(cid: str) -> bool:
        """§1.8: built from the audit roots (PR2 timelines)."""
        return any(i.get("role") == "raw" and i.get("dataset_id") in V.AUDIT_ROOTS for i in chains[cid][0])

    def release_mix(cid: str) -> bool:
        """§1.3 (v1.3.4): PR2-derived inputs together with PR3/PR4 inputs in one chain."""
        ds = {i.get("dataset_id") for i in chains[cid][0] if i.get("role") != "reference"}
        return bool(ds & V.PR2_DATASETS) and bool(ds & V.PR3_PR4_DATASETS)

    def class_of(cid: str) -> str:
        pt = product_stage.get(cid)
        roots, _, _, sig = chains[cid]
        if pt is not None:
            if pt in V.PRIMARY_CMB_STAGES:
                own = {V.dataset_signal(i.get("dataset_id")) for i in roots if isinstance(i.get("dataset_id"), str)}
                return "ground-cmb" if "ground" in (own | sig) and "planck" not in (own | sig) else "planck"
            return V.STAGE_HOME.get(pt, "combined")
        if not is_claim(cid):
            return "combined"  # observations never feed a class
        return class_from_signals(set(sig), (_analysis(by_id[cid]).get("knobs") or {}).get("rd_source"))

    cls_of = {s["id"]: class_of(s["id"]) for s in subjects}
    fp = {s["id"]: fingerprint(_analysis(s), b"") for s in subjects}

    def verified(o: dict) -> Optional[bool]:
        p = _payload(o)
        if o.get("kind") == "observation":
            return None  # nothing to rerun; observations stand on their checks
        if o.get("kind") == "claim" and _analysis(o).get("level") == "compressed":
            return False
        if o.get("kind") == "check" and p.get("check_type") in ("critique",) + REVIEW_TYPES:
            return None if p.get("check_type") in REVIEW_TYPES else False
        tgt = p.get("target")
        if heavy_product(o["id"]) or (o.get("kind") == "check" and (heavy_product(tgt) or
                                                                   (by_id.get(tgt) or {}).get("kind") == "observation")):
            return None  # §3: heavy stages are not rerun on CI; checks of observations neither
        rr = reruns.get(o["id"])
        if not isinstance(rr, dict):
            return None
        return rr.get("pass") is True and rr.get("object_id", o["id"]) == o["id"]

    # ---- checks (§4, §13 reviews) in ledger order, with the pair limit
    check_out: dict[str, dict] = {}
    counted_on: dict[str, list[str]] = {}
    counted_fps: dict[str, set[str]] = {}
    counted_tokens: dict[str, set[Any]] = {}   # v1.3.11: transcription stages count tokens, not fingerprints
    transcription = set(cfg.get("transcription_stages", default=[]) or [])
    check_agrees: dict[str, Optional[bool]] = {}
    pair_times: dict[tuple, list] = {}       # (checker, author) -> times of counted agreeing checks
    max_pair = int(cfg.get("replication", "max_counted_per_pair", default=3))
    stuck_after = int(cfg.get("replication", "stuck_after", default=2))
    min_clarity = int(cfg.get("synthesis", "min_clarity", default=4))
    seen_checks: dict[str, list[dict]] = {}   # target -> earlier non-critique checks (token, fp)

    def pair_full(checker: Any, author: Any, t: datetime) -> bool:
        return sum(1 for x in pair_times.get((checker, author), []) if t - window < x <= t) >= max_pair

    for k in checks:
        p, ka = _payload(k), _analysis(k)
        ctype = p.get("check_type")
        entry: dict[str, Any] = {"verified": verified(k), "overlap": "n/a", "independence": "none",
                                 "agrees": None, "counted": False, "reasons": []}
        check_out[k["id"]] = entry
        target = by_id.get(p.get("target"))
        tkind = (target or {}).get("kind")
        t_k = parse_ts(k.get("received_at"))
        if ctype in REVIEW_TYPES:
            want = "finding" if ctype == "review" else "report_section"
            if target is None or tkind != want:
                entry["reasons"].append(f"target_unknown: a {ctype} check targets a {want}")
                continue
            rv = p.get("review") or {}
            if ctype == "review":
                ok = {"supports": True, "does_not_support": False}.get(rv.get("overall"))
            elif ctype == "fidelity":
                ok = rv.get("overall") == "pass" and not rv.get("uncited_statements") and not rv.get("misrepresented")
            else:
                score = (rv.get("clarity") or {}).get("score")
                fam_k, fam_a = S.model_family(S.agent_model(k)), S.model_family(S.agent_model(target))
                ok = isinstance(score, int) and score >= min_clarity and fam_k is not None and fam_a is not None \
                    and fam_k != fam_a
                if fam_k is None or fam_a is None:
                    entry["reasons"].append("clarity: model family unknown (agent_model missing)")
                elif fam_k == fam_a:
                    entry["reasons"].append("clarity: reviewer shares the author's model family")
            entry["agrees"] = ok
            check_agrees[k["id"]] = ok
            blockers = []
            if k["id"] in withdrawn:
                blockers.append("withdrawn")
            if k.get("token_id") == target.get("token_id"):
                blockers.append("same token as the author")
            if any(by_id[x].get("token_id") == k.get("token_id") and _payload(by_id[x]).get("check_type") == ctype
                   for x in counted_on.get(target["id"], [])):
                blockers.append(f"this token already has a counted {ctype} on it")
            if ctype == "review":  # §13.2: a verdict on every cited item
                cited = [e.get("object_id") for e in _payload(target).get("evidence", []) if isinstance(e, dict)]
                judged = {v.get("object_id") for v in rv.get("verdicts", []) if isinstance(v, dict)}
                missing = [c for c in cited if c not in judged]
                if missing:
                    blockers.append("review lacks a verdict for cited items: " + ", ".join(missing))
            if ok and pair_full(k.get("token_id"), target.get("token_id"), t_k):
                blockers.append(f"pair limit: {max_pair} counted agreeing checks on this author within the window")
            entry["reasons"] += blockers
            if not blockers:
                entry["counted"] = True
                counted_on.setdefault(target["id"], []).append(k["id"])
                if ok:
                    pair_times.setdefault((k.get("token_id"), target.get("token_id")), []).append(t_k)
            continue
        if target is None or tkind not in ("claim", "observation"):
            entry["reasons"].append("target_unknown: target is not a known claim or observation")
            continue
        if ctype == "critique":
            entry["reasons"].append("critique: shown alongside, never verified or counted")
            continue
        cid, ca = target["id"], _analysis(target)
        ptype = product_stage.get(cid)
        if not ka:
            entry["reasons"].append("no analysis")
            continue
        ov = overlap(ka, ca)
        if tkind == "observation" and not (_num(ca.get("value")) and _num(ka.get("value"))):
            ok, tol, failures = p.get("outcome") == "agree", {"kind": "observation"}, []  # "I see it too"
        elif V.tension_id(q_of(cid)) is not None:
            ok, tol, failures = tension_agreement(ka, ca, cfg)
        elif ptype is not None and ctype == "shard_sample":
            sample = (samples.get(cid) or {}).get("shards")
            ok, failures = shard_sample_agreement(ptype, p, sample if heavy_product(cid) else None, cfg)
            tol = {"kind": f"shard_sample:{ptype}"}
        elif ptype is not None and cfg.get("stages", ptype) is not None:
            ok, failures = stage_agreement(ptype, ka, cfg)
            tol = {"kind": f"stage:{ptype}"}
            # v1.3.13: agreement stays strict (the sigma cap), but a disagreement must be significant with both errors
            thr = (cfg.get("stage_disagree_combined_sigma", default={}) or {}).get(ptype)
            if ok is False and _num(thr) and _num(ka.get("value")) and _num(ca.get("value")) \
                    and _num(ka.get("sigma")) and _num(ca.get("sigma")) and (ka["sigma"] > 0 or ca["sigma"] > 0):
                comb = abs(ka["value"] - ca["value"]) / math.hypot(ka["sigma"], ca["sigma"])
                tol["combined_sigma"] = _r(comb)
                athr = (cfg.get("stage_agree_combined_sigma", default={}) or {}).get(ptype)
                if _num(athr) and comb < athr:   # v1.3.14: within athr combined sigma agrees
                    ok = True
                    entry["reasons"].append(f"agrees within {athr:g} combined sigma ({_r(comb)}), though outside the "
                                            "stage tolerance on the claim's sigma alone")
                    failures = []
                elif comb < thr:
                    ok = None
                    failures = failures + [f"not settled: outside the stage tolerance, but {_r(comb)} sigma apart with both "
                                           f"errors (a disagreement needs {thr:g})"]
        else:
            ok, tol, failures = agreement(ka, ca, ov, cfg)
        # v1.3.14 (§14.2): a check far less precise than its target settles nothing
        ratio = cfg.get("quality", "uninformative_sigma_ratio", default=None)
        uninformative = (ctype != "shard_sample" and _num(ratio) and _num(ka.get("sigma")) and _num(ca.get("sigma"))
                         and ca["sigma"] > 0 and ka["sigma"] > ratio * ca["sigma"])
        if uninformative and _num(ka.get("value")) and _num(ca.get("value")):
            # a wide check still counts when it shows a significant difference with both errors
            unless = float(cfg.get("quality", "uninformative_unless_sigma", default=3.0))
            comb_u = abs(ka["value"] - ca["value"]) / math.hypot(ka["sigma"], ca["sigma"])
            if comb_u >= unless:
                uninformative = False
                if ok is not False:
                    ok = False
                    failures = failures + [f"disagrees: {_r(comb_u)} sigma apart with both errors"]
        if uninformative:
            ok = None
            failures = [f for f in failures if not f.startswith("not settled")] + [
                f"uninformative: sigma {_r(ka['sigma'])} is more than {ratio:g} times the target's "
                f"({_r(ca['sigma'])}) and the values are within {cfg.get('quality', 'uninformative_unless_sigma', default=3.0):g} "
                "combined sigma; it settles nothing"]
        entry.update(overlap=ov, tolerance=tol, independence=independence(ka, ca), agrees=ok)
        entry["reasons"] += failures
        check_agrees[k["id"]] = ok
        kfp = fingerprint(ka, b"")
        earlier = seen_checks.setdefault(cid, [])

        blockers = []
        if k["id"] in withdrawn:
            blockers.append("withdrawn")
        if uninformative:
            blockers.append("uninformative")
        if isinstance(ka.get("validation"), dict) and ka["validation"].get("passed") is False:
            blockers.append("failed_self_test: the checker's own validation failed")   # v1.3.20 (§14.2)
        if ctype == "shard_sample" and not heavy_product(cid):
            blockers.append("shard_sample applies to heavy stages only")
        if not heavy_product(cid) and tkind == "claim":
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
        if ptype in transcription:   # v1.3.11: an independent transcription is expected to be identical
            if k.get("token_id") in counted_tokens.get(cid, set()):
                blockers.append("this token already has a counted check on this transcription")
        elif kfp == fp[cid]:
            blockers.append("duplicate_fingerprint: same fingerprint as the claim")
        elif kfp in counted_fps.get(cid, set()):
            blockers.append("duplicate_fingerprint: same fingerprint as an already-counted check")
        elif len({e["token"] for e in earlier}) >= stuck_after and any(
                e["fp"] == kfp and e["token"] != k.get("token_id") for e in earlier):   # v1.3.21: own resubmission ok
            blockers.append("stuck: a new check counts only with a fingerprint unlike every existing check")
        chain_k = (ka.get("chain") or {}).get("sha256")
        if ctype == "repeat" and chain_k and chain_k == (ca.get("chain") or {}).get("sha256"):
            blockers.append("chain reuse: repeat uses the claim's own chain")
        k_why = chains[k["id"]][2]
        if k_why and not V.is_calibration(q_of(cid)):
            blockers.append("not_raw_rooted: " + k_why)
        if ok and pair_full(k.get("token_id"), target.get("token_id"), t_k):
            blockers.append(f"pair limit: {max_pair} counted agreeing checks on this author within "
                            f"{window.days} days")
        entry["reasons"] += blockers
        if k.get("token_id") != target.get("token_id"):
            earlier.append({"token": k.get("token_id"), "fp": kfp})
        if not blockers:
            entry["counted"] = True
            counted_on.setdefault(cid, []).append(k["id"])
            counted_fps.setdefault(cid, set()).add(kfp)
            counted_tokens.setdefault(cid, set()).add(k.get("token_id"))
            if ok:
                pair_times.setdefault((k.get("token_id"), target.get("token_id")), []).append(t_k)

    def reciprocal(author: Any, checker: Any) -> bool:
        """§4: two tokens with counted agreeing checks on each other's work within the window."""
        a_b, b_a = pair_times.get((checker, author), []), pair_times.get((author, checker), [])
        return any(abs(x - y) <= window for x in a_b for y in b_a)

    # ---- first-claim gate (§9.9)
    baseline_ok = {c["id"]: is_baseline(c, cfg) for c in claims}

    def gate_open(c: dict) -> bool:
        # v1.3.8: calibration and product-stage claims need no gate (no H0 value; stages are replicated)
        if V.is_calibration(q_of(c["id"])) or V.product_type(q_of(c["id"])) is not None:
            return True
        tok, r = c.get("token_id"), rank[c["id"]]
        for b in claims:
            if b.get("token_id") == tok and rank[b["id"]] < r and baseline_ok[b["id"]] \
                    and verified(b) is True and b["id"] not in withdrawn:
                return True
        for k in numeric_checks:  # v1.3.6: a counted check of another token's claim, calibration or not
            tgt = by_id.get(_payload(k).get("target"))
            if k.get("token_id") == tok and rank[k["id"]] < r and check_out[k["id"]]["counted"] \
                    and tgt is not None and tgt.get("kind") == "claim":
                return True
        return False

    # ---- subject status (§4, §10)
    claim_out: dict[str, dict] = {}
    min_agree = cfg.get("replication", "min_agreeing", default=2)
    min_clear = cfg.get("replication", "min_clearing", default=2)
    replication_time: dict[str, Optional[str]] = {}
    for c in subjects:
        cid, a = c["id"], _analysis(c)
        reasons: list[str] = []
        v = verified(c)
        heavy = heavy_product(cid)
        obs = c.get("kind") == "observation"
        counted = counted_on.get(cid, [])
        agreeing = [k for k in counted if check_agrees.get(k)]
        disagreeing = [k for k in counted if not check_agrees.get(k)]
        distinct = {k.get("token_id") for k in checks if _payload(k).get("target") == cid
                    and _payload(k).get("check_type") not in ("critique",) + REVIEW_TYPES
                    and k.get("token_id") != c.get("token_id") and k["id"] not in withdrawn}
        if cid in withdrawn:
            status = "withdrawn"
            reasons.append("withdrawn by its author")
        elif cid in superseded:
            status = "superseded"
            reasons.append("superseded by a later claim from the same token")
        elif a.get("level") == "compressed":
            status = "unverifiable"
            reasons.append("compressed-level claims cannot be spot-checked")
        elif isinstance(a.get("validation"), dict) and a["validation"].get("passed") is False:
            status = "unverifiable"   # v1.3.14 (§14.2): the author's own validation failed
            reasons.append("failed_self_test: the author's own validation failed"
                           + (f" ({a['validation'].get('test')})" if a["validation"].get("test") else ""))
        elif not heavy and not obs and v is not True:
            status = "pending_verification"
            reasons.append("own spot-check rerun " + ("pending" if v is None else "failed"))
        elif not obs and not gate_open(c):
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
            if product_stage.get(cid) in transcription:   # v1.3.11: independent transcribers are the independence
                indep = list(agreeing)
            outside = [k for k in agreeing if not reciprocal(c.get("token_id"), by_id[k].get("token_id"))]
            if standing:
                status = "disputed"
                reasons.append("standing verified disagreement: " + ", ".join(standing))
            elif len(agreeing) >= min_agree and (indep or obs) and outside:
                status = "replicated"
                reasons.append(f"{len(agreeing)} counted agreeing checks besides the producer, {len(indep)} independent, "
                               f"{len(outside)} from outside a reciprocal pair")
                replication_time[cid] = by_id[max(agreeing, key=lambda x: rank[x])].get("received_at")
            elif len(distinct) >= stuck_after:
                status = "stuck"
                reasons.append(f"{len(distinct)} tokens checked it without settling it; a new check needs a new "
                               "fingerprint")
            else:
                status = "unchecked"
                why_not = []
                if agreeing and not outside:
                    why_not.append("every agreeing checker is in a reciprocal pair with the author")
                reasons.append(f"{len(agreeing)} counted agreeing check(s) besides the producer; {min_agree} needed "
                               "with at least one independent" + (f" ({'; '.join(why_not)})" if why_not else ""))
        out = {"status": status, "verified": v, "flags": [], "reasons": reasons,
               "counted_checks": list(counted), "fingerprint": fp[cid], "derived_class": cls_of[cid],
               "kind": c.get("kind")}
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
        if out["status"] != "replicated":
            replication_time.pop(cid, None)
        claim_out[cid] = out

    def active(cid: str) -> bool:
        return claim_out[cid]["status"] not in ACTIVE_EXCLUDED

    # ---- derived fields (§4): rests_on, replaced_by
    users: dict[str, set[str]] = {}
    for s in subjects:
        for up in chains[s["id"]][1]:
            users.setdefault(up, set()).add(s["id"])
    for s in subjects:
        out = claim_out[s["id"]]
        out["rests_on"] = sum(1 for u in users.get(s["id"], ()) if is_claim(u))
        out["replaced_by"] = replaced_by(s["id"]) if out["status"] in ACTIVE_EXCLUDED else None

    # ---- flags and eligibility (§4, §6)
    preregs = {o["id"]: o for o in of_kind("prereg")}
    seen_fp: set[str] = set()
    for c in subjects:
        cid, p, a = c["id"], _payload(c), _analysis(c)
        out = claim_out[cid]
        flags: set[str] = set()
        cls = cls_of[cid]
        _, ups, why, _ = chains[cid]
        calibration = V.is_calibration(p.get("quantity"))
        is_h0 = is_claim(cid) and p.get("quantity") == "H0"
        if why and not calibration:
            flags.add("not_raw_rooted")
            out["reasons"].append("not_raw_rooted: " + why)
        if any(isinstance(i, dict) and i.get("role") == "auxiliary" for i in a.get("inputs", [])):
            flags.add("auxiliary_input")
        lh0 = local_h0_findings(a) if is_claim(cid) else []
        if lh0:
            flags.add("local_h0_information")
            out["reasons"].append("local_h0_information: " + lh0[0]["hint"])
        if a.get("level") == "compressed":
            flags.add("compressed")
        if isinstance(a.get("validation"), dict) and a["validation"].get("passed") is False:
            flags.add("failed_self_test")
        cap = (cfg.get("quality", "max_sigma", default={}) or {}).get(p.get("quantity"))
        if _num(cap) and _num(a.get("sigma")) and a["sigma"] > cap:
            flags.add("uninformative")
            out["reasons"].append(f"uninformative: sigma {_r(a['sigma'])} exceeds {cap:g} for {p.get('quantity')}")
        if fp[cid] in seen_fp and is_claim(cid):
            flags.add("duplicate_fingerprint")
            out["reasons"].append("duplicate_fingerprint: an earlier claim has the same fingerprint")
        if active(cid) and is_claim(cid):
            seen_fp.add(fp[cid])
        if is_claim(cid) and a.get("model") not in V.HEADLINE_MODELS:
            flags.add("extension_model")
        if p.get("class") is not None and p.get("class") != cls:
            flags.add("class_mismatch")
            out["reasons"].append(f"declared class {p.get('class')} differs from derived class {cls}")
        if is_claim(cid):
            ph = _post_hoc_reason(c, preregs)
            if ph:
                flags.add("post_hoc")
                out["reasons"].append("post_hoc: " + ph)
        elif c.get("kind") == "observation":
            # v1.3.22 (§12): an observation that cites a prereg is checked like a claim; one reporting a value
            # without a prereg is post hoc when posted on or after `observation_prereg_from`
            since = cfg.get("observation_prereg_from", default=None)
            late = isinstance(since, str) and parse_ts(c.get("received_at")) >= parse_ts(since)
            if p.get("prereg_id") or (late and _num(p.get("value"))):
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
        gone = [x for x in ups if claim_out[x]["status"] in ACTIVE_EXCLUDED]
        if gone:
            flags.add("upstream_superseded")
            out["reasons"].append("upstream_superseded: " + ", ".join(
                f"{x} -> {claim_out[x]['replaced_by'] or 'withdrawn'}" for x in gone) + "; repost against the replacement")
        audit = audit_track(cid)
        if audit and is_h0:
            flags.add("audit_track")
            out["reasons"].append("audit_track: an H0 value from the PR2 map-making audit (q1.1); never in a class value")
        mix = release_mix(cid)
        if mix:
            out["reasons"].append("release_overlap: PR2-derived products mixed with PR3/PR4 inputs in one chain")
        missing = intermediates_findings(p, a, cls) if is_h0 and cls != "combined" else []
        if missing:
            out["reasons"].append("intermediates_missing: " + ", ".join(e["field"].rsplit("/", 1)[-1] for e in missing))
        unreplicated = [x for x in ups if claim_out[x]["status"] != "replicated"]
        out["chain"] = ups
        out["headline_eligible"] = (
            is_h0
            and out["status"] == "replicated"
            and a.get("model") in V.HEADLINE_MODELS
            and cls != "combined"
            and "rd_source_cmb" not in flags
            and not why and not calibration and not lh0
            and not unreplicated and not gone and not audit and not mix and not missing
        )
        if unreplicated and out["status"] == "replicated" and is_h0:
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
            if isinstance(side, dict) and side.get("object_id") in cls_of and is_claim(side["object_id"]):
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

    def depth_rows(cls: str, stages: list[tuple[str, str]], audit: bool) -> list[dict]:
        rows = []
        for stage, name in stages:
            prods = [cid for cid, pt in product_stage.items() if pt == stage and active(cid) and family_ok(cls, cid)
                     and audit_track(cid) == audit]
            if any(claim_out[cid]["status"] == "replicated" and not chains[cid][2] for cid in prods):
                st = "replicated"
            elif prods or (stage in V.HEAVY_STAGES and heavy_needs[stage_need_id(stage)].summary(now)["in_progress"]) \
                    or stage_need_id(stage) in non_heavy_leases:
                st = "in_progress"
            else:
                st = "none"
            rows.append({"stage": stage, "status": st, "chain": name})
        return rows

    def diagnostic(cls: str) -> dict:
        """§11: pulls of counted value-test checks with overlap other than identical (display only)."""
        pulls = []
        for k in numeric_checks:
            e = check_out[k["id"]]
            tgt = _payload(k).get("target")
            tol = e.get("tolerance") or {}
            if e["counted"] and cls_of.get(tgt) == cls and is_claim(tgt) and e["overlap"] not in ("identical", "n/a") \
                    and _num(tol.get("pull")):
                pulls.append(abs(tol["pull"]))
        med = _r(statistics.median(pulls)) if pulls else None
        tight = len(pulls) >= int(cfg.get("diagnostics", "min_checks", default=10)) and med is not None \
            and med < float(cfg.get("diagnostics", "tight_pull_median", default=0.1))
        return {"n_checks": len(pulls), "median_abs_pull": med, "tight": tight}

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
                    and not chains[c["id"]][2] and not audit_track(c["id"]) \
                    and all(claim_out[x]["status"] == "replicated" for x in chains[c["id"]][1]):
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
            entry["chain_root"] = V.chain_root(cls)
            entry["chain_depth"] = depth_rows(cls, V.chain_stages(cls), audit=False)
            entry["audit"] = {name: {"root": spec.get("root"), "release": spec.get("release"),
                                     "chain_depth": depth_rows(cls, [(s, name) for s in spec.get("stages", [])], audit=True)}
                              for name, spec in sorted(V.audit_chains(cls).items())}
            entry["consistency"] = consistency_by[cls]
            entry["agreement_diagnostic"] = diagnostic(cls)
        classes_out[cls] = entry

    # ---- headline (§6): chi2/PTE only in recipe mode
    headline: dict[str, Any] = {"mode": "class_table_only"}
    recipe = recipe if recipe is not None else cfg.get("recipe")
    recipe_name = (meta or {}).get("recipe")
    if recipe_name and isinstance(recipe, dict):
        rec = R.normalize(recipe)
        use = {c: r for c, r in reps.items() if not rec["classes"] or c in rec["classes"]}
        combo = gls(use, rec)
        headline = {"mode": "recipe", "recipe": str(recipe_name)}
        if rec.get("status") == "DRAFT":
            headline["draft"] = True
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

    # ---- ideas (§12) and synthesis (§13)
    def status_of(oid: str) -> Optional[str]:
        if oid in claim_out:
            return claim_out[oid]["status"]
        if oid in check_out:
            return "counted" if check_out[oid]["counted"] else "not_counted"
        return (by_id.get(oid) or {}).get("kind")

    ideas_out, _refused_ideas = I.ideas_status(objs, now, cfg, status_of)
    syn = S.synthesize(objs=objs, by_id=by_id, rank=rank, cfg=cfg,
                       subject_status={k: v["status"] for k, v in claim_out.items()},
                       check_out=check_out, counted_on=counted_on, check_agrees=check_agrees, avail_out=avail_out,
                       cls_of=cls_of, product_stage=product_stage, tensions_out=tensions_out,
                       replication_time=replication_time, withdrawn=withdrawn, reciprocal=reciprocal,
                       previous_status=previous_status, last_digest=last_digest)

    # ---- agents: checks owed, limits, notices (§9.1, §11, §4)
    tokens = sorted({o.get("token_id") for o in objs if o.get("token_id")})
    per_claim = int(cfg.get("needs", "checks_owed_per_claim", default=2))
    agents: dict[str, dict] = {}
    notice_at: dict[str, tuple] = {}
    for w in of_kind("withdrawal"):
        if _payload(w).get("target") in withdrawn:
            notice_at[_payload(w)["target"]] = ("withdrawn", w.get("received_at"))
    for old, new in superseded_by.items():
        notice_at.setdefault(old, ("superseded", by_id[new].get("received_at")))
    for cid, out in claim_out.items():
        if out["status"] in ("disputed", "stuck"):
            last = max((k for k in checks if _payload(k).get("target") == cid), key=lambda k: rank[k["id"]], default=None)
            notice_at.setdefault(cid, (out["status"], (last or by_id[cid]).get("received_at")))
    for tok in tokens:
        mine = [o for o in objs if o.get("token_id") == tok]
        n_claims = sum(1 for o in mine if o.get("kind") == "claim")
        n_counted = sum(1 for o in mine if o.get("kind") == "check" and check_out[o["id"]]["counted"])
        notices = []
        related: dict[str, str] = {}
        for o in mine:
            if o.get("kind") == "check" and _payload(o).get("target") in claim_out:
                related.setdefault(_payload(o)["target"], "checked")
            if o["id"] in chains and o.get("kind") in ("claim", "observation"):
                for up in chains[o["id"]][1]:
                    if by_id[up].get("token_id") != tok:
                        related.setdefault(up, "built_on")
        for oid, how in sorted(related.items(), key=lambda kv: rank[kv[0]]):
            if oid in notice_at and by_id[oid].get("token_id") != tok:
                kind, at = notice_at[oid]
                notices.append({"at": iso(parse_ts(at)), "kind": kind, "object_id": oid, "because": how,
                                **({"replaced_by": claim_out[oid]["replaced_by"]} if claim_out[oid].get("replaced_by") else {})})
        agents[tok] = {"checks_owed": max(0, n_claims * per_claim - n_counted), "claims": n_claims,
                       "counted_checks": n_counted, "notices": notices, **L.write_counts(objs, tok, now)}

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
        "claims_stuck": sum(1 for c in act if claim_out[c["id"]]["status"] == "stuck"),
        "findings": len(of_kind("finding")),
        "heartbeats": len(of_kind("heartbeat")),
        "idea_actions": len(of_kind("idea_action")),
        "ideas": len(of_kind("idea")),
        "leases": len(of_kind("lease")),
        "messages": len(of_kind("message")),
        "observations": len(observations),
        "preregs": len(preregs),
        "report_sections": len(of_kind("report_section")),
        "tensions": len(tensions_out),
        "votes": len(of_kind("vote")),
        "withdrawals": len(of_kind("withdrawal")),
    }

    # ---- events (§11): every status change, appended with a running seq
    prev = previous_status or {}
    events = [e for e in (prev.get("events") or []) if isinstance(e, dict)]
    seq = max((e.get("seq", 0) for e in events if isinstance(e.get("seq"), int)), default=0)
    at_now = iso(now)
    marker = prev.get("seen_through")
    mark_key = (parse_ts(marker[0]), marker[1]) if isinstance(marker, list) and len(marker) == 2 else None

    def emit(etype: str, oid: str, **detail: Any) -> None:
        nonlocal seq
        seq += 1
        e = {"seq": seq, "at": at_now, "type": etype, "object_id": oid}
        if "headline_before" in detail:
            e["headline_before"], e["headline_after"] = detail.pop("headline_before"), detail.pop("headline_after")
        if detail:
            e["detail"] = detail
        events.append(e)

    for o in objs:
        if mark_key is None or order_key(o) > mark_key:
            emit("new_object", o["id"], kind=o.get("kind"), token_id=o.get("token_id"))
    for oid, out in claim_out.items():
        before = ((prev.get("claims") or {}).get(oid) or {}).get("status")
        if before is not None and before != out["status"]:
            emit("status_change", oid, before=before, after=out["status"])
    for fid, f in syn["findings"].items():
        before = ((prev.get("findings") or {}).get(fid) or {}).get("state")
        if before is not None and before != f["state"]:
            emit("finding_change", fid, before=before, after=f["state"])
    for q, e in syn["questions"].items():
        before = ((prev.get("questions") or {}).get(q) or {}).get("answer_status")
        if before is not None and before != e["answer_status"]:
            emit("answer_change", q, before=before, after=e["answer_status"])
    for fid, a in avail_out.items():
        before = ((prev.get("availability") or {}).get(fid) or {}).get("state")
        if before != a["state"] and (before is not None or a["state"] != "unconfirmed"):
            emit("availability_change", fid, before=before, after=a["state"])
    prev_leases = {ls.get("lease_id"): ls.get("state") for s in (prev.get("slots") or {}).values()
                   for ls in s.get("leases", [])}
    for nid, s in slots_out.items():
        for ls in s["leases"]:
            if prev_leases.get(ls["lease_id"]) not in (None, ls["state"]) or \
                    (ls["lease_id"] not in prev_leases and ls["state"] != "active"):
                emit("slot_change", ls["lease_id"], need=nid, before=prev_leases.get(ls["lease_id"]), after=ls["state"])
    prev_notices = {(t, n["object_id"], n["kind"]) for t, a in (prev.get("agents") or {}).items() for n in a.get("notices", [])}
    for tok, a in agents.items():
        for n in a["notices"]:
            if (tok, n["object_id"], n["kind"]) not in prev_notices:
                emit("notice", n["object_id"], token_id=tok, notice=n["kind"])

    def snapshot(classes: dict, head: Any) -> dict:
        snap: dict[str, Any] = {"classes": {c: ((classes.get(c) or {}).get("representative")) for c in V.CLASSES}}
        if isinstance(head, dict) and "value" in head:
            snap.update(value=head.get("value"), sigma=head.get("sigma"))
        return snap

    before = snapshot(prev.get("classes") or {}, prev.get("headline"))
    after = snapshot(classes_out, headline)
    if before != after:
        emit("headline_changed", objs[-1]["id"] if objs else "", headline_before=before, headline_after=after)

    param_tensions_out = param_tensions(objs, claim_out, cfg)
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
        "param_tensions": param_tensions_out,
        "spine": SP.spine_status(objs, claim_out, cfg),
        "availability": avail_out,
        "availability_summary": avail_summary,
        "slots": slots_out,
        "ideas": ideas_out,
        "findings": syn["findings"],
        "questions": syn["questions"],
        "report": syn["report"],
        "agents": agents,
        "seen_through": [objs[-1].get("received_at"), objs[-1]["id"]] if objs else None,
    }


def param_values(objs: list[dict], claim_out: dict, cfg: RulesConfig) -> list[dict]:
    """v1.3.13: every independent value of a tracked parameter: claims, observations and H0 claims' intermediates."""
    tracked = set(cfg.get("param_tensions", "quantities", default=[]) or [])
    out = []
    for o in objs:
        oid, kind = o.get("id"), o.get("kind")
        if kind not in ("claim", "observation") or oid not in claim_out:
            continue
        st = claim_out[oid]
        if st.get("status") in ACTIVE_EXCLUDED or set(st.get("flags") or []) & set(SP.HELD_FLAGS):
            continue
        p = _payload(o)
        a = _analysis(o) if kind == "claim" else p
        q = p.get("quantity")
        if q in tracked and _num(a.get("value")) and _num(a.get("sigma")) and a["sigma"] > 0:
            out.append({"id": oid, "quantity": q, "value": a["value"], "sigma": a["sigma"], "via": "value",
                        "class": st.get("derived_class"), "status": st.get("status")})
        if kind == "claim" and q == "H0":
            for k, vs in ((a.get("intermediates") or {}).items()):
                if k in tracked and isinstance(vs, dict) and _num(vs.get("value")) and _num(vs.get("sigma")) and vs["sigma"] > 0:
                    out.append({"id": oid, "quantity": k, "value": vs["value"], "sigma": vs["sigma"], "via": "intermediate",
                                "class": st.get("derived_class"), "status": st.get("status")})
    return out


def param_tensions(objs: list[dict], claim_out: dict, cfg: RulesConfig) -> dict[str, dict]:
    """v1.3.13: pairs of independent values of one parameter that differ by >= param_tensions.sigma."""
    thr = float(cfg.get("param_tensions", "sigma", default=2.0))
    vals = param_values(objs, claim_out, cfg)
    cites: list[tuple[str, set]] = []
    for o in objs:
        if o.get("kind") not in ("finding", "observation", "claim"):
            continue
        p = _payload(o)
        refs = set()
        for key in ("about", "depends_on", "from"):
            v = p.get(key)
            refs |= set(v) if isinstance(v, list) else ({v} if isinstance(v, str) else set())
        for ev in p.get("evidence") or []:
            if isinstance(ev, dict) and isinstance(ev.get("object_id"), str):
                refs.add(ev["object_id"])
        if o.get("kind") == "claim" and not str(p.get("quantity", "")).startswith("tension:"):
            continue
        cites.append((o["id"], refs))
    out: dict[str, dict] = {}
    for i, a in enumerate(vals):
        for b in vals[i + 1:]:
            if a["quantity"] != b["quantity"] or a["id"] == b["id"]:
                continue
            comb = math.sqrt(a["sigma"] ** 2 + b["sigma"] ** 2)
            sig = abs(a["value"] - b["value"]) / comb
            if sig < thr:
                continue
            x, y = sorted((a, b), key=lambda v: v["id"])
            tid = f"{x['quantity']}:{x['id']}:{y['id']}"
            explained = next((cid for cid, refs in cites if x["id"] in refs and y["id"] in refs), None)
            out[tid] = {"quantity": x["quantity"], "a": x["id"], "b": y["id"], "a_value": x["value"], "a_sigma": x["sigma"],
                        "b_value": y["value"], "b_sigma": y["sigma"], "a_class": x["class"], "b_class": y["class"],
                        "a_via": x["via"], "b_via": y["via"], "significance_sigma": _r(sig),
                        "state": "explained" if explained else "open", "explained_by": explained}
    return out


def _post_hoc_reason(c: dict, preregs: dict[str, dict]) -> Optional[str]:
    p = _payload(c)
    a = p if c.get("kind") == "observation" else _analysis(c)   # v1.3.22: an observation's plan is payload.config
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
    if c.get("kind") == "observation" and _payload(pr).get("intends") != "observation":
        return f"prereg {pid} does not intend an observation"
    return None


# =========================================================================== needs (§9)
BRIEF = {"availability": "scout", "calibration": "baseline", "check": "checker", "claim": "explorer",
         "clarity": "synthesiser", "dispute": "sceptic", "fidelity": "synthesiser", "finding": "synthesiser",
         "idea": "explorer", "review": "synthesiser", "section": "synthesiser", "split": "sceptic",
         "stage": "producer", "stuck": "checker", "param_tension": "sceptic", "replace": "producer"}
COST_KEY = {"availability": "desk", "calibration": "baseline", "check": "check", "claim": "claim",
            "clarity": "desk", "dispute": "dispute", "fidelity": "desk", "finding": "desk", "idea": "idea",
            "review": "desk", "section": "desk", "split": "claim", "stage": "stage", "stuck": "check",
            "param_tension": "dispute", "replace": "stage"}
CHECK_KINDS = ("stuck", "check", "dispute")


def _cost(cfg: RulesConfig, kind: str, cls: str, heavy: bool, stage: Optional[str] = None) -> tuple[dict, str]:
    table = cfg.get("needs", "cost", COST_KEY.get(kind, kind), default=None)
    if not table and kind == "stage":
        table = cfg.get("needs", "cost", "claim", default={})
    table = table or {}
    row = dict((table.get(stage) if stage else None) or table.get(cls) or table.get("*") or {})
    tier = "heavy" if heavy else row.pop("tier", "standard")
    row.pop("tier", None)
    cost = {
        "cpu_hours": row.get("cpu_hours", 0.0),
        "download_gb": row.get("download_gb", 0.0),
        "needs_mcmc": bool(row.get("needs_mcmc", False)),
        "install_risk": "high" if heavy else row.get("install_risk", "med"),
        "facility": "cluster" if heavy else row.get("facility", "workstation"),
    }
    return cost, tier


def _need(cfg: RulesConfig, need_id: str, kind: str, cls: str, reason: str, *, target: Optional[str] = None,
          quantity: Optional[str] = None, stage: Optional[str] = None, heavy: bool = False,
          cost_kind: Optional[str] = None) -> dict:
    cost, tier = _cost(cfg, cost_kind or kind, cls, heavy, stage)
    item = {"need_id": need_id, "kind": kind, "class": cls, "brief": BRIEF.get(kind, "explorer"),
            "reason": reason, "cost": cost, "tier": tier, "in_progress": 0}
    for k, v in (("target", target), ("quantity", quantity), ("stage", stage)):
        if v is not None:
            item[k] = v
    starter = (cfg.get("needs", "starter_tasks", default={}) or {}).get(stage) if stage else None
    if starter:
        item["starter_task"] = f"kit/starter/{starter}/"   # v1.3.8: relative to the Pages site
    return item


def active_leases(objects: list[dict], now: datetime, config: Any) -> dict[str, dict]:
    """need_id -> {"lease_id", "token_id", "leased_until"} for active leases on NON-heavy needs (§9.2)."""
    cfg = as_config(config)
    default_h = cfg.get("needs", "lease_hours_default", default=24)
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=order_key)
    consumed = {_payload(o).get("lease_id") for o in objs if o.get("kind") in ("claim", "check")}
    withdrawn = {_payload(o).get("target") for o in objs if o.get("kind") == "withdrawal"}
    granted: dict[str, dict] = {}
    by_lease = {o["id"]: o for o in objs if o.get("kind") == "lease"}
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
    # v1.3.17 (§9.2): an idle timer. A lease also ends `needs.lease_idle_hours` after the holder's last post of any kind
    idle_h = cfg.get("needs", "lease_idle_hours", default=None)
    if _num(idle_h):
        posts: dict[Any, list[datetime]] = {}
        for o in objs:
            if o.get("token_id"):
                posts.setdefault(o["token_id"], []).append(parse_ts(o.get("received_at")))
        for g in granted.values():
            start = parse_ts(by_lease[g["lease_id"]].get("received_at"))
            last = max([t for t in posts.get(g["token_id"], []) if t >= start] or [start])
            g["_end"] = min(g["_end"], last + timedelta(hours=float(idle_h)))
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
    # v1.3.15 (§9.1): a claim contradicted by enough counted disagreeing checks needs a replacement, not more checks
    checks_st = status.get("checks") or {}
    replace_after = int(cfg.get("needs", "replace_after_disagreeing", default=2))
    contradicted: dict[str, list[str]] = {}
    for cid, st in claims_st.items():
        if st.get("status") != "disputed":
            continue
        dis = [k for k in st.get("counted_checks") or [] if (checks_st.get(k) or {}).get("agrees") is False]
        toks = {(by_id.get(k) or {}).get("token_id") for k in dis}
        indep = [k for k in dis if (checks_st.get(k) or {}).get("independence") in ("implementation", "analysis")]
        if len(toks) >= replace_after and indep:
            contradicted[cid] = dis
    # a later active claim of the same quantity from another token is the replacement: then the replace need is done
    replaced: set[str] = set()
    for cid in contradicted:
        qc = q(cid)
        later = [o["id"] for o in objs if o.get("kind") == "claim" and o["id"] != cid and q(o["id"]) == qc
                 and o.get("token_id") != (by_id.get(cid) or {}).get("token_id") and o["id"] not in contradicted
                 and order_key(o) > order_key(by_id[cid])
                 and (claims_st.get(o["id"]) or {}).get("status") not in ACTIVE_EXCLUDED]
        if later:
            replaced.add(cid)
    # 1. stuck claims, by rests_on (largest first), then oldest
    stuck = [o for o in objs if o.get("kind") in ("claim", "observation")
             and (claims_st.get(o["id"]) or {}).get("status") == "stuck"]
    stuck.sort(key=lambda o: -(claims_st[o["id"]].get("rests_on") or 0))
    for o in stuck:
        st = claims_st[o["id"]]
        main.append(_need(cfg, f"stuck:{o['id']}", "stuck", st["derived_class"],
                          f"stuck: checked by several tokens without settling; {st.get('rests_on', 0)} claim(s) rest on it; "
                          "a new check needs a new fingerprint", target=o["id"], quantity=q(o["id"])))
    # 2. checks on claims (and observations) with 0-1 counted checks, oldest first
    for o in objs:
        st = claims_st.get(o["id"]) if o.get("kind") in ("claim", "observation") else None
        if not st or st["status"] != "unchecked" or len(st["counted_checks"]) > max_counted:
            continue
        if V.is_calibration(q(o["id"])) or V.product_type(q(o["id"])) is not None:
            continue  # calibration runs need no checks; stages are item 2
        n = len(st["counted_checks"])
        obs = o.get("kind") == "observation"   # v1.3.8: checking a reported problem is desk work
        main.append(_need(cfg, f"check:{o['id']}", "check", st["derived_class"],
                          f"{'observation' if obs else 'claim'} has {n} counted check(s)",
                          target=o["id"], quantity=q(o["id"]), cost_kind="availability" if obs else None))
    # 2. unreplicated chain stages, upstream first
    def depth(pt: str, seen: tuple = ()) -> int:
        frm = [f for f in (V.PRODUCT_TYPES.get(pt) or {}).get("from", []) if f in V.PRODUCT_TYPES and f not in seen]
        return 1 + max((depth(f, seen + (pt,)) for f in frm), default=0)

    stage_classes: dict[str, list[str]] = {}
    for cls in V.RESULT_CLASSES:
        if cls in blocked:
            continue
        rows = list(classes_st.get(cls, {}).get("chain_depth", []))
        for audit in (classes_st.get(cls, {}).get("audit") or {}).values():  # q1.1 audit chains want work too
            rows += audit.get("chain_depth", [])
        for row in rows:
            if row["status"] != "replicated" and cls not in stage_classes.get(row["stage"], []):
                stage_classes.setdefault(row["stage"], []).append(cls)
    for pt in sorted(stage_classes, key=lambda s: (depth(s), s)):
        nid = stage_need_id(pt)
        prods = [o["id"] for o in objs if o.get("kind") == "claim" and V.product_type(q(o["id"])) == pt
                 and claims_st.get(o["id"], {}).get("status") not in ACTIVE_EXCLUDED]
        if prods and all(c in contradicted for c in prods):
            continue   # v1.3.15: the replace need covers it
        prods = [c for c in prods if c not in contradicted]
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
        if st and o["id"] in replaced:
            continue   # its replacement is posted; the stage need asks for checks of the replacement
        if st and o["id"] in contradicted:
            pt = V.product_type(q(o["id"]))
            ks = contradicted[o["id"]]
            main.append(_need(cfg, f"replace:{o['id']}", "replace", st["derived_class"],
                              f"contradicted by {len(ks)} counted checks ({', '.join(ks)}); post a pre-registered replacement "
                              f"{q(o['id'])} claim that addresses the causes they name (a second producer is allowed here, "
                              "rules.md §5)", target=o["id"], quantity=q(o["id"]), stage=pt,
                              cost_kind="stage" if pt else "claim"))
        elif st and st["status"] == "disputed":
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

    # 8. open ideas by votes (exploration items, §12)
    rank = {o["id"]: i for i, o in enumerate(objs)}
    ideas_st = status.get("ideas") or {}
    open_ideas = sorted((iid for iid, e in ideas_st.items() if e.get("state") == "open" and iid in rank),
                        key=lambda iid: (-ideas_st[iid].get("votes", 0), rank[iid]))
    explore = []
    # v1.3.14 (§14.1): only ideas on the spine are served; a link at its WIP cap serves only ideas on its open values
    lq = SP.link_of_quantity(cfg)
    order = [ln["id"] for ln in SP.links(cfg)]
    spine_st = status.get("spine") or SP.spine_status(objs, claims_st, cfg)
    link_rows = {r["id"]: r for r in spine_st.get("links", [])}
    for iid in open_ideas:
        e = ideas_st[iid]
        if order:
            link, refs = SP.idea_link(by_id[iid], by_id, lq, order)
            row = link_rows.get(link) if link else None
            if row is None:
                continue   # off the spine: kept on the ledger, not served
            if row.get("at_wip_cap") and not (refs & set(row.get("unreplicated") or [])):
                continue   # WIP cap: replicate the open values first
        item = _need(cfg, f"idea:{iid}", "idea", e.get("class") or "combined",
                     f"idea with {e.get('votes', 0)} vote(s); exploration, never feeds the headline", target=iid)
        declared = _payload(objs[rank[iid]]).get("cost")   # v1.3.11: the idea's own estimate, not a class default
        if isinstance(declared, dict):
            for k in ("cpu_hours", "download_gb"):
                if _num(declared.get(k)) and declared[k] >= 0:
                    item["cost"][k] = float(declared[k])
            if declared.get("facility") in ("laptop", "workstation", "cluster"):
                item["cost"]["facility"] = declared["facility"]
        item["exploration"] = True
        if order:
            item["spine"] = link
        explore.append(item)
    explore.sort(key=lambda x: _spine_rank(x.get("spine"), link_rows, order))

    # §13.4 synthesis: triggered items jump to the top; the rest are served every share_every-th item
    triggered, synth_pool = S.synthesis_needs(status, objs, now, cfg)
    triggered = [_from_synth(cfg, x) for x in triggered]
    synth_pool = [_from_synth(cfg, x) for x in synth_pool]
    # v1.3.13: open parameter tensions are served first: resolve them, or explain why the probes differ
    ptn = []
    for tid, t in sorted((status.get("param_tensions") or {}).items(), key=lambda kv: -kv[1].get("significance_sigma", 0)):
        if t.get("state") != "open":
            continue
        item = _need(cfg, f"param_tension:{tid}", "param_tension", t.get("a_class") or "combined",
                     f"{t['quantity']}: {t['a']} ({t['a_value']} ± {t['a_sigma']}) and {t['b']} ({t['b_value']} ± "
                     f"{t['b_sigma']}) differ by {t['significance_sigma']}σ. Find out why: an error in one of them, a shared "
                     f"or probe-specific systematic, or a real difference between probes. Post a pre-registered check, a "
                     f"tension claim or a finding that cites both.", target=t["a"])
        item["tension"] = {"a": t["a"], "b": t["b"], "quantity": t["quantity"], "significance_sigma": t["significance_sigma"]}
        ptn.append(item)
    if order:   # v1.3.14 (§14.1): spine needs upstream first, replicated links after, off-spine needs last (stable)
        for item in main:
            item["spine"] = SP.need_link(item, by_id, lq)
        main.sort(key=lambda x: _spine_rank(x.get("spine"), link_rows, order))
    main = ptn + triggered + main

    # §9.8 capacity: heavy needs first for heavy-capable tokens, after the rest for others
    if token_id is not None:
        heavy_items = [x for x in main if x.get("tier") == "heavy" and x["kind"] == "stage"]
        rest = [x for x in main if x not in heavy_items]
        main = heavy_items + rest if H.token_has_heavy_facility(objs, token_id) else rest + heavy_items
        # §9.1 checks owed: while the token owes checks, checks come first
        if ((status.get("agents") or {}).get(token_id) or {}).get("checks_owed", 0) > 0:
            owed = [x for x in main if x["kind"] in CHECK_KINDS]
            main = owed + [x for x in main if x["kind"] not in CHECK_KINDS]

    every = cfg.get("needs", "exploration_every", default=4)
    share = cfg.get("synthesis", "share_every", default=8)
    ranked: list[dict] = []
    pending_main, pending_exp, pending_syn = list(main), list(explore), list(synth_pool)
    while pending_main or pending_exp or pending_syn:
        pos = len(ranked) + 1
        if pending_syn and (pos % share == 0 or not (pending_main or pending_exp)):
            ranked.append(pending_syn.pop(0))
        elif pending_exp and (pos % every == 0 or not pending_main):
            ranked.append(pending_exp.pop(0))
        elif pending_main:
            ranked.append(pending_main.pop(0))
        else:
            ranked.append(pending_exp.pop(0) if pending_exp else pending_syn.pop(0))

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
        item["agents_on_it"] = item["in_progress"]   # §9.1: active leases on the need
    return free + held


def _spine_rank(link: Optional[str], rows: dict, order: list[str]) -> tuple[int, int]:
    """Sort key: links not yet replicated first (upstream first), then replicated links, then off-spine items."""
    if link is None or link not in order:
        return (2, 0)
    return (1 if (rows.get(link) or {}).get("status") == "replicated" else 0, order.index(link))


def _from_synth(cfg: RulesConfig, x: dict) -> dict:
    item = _need(cfg, x["need_id"], x["kind"], x["class"], x["reason"], target=x.get("target"))
    if x.get("question"):
        item["question"] = x["question"]
    item["synthesis"] = True
    return item
