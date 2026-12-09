"""Byte-range data inputs (WS7 proposal 11) and the bundle environment WS7's
bundles expect (H0E_SCRATCH, H0E_BESTFIT, H0E_NPROC). Offline: HTTP tests use
a loopback server only.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import rerun  # noqa: E402
import subunit  # noqa: E402

BLOB = bytes(range(256)) * 400  # 102400 bytes


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class _Handler(http.server.BaseHTTPRequestHandler):
    mode = "honour"  # honour | ignore | short

    def log_message(self, *a):  # keep test output quiet
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        if rng and self.mode != "ignore":
            start, end = (int(x) for x in rng.split("=", 1)[1].split("-"))
            body = BLOB[start:end + 1]
            if self.mode == "short":
                body = body[:-10]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(BLOB)}")
        else:
            body = BLOB
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestParseRange(unittest.TestCase):
    def manifest(self, rng):
        e = {"url": "https://example.org/f", "sha256": "0" * 64, "dest": "f"}
        if rng != "absent":
            e["range"] = rng
        return json.dumps([e]).encode()

    def test_valid_and_absent(self):
        self.assertEqual(rerun.parse_manifest(self.manifest([0, 10]), False)[0]["range"], [0, 10])
        self.assertNotIn("range", rerun.parse_manifest(self.manifest(None), False)[0])
        self.assertNotIn("range", rerun.parse_manifest(self.manifest("absent"), False)[0])

    def test_invalid(self):
        for bad in ([10, 10], [5, 1], [-1, 4], [0], "0-9", [0.0, 9], [True, 9]):
            with self.subTest(bad=bad), self.assertRaises(rerun.BundleError):
                rerun.parse_manifest(self.manifest(bad), False)

    def test_same_url_twice_with_different_ranges(self):
        m = json.dumps([
            {"url": "https://example.org/f", "range": [0, 10], "sha256": "1" * 64, "dest": "a"},
            {"url": "https://example.org/f", "range": [10, 20], "sha256": "2" * 64, "dest": "b"},
        ]).encode()
        self.assertEqual(len(rerun.parse_manifest(m, False)), 2)

    def test_subunit_raw_range_checked(self):
        for bad in ([3, 1], "x", [0, 1, 2]):
            with self.subTest(bad=bad), self.assertRaises(subunit.DeclarationError):
                d = {"product_type": "cmb-maps", "kind": "detector-day", "id": "x",
                     "raw": [{"dataset_id": "planck-pr2-tod-hfi", "url": "https://a/b",
                              "sha256": "0" * 64, "range": bad}],
                     "tile": {"url": "https://a/t", "sha256": "1" * 64, "of_product": "2" * 64},
                     "output": "tile.npy"}
                subunit.parse_declaration(json.dumps(d).encode(),
                                          {"products": [{"product_type": "cmb-maps",
                                                         "sha256": "2" * 64}]}, False)


class TestDownloadRange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/blob"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.old_retries = rerun.DOWNLOAD_RETRIES
        rerun.DOWNLOAD_RETRIES = 1
        self.addCleanup(setattr, rerun, "DOWNLOAD_RETRIES", self.old_retries)

    def test_206_range(self):
        _Handler.mode = "honour"
        rerun._download(self.url, self.tmp / "x", 10 ** 9, [1000, 5000])
        self.assertEqual((self.tmp / "x").read_bytes(), BLOB[1000:5000])

    def test_server_ignoring_range_is_refused(self):
        _Handler.mode = "ignore"
        with self.assertRaises(rerun.BundleError):
            rerun._download(self.url, self.tmp / "x", 10 ** 9, [1000, 5000])
        self.assertFalse((self.tmp / "x").exists())

    def test_short_range_is_error(self):
        _Handler.mode = "short"
        with self.assertRaises(OSError):
            rerun._download(self.url, self.tmp / "x", 10 ** 9, [1000, 5000])

    def test_range_over_budget(self):
        _Handler.mode = "honour"
        with self.assertRaises(rerun.BundleError):
            rerun._download(self.url, self.tmp / "x", 100, [0, 5000])

    def test_whole_file_still_works(self):
        _Handler.mode = "honour"
        rerun._download(self.url, self.tmp / "x", 10 ** 9)
        self.assertEqual((self.tmp / "x").read_bytes(), BLOB)


class TestFetchRange(unittest.TestCase):
    """fetch() on file:// URLs: two slices of one file, then a tampered slice."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.src = self.tmp / "big.fits"
        self.src.write_bytes(BLOB)

    def job(self, entries):
        work = self.tmp / "work"
        work.mkdir(exist_ok=True)
        rerun.write_job(work, {"object_id": "c0001", "manifest": entries, "log": []})
        return work

    def test_two_slices_of_one_file(self):
        url = self.src.as_uri()
        work = self.job([
            {"url": url, "range": [0, 2880], "sha256": sha(BLOB[:2880]), "dest": "pr2/hdr.bin"},
            {"url": url, "range": [2880, 90000], "sha256": sha(BLOB[2880:90000]), "dest": "pr2/rows.bin"},
        ])
        data = self.tmp / "data"
        job = rerun.fetch(work, self.tmp / "cache", data)
        self.assertTrue(job["data_hashes"]["pass"], job["log"])
        self.assertEqual((data / "pr2/rows.bin").read_bytes(), BLOB[2880:90000])

    def test_wrong_slice_is_data_hash_mismatch(self):
        work = self.job([{"url": self.src.as_uri(), "range": [1, 2881],
                          "sha256": sha(BLOB[:2880]), "dest": "hdr.bin"}])
        job = rerun.fetch(work, self.tmp / "cache", self.tmp / "data")
        self.assertEqual(job["failure"], "data_hash_mismatch")


