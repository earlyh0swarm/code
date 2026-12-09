#!/usr/bin/env python3
"""Turn two bao_fit.py outputs (own data vector, published data vector; same template,
covariance and fitting range) into the desi-dr1-lrg-xi anchor_result.

  python compare_alpha.py --own own_fit.json --published pub_fit.json --out anchor_result.json

anchor_result.dalpha_iso_over_sigma = |alpha_iso_own - alpha_iso_pub| / sigma_alpha_iso_pub
anchor_result.dalpha_ap_over_sigma  = |alpha_ap_own  - alpha_ap_pub|  / sigma_alpha_ap_pub
Pass (rules.md section 6): both < 0.3. With several redshift bins, pass --own/--published
once per bin; the reported values are the maxima over bins.
"""
from __future__ import annotations

import argparse
import json
import sys


def compare(own: dict, pub: dict) -> dict:
    return {"dalpha_iso_over_sigma": abs(own["alpha_iso"] - pub["alpha_iso"]) / pub["sigma_alpha_iso"],
            "dalpha_ap_over_sigma": abs(own["alpha_ap"] - pub["alpha_ap"]) / pub["sigma_alpha_ap"]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--own", action="append", required=True)
    ap.add_argument("--published", action="append", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if len(a.own) != len(a.published):
        ap.error("give one --published per --own")
    per_bin = []
    for o, p in zip(a.own, a.published):
        with open(o) as fo, open(p) as fp:
            per_bin.append(compare(json.load(fo), json.load(fp)))
    result = {k: max(b[k] for b in per_bin) for k in ("dalpha_iso_over_sigma", "dalpha_ap_over_sigma")}
    out = {"anchor_result": result, "per_bin": per_bin,
           "pass": all(v < 0.3 for v in result.values())}
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
