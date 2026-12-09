#!/usr/bin/env python3
"""Configuration-space BAO fit of post-reconstruction xi_0, xi_2 (numpy + scipy only).

Used by the desi-dr1-lrg-xi anchor to fit the agent's own xi(s) and the published
DESI DR1 xi(s) with the SAME template, covariance and priors, so that the
difference isolates the data vector.

Model (per redshift bin, fiducial cosmology fixed):
  P(k, mu) = B^2 (1 + beta mu^2)^2 [P_nw + (P_lin - P_nw) exp(-k^2 (mu^2 S_par^2 + (1-mu^2) S_perp^2) / 2)]
             / (1 + (k mu S_fog)^2 / 2)
  P_lin, P_nw: Eisenstein & Hu (1998) with and without baryon wiggles.
  AP dilation: alpha_par, alpha_perp, parametrised as
    alpha_iso = alpha_par^(1/3) alpha_perp^(2/3),  alpha_ap = alpha_par / alpha_perp.
  xi_l(s) by numerical Hankel transform, plus a broadband a0 + a1/s + a2/s^2 per
  multipole, marginalised analytically (linear least squares).
Free non-linear parameters: alpha_iso, alpha_ap, B, beta. Errors on alpha_iso and
alpha_ap from the curvature of the profiled chi^2.

Input files: data .txt with columns s, xi0, xi2; covariance .txt/.npy (2N x 2N,
ordering [xi0(s_1..s_N), xi2(s_1..s_N)]).

  python bao_fit.py --data own.txt --cov cov.txt --zeff 0.510 --smin 50 --smax 150 --out own_fit.json
"""
from __future__ import annotations

import argparse
import json
import math
import sys

import numpy as np
from scipy.optimize import minimize
from scipy.special import spherical_jn

# DESI DR1 fiducial (Planck 2018 base LCDM): h, omega_b, omega_cdm, n_s
FIDUCIAL = {"h": 0.6736, "omega_b": 0.02237, "omega_cdm": 0.1200, "n_s": 0.9649, "T_cmb": 2.7255}


# ----------------------------------------------------------- Eisenstein & Hu 1998

def eh98_transfer(k_mpc, omega_m, omega_b, T_cmb=2.7255):
    """Full EH98 transfer function (with wiggles). k in 1/Mpc."""
    k = np.asarray(k_mpc, dtype=float)
    th = T_cmb / 2.7
    fb = omega_b / omega_m
    fc = 1.0 - fb
    z_eq = 2.5e4 * omega_m * th ** -4
    k_eq = 7.46e-2 * omega_m * th ** -2
    b1 = 0.313 * omega_m ** -0.419 * (1 + 0.607 * omega_m ** 0.674)
    b2 = 0.238 * omega_m ** 0.223
    z_d = 1291 * omega_m ** 0.251 / (1 + 0.659 * omega_m ** 0.828) * (1 + b1 * omega_b ** b2)
    R = lambda z: 31.5 * omega_b * th ** -4 * (1000.0 / z)  # noqa: E731
    R_d, R_eq = R(z_d), R(z_eq)
    s = 2.0 / (3 * k_eq) * math.sqrt(6 / R_eq) * math.log(
        (math.sqrt(1 + R_d) + math.sqrt(R_d + R_eq)) / (1 + math.sqrt(R_eq)))
    k_silk = 1.6 * omega_b ** 0.52 * omega_m ** 0.73 * (1 + (10.4 * omega_m) ** -0.95)
    q = k / (13.41 * k_eq)
    a1 = (46.9 * omega_m) ** 0.670 * (1 + (32.1 * omega_m) ** -0.532)
    a2 = (12.0 * omega_m) ** 0.424 * (1 + (45.0 * omega_m) ** -0.582)
    alpha_c = a1 ** -fb * a2 ** -(fb ** 3)
    bb1 = 0.944 / (1 + (458 * omega_m) ** -0.708)
    bb2 = (0.395 * omega_m) ** -0.0266
    beta_c = 1.0 / (1 + bb1 * (fc ** bb2 - 1))

    def t0(alpha, beta):
        C = 14.2 / alpha + 386.0 / (1 + 69.9 * q ** 1.08)
        L = np.log(math.e + 1.8 * beta * q)
        return L / (L + C * q * q)

    f = 1.0 / (1 + (k * s / 5.4) ** 4)
    T_c = f * t0(1.0, beta_c) + (1 - f) * t0(alpha_c, beta_c)
    y = (1 + z_eq) / (1 + z_d)
    G = y * (-6 * math.sqrt(1 + y) + (2 + 3 * y) * math.log((math.sqrt(1 + y) + 1) / (math.sqrt(1 + y) - 1)))
    alpha_b = 2.07 * k_eq * s * (1 + R_d) ** -0.75 * G
    beta_node = 8.41 * omega_m ** 0.435
    s_tilde = s / (1 + (beta_node / (k * s)) ** 3) ** (1.0 / 3.0)
    beta_b = 0.5 + fb + (3 - 2 * fb) * math.sqrt((17.2 * omega_m) ** 2 + 1)
    T_b = (t0(1.0, 1.0) / (1 + (k * s / 5.2) ** 2)
           + alpha_b / (1 + (beta_b / (k * s)) ** 3) * np.exp(-(k / k_silk) ** 1.4)) * np.sinc(k * s_tilde / np.pi)
    return fb * T_b + fc * T_c, s