@unittest.skipUnless(rerun.local_sandbox_available(), "no local sandbox engine")
class TestBundleEnv(unittest.TestCase):
    def test_ws7_env_vars(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        work = tmp / "work"
        (work / "bundle").mkdir(parents=True)
        (work / "bundle" / "object.json").write_text("{}")
        (work / "bundle" / "run.sh").write_text(
            'set -eu\nmkdir -p "$H0E_SCRATCH"\ntouch "$H0E_SCRATCH/ok"\n'
            'printf \'{"scratch":"%s","bestfit":"%s","nproc":"%s"}\' '
            '"$H0E_SCRATCH" "$H0E_BESTFIT" "$H0E_NPROC" > "$H0E_WORK/env.json"\n')
        rerun.write_job(work, {"object_id": "c0001", "run": "run.sh", "timeout_s": 60,
                               "offset_seed": 1, "log": []})
        (tmp / "data").mkdir()
        st = rerun.run(work, tmp / "data", engine="local")
        self.assertEqual(st["exit_code"], 0, st["log"])
        env = json.loads((work / "out" / "env.json").read_text())
        self.assertTrue(Path(env["bestfit"]).samefile(work / "bundle" / "object.json"))
        self.assertTrue((Path(env["scratch"]) / "ok").is_file())
        self.assertEqual(env["nproc"], "1")


if __name__ == "__main__":
    unittest.main()


WS7_MANIFEST = (HERE.parents[2] / "science" / "starter_tasks" / "pr2-detday-map"
                / "data_manifest.json")


@unittest.skipUnless(WS7_MANIFEST.is_file(), "WS7 pr2-detday-map bundle not in this checkout")
class TestWS7PR2Manifest(unittest.TestCase):
    """WS7's PR2 detector-day bundle as a real-world fixture."""

    def test_manifest_parses_with_ranges(self):
        entries = rerun.parse_manifest(WS7_MANIFEST.read_bytes(), False)
        ranged = [e for e in entries if "range" in e]
        self.assertGreaterEqual(len(ranged), 1)
        # Same OD file sliced more than once: dests and shas stay distinct.
        self.assertEqual(len({e["dest"] for e in entries}), len(entries))

    @unittest.skipUnless(os.environ.get("H0E_NETWORK_TESTS") == "1",
                         "live IRSA fetch; set H0E_NETWORK_TESTS=1")
    def test_live_irsa_slice_matches_sha256(self):
        entries = rerun.parse_manifest(WS7_MANIFEST.read_bytes(), False)
        e = min((e for e in entries if "range" in e), key=lambda e: e["range"][1] - e["range"][0])
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        rerun._download(e["url"], tmp / "slice", 10 ** 9, e["range"])
        self.assertEqual(hashlib.sha256((tmp / "slice").read_bytes()).hexdigest(), e["sha256"])
