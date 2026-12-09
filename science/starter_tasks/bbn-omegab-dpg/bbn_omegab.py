#!/usr/bin/env python3
"""omega_b h^2 from primordial D/H with PRyMordial, for one d(p,g)3He rate.

  python bbn_omegab.py run       --config config.yaml --out /work
  python bbn_omegab.py spotcheck --config config.yaml --bestfit bestfit.json --out /work/spotcheck.json

Likelihood: chi2(w) = (DH_th(w) - DH_obs)^2 / (sigma_obs^2 + sigma_th^2),
sigma_th from linear propagation of the four key-rate uncertainties at the
fiducial omega_b in the config (fixed, so run and spotcheck agree).
Flat prior on omega_b h^2 over the grid range. Reported value: the maximum of
the 1-D posterior (summary_statistic "map"), sigma: posterior standard deviation.

D/H(omega_b) is a least-squares cubic in ln(omega_b) fitted to the PRyMordial grid.
PRyMordial's fixed ODE tolerances leave ~5e-4 relative scatter in D/H between nearby
points (about 0.035 sigma in omega_b); the fit averages it, and run and spotcheck build
the identical grid, so both see the same smooth model.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np
import yaml
from scipy.optimize import minimize_scalar

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from prym_driver import PRyM  # noqa: E402


def chi2_fn(dh, obs, sig_obs, sig_th):
    return (dh - obs) ** 2 / (sig_obs ** 2 + sig_th ** 2)


def load_cfg(path):
    with open(path) as fh:
        cfg = yaml.safe_load(fh)
    # resolve ${H0E_DATA} in table paths
    data = os.environ.get("H0E_DATA", "/data")
    cfg["bbn"]["dpg_table"] = (cfg["bbn"]["dpg_table"].replace("${H0E_DATA}", data)
                               .replace("${H0E_BUNDLE}", HERE))
    return cfg


POLY_DEGREE = 3


def smooth_model(grid, dh):
    coef = np.polyfit(np.log(grid), np.log(dh), POLY_DEGREE)
    resid = np.log(dh) - np.polyval(coef, np.log(grid))
    return (lambda w: np.exp(np.polyval(coef, np.log(w)))), float(resid.std())


def build_model(cfg, prym):
    b = cfg["bbn"]
    sig_th, parts = prym.theory_sigma(b["fiducial_omegabh2"])
    g = cfg["grid"]
    grid = np.linspace(g["min"], g["max"], int(g["n"]))
    rows = [prym.run(w) for w in grid]
    dh = np.array([r["DH_1e5"] for r in rows])
    model, noise = smooth_model(grid, dh)
    return model, sig_th, parts, grid, rows, dh, noise


def posterior_from_grid(grid, model, obs, sig_obs, sig_th):
    fine = np.linspace(grid[0], grid[-1], 20001)
    c2 = chi2_fn(model(fine), obs, sig_obs, sig_th)
    post = np.exp(-0.5 * (c2 - c2.min()))
    post /= np.trapezoid(post, fine)
    mean = np.trapezoid(fine * post, fine)
    sd = np.sqrt(np.trapezoid((fine - mean) ** 2 * post, fine))
    i = int(np.argmin(c2))
    cdf = np.cumsum(post) * (fine[1] - fine[0])
    median = float(np.interp(0.5, cdf, fine))
    return {"map": float(fine[i]), "chi2_min": float(c2[i]), "mean": float(mean),
            "median": median, "sd": float(sd)}


def cmd_run(cfg, outdir):
    t0 = time.time()
    b = cfg["bbn"]
    obs, sig = cfg["dh_obs"]["value_1e5"], cfg["dh_obs"]["sigma_1e5"]
    prym = PRyM(b)
    model, sig_th, parts, grid, rows, dh, noise = build_model(cfg, prym)
    post = posterior_from_grid(grid, model, obs, sig, sig_th)
    result = {
        "quantity": "omega_b",
        "dpg": b["rates"]["dpg"],
        "value": round(post["map"], 6),
        "sigma": round(post["sd"], 6),
        "posterior": post,
        "theory_sigma_DH_1e5": sig_th,
        "theory_sigma_parts": parts,
        "N_eff": rows[len(rows) // 2]["N_eff"],
        "Yp_at_map": float(np.interp(post["map"], grid, [r["Yp"] for r in rows])),
        "grid": {"omegabh2": grid.tolist(), "DH_1e5": dh.tolist(),
                 "smoothing": f"cubic in ln(omega_b), rms residual {noise:.2e} in ln(D/H)"},
        "bestfit": {"params": {"ombh2": post["map"]}, "chi2_total": post["chi2_min"],
                    "chi2_by_component": {"bbn_dh": post["chi2_min"]}},
        "seconds": round(time.time() - t0, 1),
    }
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "result.json"), "w") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)
    with open(os.path.join(outdir, "bestfit.json"), "w") as fh:
        json.dump(result["bestfit"]["params"], fh, indent=2)
    print(json.dumps({k: result[k] for k in ("dpg", "value", "sigma", "seconds")}))


def cmd_spotcheck(cfg, bestfit_path, out):
    t0 = time.time()
    b = cfg["bbn"]
    obs, sig = cfg["dh_obs"]["value_1e5"], cfg["dh_obs"]["sigma_1e5"]
    with open(bestfit_path) as fh:
        bf = json.load(fh)
    for key in ("payload", "analysis", "bestfit", "params"):
        if key in bf and isinstance(bf[key], dict):
            bf = bf[key]
    w0 = float(bf["ombh2"])
    prym = PRyM(b)
    model, sig_th, _, grid, _, _, _ = build_model(cfg, prym)
    chi2_bf = float(chi2_fn(model(w0), obs, sig, sig_th))
    seed = int(os.environ.get("H0E_OFFSET_SEED", "0"))
    off = 0.0003 * np.random.default_rng(seed).standard_normal()
    centre = w0 + off
    n = [0]

    def f(w):
        n[0] += 1
        return float(chi2_fn(model(w), obs, sig, sig_th))

    lo, hi = max(centre - 0.0015, grid[0]), min(centre + 0.0015, grid[-1])
    res = minimize_scalar(f, bounds=(lo, hi), method="bounded",
                          options={"xatol": float(cfg.get("spotcheck", {}).get("xatol", 2e-6))})
    out_doc = {"chi2_at_bestfit": float(chi2_bf), "h0_reminimised": float(res.x),
               "quantity_param": "ombh2", "chi2_at_reminimum": float(res.fun),
               "n_evaluations": n[0], "prymordial_runs": len(grid) + 9, "offset_seed": seed,
               "seconds": round(time.time() - t0, 1)}
    with open(out, "w") as fh:
        json.dump(out_doc, fh, indent=2, sort_keys=True)
    print(json.dumps(out_doc, sort_keys=True))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "spotcheck"])
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--bestfit")
    a = ap.parse_args(argv)
    cfg = load_cfg(os.path.abspath(a.config))
    out = os.path.abspath(a.out)
    if a.mode == "run":
        cmd_run(cfg, out)
    else:
        if not a.bestfit:
            ap.error("--bestfit is required for spotcheck")
        cmd_spotcheck(cfg, os.path.abspath(a.bestfit), out)


if __name__ == "__main__":
    main()
