"""Cobaya likelihood: primordial D/H with a PRyMordial prediction of D/H(omega_b h^2).

At initialisation the prediction is tabulated on a fixed omega_b grid and fitted
with a least-squares cubic in ln(omega_b) (this averages PRyMordial's ~5e-4 relative
ODE noise; see starter_tasks/bbn-omegab-dpg/bbn_omegab.py), and the key-rate theory error is propagated linearly at a fixed
fiducial omega_b, so the likelihood is deterministic and identical in run and
spot-check modes. N_eff is the Standard Model value PRyMordial computes
(about 3.044), matching theory.n_eff in the bundle config.

Options (cobaya yaml, under this likelihood):
  dh_value_1e5, dh_sigma_1e5   observed (D/H)_p x 1e5
  bbn                          same block as the bbn-omegab-dpg configs
  grid                         {min, max, n}
"""
from __future__ import annotations

import os
import sys

import numpy as np
from cobaya.likelihood import Likelihood

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


class BBNDH(Likelihood):
    dh_value_1e5: float = 2.527
    dh_sigma_1e5: float = 0.030
    bbn: dict = {}
    grid: dict = {"min": 0.0195, "max": 0.0250, "n": 23}

    def initialize(self):
        from prym_driver import PRyM
        cwd = os.getcwd()
        try:
            prym = PRyM(self.bbn, scratch=os.environ.get("H0E_SCRATCH"))
            self.sigma_th, self.theory_parts = prym.theory_sigma(float(self.bbn["fiducial_omegabh2"]))
            w = np.linspace(self.grid["min"], self.grid["max"], int(self.grid["n"]))
            dh = np.array([prym.run(x)["DH_1e5"] for x in w])
        finally:
            os.chdir(cwd)
        self.wmin, self.wmax = w[0], w[-1]
        self.coef = np.polyfit(np.log(w), np.log(dh), 3)
        self.var = self.dh_sigma_1e5 ** 2 + self.sigma_th ** 2
        self.log.info("D/H table ready: sigma_th=%.4f (x1e5)", self.sigma_th)

    def get_requirements(self):
        return {"ombh2": None}

    def logp(self, **params_values):
        w = self.provider.get_param("ombh2")
        if not (self.wmin <= w <= self.wmax):
            return -np.inf
        dh = float(np.exp(np.polyval(self.coef, np.log(w))))
        return -0.5 * (dh - self.dh_value_1e5) ** 2 / self.var
