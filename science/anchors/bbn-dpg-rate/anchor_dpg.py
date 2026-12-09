#!/usr/bin/env python3
"""bbn-dpg-rate anchor: refit the d(p,g)3He rate from published S-factor data and
compare it with a compiled rate table over 0.05-0.5 GK (rules.md section 6).

  python anchor_dpg.py --sfactor data.csv [--sfactor more.csv ...] \
      --reference dpHe3g.txt --degree 2 --out anchor_result.json

--reference is a 3-column table (T9, median rate, exp-sigma factor), the format
PRyMordial ships (e.g. key_nacreii_rates/dpHe3g.txt, which cites LUNA 2020).
The quoted 1-sigma fractional error of the reference is (exp-sigma - 1).

anchor_result.max_frac_dev_over_quoted_err =
    max over T9 in [0.05, 0.5] of |R_fit / R_ref - 1| / (expsigma_ref - 1).
Pass: < 1.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sfactor_rate as sr  # noqa: E402

T9_GRID = np.round(np.geomspace(0.05, 0.5, 21), 6)


def evaluate(rows, ref_table, degree=2, n_mc=400, seed=1):
    coef, pcov, chi2, dof = sr.fit_polynomial(rows, degree=degree)
    rate, frac_err = sr.rate_with_errors(coef, pcov, T9_GRID, n_mc=n_mc, seed=seed)
    t9r, medr, esr = ref_table[:, 0], ref_table[:, 1], ref_table[:, 2]
    ref = np.exp(np.interp(np.log(T9_GRID), np.log(t9r), np.log(medr)))
    ref_err = np.interp(np.log(T9_GRID), np.log(t9r), esr) - 1.0
    dev = np.abs(rate / ref - 1.0) / ref_err
    return {
        "anchor_result": {"max_frac_dev_over_quoted_err": float(dev.max())},
        "pass": bool(dev.max() < 1.0),
        "fit": {"degree": degree, "coef_MeV_b": coef.tolist(), "cov": pcov.tolist(),
                "chi2": chi2, "dof": dof, "S0_eV_b": float(coef[0] * 1e6),
                "S0_err_eV_b": float(np.sqrt(pcov[0, 0]) * 1e6)},
        "table": [{"T9": float(t), "rate_fit": float(r), "frac_err_fit": float(e),
                   "rate_ref": float(rr), "frac_err_ref": float(re), "dev_over_err": float(d)}
                  for t, r, e, rr, re, d in zip(T9_GRID, rate, frac_err, ref, ref_err, dev)],
        "n_points": len(rows),
        "datasets": sorted({r["dataset"] for r in rows}),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sfactor", action="append", required=True)
    ap.add_argument("--reference", required=True)
    ap.add_argument("--degree", type=int, default=2)
    ap.add_argument("--n-mc", type=int, default=400)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rows = [r for p in a.sfactor for r in sr.read_sfactor_csv(p)]
    res = evaluate(rows, np.loadtxt(a.reference), a.degree, a.n_mc)
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=2)
    print(json.dumps({"max_frac_dev_over_quoted_err": res["anchor_result"]["max_frac_dev_over_quoted_err"],
                      "pass": res["pass"], "chi2/dof": f"{res['fit']['chi2']:.2f}/{res['fit']['dof']}"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
