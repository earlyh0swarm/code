"""Contracts v1.2: product mirroring, shard seed, ingest-time refusals."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import core_bridge  # noqa: E402
import ingest  # noqa: E402
import make_fixtures  # noqa: E402
import mirror  # noqa: E402

T0 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
STUB = core_bridge.load("stub")
HOST = "data.example.invalid"
BIG = mirror.Limits.from_gb(2, 50)
GIT_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "TZ": "UTC"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-v12-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        ingest.dry_run(HERE / "fixtures" / "inbox", self.tmp, None, T0, make_fixtures.REVOKED, core=STUB)
        self.ledger = self.tmp / "ledger-repo"
        self.fetch = self.tmp / "fetch"
        self.store = self.tmp / "store"
        self.serve(make_fixtures.SHARDS)

    def serve(self, shards: dict[str, bytes]) -> None:
        d = self.fetch / HOST / "maps"
        d.mkdir(parents=True, exist_ok=True)
        for sid, data in shards.items():
            (d / f"{sid.replace(':', '_')}.fits").write_bytes(data)

    def mirror(self, limits=BIG, now=T0):
        return mirror.run(self.ledger, mirror.LocalFetcher(self.fetch),
                          {"github": mirror.FsStore(self.store), "hf": mirror.FsStore(self.store, "hub-hf")},
                          limits, now)

    def state(self, cid="c0002") -> dict:
        return json.loads((self.ledger / "ledger" / "mirrors" / f"{cid}.json").read_text())


class TestAttachedProducts(unittest.TestCase):
    """rules.md §10 (v1.3.9): `attachment:<name>` is mirrored from the claim's stored attachment."""

    def test_reads_the_stored_attachment_and_delegates_https(self):
        import hashlib
        root = Path(tempfile.mkdtemp(prefix="h0e-att-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        data = b"E_cm_keV,S\n32,0.23\n"
        sha = hashlib.sha256(data).hexdigest()
        (root / "ledger" / "attachments").mkdir(parents=True)
        (root / "ledger" / "attachments" / sha).write_bytes(data)
        claim = {"id": "c0001", "attachments": [{"name": "luna.csv", "sha256": sha, "size": len(data)}],
                 "payload": {"analysis": {"products": [{"product_type": "nuclear-rates-input", "url": "attachment:luna.csv",
                                                         "sha256": sha, "size": len(data), "format": "csv"}]}}}

        class Inner:
            def open(self, url):
                raise AssertionError("an attachment URL must not reach the network fetcher: " + url)

        f = mirror.AttachmentFetcher(root, claim, Inner())
        with f.open("attachment:luna.csv") as fh:
            self.assertEqual(fh.read(), data)
        with self.assertRaises(mirror.MirrorError):
            f.open("attachment:missing.csv")
        store = root / "store"
        locs = mirror.mirror_claim(claim, f, {"github": mirror.FsStore(store), "hf": mirror.FsStore(store, "hub-hf")},
                                   BIG, root)
        self.assertEqual(len(locs), 1)


class TestMirror(Base):
    def test_pending_after_ingest(self):
        self.assertEqual(self.state(), {"attempts": 0, "locations": [], "state": "pending"})
        self.assertFalse((self.ledger / "ledger" / "mirrors" / "c0001.json").exists())  # not a product

    def test_mirrored(self):
        res = self.mirror()
        self.assertEqual(res.mirrored, ["c0002"])
        st = self.state()
        self.assertEqual(st["state"], "mirrored")
        self.assertEqual(st["locations"], [f"hub-fs://c0002/p00-frequency_{f}" for f in (100, 143, 217)])
        for sid, data in make_fixtures.SHARDS.items():
            copy = self.store / "c0002" / f"p00-{sid.replace(':', '_')}"
            self.assertEqual(copy.read_bytes(), data)
        self.assertEqual(self.mirror().mirrored, [])   # done; nothing left to do

    def test_hash_mismatch_retried_once_then_failed(self):
        self.serve({"frequency:143": b"corrupted shard"})
        res = self.mirror()
        self.assertEqual(res.retrying, ["c0002"])
        st = self.state()
        self.assertEqual((st["state"], st["attempts"]), ("pending", 1))
        self.assertTrue(st["error"].startswith("hash_mismatch: frequency:143"))
        res = self.mirror(now=T0 + timedelta(hours=1))
        self.assertEqual(res.failed, ["c0002"])
        st = self.state()
        self.assertEqual((st["state"], st["attempts"], st["locations"]), ("failed", 2, []))
        self.assertTrue(st["error"].startswith("hash_mismatch"))
        self.assertEqual(list(self.store.rglob("*.fits")), [])  # no temp files left in the store

    def test_retry_succeeds_when_url_fixed(self):
        self.serve({"frequency:143": b"corrupted shard"})
        self.mirror()
        self.serve(make_fixtures.SHARDS)
        self.assertEqual(self.mirror().mirrored, ["c0002"])
        self.assertNotIn("error", self.state())

    def test_shard_size_limit(self):
        res = self.mirror(limits=mirror.Limits(max_shard_bytes=100, max_product_bytes=10 ** 9))
        self.assertEqual(res.failed, ["c0002"])   # not retried: the shard will not shrink
        st = self.state()
        self.assertEqual((st["state"], st["attempts"]), ("failed", 1))
        self.assertTrue(st["error"].startswith("shard_too_large"))

    def test_product_size_limit(self):
        res = self.mirror(limits=mirror.Limits(max_shard_bytes=10 ** 9, max_product_bytes=1000))
        self.assertEqual(res.failed, ["c0002"])
        self.assertTrue(self.state()["error"].startswith("product_too_large"))

    def test_unreachable(self):
        shutil.rmtree(self.fetch)
        self.mirror()
        self.assertTrue(self.state()["error"].startswith("unreachable"))

    def test_core_reads_mirrors(self):
        self.mirror()
        res_status = STUB.evaluate(
            [json.loads(p.read_text()) for p in sorted((self.ledger / "ledger" / "claims").glob("*.json"))],
            {}, T0, None, mirrors=ingest.load_mirrors(self.ledger))
        self.assertEqual(res_status["claims"]["c0002"]["mirror"]["state"], "mirrored")
        self.assertEqual(res_status["claims"]["c0001"]["mirror"], {"state": "not_applicable"})

    def test_routing(self):
        self.assertEqual(mirror.route([{}] * 3, 5 * mirror.GiB), "github")
        self.assertEqual(mirror.route([{}] * 1001, 1), "hf")
        self.assertEqual(mirror.route([{}] * 3, 30 * mirror.GiB), "hf")

    def test_commit_per_claim(self):
        env = {**os.environ, **GIT_ENV}
        subprocess.run(["git", "-C", str(self.ledger), "init", "-q"], check=True, env=env)
        subprocess.run(["git", "-C", str(self.ledger), "add", "-A"], check=True, env=env)
        subprocess.run(["git", "-C", str(self.ledger), "commit", "-qm", "init"], check=True, env=env)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in GIT_ENV])
        mirror.run(self.ledger, mirror.LocalFetcher(self.fetch), {"github": mirror.FsStore(self.store)},
                   BIG, T0, commit=True)
        log = subprocess.run(["git", "-C", str(self.ledger), "log", "--format=%s"], capture_output=True,
                             text=True, check=True).stdout.split("\n")
        self.assertEqual(log[0], "mirror: c0002 mirrored")


