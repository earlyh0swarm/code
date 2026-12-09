"""cobaya_task.py helpers that do not need cobaya: verify-data, stage, render, load_bestfit."""
import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile

import yaml

import cobaya_task as ct


def _read(path):
    with open(path) as fh:
        return fh.read().strip()


def dump(obj, path):
    with open(path, "w") as fh:
        json.dump(obj, fh)


class TestCobayaTask(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        os.makedirs(f"{self.d}/data/sub")
        with open(f"{self.d}/data/sub/a.txt", "w") as fh:
            fh.write("hello")

    def tearDown(self):
        self.tmp.cleanup()

    def _args(self, **kw):
        return type("A", (), kw)()

    def test_verify_data(self):
        good = hashlib.sha256(b"hello").hexdigest()
        m = f"{self.d}/m.json"
        dump([{"url": "u", "sha256": good, "dest": "sub/a.txt"}], m)
        self.assertEqual(ct.cmd_verify_data(self._args(manifest=m, data=f"{self.d}/data")), 0)
        dump([{"url": "u", "sha256": "0" * 64, "dest": "sub/a.txt"}], m)
        self.assertEqual(ct.cmd_verify_data(self._args(manifest=m, data=f"{self.d}/data")), 3)

    def test_stage(self):
        data = f"{self.d}/data"
        with zipfile.ZipFile(f"{data}/z.zip", "w") as z:
            z.writestr("prob_table.txt", "1 2 3")
        with tarfile.open(f"{data}/t.tar.gz", "w:gz") as t:
            for name in ("top-1.0/baseline/plc_3.0/hi_l/plik/x.clik/f.dat", "top-1.0/other/y.dat"):
                info = tarfile.TarInfo(name)
                info.size = 3
                t.addfile(info, io.BytesIO(b"abc"))
        task = {"stage": [
            {"kind": "link", "src": "sub", "dest": "data/linked"},
            {"kind": "unzip", "src": "z.zip", "dest": "data/lowE", "version_dat": {"dir": "data/lowE", "value": "v1"}},
            {"kind": "untar", "src": "t.tar.gz", "dest": "data/planck_2018", "anchor": "baseline/",
             "members": ["hi_l/plik/x.clik"]},
            {"kind": "untar", "src": "t.tar.gz", "dest": "data/supp", "strip": 1},
        ]}
        tj = f"{self.d}/task.json"
        dump(task, tj)
        pk = f"{self.d}/pk"
        self.assertEqual(ct.cmd_stage(self._args(task=tj, data=data, packages=pk)), 0)
        self.assertTrue(os.path.islink(f"{pk}/data/linked"))
        self.assertEqual(_read(f"{pk}/data/lowE/version.dat"), "v1")
        self.assertTrue(os.path.isfile(f"{pk}/data/planck_2018/baseline/plc_3.0/hi_l/plik/x.clik/f.dat"))
        self.assertFalse(os.path.exists(f"{pk}/data/planck_2018/other"))
        self.assertTrue(os.path.isfile(f"{pk}/data/supp/other/y.dat"))

    def test_stage_rejects_traversal(self):
        data = f"{self.d}/data"
        with zipfile.ZipFile(f"{data}/bad.zip", "w") as z:
            z.writestr("../../evil.txt", "x")
        tj = f"{self.d}/task.json"
        dump({"stage": [{"kind": "unzip", "src": "bad.zip", "dest": "data/x"}]}, tj)
        with self.assertRaises(SystemExit):
            ct.cmd_stage(self._args(task=tj, data=data, packages=f"{self.d}/pk"))

    def test_render(self):
        cfg = f"{self.d}/config.yaml"
        with open(cfg, "w") as fh:
            fh.write("likelihood:\n  x: {path: '${H0E_DATA}/q', py: '${H0E_BUNDLE}'}\n"
                     "sampler: {mcmc: {seed: 1}}\nh0e_minimize: {method: bobyqa}\nparams: {}\n")
        os.environ["H0E_DATA"] = "/data"
        out = f"{self.d}/info.yaml"
        ct.cmd_render(self._args(config=cfg, out=out, output="/work/chains/t", sampler="minimize"))
        info = yaml.safe_load(_read(out))
        self.assertEqual(info["likelihood"]["x"]["path"], "/data/q")
        self.assertEqual(info["likelihood"]["x"]["py"], self.d)
        self.assertEqual(info["sampler"], {"minimize": {"method": "bobyqa"}})
        self.assertNotIn("h0e_minimize", info)
        ct.cmd_render(self._args(config=cfg, out=out, output=None, sampler="none"))
        info = yaml.safe_load(_read(out))
        self.assertNotIn("sampler", info)
        self.assertNotIn("output", info)

    def test_load_bestfit_shapes(self):
        p = f"{self.d}/b.json"
        for doc in ({"H0": 67.0}, {"bestfit": {"params": {"H0": 67.0}}},
                    {"payload": {"analysis": {"bestfit": {"params": {"H0": 67.0}, "chi2_total": 1}}}}):
            dump(doc, p)
            self.assertEqual(ct.load_bestfit(p), {"H0": 67.0})


if __name__ == "__main__":
    unittest.main()
