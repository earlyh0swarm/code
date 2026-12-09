#!/usr/bin/env python3
"""DRAFT cross-class correlation of the class-representative H0 values, for
recipes/headline-v1.yaml. Every number here is an input assumption listed in
ASSUMPTIONS; the human reviewer signs off on them, not on the code.

Pairs and models (classes alphabetical: bao-early-rd, cmb-lensing, ground-cmb, planck, rd-free):

  planck - ground-cmb      shared sky: cosmic variance of the modes both measure.
                           Per-multipole Fisher model: rho = sum_l sqrt(F_A F_B) rho_l / sqrt(F_A F_B totals),
                           rho_l = f_ov / sqrt(f_A f_B) * C_l^2 / ((C_l + N_A)(C_l + N_B)).
                           Plus a shared low-ell tau term when the ground-cmb claim uses Planck lowE.
  bao-early-rd - rd-free   mock propagation of shared inputs: BBN omega_b draws (both routes
                           usually take it) and the shared fraction of DESI galaxy noise.
  cmb-lensing pairs        (v1.2 class) ASSUMED values, no model yet: the lensing route shares the
                           BBN omega_b prior and the uncalibrated-BAO Omega_m information with
                           bao-early-rd, and its maps with planck (lensing 4-point vs primary
                           2-point are nearly independent; the shared part is cosmic variance of
                           the lenses and the A_L-type peak smoothing). See ASSUMPTIONS["cmb_lensing"].
  every other pair         no shared data -> 0 (systematic-model correlations are not statistical
                           and are handled by the chi2/PTE consistency report, not by rho).

  python cross_class_corr.py --out corr_draft.json [--draws 200000]
"""
from __future__ import annotations

import argparse
import json
import math
import sys

import numpy as np

CLASSES = ["bao-early-rd", "cmb-lensing", "ground-cmb", "planck", "rd-free"]

ASSUMPTIONS = {
    "cmb": {
        # effective single-channel (TT-like) noise in uK-arcmin and Gaussian beam FWHM in arcmin
        "planck": {"f_sky": 0.60, "noise_uk_arcmin": 40.0, "fwhm_arcmin": 5.0, "lmin": 30, "lmax": 2500},
        "act_dr6": {"f_sky": 0.45, "noise_uk_arcmin": 15.0, "fwhm_arcmin": 1.4, "lmin": 600, "lmax": 6000},
        "spt3g_d1": {"f_sky": 0.036, "noise_uk_arcmin": 4.0, "fwhm_arcmin": 1.2, "lmin": 400, "lmax": 4000},
        "overlap_with_planck": {"act_dr6": 0.40, "spt3g_d1": 0.035},
        # weight of each experiment in the ground-cmb class representative (median of claims)
        "ground_cmb_mix": {"act_dr6": 0.6, "spt3g_d1": 0.4},
        # shared Planck low-ell tau: corr(H0, tau) in each route and the fraction of ground-cmb
        # claims that use Planck lowE (the rest use a Gaussian prior, also Planck-derived)
        "corr_h0_tau": {"planck": 0.10, "ground": 0.15},
        "frac_ground_sharing_tau": 1.0,
    },
    "cmb_lensing": {
        # direct assumptions (draft; replace with a mock propagation, plan step C5.3)
        "rho_with_bao_early_rd": 0.35,   # shared BBN omega_b + shared BAO Omega_m information; range 0.2-0.5
        "rho_with_planck": 0.15,         # shared maps; range 0.05-0.3
        "rho_with_rd_free": 0.05,        # shared galaxy-shape Omega_m only if the same tracers are used; range 0-0.15
    },
    "bao_rdfree": {
        "sigma_omega_b": 0.00025,       # BBN omega_b posterior used by both routes
        "omega_b": 0.0220,
        # d ln H0 / d ln omega_b in each route at fixed BAO / shape data
        "dlnH0_dlnob_bao_early_rd": None,   # computed from the r_d fitting formula below
        "dlnH0_dlnob_rd_free": 0.10,        # weak: baryon suppression of the shape; ASSUMED, range 0-0.3
        "frac_rd_free_with_bbn_prior": 0.8,
        # shared galaxy noise: fraction of the rd-free data in the BAO sample, and the correlation
        # between the BAO-feature and broadband-shape H0 estimators from identical data
        "catalogue_overlap_fraction": 0.5,  # e.g. DESI DR1 full shape inside DR2 BAO
        "rho_bao_shape_same_data": 0.15,    # ASSUMED; measure on Abacus/EZ mocks (plan step C5)
        "sigma_h0_bao_early_rd": 0.55,
        "sigma_h0_rd_free": 2.5,
    },
}


