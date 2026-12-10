#!/usr/bin/env python3
"""Thermonuclear rate from an astrophysical S-factor (non-resonant, charged particles).

    N_A<sigma v>(T9) = 3.7318e10 / sqrt(mu) * T9^(-3/2)
                       * integral_0^inf S(E) exp(-11.605 E / T9 - 0.989534 Z1 Z2 sqrt(mu / E)) dE

E in MeV (centre of mass), S in MeV b, mu in amu, result in cm^3 mol^-1 s^-1.
Constants as in standard nuclear-astrophysics texts (sigma = S/E exp(-2 pi eta),
2 pi eta = 0.989534 Z1 Z2 sqrt(mu/E)).

Also: weighted polynomial fit of S(E) to data with a full covariance (stat
uncorrelated + one common normalisation systematic per dataset), and Monte
Carlo propagation of the fit covariance into the rate.

numpy only; used by the bbn-dpg-rate anchor and the bbn-omegab-dpg bundle.
This file is copied byte-for-byte into bundles; the source of truth is
science/starter_tasks/_shared/.
"""
from __future__ import annotations

import csv
import math

import numpy as np
_trapz = getattr(np, "trapezoid", None) or np.trapz   # numpy 1.x (Python 3.8) has only trapz

# d + p -> 3He + gamma, nuclear masses in amu (CODATA/AME; electrons removed)
M_P = 1.007276467
M_D = 2.013553213
MU_DP = M_P * M_D / (M_P + M_D)
Z_DP = (1, 1)


def _grid(t9: float, z1: int, z2: int, mu: float, n: int = 4000):
    """Integration grid in E (MeV) centred on the Gamow window."""
    b = 0.989534 * z1 * z2 * math.sqrt(mu)
    kt = t9 / 11.605
    e0 = (b * kt / 2.0) ** (2.0 / 3.0)            # Gamow peak
    width = 4.0 * math.sqrt(e0 * kt / 3.0)        # 1/e full width
    lo = max(e0 - 6 * width, 1e-7)
    hi = e0 + 10 * width
    return np.linspace(lo, hi, n), b


def rate_from_sfactor(s_of_e, t9, z1: int = 1, z2: int = 1, mu: float = MU_DP):
    """N_A<sigma v> in cm^3/mol/s. `s_of_e` maps E[MeV] (array) -> S[MeV b]."""
    t9 = np.atleast_1d(np.asarray(t9, dtype=float))
    out = np.empty_like(t9)
    for i, t in enumerate(t9):
        e, b = _grid(t, z1, z2, mu)
        integrand = s_of_e(e) * np.exp(-11.605 * e / t - b / np.sqrt(e))
        out[i] = 3.7318e10 / math.sqrt(mu) * t ** -1.5 * _trapz(integrand, e)
    return out


def gamow_approx_rate(s0: float, t9, z1: int = 1, z2: int = 1, mu: float = MU_DP):
    """Saddle-point (Gamow-peak) approximation for constant S, used in tests."""
    t9 = np.asarray(t9, dtype=float)
    b = 0.989534 * z1 * z2 * math.sqrt(mu)
    kt = t9 / 11.605
    e0 = (b * kt / 2.0) ** (2.0 / 3.0)
    tau = 3.0 * e0 / kt
    delta = 4.0 * np.sqrt(e0 * kt / 3.0)
    integral = s0 * math.sqrt(math.pi) / 2.0 * delta * np.exp(-tau)
    return 3.7318e10 / math.sqrt(mu) * t9 ** -1.5 * integral


# ---------------------------------------------------------------- fitting

def read_sfactor_csv(path: str):
    """CSV with columns: dataset,E_cm_keV,S_eV_b,stat_eV_b,sys_frac
    sys_frac is the dataset's common normalisation uncertainty (fraction).
    Lines starting with '#' are comments."""
    rows = []
    with open(path) as fh:
        reader = csv.DictReader(line for line in fh if not line.lstrip().startswith("#"))
        for r in reader:
            rows.append({
                "dataset": r["dataset"].strip(),
                "E": float(r["E_cm_keV"]) * 1e-3,           # MeV
                "S": float(r["S_eV_b"]) * 1e-6,              # MeV b
                "stat": float(r["stat_eV_b"]) * 1e-6,
                "sys_frac": float(r["sys_frac"]),
            })
    if not rows:
        raise ValueError(f"no data rows in {path}")
    return rows


def data_covariance(rows):
    n = len(rows)
    cov = np.zeros((n, n))
    for i, a in enumerate(rows):
        cov[i, i] = a["stat"] ** 2
        for j, b in enumerate(rows):
            if a["dataset"] == b["dataset"]:
                cov[i, j] += a["sys_frac"] * b["sys_frac"] * a["S"] * b["S"]
    return cov


def fit_polynomial(rows, degree: int = 2):
    """Generalised least squares fit S(E) = sum_k c_k E^k. Returns (coef, cov, chi2, dof)."""
    e = np.array([r["E"] for r in rows])
    s = np.array([r["S"] for r in rows])
    cov = data_covariance(rows)
    a = np.vander(e, degree + 1, increasing=True)
    cinv = np.linalg.inv(cov)
    fisher = a.T @ cinv @ a
    pcov = np.linalg.inv(fisher)
    coef = pcov @ a.T @ cinv @ s
    resid = s - a @ coef
    chi2 = float(resid @ cinv @ resid)
    return coef, pcov, chi2, len(rows) - (degree + 1)


def poly_sfactor(coef):
    coef = np.asarray(coef)
    return lambda e: np.polyval(coef[::-1], e)


def rate_with_errors(coef, pcov, t9, n_mc: int = 400, seed: int = 1):
    """Median rate and fractional 1-sigma error from MC over the fit covariance."""
    rng = np.random.default_rng(seed)
    draws = rng.multivariate_normal(coef, pcov, size=n_mc)
    rates = np.array([rate_from_sfactor(poly_sfactor(c), t9) for c in draws])
    central = rate_from_sfactor(poly_sfactor(coef), t9)
    lo, med, hi = np.percentile(rates, [15.865, 50, 84.135], axis=0)
    frac_err = 0.5 * (hi - lo) / med
    return central, frac_err


def write_prymordial_table(path: str, t9, median, frac_err, header: str):
    """3-column table (T9, median, exp-sigma) in the format PRyMordial reads."""
    with open(path, "w") as fh:
        fh.write(f"# {header}\n")
        for t, m, f in zip(t9, median, frac_err):
            fh.write(f"{t:.18e} {m:.18e} {1.0 + f:.18e}\n")
