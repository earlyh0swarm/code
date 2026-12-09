"""Contracts v1.3: finding / report_section kinds, digests, report publishing."""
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
import digest  # noqa: E402
import events  # noqa: E402
import ingest  # noqa: E402
import make_fixtures  # noqa: E402
import pages_build  # noqa: E402
from reruns import LocalReruns  # noqa: E402

T0 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
STUB = core_bridge.load("stub")
A, B = make_fixtures.TOKEN_A, make_fixtures.TOKEN_B
CONF = {"level": "medium", "reason": "Stub fixture."}


def section(q: str, status: str, cite: str = "f0001") -> dict:
    return {"kind": "report_section", "question": q, "answer_status": status, "confidence": CONF,
            "answer": f"Answer for {q} [{cite}].", "body_md": f"Body for {q}: the evidence so far, what was tried, and what is still open, "
                       f"stated plainly for a reader outside the ledger [{cite}].",
            "open_problems": [], "what_would_change": "New replicated evidence."}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-v13-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.inbox = self.tmp / "inbox-repo"
        self.ledger = self.tmp / "ledger-repo"
        shutil.copytree(HERE / "fixtures" / "inbox", self.inbox / "inbox")
        ingest.init_ledger(self.ledger, make_fixtures.REVOKED)
        self.n = 200
        self.run_ingest(T0)

    def run_ingest(self, now):
        res = ingest.ingest(self.inbox, self.ledger, LocalReruns(self.tmp / "reruns"), now, core=STUB)
        ingest.delete_processed(self.inbox, res.processed)
        return res

    def post(self, token: str, kind: str, payload: dict) -> str:
        self.n += 1
        _, env = make_fixtures.envelope(token, self.n, 59, kind, payload, [])
        p = self.inbox / "inbox" / token / f"{env['submission_id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(env))
        return env["submission_id"]


class TestKinds(Base):
    def test_stored(self):
        for rel in ("findings/f0001.json", "report_sections/r0001.json", "checks/k0003.json"):
            self.assertTrue((self.ledger / "ledger" / rel).exists(), rel)
        st = json.loads((self.ledger / "status" / f"{make_fixtures.sid(31)}.json").read_text())
        self.assertEqual(st["state"], "not_counted")   # a review check: no rerun; stub counts none

    def test_section_citation_must_exist(self):
        sid = self.post(B, "report_section", section("q2.1", "open", cite="f0042"))
        self.run_ingest(T0 + timedelta(minutes=5))
        st = json.loads((self.ledger / "status" / f"{sid}.json").read_text())
        self.assertEqual((st["error"]["code"], st["error"]["field"]), ("target_unknown", "/answer"))


