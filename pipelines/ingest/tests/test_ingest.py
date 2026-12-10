"""Offline tests for the ingest pipeline. Run:

    H0E_CORE=stub python3.11 -m unittest discover -s pipelines/ingest/tests

Set H0E_UPDATE_GOLDEN=1 to rewrite tests/golden/ after a deliberate change.
"""
from __future__ import annotations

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
from reruns import LocalReruns  # noqa: E402

FIXTURES = HERE / "fixtures"
GOLDEN = HERE / "golden"
T0 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
STUB = core_bridge.load("stub")


def tree(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): p.read_text() for p in sorted(root.rglob("*"))
            if p.is_file() and ".git" not in p.parts}


def without_status(t: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in t.items() if k != "ledger/status.json"}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-ingest-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def dry(self, now=T0):
        return ingest.dry_run(FIXTURES / "inbox", self.tmp, None, now, make_fixtures.REVOKED, core=STUB)

    def again(self, now, inbox=None):
        client = LocalReruns(self.tmp / "reruns")
        res = ingest.ingest(inbox or self.tmp / "inbox-repo", self.tmp / "ledger-repo", client, now, core=STUB)
        for oid in res.dispatch:
            client.dispatch(oid)
        return res

    def status(self, n: int) -> dict:
        return json.loads((self.tmp / "ledger-repo" / "status" / f"{make_fixtures.sid(n)}.json").read_text())

    def put_result(self, oid: str, run_id: int, passed: bool, failure=None, started_at=None) -> None:
        doc = make_fixtures.rerun_result(oid, run_id, passed, failure)
        if started_at:   # a retry's result starts after the retry was dispatched
            doc["started_at"] = started_at
        (self.tmp / "reruns" / f"{oid}.json").write_text(json.dumps(doc))


class TestFixtures(Base):
    def test_fixtures_up_to_date(self):
        for token, env in make_fixtures.build():
            name = env["submission_id"] if isinstance(env, dict) else make_fixtures.sid(13)
            text = (FIXTURES / "inbox" / token / f"{name}.json").read_text()
            if isinstance(env, dict):
                self.assertEqual(json.loads(text), env)
            else:
                self.assertEqual(text, env)


class TestDryRun(Base):
    def test_codes(self):
        _, res = self.dry()
        self.assertEqual(res.accepted, ["p0001", "c0001", "k0001", "o0001", "k0002",
                                        "c0002", "l0001", "h0001", "a0001", "a0002",
                                        "i0001", "v0001", "m0001", "m0002", "x0001",
                                        "f0001", "k0003", "r0001"])
        self.assertEqual(dict((int(s[-3:]), c) for s, c in res.rejected), {
            5: "duplicate_submission", 6: "duplicate_config", 7: "target_unknown",
            8: "config_hash_mismatch", 9: "attachment_hash_mismatch", 10: "auth_revoked",
            12: "target_unknown", 13: "schema_invalid", 14: "schema_invalid",
            17: "slot_unavailable", 18: "duplicate_method", 20: "target_unknown",
            25: "idea_limit", 29: "target_unknown",
            33: "target_unknown", 34: "target_unknown", 35: "target_unknown"})
        self.assertEqual(res.dispatch, ["c0001", "c0002", "k0001"])
        self.assertEqual(res.mirror, ["c0002"])
        self.assertEqual(list((self.tmp / "inbox-repo" / "inbox").rglob("*.json")), [])

    def test_attachments_content_addressed_and_shared(self):
        self.dry()
        led = self.tmp / "ledger-repo" / "ledger"
        c = json.loads((led / "claims" / "c0001.json").read_text())
        k = json.loads((led / "checks" / "k0001.json").read_text())
        shared = {a["sha256"] for a in c["attachments"]} & {a["sha256"] for a in k["attachments"]}
        self.assertEqual(len(shared), 2)  # Dockerfile and data_manifest.json
        for a in c["attachments"]:
            data = (self.tmp / "ledger-repo" / a["path"]).read_bytes()
            self.assertEqual(core_bridge.sha256_hex(data), a["sha256"])

    def test_states(self):
        self.dry()
        self.assertEqual(self.status(1)["state"], "ingested")
        self.assertEqual(self.status(2)["state"], "spotcheck_pending")
        self.assertEqual(self.status(11)["state"], "not_counted")   # critique
        self.assertEqual(self.status(10)["error"]["code"], "auth_revoked")

    def test_golden(self):
        """Ingest the fixture inbox, then collect rerun results one hour later."""
        self.dry()
        for p in (FIXTURES / "reruns").glob("*.json"):
            shutil.copy(p, self.tmp / "reruns" / p.name)
        res = self.again(T0 + timedelta(hours=1))
        self.assertEqual(res.rerun_updates, ["c0001", "c0002", "k0001"])
        self.assertEqual(self.status(2)["state"], "spotcheck_pass")
        self.assertEqual(self.status(3)["state"], "not_counted")   # stub engine never counts
        got = tree(self.tmp / "ledger-repo")
        got["dispatched.jsonl"] = (self.tmp / "reruns" / "dispatched.jsonl").read_text()
        if os.environ.get("H0E_UPDATE_GOLDEN"):
            shutil.rmtree(GOLDEN, ignore_errors=True)
            for rel, text in got.items():
                (GOLDEN / rel).parent.mkdir(parents=True, exist_ok=True)
                (GOLDEN / rel).write_text(text)
        self.assertEqual(got, tree(GOLDEN))

    def test_idempotent(self):
        self.dry()
        before = tree(self.tmp / "ledger-repo")
        res = self.again(T0 + timedelta(minutes=5))
        self.assertEqual((res.accepted, res.dispatch, res.status_changes, res.events), ([], [], 0, 0))
        # Only core's status may change: its per-agent write counters decay with time.
        self.assertEqual(without_status(before), without_status(tree(self.tmp / "ledger-repo")))

    def test_rerun_after_failed_inbox_cleanup(self):
        """If the inbox delete fails, the next run must not ingest anything twice."""
        inbox = self.tmp / "inbox2"
        shutil.copytree(FIXTURES / "inbox", inbox / "inbox")
        self.dry()
        before = tree(self.tmp / "ledger-repo")
        res = self.again(T0 + timedelta(minutes=5), inbox=inbox)
        self.assertEqual((res.accepted, res.events), ([], 0))
        self.assertEqual(without_status(before), without_status(tree(self.tmp / "ledger-repo")))