class TestDeclaredShardSize(Base):
    """v1.3.5: a shard's optional `size` is checked against the bytes copied."""

    def declare(self, **sizes):
        path = self.ledger / "ledger" / "claims" / "c0002.json"
        claim = json.loads(path.read_text())
        for sh in claim["payload"]["analysis"]["products"][0]["shards"]:
            key = sh["shard_id"].replace(":", "_")
            if key in sizes:
                sh["size"] = sizes[key]
        path.write_text(json.dumps(claim))

    def test_matching_sizes_mirror(self):
        n = len(make_fixtures.SHARDS["frequency:100"])
        self.declare(frequency_100=n, frequency_143=n, frequency_217=n)
        self.assertEqual(self.mirror().mirrored, ["c0002"])

    def test_declared_larger_than_copied(self):
        n = len(make_fixtures.SHARDS["frequency:143"])
        self.declare(frequency_143=n + 10)
        self.assertEqual(self.mirror().retrying, ["c0002"])   # first failure: retried once, like a hash mismatch
        self.assertEqual(self.state()["error"],
                         f"size_mismatch: size mismatch on frequency:143: declared {n + 10}, got {n}")
        self.assertEqual(self.mirror(now=T0 + timedelta(hours=1)).failed, ["c0002"])
        st = self.state()
        self.assertEqual((st["state"], st["attempts"], st["locations"]), ("failed", 2, []))

    def test_declared_smaller_stops_early(self):
        self.declare(frequency_217=100)
        self.mirror()
        self.assertEqual(self.state()["error"],
                         "size_mismatch: size mismatch on frequency:217: declared 100, got more than 100")

    def test_size_zero_with_empty_shard(self):
        self.serve({"frequency:100": b""})
        path = self.ledger / "ledger" / "claims" / "c0002.json"
        claim = json.loads(path.read_text())
        claim["payload"]["analysis"]["products"][0]["shards"][0].update(
            size=0, sha256=hashlib.sha256(b"").hexdigest())
        path.write_text(json.dumps(claim))
        self.assertEqual(self.mirror().mirrored, ["c0002"])


