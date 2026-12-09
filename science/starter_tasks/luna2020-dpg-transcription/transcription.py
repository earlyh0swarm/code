#!/usr/bin/env python3
"""Validate a transcription of the LUNA 2020 S-factor table, and compare two transcriptions.

  python transcription.py validate --config config.yaml --csv luna2020_sfactor.csv --out result.json
  python transcription.py compare  --a mine.csv --b theirs.csv --out stage_metrics.json

compare gives the nuclear-rates-input stage metric (rules.md §5): max over points of
|S_a - S_b| / quoted_err, with quoted_err = sqrt(stat^2 + (sys_frac*S)^2) from transcription a; points
are matched on E_cm (to 0.05 keV). Pass: < 0.1. stdlib only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys


def read(path):
    with open(path) as fh:
        rows = list(csv.DictReader(ln for ln in fh if not ln.lstrip().startswith("#")))
    return [{k: (v.strip() if k == "dataset" else float(v)) for k, v in r.items()} for r in rows]


def validate(cfg, path):
    rows = read(path)
    errs = []
    if len(rows) != int(cfg["expected_rows"]):
        errs.append(f"expected {cfg['expected_rows']} rows, found {len(rows)}")
    lo, hi = cfg["e_cm_kev_range"]
    for i, r in enumerate(rows):
        if r["dataset"] != cfg["dataset_label"]:
            errs.append(f"row {i}: dataset {r['dataset']!r} != {cfg['dataset_label']!r}")
        if not lo <= r["E_cm_keV"] <= hi:
            errs.append(f"row {i}: E_cm {r['E_cm_keV']} keV outside {lo}-{hi}")
        if not (r["S_eV_b"] > 0 and r["stat_eV_b"] > 0 and 0 <= r["sys_frac"] < 0.5):
            errs.append(f"row {i}: non-physical S, stat or sys_frac")
    es = [r["E_cm_keV"] for r in rows]
    if es != sorted(es):
        errs.append("rows are not in increasing energy")
    with open(path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    return {"rows": len(rows), "errors": errs, "valid": not errs, "product_sha256": sha}


def compare(a_rows, b_rows):
    worst, unmatched = 0.0, []
    for ra in a_rows:
        rb = next((r for r in b_rows if abs(r["E_cm_keV"] - ra["E_cm_keV"]) <= 0.05), None)
        if rb is None:
            unmatched.append(ra["E_cm_keV"])
            continue
        err = math.hypot(ra["stat_eV_b"], ra["sys_frac"] * ra["S_eV_b"])
        worst = max(worst, abs(ra["S_eV_b"] - rb["S_eV_b"]) / err)
    return {"max_abs_diff_over_quoted_err": worst, "unmatched_energies_keV": unmatched,
            "pass": worst < 0.1 and not unmatched and len(a_rows) == len(b_rows)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate"); v.add_argument("--config", required=True); v.add_argument("--csv", required=True); v.add_argument("--out", required=True)
    c = sub.add_parser("compare"); c.add_argument("--a", required=True); c.add_argument("--b", required=True); c.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "validate":
        import yaml
        with open(a.config) as fh:
            res = validate(yaml.safe_load(fh), a.csv)
    else:
        res = compare(read(a.a), read(a.b))
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps(res))
    return 0 if res.get("valid", res.get("pass")) else 1


if __name__ == "__main__":
    sys.exit(main())