def eh98_nowiggle(k_mpc, omega_m, omega_b, h, T_cmb=2.7255):
    k = np.asarray(k_mpc, dtype=float)
    th = T_cmb / 2.7
    fb = omega_b / omega_m
    alpha_g = 1 - 0.328 * math.log(431 * omega_m) * fb + 0.38 * math.log(22.3 * omega_m) * fb ** 2
    s = 44.5 * math.log(9.83 / omega_m) / math.sqrt(1 + 10 * omega_b ** 0.75)
    gamma_eff = (omega_m / h) * (alpha_g + (1 - alpha_g) / (1 + (0.43 * k * s) ** 4))
    q = k * th ** 2 / (gamma_eff * h)
    L0 = np.log(2 * math.e + 1.8 * q)
    C0 = 14.2 + 731.0 / (1 + 62.5 * q)
    return L0 / (L0 + C0 * q * q)


def linear_power(k_h, fid=FIDUCIAL):
    """(P_lin, P_nw) up to normalisation; k in h/Mpc."""
    h = fid["h"]
    om = fid["omega_b"] + fid["omega_cdm"]
    k = k_h * h
    tw, _ = eh98_transfer(k, om, fid["omega_b"], fid["T_cmb"])
    tn = eh98_nowiggle(k, om, fid["omega_b"], h, fid["T_cmb"])
    shape = k_h ** fid["n_s"]
    return shape * tw ** 2, shape * tn ** 2


# ----------------------------------------------------------- template

class Template:
    def __init__(self, s, sigma_par=6.0, sigma_perp=3.0, sigma_fog=2.0, fid=FIDUCIAL,
                 nk=3000, nmu=24):
        self.s = np.asarray(s, dtype=float)
        self.k = np.geomspace(1e-4, 3.0, nk)
        self.plin, self.pnw = linear_power(self.k, fid)
        self.sig = (sigma_par, sigma_perp, sigma_fog)
        self.mu, self.wmu = np.polynomial.legendre.leggauss(nmu)
        self.L2 = 0.5 * (3 * self.mu ** 2 - 1)
        self.damp = np.exp(-self.k ** 2 * 1.0)  # Gaussian taper to suppress Hankel ringing
        self.j0 = spherical_jn(0, np.outer(self.s, self.k))
        self.j2 = spherical_jn(2, np.outer(self.s, self.k))
        self.dk = np.gradient(self.k)

    def xi(self, alpha_iso, alpha_ap, B, beta):
        a_perp = alpha_iso * alpha_ap ** (-1.0 / 3.0)
        a_par = alpha_iso * alpha_ap ** (2.0 / 3.0)
        F = a_par / a_perp
        kk = self.k[:, None]
        mm = self.mu[None, :]
        fac = np.sqrt(1 + mm ** 2 * (F ** -2 - 1))
        kt = kk / a_perp * fac
        mt = mm / F / fac
        pl = np.interp(np.log(kt), np.log(self.k), self.plin, left=0, right=0)
        pn = np.interp(np.log(kt), np.log(self.k), self.pnw, left=0, right=0)
        sp, sv, sf = self.sig
        wig = np.exp(-kt ** 2 * (mt ** 2 * sp ** 2 + (1 - mt ** 2) * sv ** 2) / 2)
        p = B ** 2 * (1 + beta * mt ** 2) ** 2 * (pn + (pl - pn) * wig) / (1 + (kt * mt * sf) ** 2 / 2)
        p /= a_par * a_perp ** 2
        p0 = 0.5 * (p * self.wmu).sum(axis=1)
        p2 = 2.5 * (p * self.wmu * self.L2).sum(axis=1)
        w = self.k ** 2 * self.dk * self.damp / (2 * math.pi ** 2)
        return self.j0 @ (w * p0), -(self.j2 @ (w * p2))


