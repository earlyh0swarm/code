#!/usr/bin/env python3
"""EXFOR d(p,g)3He data -> S(E) fit -> thermonuclear rate table (product:nuclear-rates).

  python fit_rate.py run       --config config.yaml --data /data --out /work
  python fit_rate.py spotcheck --config config.yaml --data /data --out /work/spotcheck.json

Inputs: the EXFOR subentries in config.datasets, plus the product inputs in config.products
(v1.3.6: the transcribed LUNA 2020 table, product:nuclear-rates-input). Set H0E_EXFOR_ONLY=1 to fit EXFOR alone.

Outputs (run): rate_table.txt (T9, rate [cm^3/mol/s], frac_err; PRyMordial 3-column format, T9 on
logspace(-3, 1, 500)), sfactor_rows.csv, result.json with the fit and
stage_metrics.max_frac_dev_over_quoted_err against the reference table over 0.05-0.5 GK
(informational: rules.md section 5 decides agreement between producers, not against the reference).
spotcheck: recomputes everything and reports the fit chi2 and the sha256 of rate_table.txt
(the pipeline is deterministic for a fixed seed).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys

import numpy as np
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exfor            # noqa: E402
import sfactor_rate as sr  # noqa: E402

T9_TABLE = np.logspace(-3, 1, 500)
T9_TEST = np.round(np.geomspace(0.05, 0.5, 21), 6)


def collect(cfg, data):
    rows, used = [], []
    emax = float(cfg["fit"]["e_max_mev"])
    exfor_only = os.environ.get("H0E_EXFOR_ONLY") == "1"
    for pr in cfg.get("products", []):
        path = os.path.join(data, pr["file"])
        if exfor_only:
            used.append({"dataset": pr["dataset"], "product": pr["type"], "points": 0, "skipped": "H0E_EXFOR_ONLY=1"})
            continue
        if not os.path.exists(path):
            if pr.get("required", True):
                raise SystemExit(f"missing product input {pr['type']} ({pr['file']}); set H0E_EXFOR_ONLY=1 for the EXFOR-only comparison")
            continue
        r = [x for x in sr.read_sfactor_csv(path) if x["E"] <= emax]
        rows += r
        used.append({"dataset": pr["dataset"], "product": pr["type"], "from_claim": pr.get("from_claim"),
                     "points": len(r), "sys_frac": r[0]["sys_frac"] if r else None})
    for d in cfg["datasets"]:
        sub = exfor.read_subentries(os.path.join(data, d["file"]))[d["subent"]]
        dd = dict(d)
        if "sys_frac" not in dd and not dd.get("sys_from_common"):
            dd["sys_frac"] = float(cfg["fit"]["sys_frac_default"])
        r = [x for x in exfor.to_sfactor_rows(dd, sub) if x["E"] <= emax]
        rows += r
        used.append({"dataset": d["dataset"], "subent": d["subent"], "points": len(r),
                     "sys_frac": r[0]["sys_frac"] if r else None})
    return rows, used


def compute(cfg, data):
    rows, used = collect(cfg, data)
    coef, pcov, chi2, dof = sr.fit_polynomial(rows, degree=int(cfg["fit"]["degree"]))
    rate, frac = sr.rate_with_errors(coef, pcov, T9_TABLE, n_mc=int(cfg["fit"]["n_mc"]), seed=int(cfg["fit"]["seed"]))
    return rows, used, coef, pcov, chi2, dof, rate, frac


def compare(rate, frac, ref_path):
    ref = np.loadtxt(ref_path)
    lr = np.exp(np.interp(np.log(T9_TEST), np.log(ref[:, 0]), np.log(ref[:, 1])))
    lerr = np.interp(np.log(T9_TEST), np.log(ref[:, 0]), ref[:, 2]) - 1.0
    mine = np.exp(np.interp(np.log(T9_TEST), np.log(T9_TABLE), np.log(rate)))
    mfrac = np.interp(np.log(T9_TEST), np.log(T9_TABLE), frac)
    dev = np.abs(mine / lr - 1) / lerr
    return {"max_frac_dev_over_quoted_err": float(dev.max()),
            "max_frac_dev_over_combined_err": float((np.abs(mine / lr - 1) / np.hypot(lerr, mfrac)).max()),
            "ratio_to_reference": {f"{t:g}": float(m / r) for t, m, r in zip(T9_TEST[::5], mine[::5], lr[::5])},
            "own_frac_err": {f"{t:g}": float(f) for t, f in zip(T9_TEST[::5], mfrac[::5])}}


def write_table(path, rate, frac, header):
    sr.write_prymordial_table(path, T9_TABLE, rate, frac, header)
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "spotcheck"])
    ap.add_argument("--config", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.config) as fh:
        cfg = yaml.safe_load(fh)
    rows, used, coef, pcov, chi2, dof, rate, frac = compute(cfg, a.data)
    header = "d(p,g)3He rate from EXFOR S-factor fit (h0-early nuclear-rates product); T9 median exp-sigma"
    if a.mode == "spotcheck":
        tmp = a.out + ".rate_table.txt"
        sha = write_table(tmp, rate, frac, header)
        out = {"chi2_at_bestfit": chi2, "h0_reminimised": float(coef[0] * 1e6), "quantity_param": "S0_eV_b",
               "product_sha256": sha, "points": len(rows)}
        with open(a.out, "w") as fh:
            json.dump(out, fh, indent=1)
        print(json.dumps(out))
        return 0
    os.makedirs(a.out, exist_ok=True)
    sha = write_table(os.path.join(a.out, "rate_table.txt"), rate, frac, header)
    with open(os.path.join(a.out, "sfactor_rows.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["dataset", "E_cm_keV", "S_eV_b", "stat_eV_b", "sys_frac"])
        for r in rows:
            w.writerow([r["dataset"], f"{r['E']*1e3:.4f}", f"{r['S']*1e6:.6g}", f"{r['stat']*1e6:.6g}", f"{r['sys_frac']:.4f}"])
    ref = cfg.get("reference", {}).get("table")
    metrics = compare(rate, frac, os.path.join(a.data, ref)) if ref else {}
    res = {"product": {"type": "nuclear-rates", "file": "rate_table.txt", "sha256": sha},
           "fit": {"degree": int(cfg["fit"]["degree"]), "coef_MeV_b": coef.tolist(), "cov": pcov.tolist(),
                   "chi2": chi2, "dof": dof, "S0_eV_b": float(coef[0] * 1e6), "S0_err_eV_b": float(np.sqrt(pcov[0, 0]) * 1e6)},
           "datasets": used, "points": len(rows),
           "stage_metrics_vs_reference": metrics, "reference": cfg.get("reference", {}).get("label")}
    with open(os.path.join(a.out, "result.json"), "w") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps({"points": len(rows), "chi2/dof": f"{chi2:.1f}/{dof}", "S0_eV_b": res["fit"]["S0_eV_b"],
                      "S0_err": res["fit"]["S0_err_eV_b"], **{k: metrics[k] for k in list(metrics)[:2]}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