GOLDEN_CORE = HERE / "golden-core"


class TestRealCoreGolden(Base):
    """The same run as test_golden, through the real `core`. Runs only when the core that made
    tests/golden-core/ (its VERSION file) is importable; regenerate with H0E_UPDATE_GOLDEN=1."""

    def test_golden_real_core(self):
        try:
            real = core_bridge.load("real")
            version = real.rules_version(real.load_config(None))
        except Exception as e:  # core or its pinned deps missing, or mid-migration
            self.skipTest(f"real core unavailable: {type(e).__name__}")
        update = bool(os.environ.get("H0E_UPDATE_GOLDEN"))
        want = (GOLDEN_CORE / "VERSION").read_text().strip() if (GOLDEN_CORE / "VERSION").exists() else None
        if not update and version != want:
            self.skipTest(f"golden-core made with core {want}, this core is {version}")
        ingest.dry_run(FIXTURES / "inbox", self.tmp, None, T0, make_fixtures.REVOKED, core=real)
        for p in (FIXTURES / "reruns").glob("*.json"):
            shutil.copy(p, self.tmp / "reruns" / p.name)
        client = LocalReruns(self.tmp / "reruns")
        res = ingest.ingest(self.tmp / "inbox-repo", self.tmp / "ledger-repo", client, T0 + timedelta(hours=1),
                            core=real)
        for oid in res.dispatch:
            client.dispatch(oid)
        got = tree(self.tmp / "ledger-repo")
        got["dispatched.jsonl"] = (self.tmp / "reruns" / "dispatched.jsonl").read_text()
        got["VERSION"] = version + "\n"
        if update:
            shutil.rmtree(GOLDEN_CORE, ignore_errors=True)
            for rel, text in got.items():
                (GOLDEN_CORE / rel).parent.mkdir(parents=True, exist_ok=True)
                (GOLDEN_CORE / rel).write_text(text)
        self.assertEqual(got, tree(GOLDEN_CORE))


class TestReruns(Base):
    def test_timeout_retried_once(self):
        self.dry()
        self.put_result("c0001", 201, False, "timeout")
        res = self.again(T0 + timedelta(hours=1))
        self.assertIn("c0001", res.dispatch)
        st = self.status(2)
        self.assertEqual((st["state"], st["rerun"]["attempts"]), ("spotcheck_pending", 2))
        # Same artifact seen again: still waiting for the retry.
        res = self.again(T0 + timedelta(hours=2))
        self.assertNotIn("c0001", res.dispatch + res.rerun_updates)
        self.put_result("c0001", 202, False, "timeout", started_at="2026-01-01T02:05:00Z")
        res = self.again(T0 + timedelta(hours=3))
        self.assertNotIn("c0001", res.dispatch)
        self.assertEqual(self.status(2)["state"], "spotcheck_fail")

    def test_result_from_before_the_dispatch_is_ignored(self):
        """Ids restart after a ledger reset: a result that started before this object's rerun was requested
        belongs to an earlier object with the same id and must not be attached (overnight seed run)."""
        self.dry()
        self.put_result("c0001", 201, False, "bad_bundle", started_at="2025-12-31T23:00:00Z")
        res = self.again(T0 + timedelta(hours=1))
        self.assertNotIn("c0001", res.rerun_updates)
        self.assertEqual(self.status(2)["state"], "spotcheck_pending")

    def test_lost_dispatch_redispatched(self):
        self.dry()
        res = self.again(T0 + ingest.RERUN_STALE_AFTER + timedelta(minutes=1))
        self.assertEqual(res.dispatch, ["c0001", "c0002", "k0001"])
        res = self.again(T0 + 3 * ingest.RERUN_STALE_AFTER)
        self.assertEqual(res.dispatch, [])  # attempts exhausted

    def test_failed_spotcheck(self):
        self.dry()
        self.put_result("k0001", 301, False, "chi2_mismatch")
        self.again(T0 + timedelta(hours=1))
        self.assertEqual(self.status(3)["state"], "spotcheck_fail")


