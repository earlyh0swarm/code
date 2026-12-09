#!/usr/bin/env python3
"""Helper for cobaya-based starter bundles. Subcommands:

  verify-data  --manifest data_manifest.json --data /data
      re-hash every manifest entry (defence in depth; the trusted rerun step
      already does this).
  stage        --task task.json --data /data --packages $COBAYA_PACKAGES_PATH
      build cobaya's packages layout (links, zip/tar members, version.dat markers).
  render       --config config.yaml --out info.yaml [--output PREFIX] [--sampler mcmc|minimize|none]
      substitute ${H0E_DATA}, ${H0E_BUNDLE}, ${H0E_SCRATCH} and set output/sampler.
  summarise    --root PREFIX --task task.json --out result.json [--minimum-root PREFIX]
      posterior mean/sd of the quantity, R-1, effective samples, best fit.
  spotcheck    --info info.yaml --task task.json --bestfit bestfit.json --out spotcheck.json
      the rerun contract (api.md section 7):
        chi2_at_bestfit = -2 * sum(log-likelihoods) at the posted best fit
                          (all sampled params, nuisances included; priors excluded,
                          matching cobaya's "chi2" at a minimum);
        h0_reminimised  = task.json spotcheck.quantity_param (sampled or derived)
                          after re-minimising -log posterior over spotcheck.cosmo_params
                          only, nuisances fixed at the best fit, starting from best fit
                          + offset drawn with seed H0E_OFFSET_SEED (in proposal-width units).

Copied byte-for-byte into each cobaya bundle; the source of truth is
science/starter_tasks/_shared/. Do not edit the copies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time

SHARED_VERSION = "2"


# ------------------------------------------------------------------ helpers

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_bestfit(path: str) -> dict:
    """Accept {param: value}, an analysis.bestfit block, or a whole ledger object/payload."""
    with open(path) as fh:
        doc = json.load(fh)
    for key in ("payload", "analysis", "bestfit", "params"):
        if isinstance(doc, dict) and isinstance(doc.get(key), dict):
            doc = doc[key]
    if not doc or not all(isinstance(v, (int, float)) for v in doc.values()):
        raise SystemExit("bestfit file does not resolve to a {param: number} map")
    return {k: float(v) for k, v in doc.items()}


def param_scale(info_params: dict, name: str, value: float) -> float:
    spec = info_params.get(name, {})
    if isinstance(spec, dict):
        if spec.get("proposal"):
            return float(spec["proposal"])
        ref = spec.get("ref")
        if isinstance(ref, dict) and ref.get("scale"):
            return float(ref["scale"])
    return max(abs(value) * 0.01, 1e-4)


def param_bounds(info_params: dict, name: str):
    spec = info_params.get(name, {})
    prior = spec.get("prior", {}) if isinstance(spec, dict) else {}
    if isinstance(prior, dict) and "min" in prior and "max" in prior:
        return float(prior["min"]), float(prior["max"])
    return -math.inf, math.inf


# ------------------------------------------------------------------ subcommands

def cmd_verify_data(a) -> int:
    with open(a.manifest) as fh:
        entries = json.load(fh)
    bad = []
    for e in entries:
        p = os.path.join(a.data, e["dest"])
        if not os.path.exists(p):
            bad.append(f"missing {e['dest']}")
        elif sha256_file(p) != e["sha256"]:
            bad.append(f"sha256 mismatch {e['dest']}")
    if bad:
        print("\n".join(bad), file=sys.stderr)
        return 3
    print(f"verified {len(entries)} data files")
    return 0


def _within(base: str, target: str) -> bool:
    base = os.path.realpath(base)
    return os.path.realpath(target).startswith(base + os.sep) or os.path.realpath(target) == base


def cmd_stage(a) -> int:
    """Assemble cobaya's packages layout from verified /data files (task.json "stage").

    Entry keys: kind (link|unzip|untar), src (relative to --data unless absolute),
    dest (relative to --packages), anchor (untar: keep member paths from this
    substring on, e.g. "baseline/"), members (untar: required substrings),
    strip (untar: leading components to drop), version_dat ({dir, value}).
    """
    import shutil
    import tarfile
    import zipfile
    with open(a.task) as fh:
        entries = json.load(fh).get("stage", [])
    for e in entries:
        src = e["src"] if os.path.isabs(e["src"]) else os.path.join(a.data, e["src"])
        dest = os.path.join(a.packages, e["dest"])
        kind = e["kind"]
        if kind == "link":
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.lexists(dest):
                os.remove(dest)
            os.symlink(src, dest)
        elif kind == "unzip":
            os.makedirs(dest, exist_ok=True)
            with zipfile.ZipFile(src) as z:
                for m in z.namelist():
                    if not _within(dest, os.path.join(dest, m)):
                        raise SystemExit(f"unsafe path in {src}: {m}")
                z.extractall(dest)
        elif kind == "untar":
            os.makedirs(dest, exist_ok=True)
            anchor, strip = e.get("anchor"), int(e.get("strip", 0))
            want = e.get("members", [])
            n = 0
            with tarfile.open(src) as t:
                for m in t.getmembers():
                    name = m.name
                    if want and not any(w in name for w in want):
                        continue
                    if anchor:
                        i = name.find(anchor)
                        if i < 0:
                            continue
                        name = name[i:]
                    parts = name.split("/")[strip:]
                    if not parts or not parts[0]:
                        continue
                    if not (m.isfile() or m.isdir()):
                        continue  # no links or devices from archives
                    out = os.path.join(dest, *parts)
                    if not _within(dest, out):
                        raise SystemExit(f"unsafe path in {src}: {m.name}")
                    if m.isdir():
                        os.makedirs(out, exist_ok=True)
                        continue
                    os.makedirs(os.path.dirname(out), exist_ok=True)
                    with t.extractfile(m) as fin, open(out, "wb") as fout:
                        shutil.copyfileobj(fin, fout)
                    n += 1
            if n == 0:
                raise SystemExit(f"nothing extracted from {src} for {e}")
        else:
            raise SystemExit(f"unknown stage kind {kind}")
        vd = e.get("version_dat")
        if vd:
            d = os.path.join(a.packages, vd["dir"])
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "version.dat"), "w") as fh:
                fh.write(vd["value"] + "\n")
    print(f"staged {len(entries)} entries into {a.packages}")
    return 0


def render_text(text: str, bundle: str, data: str, scratch: str) -> str:
    return (text.replace("${H0E_DATA}", data)
                .replace("${H0E_BUNDLE}", bundle)
                .replace("${H0E_SCRATCH}", scratch))


def cmd_render(a) -> int:
    import yaml
    bundle = os.path.dirname(os.path.abspath(a.config))
    with open(a.config) as fh:
        text = render_text(fh.read(), bundle, os.environ.get("H0E_DATA", "/data"),
                           os.environ.get("H0E_SCRATCH", "/tmp/h0e"))
    info = yaml.safe_load(text)
    if a.output:
        info["output"] = a.output
    else:
        info.pop("output", None)
    if a.sampler == "minimize":
        info["sampler"] = {"minimize": info.get("h0e_minimize", {"method": "bobyqa", "best_of": 2})}
    elif a.sampler == "none":
        info.pop("sampler", None)
    info.pop("h0e_minimize", None)
    with open(a.out, "w") as fh:
        yaml.safe_dump(info, fh, sort_keys=False)
    return 0


def cmd_summarise(a) -> int:
    from getdist import loadMCSamples
    with open(a.task) as fh:
        task = json.load(fh)
    q = task["spotcheck"]["quantity_param"]
    s = loadMCSamples(a.root, settings={"ignore_rows": float(task.get("burn_in", 0.3))})
    p = s.getParams()
    vals = getattr(p, q)
    mean = float(s.mean(vals))
    sd = float(s.std(vals))
    out = {"quantity_param": q, "mean": mean, "sd": sd,
           "median": float(s.confidence(vals, 0.5, upper=False)),
           "n_eff": float(s.getEffectiveSamples(s.index[q])),
           "intermediates": {}}
    # cobaya's own convergence record (last row of <root>.progress) is the reference;
    # getdist's Gelman-Rubin needs several chain files and is kept only as a cross-check.
    out["R_minus_1"] = None
    if os.path.exists(a.root + ".progress"):
        with open(a.root + ".progress") as fh:
            rows = [ln.split() for ln in fh if ln.strip() and not ln.startswith("#")]
        if rows:
            out["R_minus_1"] = float(rows[-1][3])
            out["R_minus_1_cl"] = float(rows[-1][4])
            out["R_minus_1_source"] = "cobaya .progress"
    try:
        out["R_minus_1_getdist"] = float(s.getGelmanRubin())
    except Exception:  # a single chain file
        out["R_minus_1_getdist"] = None
    for name, key in task.get("intermediates", {}).items():
        if key in s.index:
            v = getattr(p, key)
            out["intermediates"][name] = {"value": float(s.mean(v)), "sigma": float(s.std(v))}
    if a.minimum_root:
        import yaml
        with open(a.minimum_root + ".minimum.txt") as fh:  # getdist-format table from cobaya.minimize
            lines = [ln for ln in fh if ln.strip()]
        header = lines[0].lstrip("#").split()
        row = [float(x) for x in lines[1].split()]
        bf = dict(zip(header, row))
        with open(a.minimum_root + ".updated.yaml") as fh:
            upd = yaml.safe_load(fh)
        sampled = [k for k, v in upd["params"].items()
                   if isinstance(v, dict) and "prior" in v]
        likes = set(upd.get("likelihood", {}))
        chi2_comp = {k[len("chi2__"):]: v for k, v in bf.items()
                     if k.startswith("chi2__") and k[len("chi2__"):] in likes}
        out["bestfit"] = {"params": {k: bf[k] for k in sampled if k in bf},
                          "chi2_total": bf.get("chi2", float("nan")),
                          "chi2_by_component": chi2_comp,
                          "quantity_at_bestfit": bf.get(q)}
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
    print(json.dumps({k: out[k] for k in ("quantity_param", "mean", "sd", "R_minus_1", "n_eff")}))
    return 0


def cmd_spotcheck(a) -> int:
    import numpy as np
    import yaml
    from cobaya.model import get_model

    with open(a.info) as fh:
        info = yaml.safe_load(fh)
    with open(a.task) as fh:
        sc = json.load(fh)["spotcheck"]
    bestfit = load_bestfit(a.bestfit)
    info.pop("sampler", None)
    info.pop("output", None)
    t0 = time.time()
    model = get_model(info)
    sampled = list(model.parameterization.sampled_params())
    missing = [p for p in sampled if p not in bestfit]
    if missing:
        raise SystemExit(f"bestfit lacks sampled params: {missing}")
    point = {p: bestfit[p] for p in sampled}
    lp = model.logposterior(point)
    chi2 = float(-2.0 * np.sum(lp.loglikes))
    derived_names = list(model.parameterization.derived_params())

    cosmo = [p for p in sc["cosmo_params"] if p in sampled]
    if not cosmo:
        raise SystemExit("no cosmology parameters to re-minimise")
    scales = np.array([param_scale(info["params"], p, point[p]) for p in cosmo])
    bounds = [param_bounds(info["params"], p) for p in cosmo]
    seed = int(os.environ.get("H0E_OFFSET_SEED", "0"))
    rng = np.random.default_rng(seed)
    x_best = np.array([point[p] for p in cosmo])
    x0 = x_best + float(sc.get("offset_in_proposal_units", 1.0)) * scales * rng.standard_normal(len(cosmo))
    n_eval = [0]

    def neglogpost(u):
        p = dict(point)
        p.update(dict(zip(cosmo, x_best + u * scales)))
        n_eval[0] += 1
        val = model.logpost(p)
        return 1e30 if not np.isfinite(val) else -float(val)

    lo = np.array([(b[0] - xb) / s for b, xb, s in zip(bounds, x_best, scales)])
    hi = np.array([(b[1] - xb) / s for b, xb, s in zip(bounds, x_best, scales)])
    lo = np.where(np.isfinite(lo), lo, -50.0)
    hi = np.where(np.isfinite(hi), hi, 50.0)
    u0 = np.clip((x0 - x_best) / scales, lo + 1e-9, hi - 1e-9)
    if sc.get("method", "bobyqa") == "bobyqa":
        import pybobyqa
        res = pybobyqa.solve(neglogpost, u0, bounds=(lo, hi), rhobeg=float(sc.get("rhobeg", 0.5)),
                             rhoend=float(sc.get("rhoend", 1e-3)), maxfun=int(sc.get("maxfun", 600)))
        u_min = res.x
    else:
        from scipy.optimize import minimize
        u_min = minimize(neglogpost, u0, method="Powell",
                         options={"xtol": float(sc.get("rhoend", 1e-3)),
                                  "maxfev": int(sc.get("maxfun", 1500))}).x

    p_min = dict(point)
    p_min.update(dict(zip(cosmo, x_best + u_min * scales)))
    lp_min = model.logposterior(p_min)
    q = sc.get("quantity_param", "H0")
    if q in p_min:
        qv = float(p_min[q])
    elif q in derived_names:
        qv = float(lp_min.derived[derived_names.index(q)])
    else:
        raise SystemExit(f"quantity_param {q} is neither sampled nor derived")
    out = {
        "chi2_at_bestfit": chi2,
        "h0_reminimised": qv,
        "quantity_param": q,
        "chi2_at_reminimum": float(-2.0 * np.sum(lp_min.loglikes)),
        "chi2_by_component_at_bestfit": {k: float(-2 * v) for k, v in zip(model.likelihood.keys(), lp.loglikes)},
        "n_evaluations": n_eval[0],
        "offset_seed": seed,
        "seconds": round(time.time() - t0, 1),
        "shared_version": SHARED_VERSION,
    }
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify-data"); v.add_argument("--manifest", required=True); v.add_argument("--data", required=True)
    g = sub.add_parser("stage"); g.add_argument("--task", required=True); g.add_argument("--data", required=True)
    g.add_argument("--packages", required=True)
    r = sub.add_parser("render"); r.add_argument("--config", required=True); r.add_argument("--out", required=True)
    r.add_argument("--output"); r.add_argument("--sampler", choices=["mcmc", "minimize", "none"], default="mcmc")
    s = sub.add_parser("summarise"); s.add_argument("--root", required=True); s.add_argument("--task", required=True)
    s.add_argument("--out", required=True); s.add_argument("--minimum-root")
    c = sub.add_parser("spotcheck"); c.add_argument("--info", required=True); c.add_argument("--task", required=True)
    c.add_argument("--bestfit", required=True); c.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return {"verify-data": cmd_verify_data, "stage": cmd_stage, "render": cmd_render,
            "summarise": cmd_summarise, "spotcheck": cmd_spotcheck}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
