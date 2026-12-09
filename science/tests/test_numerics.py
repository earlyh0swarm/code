"""Offline numerical tests: S-factor rate, dpg anchor, BAO fitter, band-power and alpha
comparisons, GLS recipe, cross-class correlation, BBN posterior helpers."""
import json
import math
import os
import tempfile
import unittest

import numpy as np
import yaml

from _paths import SCIENCE


class TestSfactorRate(unittest.TestCase):
    def test_gamow_peak_against_analytic(self):
        import sfactor_rate as sr
        t9 = np.array([0.05, 0.1, 0.3, 0.5, 1.0])
        num = sr.rate_from_sfactor(lambda e: 0 * e + 2e-7, t9)
        approx = sr.gamow_approx_rate(2e-7, t9)
        # standard first-order correction to the saddle point: 1 + 5/(12 tau)
        b = 0.989534 * math.sqrt(sr.MU_DP)
        kt = t9 / 11.605
        tau = 3 * (b * kt / 2) ** (2 / 3) / kt
        np.testing.assert_allclose(num, approx * (1 + 5 / (12 * tau)), rtol=0.02)

    def test_fit_recovers_polynomial(self):
        import sfactor_rate as sr
        true = [0.2163e-6, 5.6e-6, 5.0e-6]
        e = np.linspace(0.03, 0.27, 13)
        rows = [{"dataset": "a", "E": x, "S": float(np.polyval(true[::-1], x)), "stat": 0.03 * float(np.polyval(true[::-1], x)),
                 "sys_frac": 0.027} for x in e]
        coef, pcov, chi2, dof = sr.fit_polynomial(rows, 2)
        np.testing.assert_allclose(coef, true, rtol=1e-8)
        self.assertLess(chi2, 1e-10)
        self.assertEqual(dof, 10)

    def test_csv_reader_and_table_writer(self):
        import sfactor_rate as sr
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.csv")
            with open(p, "w") as fh:
                fh.write("# comment\ndataset,E_cm_keV,S_eV_b,stat_eV_b,sys_frac\nX,50,0.3,0.01,0.02\n")
            rows = sr.read_sfactor_csv(p)
            self.assertAlmostEqual(rows[0]["E"], 0.05)
            self.assertAlmostEqual(rows[0]["S"], 0.3e-6)
            q = os.path.join(d, "t.txt")
            sr.write_prymordial_table(q, [0.1, 0.2], [1.0, 2.0], [0.03, 0.04], "test")
            t = np.loadtxt(q)
            np.testing.assert_allclose(t[:, 2], [1.03, 1.04])
            empty = os.path.join(d, "e.csv")
            with open(empty, "w") as fh:
                fh.write("dataset,E_cm_keV,S_eV_b,stat_eV_b,sys_frac\n")
            with self.assertRaises(ValueError):
                sr.read_sfactor_csv(empty)


class TestDpgAnchor(unittest.TestCase):
    def test_noiseless_refit_passes(self):
        import anchor_dpg as A
        import sfactor_rate as sr
        true = [0.2163e-6, 5.6e-6, 5.0e-6]
        e = np.linspace(0.03, 0.27, 13)
        rows = [{"dataset": "a", "E": x, "S": float(np.polyval(true[::-1], x)),
                 "stat": 0.03 * float(np.polyval(true[::-1], x)), "sys_frac": 0.027} for x in e]
        t9 = np.logspace(-3, 1, 200)
        ref = np.column_stack([t9, sr.rate_from_sfactor(sr.poly_sfactor(true), t9), np.full_like(t9, 1.03)])
        r = A.evaluate(rows, ref, n_mc=100)
        self.assertTrue(r["pass"])
        self.assertLess(r["anchor_result"]["max_frac_dev_over_quoted_err"], 0.05)

    def test_biased_reference_fails(self):
        import anchor_dpg as A
        import sfactor_rate as sr
        true = [0.2163e-6, 5.6e-6, 5.0e-6]
        e = np.linspace(0.03, 0.27, 13)
        rows = [{"dataset": "a", "E": x, "S": float(np.polyval(true[::-1], x)),
                 "stat": 0.01 * float(np.polyval(true[::-1], x)), "sys_frac": 0.0} for x in e]
        t9 = np.logspace(-3, 1, 200)
        ref = np.column_stack([t9, 1.08 * sr.rate_from_sfactor(sr.poly_sfactor(true), t9), np.full_like(t9, 1.03)])
        self.assertFalse(A.evaluate(rows, ref, n_mc=50)["pass"])