class TestDigest(Base):
    def test_first_then_scheduled(self):
        d1 = digest.run(self.ledger, T0 + timedelta(hours=1), STUB)
        self.assertEqual((d1["id"], d1["triggers"]), ("d0001", ["first digest"]))
        self.assertIsNone(digest.run(self.ledger, T0 + timedelta(days=15), STUB))
        d2 = digest.run(self.ledger, T0 + timedelta(days=31), STUB)
        self.assertEqual((d2["id"], d2["previous"], d2["triggers"]), ("d0002", "d0001", ["digest_days elapsed"]))

    def test_forced_content(self):
        digest.run(self.ledger, T0 + timedelta(hours=1), STUB)            # d0001: first digest
        d = digest.run(self.ledger, T0 + timedelta(hours=2), STUB, force=True)
        self.assertEqual(d["triggers"], ["manual"])
        self.assertEqual((d["sections"]["q1.3"]["section"], d["sections"]["q1.3"]["answer_status"]), ("r0001", "open"))
        self.assertIsNone(d["sections"]["q2"]["section"])
        self.assertFalse(d["closing"])
        self.assertEqual(json.loads((self.ledger / "ledger" / "digests" / "d0002.json").read_text()), d)
        status = json.loads((self.ledger / "ledger" / "status.json").read_text())
        self.assertEqual(status["report"]["last_digest"], "d0002")
        self.assertLessEqual(d["events_seq"], max(e["seq"] for e in status["events"]))
        # a later ingest run with nothing new changes no events
        before = events.read_log(self.ledger)
        self.run_ingest(T0 + timedelta(hours=3))
        self.assertEqual(events.read_log(self.ledger), before)

    def test_answer_status_change_triggers(self):
        digest.run(self.ledger, T0 + timedelta(hours=1), STUB)
        self.post(A, "report_section", {**section("q1.3", "supported"), "supersedes": "r0001"})
        res = self.run_ingest(T0 + timedelta(hours=2))
        self.assertTrue(res.digest_due)
        d = digest.run(self.ledger, T0 + timedelta(hours=3), STUB)
        self.assertEqual(d["triggers"], ["answer status of q1.3 changed"])
        self.assertEqual(d["changelog"]["sections_replaced"], [{"question": "q1.3", "before": "r0001", "after": "r0002"}])
        self.assertIsNone(digest.run(self.ledger, T0 + timedelta(hours=4), STUB))

    def test_chain_reason_fires_once(self):
        status = {"classes": {"planck": {"chain_depth": [{"stage": "cmb-bandpowers", "status": "replicated"},
                                                         {"stage": "cmb-likelihood", "status": "replicated"}]},
                              "rd-free": {"chain_depth": [{"stage": "x", "status": "in_progress"}]}},
                  "questions": {}}
        prev = {"at": "2026-01-01T00:00:00Z", "sections": {}, "classes_reproduced": []}
        self.assertEqual(STUB.digest_due(status, prev, T0, None), ["class planck: whole chain reproduced"])
        self.assertEqual(digest.reproduced_classes(status), ["planck"])
        prev["classes_reproduced"] = ["planck"]   # recorded by digest.py in the digest frame
        self.assertEqual(STUB.digest_due(status, prev, T0, None), [])

    def test_closing_report(self):
        for q in ("q1", "q2", "q3", "q4", "q5"):
            self.post(A if q in ("q1", "q3", "q5") else B, "report_section",
                      section(q, "unanswerable" if q == "q5" else "supported"))
        res = self.run_ingest(T0 + timedelta(hours=1))
        self.assertEqual(len(res.accepted), 5)
        d1 = digest.run(self.ledger, T0 + timedelta(hours=2), STUB)
        self.assertTrue(d1["closing"])
        d2 = digest.run(self.ledger, T0 + timedelta(days=40), STUB)
        self.assertFalse(d2["closing"])   # later digests supersede the closing report, not replace it

    def test_cli_commit(self):
        env = {**os.environ, "H0E_CORE": "stub", "TZ": "UTC", "GIT_AUTHOR_NAME": "t",
               "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        git = ["git", "-C", str(self.ledger)]
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "init"]):
            subprocess.run(git + args, check=True, env=env)
        out = subprocess.run([sys.executable, str(HERE.parent / "digest.py"), "run", "--ledger", str(self.ledger),
                              "--force", "--commit", "--now", "2026-01-02T00:00:00Z"],
                             check=True, capture_output=True, text=True, env=env).stdout
        self.assertEqual(json.loads(out), {"digest": "d0001", "triggers": ["manual", "first digest"]})
        msg = subprocess.run(git + ["log", "-1", "--format=%s"], capture_output=True, text=True, env=env).stdout
        self.assertEqual(msg.strip(), "digest: d0001 (manual; first digest)")
        self.assertEqual(subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True).stdout, "")


class TestPublish(Base):
    def test_files(self):
        digest.run(self.ledger, T0 + timedelta(hours=1), STUB)
        out = self.tmp / "site"
        pages_build.build(self.ledger, out, "abc123", T0 + timedelta(hours=1), STUB)
        v1 = out / "v1"
        report = json.loads((v1 / "report.json").read_text())
        self.assertEqual((report["ledger_commit"], report["last_digest"], report["done"]), ("abc123", "d0001", False))
        self.assertEqual(report["questions"]["q1.3"]["parent"], "q1")
        self.assertEqual(report["sections"]["q1.3"]["id"], "r0001")
        self.assertEqual(report["findings_by_state"], {"open": ["f0001"]})
        f = json.loads((v1 / "findings" / "f0001.json").read_text())
        self.assertEqual((f["finding"]["id"], f["state"]["question"]), ("f0001", "q1.3"))
        self.assertEqual([r["check"]["id"] for r in f["reviews"]], ["k0003"])
        d = json.loads((v1 / "digests" / "d0001.json").read_text())
        self.assertEqual(d["id"], "d0001")
        idx = json.loads((v1 / "digests" / "index.json").read_text())
        self.assertEqual([x["id"] for x in idx["digests"]], ["d0001"])
        ideas = json.loads((v1 / "ideas.json").read_text())
        self.assertEqual((ideas["ideas"]["i0001"]["state"], ideas["ideas"]["i0001"]["votes"]), ("held", 1))
        thread = json.loads((v1 / "messages" / "c0001.json").read_text())
        self.assertEqual([m["id"] for m in thread["messages"]], ["m0001", "m0002"])   # reply joins the thread


if __name__ == "__main__":
    unittest.main()