def cl_tt_proxy(ell):
    """Smooth TT-like D_ell proxy (uK^2) with a damping tail; only ratios C/N matter."""
    d = 5500.0 * np.exp(-((ell / 1400.0) ** 1.3)) + 200.0 * np.exp(-ell / 600.0)
    return d * 2 * np.pi / (ell * (ell + 1))


def noise_cl(ell, noise_uk_arcmin, fwhm_arcmin):
    n = (noise_uk_arcmin * math.pi / 10800.0) ** 2
    sig = fwhm_arcmin * math.pi / 10800.0 / math.sqrt(8 * math.log(2))
    return n * np.exp(ell * (ell + 1) * sig ** 2)


def rho_cmb_pair(A, B, f_ov):
    ell = np.arange(2, 8001, dtype=float)
    C = cl_tt_proxy(ell)

    def fisher(X):
        N = noise_cl(ell, X["noise_uk_arcmin"], X["fwhm_arcmin"])
        F = (2 * ell + 1) * X["f_sky"] / (2 * (C + N) ** 2) * C ** 2   # D_l ~ C_l proxy for dC/dH0
        F[(ell < X["lmin"]) | (ell > X["lmax"])] = 0
        return F, N

    FA, NA = fisher(A)
    FB, NB = fisher(B)
    rho_l = f_ov / math.sqrt(A["f_sky"] * B["f_sky"]) * C ** 2 / ((C + NA) * (C + NB))
    return float(np.sum(np.sqrt(FA * FB) * rho_l) / math.sqrt(FA.sum() * FB.sum()))


def rd_fit(omega_b, omega_cb, n_eff=3.044):
    """Sound horizon fitting formula (Mpc), adequate for derivatives near LCDM."""
    return 147.05 * (omega_b / 0.02236) ** -0.13 * (omega_cb / 0.1432) ** -0.23 * (n_eff / 3.04) ** -0.1


def dlnH0_dlnob_bao(omega_b=0.0220, Om=0.30, h=0.68):
    """BAO fixes Omega_m and r_d*h; solve r_d(omega_b, Om h^2) * h = const for h."""
    target = rd_fit(omega_b, Om * h * h) * h

    def solve(ob):
        lo, hi = 0.4, 1.0
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if rd_fit(ob, Om * mid * mid) * mid > target:
                hi = mid
            else:
                lo = mid
        return 0.5 * (lo + hi)

    e = 1e-3
    return (math.log(solve(omega_b * (1 + e))) - math.log(solve(omega_b * (1 - e)))) / (2 * e)


def rho_bao_rdfree(a, draws, seed=7):
    rng = np.random.default_rng(seed)
    s_bao = a["dlnH0_dlnob_bao_early_rd"] or dlnH0_dlnob_bao(a["omega_b"])
    s_rf = a["dlnH0_dlnob_rd_free"] * a["frac_rd_free_with_bbn_prior"]
    H = 68.0
    dob = rng.normal(0, a["sigma_omega_b"] / a["omega_b"], draws)          # shared ln omega_b
    # shared galaxy noise component, correlated between the two estimators
    g = rng.normal(0, 1, draws)
    rho_g = a["rho_bao_shape_same_data"] * a["catalogue_overlap_fraction"]
    # totals: route sigma fixed; the shared parts are carved out of it
    sb, sr = a["sigma_h0_bao_early_rd"], a["sigma_h0_rd_free"]
    bbn_b, bbn_r = H * s_bao * dob, H * s_rf * dob
    gal_b = sb * math.sqrt(max(rho_g, 0)) * g
    gal_r = sr * math.sqrt(max(rho_g, 0)) * g
    rest_b = rng.normal(0, 1, draws) * math.sqrt(max(sb ** 2 - bbn_b.var() - gal_b.var(), 1e-12))
    rest_r = rng.normal(0, 1, draws) * math.sqrt(max(sr ** 2 - bbn_r.var() - gal_r.var(), 1e-12))
    xb, xr = bbn_b + gal_b + rest_b, bbn_r + gal_r + rest_r
    return float(np.corrcoef(xb, xr)[0, 1]), s_bao