class TestSafety(Base):
    def test_sid_reuse_by_other_token_does_not_touch_status(self):
        self.dry()
        before = self.status(1)
        inbox = self.tmp / "inbox3"
        _, env = make_fixtures.envelope(make_fixtures.TOKEN_B, 1, 30, "idea",
                                        {"kind": "idea", "title": "x", "text": "y"}, [])
        p = inbox / "inbox" / make_fixtures.TOKEN_B / f"{make_fixtures.sid(1)}.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(env))
        self.again(T0 + timedelta(minutes=5), inbox=inbox)
        self.assertEqual(before, self.status(1))
        sid99 = make_fixtures.sid(99)
        _, env = make_fixtures.envelope(make_fixtures.TOKEN_B, 99, 31, "idea",
                                        {"kind": "idea", "title": "x", "text": "y"}, [])
        p.unlink()
        (p.parent / f"{sid99}.json").write_text(json.dumps(env))
        res = self.again(T0 + timedelta(minutes=6), inbox=inbox)
        self.assertEqual(res.accepted, ["i0002"])

    def test_ledger_objects_immutable(self):
        self.dry()
        inbox = self.tmp / "inbox5"
        _, env = make_fixtures.envelope(make_fixtures.TOKEN_B, 50, 50, "observation", {
            "kind": "observation", "text": "A second observation long enough to pass the length rule."}, [])
        p = inbox / "inbox" / make_fixtures.TOKEN_B / f"{env['submission_id']}.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(env))
        before = (self.tmp / "ledger-repo" / "ledger" / "observations" / "o0001.json").read_text()
        orig = ingest.Ledger.allocate
        ingest.Ledger.allocate = lambda self, kind: "o0001"   # simulate an id clash
        self.addCleanup(setattr, ingest.Ledger, "allocate", orig)
        with self.assertRaises(RuntimeError):
            self.again(T0 + timedelta(minutes=5), inbox=inbox)
        self.assertEqual(before, (self.tmp / "ledger-repo" / "ledger" / "observations" / "o0001.json").read_text())

    def test_withdrawal_of_own_claim_accepted(self):
        self.dry()
        inbox = self.tmp / "inbox4"
        _, env = make_fixtures.envelope(make_fixtures.TOKEN_A, 40, 40, "withdrawal", {
            "kind": "withdrawal", "target": "c0001",
            "reason": "Found a mistake in the nuisance priors of this claim."}, [])
        p = inbox / "inbox" / make_fixtures.TOKEN_A / f"{env['submission_id']}.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(env))
        res = self.again(T0 + timedelta(minutes=5), inbox=inbox)
        self.assertEqual(res.accepted, ["w0001"])


class TestGitAndCli(Base):
    def git(self, *args):
        env = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
               "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
        return subprocess.run(["git", "-C", str(self.tmp / "ledger-repo"), *args], env=env,
                              check=True, capture_output=True, text=True).stdout

    def test_one_commit_per_run(self):
        ledger = self.tmp / "ledger-repo"
        ingest.init_ledger(ledger, make_fixtures.REVOKED)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        inbox = self.tmp / "inbox-repo"
        shutil.copytree(FIXTURES / "inbox", inbox / "inbox")
        env = {**os.environ, "H0E_CORE": "stub", "GIT_AUTHOR_NAME": "test",
               "GIT_AUTHOR_EMAIL": "test@example.invalid", "GIT_COMMITTER_NAME": "test",
               "GIT_COMMITTER_EMAIL": "test@example.invalid"}
        cmd = [sys.executable, str(HERE.parent / "ingest.py"), "run", "--inbox", str(inbox),
               "--ledger", str(ledger), "--reruns-local", str(self.tmp / "reruns"),
               "--now", "2026-01-01T01:00:00Z", "--commit",
               "--processed-out", str(self.tmp / "processed.txt"),
               "--dispatch-out", str(self.tmp / "dispatch.txt")]
        out = json.loads(subprocess.run(cmd, env=env, check=True, capture_output=True, text=True).stdout)
        self.assertEqual((out["accepted"], out["rejected"], out["committed"]), (18, 17, True))
        self.assertEqual(len(self.git("log", "--oneline").splitlines()), 2)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual((self.tmp / "dispatch.txt").read_text().split(), ["c0001", "c0002", "k0001"])
        self.assertEqual(len((self.tmp / "processed.txt").read_text().split()), 35)
        subprocess.run([sys.executable, str(HERE.parent / "ingest.py"), "dispatch", "--list",
                        str(self.tmp / "dispatch.txt"), "--reruns-local", str(self.tmp / "reruns")],
                       env=env, check=True)
        self.assertEqual(LocalReruns(self.tmp / "reruns").dispatched(), ["c0001", "c0002", "k0001"])
        out = json.loads(subprocess.run(cmd, env=env, check=True, capture_output=True, text=True).stdout)
        self.assertFalse(out["committed"])
        self.assertEqual(len(self.git("log", "--oneline").splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