class TestBaoFit(unittest.TestCase):
    def test_template_peak_and_recovery(self):
        import bao_fit as bf
        s = np.arange(50, 151, 4.0)
        t = bf.Template(s)
        x0, x2 = t.xi(1.02, 0.97, 1.8, 0.45)
        mid = (s > 80) & (s < 120)
        self.assertTrue(90 <= s[mid][np.argmax(x0[mid])] <= 106)
        n = len(s)
        C = np.diag(np.concatenate([np.full(n, (0.01 * abs(x0).max()) ** 2)] * 2))
        r = bf.Fitter(s, x0, x2, C).fit()
        self.assertAlmostEqual(r["alpha_iso"], 1.02, places=4)
        self.assertAlmostEqual(r["alpha_ap"], 0.97, places=3)
        self.assertGreater(r["sigma_alpha_ap"], r["sigma_alpha_iso"])

    def test_compare_alpha(self):
        import compare_alpha as ca
        own = {"alpha_iso": 1.010, "alpha_ap": 0.99}
        pub = {"alpha_iso": 1.000, "alpha_ap": 1.00, "sigma_alpha_iso": 0.02, "sigma_alpha_ap": 0.05}
        r = ca.compare(own, pub)
        self.assertAlmostEqual(r["dalpha_iso_over_sigma"], 0.5)
        self.assertAlmostEqual(r["dalpha_ap_over_sigma"], 0.2)


class TestBandpowers(unittest.TestCase):
    def _tables(self, f):
        ells = np.arange(50, 2500, 30.0)
        pub = {("TT", "143x143", e): (1000.0 / e, 0.01 * 1000.0 / e) for e in ells}
        own = {k: (v[0] + f(k[2]) * v[1], None) for k, v in pub.items()}
        return own, pub

    def test_identical(self):
        import compare_bandpowers as cb
        own, pub = self._tables(lambda e: 0.0)
        r, d = cb.bandpower_stats(own, pub)
        self.assertAlmostEqual(r["rms_dev_over_sigma"], 0.0)
        self.assertEqual(d["n_missing"], 0)

    def test_offset_and_tilt(self):
        import compare_bandpowers as cb
        rng = np.random.default_rng(1)
        noise = {e: 0.02 * rng.standard_normal() for e in np.arange(50, 2500, 30.0)}
        own, pub = self._tables(lambda e: 0.1 + noise[e])
        r, _ = cb.bandpower_stats(own, pub)
        self.assertGreater(abs(r["slope_a"]) / r["slope_a_err"], 2)
        own, pub = self._tables(lambda e: 0.1 * (e - 1000) / 1000 + noise[e])
        r, _ = cb.bandpower_stats(own, pub)
        self.assertGreater(abs(r["slope_b"]) / r["slope_b_err"], 2)
        self.assertLess(abs(r["slope_a"]) / r["slope_a_err"], 2)

    def test_verdict(self):
        import compare_bandpowers as cb
        good = {"rms_dev_over_sigma": 0.05, "slope_a": 0.01, "slope_a_err": 0.02, "slope_b": 0.0,
                "slope_b_err": 0.03, "dH0_over_sigma": 0.02, "dtheta_over_sigma": 0.01}
        self.assertTrue(cb.verdict(good))
        self.assertFalse(cb.verdict({**good, "dH0_over_sigma": 0.2}))