def build(assume=ASSUMPTIONS, draws=200000):
    c = assume["cmb"]
    rho_pg = 0.0
    parts = {}
    for exp, w in c["ground_cmb_mix"].items():
        r = rho_cmb_pair(c["planck"], c[exp], c["overlap_with_planck"][exp])
        parts[exp] = r
        rho_pg += w * r
    rho_tau = c["corr_h0_tau"]["planck"] * c["corr_h0_tau"]["ground"] * c["frac_ground_sharing_tau"]
    rho_pg_total = rho_pg + rho_tau
    rho_br, s_bao = rho_bao_rdfree(assume["bao_rdfree"], draws)
    R = np.eye(len(CLASSES))
    ix = {k: i for i, k in enumerate(CLASSES)}
    R[ix["planck"], ix["ground-cmb"]] = R[ix["ground-cmb"], ix["planck"]] = rho_pg_total
    R[ix["bao-early-rd"], ix["rd-free"]] = R[ix["rd-free"], ix["bao-early-rd"]] = rho_br
    L = assume["cmb_lensing"]
    for other, key in (("bao-early-rd", "rho_with_bao_early_rd"), ("planck", "rho_with_planck"),
                       ("rd-free", "rho_with_rd_free")):
        R[ix["cmb-lensing"], ix[other]] = R[ix[other], ix["cmb-lensing"]] = L[key]
    return {
        "classes": CLASSES,
        "matrix": np.round(R, 3).tolist(),
        "components": {"planck_ground_cmb_sky": {k: round(v, 3) for k, v in parts.items()},
                       "planck_ground_cmb_tau": round(rho_tau, 3),
                       "bao_rd_free": round(rho_br, 3),
                       "dlnH0_dlnob_bao_early_rd": round(s_bao, 3)},
        "assumptions": assume,
    }


def recipe_block(res: dict, classes: list[str]) -> dict:
    """The recipe's `classes` + `correlation` (core's format: ordered list + symmetric matrix)."""
    ix = [res["classes"].index(c) for c in classes]
    R = res["matrix"]
    return {"classes": list(classes), "correlation": [[round(R[i][j], 2) for j in ix] for i in ix]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--draws", type=int, default=200000)
    ap.add_argument("--recipe-classes", nargs="+",
                    help="print the recipe block for these classes, in this order (e.g. without a blocked class)")
    a = ap.parse_args(argv)
    res = build(draws=a.draws)
    if a.recipe_classes:
        import yaml
        print(yaml.safe_dump(recipe_block(res, a.recipe_classes), default_flow_style=None, sort_keys=False))
    # sensitivity: vary the least-known inputs over their stated ranges
    import copy
    sens = {}
    for label, path, vals in [
        ("act overlap", ("cmb", "overlap_with_planck", "act_dr6"), [0.25, 0.40, 0.45]),
        ("ground mix act weight", ("cmb", "ground_cmb_mix"), [{"act_dr6": 1.0, "spt3g_d1": 0.0},
                                                              {"act_dr6": 0.0, "spt3g_d1": 1.0}]),
        ("rd-free omega_b response", ("bao_rdfree", "dlnH0_dlnob_rd_free"), [0.0, 0.3]),
        ("BAO/shape same-data rho", ("bao_rdfree", "rho_bao_shape_same_data"), [0.0, 0.4]),
    ]:
        out = []
        for v in vals:
            A = copy.deepcopy(ASSUMPTIONS)
            d = A
            for k in path[:-1]:
                d = d[k]
            d[path[-1]] = v
            m = build(A, draws=50000)["matrix"]
            out.append({"value": v, "rho_planck_ground": m[3][2], "rho_bao_rdfree": m[0][4]})
        sens[label] = out
    res["sensitivity"] = sens
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=2)
    print(json.dumps({"matrix": res["matrix"], "components": res["components"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