def broadband_design(s):
    s = np.asarray(s, dtype=float)
    n = len(s)
    cols = []
    for ell in (0, 2):
        for pw in (0, -1, -2):
            c = np.zeros(2 * n)
            c[(0 if ell == 0 else n):(n if ell == 0 else 2 * n)] = s ** pw
            cols.append(c)
    return np.array(cols).T


class Fitter:
    def __init__(self, s, xi0, xi2, cov, **tkw):
        self.s = np.asarray(s, dtype=float)
        self.d = np.concatenate([xi0, xi2])
        self.cinv = np.linalg.inv(cov)
        self.tpl = Template(self.s, **tkw)
        self.A = broadband_design(self.s)
        self.AtC = self.A.T @ self.cinv
        self.M = np.linalg.inv(self.AtC @ self.A)

    def chi2(self, theta):
        ai, aap, B, beta = theta
        if not (0.8 < ai < 1.2 and 0.7 < aap < 1.3 and 0.1 < B < 10 and -0.5 < beta < 2.0):
            return 1e12
        m0, m2 = self.tpl.xi(ai, aap, B, beta)
        r = self.d - np.concatenate([m0, m2])
        bb = self.M @ (self.AtC @ r)           # broadband marginalised (best fit)
        r = r - self.A @ bb
        return float(r @ self.cinv @ r)

    def fit(self, start=(1.0, 1.0, 1.5, 0.4)):
        best = None
        for b0 in (start[2], 1.0, 2.0):
            res = minimize(self.chi2, (start[0], start[1], b0, start[3]), method="Nelder-Mead",
                           options={"xatol": 1e-6, "fatol": 1e-8, "maxiter": 8000})
            if best is None or res.fun < best.fun:
                best = res
        th = best.x

        def prof(a):
            r = minimize(lambda nb: self.chi2([a[0], a[1], nb[0], nb[1]]), th[2:], method="Nelder-Mead",
                         options={"xatol": 1e-6, "fatol": 1e-9})
            return r.fun

        h = np.array([2e-3, 4e-3])
        H = np.zeros((2, 2))
        c0 = prof(th[:2])
        for i in range(2):
            for j in range(2):
                e_i = np.eye(2)[i] * h[i]
                e_j = np.eye(2)[j] * h[j]
                H[i, j] = (prof(th[:2] + e_i + e_j) - prof(th[:2] + e_i - e_j)
                           - prof(th[:2] - e_i + e_j) + prof(th[:2] - e_i - e_j)) / (4 * h[i] * h[j])
        cov = 2.0 * np.linalg.inv(H)
        return {"alpha_iso": float(th[0]), "alpha_ap": float(th[1]), "B": float(th[2]), "beta": float(th[3]),
                "sigma_alpha_iso": float(math.sqrt(cov[0, 0])), "sigma_alpha_ap": float(math.sqrt(cov[1, 1])),
                "corr": float(cov[0, 1] / math.sqrt(cov[0, 0] * cov[1, 1])),
                "chi2": float(c0), "dof": int(len(self.d) - 4 - self.A.shape[1])}


def load(data, cov, smin, smax):
    arr = np.loadtxt(data)
    s, xi0, xi2 = arr[:, 0], arr[:, 1], arr[:, 2]
    C = np.load(cov) if cov.endswith(".npy") else np.loadtxt(cov)
    n = len(s)
    keep = (s >= smin) & (s <= smax)
    idx = np.concatenate([np.where(keep)[0], n + np.where(keep)[0]])
    return s[keep], xi0[keep], xi2[keep], C[np.ix_(idx, idx)]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--cov", required=True)
    ap.add_argument("--smin", type=float, default=48.0)
    ap.add_argument("--smax", type=float, default=152.0)
    ap.add_argument("--sigma-par", type=float, default=6.0)
    ap.add_argument("--sigma-perp", type=float, default=3.0)
    ap.add_argument("--sigma-fog", type=float, default=2.0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    s, x0, x2, C = load(a.data, a.cov, a.smin, a.smax)
    res = Fitter(s, x0, x2, C, sigma_par=a.sigma_par, sigma_perp=a.sigma_perp, sigma_fog=a.sigma_fog).fit()
    res.update({"smin": a.smin, "smax": a.smax, "data": a.data})
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=2)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
