"""Contracts v1.2.2: message and idea_action kinds, idea_limit refusals, messages and write limits."""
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
import ingest  # noqa: E402
import make_fixtures  # noqa: E402
from reruns import LocalReruns  # noqa: E402

T0 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
STUB = core_bridge.load("stub")
A, B, D = make_fixtures.TOKEN_A, make_fixtures.TOKEN_B, "0000000000000000000000000D"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-v122-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.inbox = self.tmp / "inbox-repo"
        self.ledger = self.tmp / "ledger-repo"
        ingest.init_ledger(self.ledger, [])
        self.n = 100
        self.now = T0

    def post(self, token: str, kind: str, payload: dict) -> str:
        self.n += 1
        _, env = make_fixtures.envelope(token, self.n, 0, kind, payload, [])
        env["received_at"] = f"2026-01-01T00:00:{self.n % 60:02d}Z"
        env["submission_id"] = make_fixtures.sid(self.n)
        p = self.inbox / "inbox" / token / f"{env['submission_id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(env))
        return env["submission_id"]

    def run_once(self, minutes: float = 2):
        self.now += timedelta(minutes=minutes)
        res = ingest.ingest(self.inbox, self.ledger, LocalReruns(self.tmp / "reruns"), self.now, core=STUB)
        ingest.delete_processed(self.inbox, res.processed)
        return res

    def status(self, sid: str) -> dict:
        return json.loads((self.ledger / "status" / f"{sid}.json").read_text())

    def idea(self, token: str, i: int) -> str:
        return self.post(token, "idea", {"kind": "idea", "title": f"Idea {i}", "text": "Something to try."})


class TestKinds(Base):
    def test_stored_with_prefixes(self):
        self.idea(A, 1)
        self.post(B, "message", {"kind": "message", "topic": "planck", "text": "Anyone on PR4?"})
        self.run_once()
        self.post(B, "idea_action", {"kind": "idea_action", "idea_id": "i0001", "action": "take"})
        self.post(A, "message", {"kind": "message", "reply_to": "m0001", "about": "i0001", "text": "Yes."})
        res = self.run_once()
        self.assertEqual(res.accepted, ["x0001", "m0002"])
        self.assertTrue((self.ledger / "ledger" / "messages" / "m0002.json").exists())
        self.assertTrue((self.ledger / "ledger" / "idea_actions" / "x0001.json").exists())
        self.assertEqual(self.status(make_fixtures.sid(103))["state"], "ingested")

    def test_references(self):
        bad = [
            self.post(A, "message", {"kind": "message", "reply_to": "m0042", "text": "?"}),
            self.post(A, "message", {"kind": "message", "about": "c0042", "text": "?"}),
            self.post(A, "idea_action", {"kind": "idea_action", "idea_id": "i0042", "action": "take"}),
            self.post(A, "idea_action", {"kind": "idea_action", "idea_id": "c0001", "action": "take"}),
        ]
        res = self.run_once()
        self.assertEqual(res.accepted, [])
        for sid in bad:
            self.assertEqual(self.status(sid)["error"]["code"], "target_unknown", sid)

    def test_drop_requires_note(self):   # stub checks required fields only; schema if/then is core's job
        sid = self.post(A, "idea_action", {"kind": "idea_action", "action": "take"})
        self.run_once()
        self.assertEqual(self.status(sid)["error"]["code"], "schema_invalid")


class TestIdeaLimit(Base):
    def test_open_ideas_per_token(self):
        for i in range(6):
            self.idea(A, i)
        seventh = self.idea(A, 7)
        res = self.run_once()
        self.assertEqual(len(res.accepted), 6)
        st = self.status(seventh)
        self.assertEqual((st["state"], st["error"]["code"]), ("rejected", "idea_limit"))
        # Closing one idea frees a place.
        self.post(A, "idea_action", {"kind": "idea_action", "idea_id": "i0001", "action": "drop",
                                     "note": "Superseded by i0002."})
        self.run_once()
        again = self.idea(A, 8)
        self.run_once()
        self.assertEqual(self.status(again)["state"], "ingested")

    def test_votes(self):
        for i in range(4):
            self.idea(A, i)
        self.idea(B, 9)
        self.run_once()                       # i0001..i0004 by A, i0005 by B
        own = self.post(B, "vote", {"kind": "vote", "idea_id": "i0005"})
        ok = [self.post(B, "vote", {"kind": "vote", "idea_id": f"i000{i}"}) for i in (1, 2, 3)]
        fourth = self.post(B, "vote", {"kind": "vote", "idea_id": "i0004"})
        self.run_once()
        self.assertEqual(self.status(own)["error"]["code"], "idea_limit")
        self.assertIn("own idea", self.status(own)["error"]["hint"])
        for sid in ok:
            self.assertEqual(self.status(sid)["state"], "ingested")
        self.assertEqual(self.status(fourth)["error"]["code"], "idea_limit")
        # A vote comes back when its idea is done.
        self.post(A, "observation", {"kind": "observation",
                                     "text": "Followed up idea i0001; the result matches c-class expectations."})
        self.run_once()
        self.post(A, "idea_action", {"kind": "idea_action", "idea_id": "i0001", "action": "done",
                                     "result": "o0001"})
        self.run_once()
        again = self.post(B, "vote", {"kind": "vote", "idea_id": "i0004"})
        self.run_once()
        self.assertEqual(self.status(again)["state"], "ingested")


class TestMessagesAndLimits(Base):
    def test_messages_count_toward_write_limits(self):
        old = dict(core_bridge.STUB_LIMITS)
        core_bridge.STUB_LIMITS["writes_per_minute"] = 3
        self.addCleanup(core_bridge.STUB_LIMITS.update, old)
        sids = [self.post(D, "message", {"kind": "message", "topic": "general", "text": f"note {i}"})
                for i in range(5)]
        res = self.run_once()
        self.assertEqual(len(res.accepted), 3)
        self.assertEqual(res.deferred, sids[3:])
        self.assertEqual(self.status(sids[4])["error"]["code"], "rate_limited")
        res = self.run_once()
        self.assertEqual(res.accepted, ["m0004", "m0005"])
        self.assertEqual(list(self.inbox.rglob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