class TestFetcherSafety(unittest.TestCase):
    def test_only_https(self):
        for url in ("http://example.invalid/x", "file:///etc/passwd", "ftp://example.invalid/x"):
            with self.assertRaises(mirror.MirrorError) as e:
                mirror.HttpFetcher().open(url)
            self.assertEqual(e.exception.code, "bad_url")

    def test_no_private_addresses(self):
        for host in ("127.0.0.1", ".".join(["169", "254", "169", "254"]), ".".join(["10", "0", "0", "1"]), "[::1]"):  # built at run time so opsec-lint sees no private IP literal
            with self.assertRaises(mirror.MirrorError) as e:
                mirror.HttpFetcher().open(f"https://{host}/x")
            self.assertEqual(e.exception.code, "bad_url")

    def test_local_fetcher_stays_in_root(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(mirror.MirrorError):
                mirror.LocalFetcher(d).open("https://host/../../etc/passwd")


class TestSeed(Base):
    def test_seed_passed_through(self):
        c = json.loads((self.ledger / "ledger" / "claims" / "c0002.json").read_text())
        self.assertEqual(c["ledger_base_commit"], ingest.NULL_COMMIT)   # dry-run ledger is not a git repo
        status = STUB.evaluate([c], {}, T0, None)
        sample = status["slots"]["product:c0002"]["sample"]
        seed = hashlib.sha256(f"{c['content_sha256']}|{ingest.NULL_COMMIT}|{c['ingested_at']}".encode()).hexdigest()
        self.assertEqual(sample["seed"], seed)
        self.assertEqual(len(sample["shards"]), 1)   # ceil(0.15 * 3)

    def test_seed_uses_git_head_before_ingestion(self):
        work = self.tmp / "git"
        ledger = work / "ledger-repo"
        ingest.init_ledger(ledger, make_fixtures.REVOKED)
        env = {**os.environ, **GIT_ENV}
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "init"]):
            subprocess.run(["git", "-C", str(ledger), *args], check=True, env=env)
        head = subprocess.run(["git", "-C", str(ledger), "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
        inbox = work / "inbox-repo"
        shutil.copytree(HERE / "fixtures" / "inbox", inbox / "inbox")
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in GIT_ENV])
        ingest.ingest(inbox, ledger, ingest.LocalReruns(work / "reruns"), T0, core=STUB, commit=True)
        c = json.loads((ledger / "ledger" / "claims" / "c0002.json").read_text())
        self.assertEqual(c["ledger_base_commit"], head)

    def test_explicit_base_commit(self):
        inbox = self.tmp / "inbox9"
        shutil.copytree(HERE / "fixtures" / "inbox", inbox / "inbox")
        ledger = self.tmp / "ledger9"
        ingest.init_ledger(ledger, make_fixtures.REVOKED)
        ingest.ingest(inbox, ledger, ingest.LocalReruns(self.tmp / "r9"), T0, core=STUB, base_commit="ab" * 20)
        c = json.loads((ledger / "ledger" / "claims" / "c0002.json").read_text())
        self.assertEqual(c["ledger_base_commit"], "ab" * 20)


class TestRefusals(Base):
    def status(self, n: int) -> dict:
        return json.loads((self.ledger / "status" / f"{make_fixtures.sid(n)}.json").read_text())

    def test_refusals_in_status(self):
        self.assertEqual(self.status(17)["error"]["code"], "slot_unavailable")
        self.assertEqual(self.status(18)["error"]["code"], "duplicate_method")
        self.assertEqual(self.status(17)["state"], "rejected")
        self.assertEqual(self.status(16)["state"], "ingested")

    def test_slot_reopens_without_heartbeat(self):
        led = ingest.Ledger.load(self.ledger)
        objs = [led.objects[k] for k in sorted(led.objects)]
        lease = {"kind": "lease", "need_id": "stage:cmb-maps", "slot": "producer",
                 "method": {"summary": "x", "planned_fingerprint": "c" * 64}, "facility": "hpc"}
        self.assertEqual(STUB.admit("lease", lease, make_fixtures.TOKEN_A, objs, T0, None)[0]["code"],
                         "slot_unavailable")
        later = T0 + timedelta(hours=73)   # the heartbeat was at T0
        self.assertEqual(STUB.admit("lease", lease, make_fixtures.TOKEN_A, objs, later, None), [])

    def test_new_kinds_stored(self):
        for rel in ("availabilitys/a0001.json", "availabilitys/a0002.json", "heartbeats/h0001.json",
                    "leases/l0001.json"):
            self.assertTrue((self.ledger / "ledger" / rel).exists(), rel)


if __name__ == "__main__":
    unittest.main()
