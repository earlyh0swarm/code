#!/usr/bin/env python3
"""planck-bandpowers anchor: compare the agent's binned spectra with the published
plik data vector, and combine with the likelihood-swap parameter test.

  python compare_bandpowers.py --own own.txt --published plik.txt \
      --swap-baseline swap_published.json --swap-own swap_own.json --out anchor_result.json

own.txt / published.txt: whitespace columns  spectrum  cross  ell_eff  Cl  [sigma]
  spectrum in {TT, TE, EE}; cross e.g. 143x217; Cl in muK^2 (D_ell or C_ell, the same in both).
  sigma (published file only): the square root of the plik covariance diagonal.
Rows are matched on (spectrum, cross, ell_eff rounded to 0.1).

swap_*.json: outputs of `cobaya_task.py spotcheck`-style minimisations, or any JSON with
  {"H0": .., "theta_star": .., "sigma_H0": .., "sigma_theta_star": ..}; the published-data
  run supplies the sigmas (posterior widths of the baseline claim).

anchor_result (rules.md section 6):
  rms_dev_over_sigma = sqrt(mean((own - pub)^2 / sigma^2))           pass < 0.15
  slope_a, slope_b   = least-squares fit of (own - pub)/sigma = a + b * (ell - 1000)/1000,
                       unit weights; *_err from the residual scatter  pass |a|/max(err, 0.05) < 2,
                                                                       |b|/max(err, 0.05) < 2 (v1.3.23 floor)
  dH0_over_sigma, dtheta_over_sigma from the swap runs                pass both < 0.1
"""
from __future__ import annotations

import argparse
import json
import math
import sys

import numpy as np


def read_table(path, need_sigma):
    rows = {}
    with open(path) as fh:
        for ln in fh:
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            p = ln.split()
            key = (p[0], p[1], round(float(p[2]), 1))
            rows[key] = (float(p[3]), float(p[4]) if len(p) > 4 else None)
    if need_sigma and any(v[1] is None for v in rows.values()):
        raise SystemExit(f"{path}: sigma column required")
    return rows


def bandpower_stats(own: dict, pub: dict):
    keys = sorted(set(own) & set(pub))
    if not keys:
        raise SystemExit("no matching bins")
    missing = sorted(set(pub) - set(own))
    z = np.array([(own[k][0] - pub[k][0]) / pub[k][1] for k in keys])
    ell = np.array([k[2] for k in keys])
    x = (ell - 1000.0) / 1000.0
    A = np.column_stack([np.ones_like(x), x])
    coef, *_ = np.linalg.lstsq(A, z, rcond=None)
    resid = z - A @ coef
    dof = max(len(z) - 2, 1)
    s2 = float(resid @ resid) / dof
    cov = s2 * np.linalg.inv(A.T @ A)
    return {
        "rms_dev_over_sigma": float(math.sqrt(np.mean(z * z))),
        "slope_a": float(coef[0]), "slope_a_err": float(math.sqrt(cov[0, 0])),
        "slope_b": float(coef[1]), "slope_b_err": float(math.sqrt(cov[1, 1])),
    }, {"n_bins": len(keys), "n_missing": len(missing), "max_abs_dev_over_sigma": float(np.abs(z).max())}


def swap_stats(base: dict, own: dict):
    return {"dH0_over_sigma": abs(own["H0"] - base["H0"]) / base["sigma_H0"],
            "dtheta_over_sigma": abs(own["theta_star"] - base["theta_star"]) / base["sigma_theta_star"]}


SLOPE_ERR_FLOOR = 0.05   # rules_v1.yaml stages.cmb-bandpowers.slope_*.err_floor (v1.3.23)


def verdict(r: dict) -> bool:
    return (r["rms_dev_over_sigma"] < 0.15
            and abs(r["slope_a"]) / max(r["slope_a_err"], SLOPE_ERR_FLOOR) < 2
            and abs(r["slope_b"]) / max(r["slope_b_err"], SLOPE_ERR_FLOOR) < 2
            and abs(r["dH0_over_sigma"]) < 0.1 and abs(r["dtheta_over_sigma"]) < 0.1)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--own", required=True)
    ap.add_argument("--published", required=True)
    ap.add_argument("--swap-baseline", required=True)
    ap.add_argument("--swap-own", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res, diag = bandpower_stats(read_table(a.own, False), read_table(a.published, True))
    with open(a.swap_baseline) as fb, open(a.swap_own) as fo:
        res.update(swap_stats(json.load(fb), json.load(fo)))
    out = {"anchor_result": res, "diagnostics": diag, "pass": verdict(res)}
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
