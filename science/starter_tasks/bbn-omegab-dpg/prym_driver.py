#!/usr/bin/env python3
"""Thin driver around PRyMordial for D/H(omega_b) predictions with a chosen d(p,g) rate.

PRyMordial reads its rate tables relative to the current working directory and
keeps its settings in module globals, so this driver:
  * copies the pinned PRyMordial tree (env H0E_PRYM_DIR, default /opt/PRyMordial)
    to a writable scratch directory and imports from there;
  * loads every key rate from one compilation (`others`, default PRIMAT);
  * overrides only the d(p,g)3He table, so the d(p,g) choice is the single
    knob that differs between runs.

d(p,g) table sources (config key `dpg_table`):
  prymordial:<relative path>   a 3-column table shipped with PRyMordial
                               (e.g. key_nacreii_rates/dpHe3g.txt, which cites LUNA 2020)
  sfactor_csv:<path>           S-factor points -> polynomial fit -> rate table
                               (sfactor_rate.py), e.g. a transcribed theory curve
  table:<path>                 a 3-column (T9, median, exp-sigma) table

Copied byte-for-byte into bundles; source of truth: science/starter_tasks/_shared/.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

import numpy as np

KEY_REACTIONS = ("npdg", "dpHe3g", "ddHe3n", "ddtp")


class PRyM:
    def __init__(self, cfg: dict, scratch: str | None = None):
        src = os.environ.get("H0E_PRYM_DIR", "/opt/PRyMordial")
        self.dir = os.path.join(scratch or tempfile.mkdtemp(prefix="prym_"), "PRyMordial")
        if not os.path.isdir(self.dir):
            shutil.copytree(src, self.dir)
        os.chdir(self.dir)                       # PRyMordial resolves tables from cwd
        sys.path.insert(0, self.dir)
        import PRyM.PRyM_init as ini            # noqa: E402
        self.ini = ini
        ini.verbose_flag = False
        ini.julia_flag = False
        ini.smallnet_flag = bool(cfg.get("small_network", True))
        if "tau_n_s" in cfg:
            ini.tau_n = float(cfg["tau_n_s"]) * ini.second
        others = cfg.get("others", "primat")
        if others not in ("primat", "nacreii"):
            raise ValueError("others must be primat or nacreii")
        ini.nacreii_flag = others == "nacreii"
        ini.rates_dir = "key_nacreii_rates/" if ini.nacreii_flag else "key_primat_rates/"
        ini.ReloadKeyRates()
        self._set_dpg(cfg["dpg_table"])
        import PRyM.PRyM_main as main           # noqa: E402
        self.main = main

    def _set_dpg(self, spec: str):
        kind, _, path = spec.partition(":")
        ini = self.ini
        if kind == "prymordial":
            t = np.loadtxt(os.path.join(self.dir, "PRyMrates", "nuclear", path))
        elif kind == "table":
            t = np.loadtxt(path)
        elif kind == "sfactor_csv":
            import sfactor_rate as sr
            rows = sr.read_sfactor_csv(path)
            coef, pcov, _, _ = sr.fit_polynomial(rows, degree=2)
            t9 = np.logspace(-3, 1, 500)
            med, frac = sr.rate_with_errors(coef, pcov, t9, n_mc=200)
            t = np.column_stack([t9, med, 1.0 + frac])
        else:
            raise ValueError(f"unknown dpg_table spec {spec!r}")
        ini.dpHe3g_T9, ini.dpHe3g_median, ini.dpHe3g_expsigma = t[:, 0], t[:, 1], t[:, 2]
        self.dpg_table = t

    def run(self, omegabh2: float, shifts: dict | None = None) -> dict:
        """D/H (x1e5), Yp and N_eff at omega_b h^2, with rate nuisances p_<reaction>
        (in units of each table's log-normal sigma)."""
        ini = self.ini
        for r in KEY_REACTIONS:
            setattr(ini, f"p_{r}", 0.0)
        for r, v in (shifts or {}).items():
            setattr(ini, f"p_{r}", float(v))
        ini.Omegabh2 = float(omegabh2)
        ini.eta0b = ini.Omegabh2_to_eta0b * ini.Omegabh2
        ini.compute_bckg_flag = True
        ini.compute_nTOp_flag = True
        res = self.main.PRyMclass().PRyMresults()
        return {"N_eff": float(res[0]), "Yp": float(res[4]), "DH_1e5": float(res[5])}

    def theory_sigma(self, omegabh2: float, step: float = 1.0) -> tuple[float, dict]:
        """Linear propagation of the key-rate uncertainties into D/H (x1e5)."""
        base = self.run(omegabh2)["DH_1e5"]
        derivs = {}
        for r in KEY_REACTIONS:
            up = self.run(omegabh2, {r: step})["DH_1e5"]
            dn = self.run(omegabh2, {r: -step})["DH_1e5"]
            derivs[r] = (up - dn) / (2 * step)
        return float(np.sqrt(sum(d * d for d in derivs.values()))), {"DH_1e5": base, **derivs}
