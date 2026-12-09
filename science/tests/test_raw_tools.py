"""Offline tests for the raw-root starter tools (no network)."""
import os
import sys
import tempfile
import unittest

import numpy as np

from _paths import TASKS

for d in ("pr2-detday-map", "exfor-dpg-rate", "ztf-sn-photometry"):
    p = os.path.join(TASKS, d)
    if p not in sys.path:
        sys.path.insert(0, p)


class TestHealpix(unittest.TestCase):
    def test_ang2pix_nest_reference_values(self):
        import mapmaker as mm
        th = np.array([0.1, 0.7, 1.2, 1.9, 2.5, 3.0])
        ph = np.array([0.2, 1.4, 2.9, 4.1, 5.5, 6.2])
        # healpy 1.18.1 ang2pix(1024, th, ph, nest=True)
        self.assertEqual(mm.ang2pix_nest(1024, th, ph).tolist(), [1043204, 476166, 7249738, 11376488, 11780312, 11551938])

    def test_mapmaker_synthetic(self):
        import mapmaker as mm
        n = 4000
        sci = np.zeros(n, dtype=mm.SCI_DT)
        obt = np.zeros(n, dtype=mm.OBT_DT)
        ptg = np.zeros(n, dtype=mm.PTG_DT)
        ptg["THETA"] = 1.0
        ptg["PHI"] = np.linspace(0, 0.01, n)
        sci["SIGNAL"] = 1e-4 + np.where(np.arange(n) < n // 2, 2e-3, -1e-3)    # two rings, different offsets
        sci["FLAG"][::10] = 1                                                    # TotalFlag every 10th
        glob = np.zeros(2, dtype=mm.GLOB_DT)
        glob["BEGIDX"] = [1000, 1000 + n // 2]
        cfg = {"first_sample_index": 1000, "nside": 64, "baselines": "ring_mean"}
        m, hits, st = mm.make_map(cfg, sci, obt, ptg, glob)
        self.assertEqual(st["kept"], n - n // 10)
        self.assertEqual(st["rings"], [240, 241])
        seen = m[hits > 0]
        np.testing.assert_allclose(seen, 0.0, atol=1e-12)                        # offsets removed exactly


class TestExfor(unittest.TestCase):
    X4 = """SUBENT        X0001002   20200101
BIB                  1          1
REACTION   (1-H-2(P,G)2-HE-3,,SIG)
ENDBIB               1
COMMON               1          3
ERR-1
PER-CENT
        5.
ENDCOMMON            3
DATA                 3          2
EN         DATA       DATA-ERR
KEV        MICRO-B    MICRO-B
      90.0       0.4        0.04
     150.0       0.8        0.08
ENDDATA              4
ENDSUBENT            9
"""

    def test_parse_and_convert(self):
        import exfor
        with tempfile.NamedTemporaryFile("w", suffix=".x4", delete=False) as fh:
            fh.write(self.X4)
        try:
            sub = exfor.read_subentries(fh.name)["X0001002"]
        finally:
            os.unlink(fh.name)
        self.assertEqual(sub["common"]["ERR-1"], ("PER-CENT", 5.0))
        self.assertEqual(sub["data"]["DATA"][1], [0.4, 0.8])
        rows = exfor.to_sfactor_rows({"dataset": "x", "kind": "sigma", "energy": "EN", "energy_frame": "lab_p_on_d",
                                      "value": "DATA", "stat": "DATA-ERR", "sys_from_common": ["ERR-1"]}, sub)
        e = 0.090 * exfor.M_D / (exfor.M_P + exfor.M_D)
        self.assertAlmostEqual(rows[0]["E"], e)
        self.assertAlmostEqual(rows[0]["S"], 0.4e-6 * e * np.exp(exfor.two_pi_eta(e)))
        self.assertAlmostEqual(rows[0]["sys_frac"], 0.05)
        self.assertAlmostEqual(rows[0]["stat"] / rows[0]["S"], 0.1)


class TestZtfPhot(unittest.TestCase):
    def test_psf_fit_recovers_flux(self):
        import ztf_phot as z
        yy, xx = np.mgrid[0:25, 0:25]
        psf = np.exp(-((xx - 12) ** 2 + (yy - 12) ** 2) / (2 * 2.0 ** 2))
        img = np.random.default_rng(1).normal(0, 1.0, (65, 65))
        y0, x0 = 32.3, 31.6
        Y, X = np.mgrid[0:65, 0:65]
        star = np.exp(-((X - x0) ** 2 + (Y - y0) ** 2) / (2 * 2.0 ** 2))
        img += 500 * star / star.sum()
        f, ef = z.fit_flux(img, psf, x0, y0)
        self.assertAlmostEqual(f, 500, delta=4 * ef)
        self.assertGreater(ef, 0)


if __name__ == "__main__":
    unittest.main()


class TestRedshiftMetrics(unittest.TestCase):
    def test_match_and_catastrophic(self):
        p = os.path.join(TASKS, "desi-redshift-tile")
        if p not in sys.path:
            sys.path.insert(0, p)
        import rr_tile as r
        mine = {"targets": [{"id": 1, "z": 0.5}, {"id": 2, "z": None}, {"id": 3, "z": 0.8}, {"id": 4, "z": None}, {"id": 5, "z": 1.0}]}
        ref = {1: (0.5001, 0), 2: (0.7, 4), 3: (0.9, 0), 4: (0.6, 0), 5: (1.002, 0)}
        m = r.metrics(mine, ref, 0.0033, 0.01)
        # 1 match; 2 both flagged -> agree; 3 catastrophic; 4 one-sided -> catastrophic; 5 match (dz/(1+z)=0.001)
        self.assertAlmostEqual(m["match_fraction"], 3 / 5)
        self.assertAlmostEqual(m["catastrophic_fraction"], 2 / 5)


class TestLunaTranscription(unittest.TestCase):
    def _write(self, d, name, rows):
        p = os.path.join(d, name)
        with open(p, "w") as fh:
            fh.write("# test\ndataset,E_cm_keV,S_eV_b,stat_eV_b,sys_frac\n")
            for r in rows:
                fh.write(",".join(str(x) for x in r) + "\n")
        return p

    def test_validate_and_compare(self):
        p = os.path.join(TASKS, "luna2020-dpg-transcription")
        if p not in sys.path:
            sys.path.insert(0, p)
        import transcription as t
        cfg = {"expected_rows": 2, "e_cm_kev_range": [32.0, 263.5], "dataset_label": "Mossa2020"}
        with tempfile.TemporaryDirectory() as d:
            a = self._write(d, "a.csv", [("Mossa2020", 40.0, 0.40, 0.01, 0.027), ("Mossa2020", 200.0, 1.50, 0.03, 0.027)])
            b = self._write(d, "b.csv", [("Mossa2020", 40.0, 0.40, 0.01, 0.027), ("Mossa2020", 200.0, 1.502, 0.03, 0.027)])
            bad = self._write(d, "bad.csv", [("Mossa2020", 300.0, 0.4, 0.01, 0.027)])
            self.assertTrue(t.validate(cfg, a)["valid"])
            self.assertFalse(t.validate(cfg, bad)["valid"])
            m = t.compare(t.read(a), t.read(b))
            self.assertAlmostEqual(m["max_abs_diff_over_quoted_err"], 0.002 / np.hypot(0.03, 0.027 * 1.5))
            self.assertTrue(m["pass"])
            # the shipped template is header-only (the transcription is the task)
            self.assertEqual(t.read(os.path.join(p, "luna2020_sfactor.csv")), [])