class TestRecipe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(f"{SCIENCE}/recipes/headline-v1.yaml") as fh:
            cls.r = yaml.safe_load(fh)

    def test_recipe_is_draft_and_well_formed(self):
        import gls_reference as g
        r = self.r
        self.assertEqual(r["status"], "DRAFT")
        self.assertIsNone(r["signoff"])
        self.assertEqual(r["name"], "headline-v1")
        with open(f"{SCIENCE}/../contracts/vocab.yaml") as fh:
            vocab = yaml.safe_load(fh)
        classes = r["classes"]                         # core's format: ordered list + matrix
        self.assertTrue(set(classes) <= set(vocab["classes"]) - {"combined"})
        self.assertEqual(len(set(classes)), len(classes))
        M = np.array(r["correlation"], dtype=float)
        self.assertEqual(M.shape, (len(classes), len(classes)))
        R = np.array([[g.rho(r, a, b) for b in classes] for a in classes])
        np.testing.assert_allclose(R, M)
        np.testing.assert_allclose(R, R.T)
        np.testing.assert_allclose(np.diag(R), 1)
        self.assertGreater(np.linalg.eigvalsh(R).min(), 0)

    def test_gls(self):
        import gls_reference as g
        rec = dict(self.r)
        res = g.combine(rec, {"planck": [67.0, 0.5], "bao-early-rd": [69.0, 0.5]})
        self.assertAlmostEqual(res["value"], 68.0)
        self.assertAlmostEqual(res["sigma"], 0.5 / math.sqrt(2))
        self.assertAlmostEqual(res["chi2"], 8.0)
        self.assertAlmostEqual(res["pte"], 0.004677734981047266, places=10)
        self.assertIsNone(g.combine(rec, {"planck": [67.0, 0.5]}))
        # correlated pair: GLS with the recipe's rho(cmb-lensing, planck)
        r_cp = g.rho(rec, "cmb-lensing", "planck")
        self.assertGreater(r_cp, 0)
        res = g.combine(rec, {"planck": [67.0, 0.5], "cmb-lensing": [68.0, 0.5]})
        self.assertAlmostEqual(res["value"], 67.5)
        self.assertAlmostEqual(res["sigma"], 0.5 * math.sqrt((1 + r_cp) / 2))
        # the older nested form still reads the same numbers
        nested = {"correlation": {"cmb-lensing": {"planck": r_cp}}}
        self.assertAlmostEqual(g.rho(nested, "planck", "cmb-lensing"), r_cp)

    def test_chi2_sf(self):
        import gls_reference as g
        for x, k, want in [(0.5, 1, 0.4795001221869535), (3.2, 2, 0.20189651799465538),
                           (10.0, 3, 0.018566135463043), (40.0, 5, 1.4933679000503e-07)]:
            self.assertAlmostEqual(g.chi2_sf(x, k) / want, 1.0, places=9)


class TestCrossClass(unittest.TestCase):
    def test_draft_matrix_matches_recipe(self):
        import cross_class_corr as cc
        import gls_reference as g
        res = cc.build(draws=200000)
        R = np.array(res["matrix"])
        with open(f"{SCIENCE}/recipes/headline-v1.yaml") as fh:
            rec = yaml.safe_load(fh)
        block = cc.recipe_block(res, rec["classes"])
        np.testing.assert_allclose(np.array(block["correlation"]), np.array(rec["correlation"]), atol=0.006)
        # v1.3.6: ground-cmb is in the recipe with the draft planck correlation; a class
        # missing from `classes` gets zero correlation from gls_reference
        self.assertAlmostEqual(g.rho(rec, "ground-cmb", "planck"), 0.29)
        self.assertEqual(g.rho({"classes": ["planck"], "correlation": [[1.0]]}, "ground-cmb", "planck"), 0.0)
        self.assertAlmostEqual(res["components"]["dlnH0_dlnob_bao_early_rd"], 0.13 / 0.54, delta=0.01)


class TestBbnHelpers(unittest.TestCase):
    def test_posterior_and_smoothing(self):
        import bbn_omegab as b
        grid = np.linspace(0.0205, 0.0240, 15)
        dh = 2.5 * (grid / 0.022) ** -1.6
        model, noise = b.smooth_model(grid, dh * (1 + 5e-4 * np.sin(np.arange(15) * 2.3)))
        self.assertLess(noise, 6e-4)
        post = b.posterior_from_grid(grid, model, 2.5, 0.03, 0.028)
        self.assertAlmostEqual(post["map"], 0.022, delta=2e-5)
        # sigma ~ omega * sqrt(0.03^2+0.028^2)/2.5/1.6
        self.assertAlmostEqual(post["sd"], 0.022 * math.hypot(0.03, 0.028) / 2.5 / 1.6, delta=1.5e-5)


if __name__ == "__main__":
    unittest.main()
