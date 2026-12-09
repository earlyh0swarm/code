"""Contracts v1.2.1: write limits, events feed, agent notices, heartbeat handover."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import core_bridge  # noqa: E402
import events  # noqa: E402
import ingest  # noqa: E402
import make_fixtures  # noqa: E402
import pages_build  # noqa: E402
from reruns import LocalReruns  # noqa: E402

T0 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
STUB = core_bridge.load("stub")
A, B = make_fixtures.TOKEN_A, make_fixtures.TOKEN_B


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-v121-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.inbox = self.tmp / "inbox-repo"
        self.ledger = self.tmp / "ledger-repo"
        shutil.copytree(HERE / "fixtures" / "inbox", self.inbox / "inbox")
        ingest.init_ledger(self.ledger, make_fixtures.REVOKED)

    def run_once(self, now):
        client = LocalReruns(self.tmp / "reruns")
        res = ingest.ingest(self.inbox, self.ledger, client, now, core=STUB)
        ingest.delete_processed(self.inbox, res.processed)
        return res

    def status(self, n: int) -> dict:
        return json.loads((self.ledger / "status" / f"{make_fixtures.sid(n)}.json").read_text())

    def post(self, token: str, n: int, minute: int, kind: str, payload: dict) -> None:
        _, env = make_fixtures.envelope(token, n, minute, kind, payload, [])
        p = self.inbox / "inbox" / token / f"{env['submission_id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(env))

    def limits(self, **kw):
        old = dict(core_bridge.STUB_LIMITS)
        core_bridge.STUB_LIMITS.update(kw)
        self.addCleanup(core_bridge.STUB_LIMITS.update, old)


class TestWriteLimits(Base):
    def test_deferred_not_dropped(self):
        unlimited = self.tmp / "u"
        _, ref = ingest.dry_run(HERE / "fixtures" / "inbox", unlimited, None, T0, make_fixtures.REVOKED, core=STUB)
        ref_led = ingest.Ledger.load(unlimited / "ledger-repo")
        ref_sids = sorted(ref_led.objects[o]["submission_id"] for o in ref.accepted)
        self.limits(writes_per_minute=3)

        res = self.run_once(T0)
        per_token = {}
        for oid in res.accepted:
            obj = ingest.Ledger.load(self.ledger).objects[oid]
            per_token[obj["token_id"]] = per_token.get(obj["token_id"], 0) + 1
        self.assertTrue(all(n <= 3 for n in per_token.values()), per_token)
        self.assertTrue(res.deferred)
        st = self.status(int(res.deferred[0][-3:]))
        self.assertEqual((st["state"], st["error"]["code"]), ("queued", "rate_limited"))
        for sid in res.deferred:   # still in the inbox
            self.assertTrue(list(self.inbox.rglob(f"{sid}.json")), sid)

        accepted = list(res.accepted)
        now = T0
        for _ in range(10):
            if not res.deferred:
                break
            now += timedelta(minutes=2)
            res = self.run_once(now)
            accepted += res.accepted
        self.assertEqual(res.deferred, [])
        led = ingest.Ledger.load(self.ledger)
        got = sorted(led.objects[o]["submission_id"] for o in accepted)
        # Nothing lost. The one difference: A's reply (sid 27) names B's m0001 by an id the fixture
        # guesses; while B is deferred that message does not exist yet, so the reply is rejected.
        # A real agent can only reply to a message it has already seen.
        self.assertEqual(sorted(set(ref_sids) - set(got)), [make_fixtures.sid(27)])
        self.assertEqual(self.status(27)["error"]["code"], "target_unknown")
        self.assertIn(make_fixtures.sid(19), got)   # B's heartbeat waited for B's deferred lease
        self.assertEqual(list(self.inbox.rglob("*.json")), [])
        self.assertNotEqual(self.status(2)["state"], "queued")

    def test_claims_per_day(self):
        self.limits(claims_per_day=1)
        res = self.run_once(T0)
        self.assertIn(make_fixtures.sid(15), res.deferred)   # A's second claim (the product)
        self.assertEqual(self.status(15)["error"]["code"], "rate_limited")
        res = self.run_once(T0 + timedelta(hours=1))
        self.assertIn(make_fixtures.sid(15), res.deferred)
        res = self.run_once(T0 + timedelta(days=1, minutes=1))
        self.assertIn("c0002", res.accepted)
        self.assertEqual(self.status(15)["state"], "spotcheck_pending")
        self.assertNotIn("error", self.status(15))

    def test_rejections_are_not_deferred(self):
        self.limits(writes_per_minute=0)
        res = self.run_once(T0)
        self.assertEqual(res.accepted, [])
        self.assertIn((make_fixtures.sid(10), "auth_revoked"), res.rejected)   # revoked: dropped
        self.assertIn((make_fixtures.sid(13), "schema_invalid"), res.rejected)  # unreadable: dropped
        self.assertNotIn(make_fixtures.sid(10), res.deferred)
        self.assertEqual(len(res.deferred) + len(res.rejected), 35)


class TestEvents(Base):
    def test_seq_monotonic_and_appended(self):
        self.run_once(T0)
        log1 = events.read_log(self.ledger)
        self.assertEqual([e["seq"] for e in log1], list(range(1, len(log1) + 1)))
        self.assertEqual(sum(e["type"] == "object_new" for e in log1), 18)
        self.assertTrue(all({"seq", "at", "type", "object_id", "detail"} <= set(e) for e in log1))
        # no change -> no events
        self.run_once(T0 + timedelta(minutes=5))
        self.assertEqual(events.read_log(self.ledger), log1)
        # a withdrawal adds events after the existing ones, never renumbering
        self.post(A, 90, 50, "withdrawal", {"kind": "withdrawal", "target": "c0001",
                                            "reason": "Nuisance prior was mis-specified in the config."})
        self.run_once(T0 + timedelta(minutes=10))
        log2 = events.read_log(self.ledger)
        self.assertEqual(log2[:len(log1)], log1)
        new = log2[len(log1):]
        self.assertEqual([e["seq"] for e in new], list(range(len(log1) + 1, len(log2) + 1)))
        kinds = {(e["type"], e["object_id"]) for e in new}
        self.assertIn(("object_new", "w0001"), kinds)
        self.assertIn(("status_changed", "c0001"), kinds)
        self.assertIn(("notice", "c0001"), kinds)

    def test_fold_round_trip(self):
        old = {"claim:c1": "unchecked"}
        new = {"claim:c1": "replicated", "object:c2": {"kind": "claim"}}
        evs = events.diff(old, new, "t", 5)
        self.assertEqual([e["seq"] for e in evs], [5, 6])
        self.assertEqual(evs[0]["type"], "object_new")
        self.assertEqual(events.fold([{"detail": {"key": "claim:c1", "value": "unchecked"}}] + evs), new)

    def test_published(self):
        self.run_once(T0)
        out = self.tmp / "site"
        pages_build.build(self.ledger, out, "abc123", T0, STUB)
        v1 = out / "v1"
        lines = (v1 / "events.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), len(events.read_log(self.ledger)))
        latest = json.loads((v1 / "events" / "latest.json").read_text())
        self.assertEqual((latest["ledger_commit"], latest["last_seq"]), ("abc123", len(lines)))
        self.assertEqual(latest["events"][-1]["seq"], len(lines))

    def test_latest_capped(self):
        log = [{"seq": i, "at": "t", "type": "x", "object_id": "o", "detail": {}} for i in range(1, 251)]
        (self.ledger / "ledger" / "status.json").write_text(json.dumps({"events": log}))
        events.publish(self.ledger, self.tmp / "o", {"generated_at": "g", "ledger_commit": "c"})
        latest = json.loads((self.tmp / "o" / "v1" / "events" / "latest.json").read_text())
        self.assertEqual([e["seq"] for e in latest["events"]], list(range(51, 251)))


class TestAgents(Base):
    def agent(self, out: Path, tid: str) -> dict:
        return json.loads((out / "v1" / "agents" / f"{tid}.json").read_text())

    def test_notice_and_checks_owed(self):
        self.run_once(T0)
        self.post(A, 90, 50, "withdrawal", {"kind": "withdrawal", "target": "c0001", "replacement": "c0002",
                                            "reason": "Nuisance prior was mis-specified in the config."})
        self.run_once(T0 + timedelta(minutes=5))
        for site in ("stub", "real"):
            out = self.tmp / f"site-{site}"
            if site == "stub":
                orig = pages_build.SITE_BUILD
                pages_build.SITE_BUILD = self.tmp / "missing.py"
                try:
                    used = pages_build.build(self.ledger, out, "abc123", T0, STUB)
                finally:
                    pages_build.SITE_BUILD = orig
            else:
                if not pages_build.SITE_BUILD.exists():
                    continue
                used = pages_build.build(self.ledger, out, "abc123", T0, STUB)
            self.assertEqual(used, site if site == "stub" else "site")
            b = self.agent(out, B)
            self.assertEqual(b["notices"], [{"at": "2026-01-01T01:05:00Z", "because": "checked", "kind": "withdrawn",
                                             "object_id": "c0001", "replaced_by": "c0002"}])
            self.assertEqual(b["checks_owed"], 0)          # B posted no claims
            a = self.agent(out, A)
            self.assertEqual((a["notices"], a["checks_owed"]), ([], 4))   # two claims, no counted checks
            self.assertEqual(b["ledger_commit"], "abc123")

    def test_superseded_notice(self):
        status = STUB.evaluate([
            {"id": "c0001", "kind": "claim", "token_id": A, "ingested_at": "t1", "content_sha256": "0",
             "payload": {"analysis": {}}},
            {"id": "c0002", "kind": "claim", "token_id": B, "ingested_at": "t2", "content_sha256": "1",
             "payload": {"analysis": {"inputs": [{"from_claim": "c0001"}]}}},
            {"id": "c0003", "kind": "claim", "token_id": A, "ingested_at": "t3", "content_sha256": "2",
             "payload": {"supersedes": "c0001", "analysis": {}}},
        ], {}, T0, None)
        self.assertEqual(status["claims"]["c0001"]["status"], "superseded")
        self.assertEqual(status["agents"][B]["notices"],
                         [{"at": "t3", "because": "built_on", "kind": "superseded", "object_id": "c0001",
                           "replaced_by": "c0003"}])


class TestHandover(Base):
    def test_handover_on_lease_status(self):
        self.run_once(T0)
        st = self.status(16)   # the lease l0001
        self.assertEqual(st["object_id"], "l0001")
        self.assertEqual(st["handover"]["heartbeat_id"], "h0001")
        self.assertTrue(st["handover"]["text"].startswith("Chunks 1-40 done"))
        self.assertEqual(st["handover"]["progress"], 0.25)

    def test_heartbeat_without_handover_rejected(self):
        self.run_once(T0)
        self.post(B, 91, 51, "heartbeat", {"kind": "heartbeat", "lease_id": "l0001", "progress": 0.3})
        res = self.run_once(T0 + timedelta(minutes=5))
        self.assertEqual(res.rejected, [(make_fixtures.sid(91), "schema_invalid")])
        self.assertEqual(self.status(16)["handover"]["heartbeat_id"], "h0001")


if __name__ == "__main__":
    unittest.main()
