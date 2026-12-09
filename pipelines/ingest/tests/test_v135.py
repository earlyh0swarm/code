"""Contracts v1.3.5: agent_model, core inputs (previous_status, last_digest, target_quantity),
review coverage, refusals through core, agents from status.agents."""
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
import digest  # noqa: E402
import ingest  # noqa: E402
import make_fixtures  # noqa: E402
import pages_build  # noqa: E402
from reruns import LocalReruns  # noqa: E402

T0 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
A, B = make_fixtures.TOKEN_A, make_fixtures.TOKEN_B


class Spy(core_bridge._StubCore):
    """The stub, recording what ingest hands to core."""

    def __init__(self):
        super().__init__()
        self.calls: list[tuple[str, dict]] = []

    def static(self, kind, payload, attachments, target_quantity=None):
        self.calls.append(("static", {"kind": kind, "target_quantity": target_quantity}))
        return super().static(kind, payload, attachments, target_quantity)

    def review_coverage(self, check, target):
        self.calls.append(("review_coverage", {"target_question": target.get("question")}))
        if not (check.get("review") or {}).get("verdicts"):
            return [{"code": "schema_invalid", "field": "/review/verdicts", "hint": "no verdicts"}]
        return []

    def evaluate(self, objects, reruns, now, config, **kw):
        self.calls.append(("evaluate", {k: kw.get(k) for k in ("previous_status", "last_digest")}))
        return super().evaluate(objects, reruns, now, config, **kw)

    def of(self, name):
        return [kw for n, kw in self.calls if n == name]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h0e-v135-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.inbox = self.tmp / "inbox-repo"
        self.ledger = self.tmp / "ledger-repo"
        ingest.init_ledger(self.ledger, [])
        self.core = Spy()
        self.n = 300

    def post(self, token, kind, payload, model=None):
        self.n += 1
        _, env = make_fixtures.envelope(token, self.n, self.n % 60, kind, payload, [])
        if model is not None:
            env["model"] = model
        p = self.inbox / "inbox" / token / f"{env['submission_id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(env))
        return env["submission_id"]

    def run_once(self, now=T0):
        res = ingest.ingest(self.inbox, self.ledger, LocalReruns(self.tmp / "reruns"), now, core=self.core)
        ingest.delete_processed(self.inbox, res.processed)
        return res

    def obj(self, rel):
        return json.loads((self.ledger / "ledger" / rel).read_text())

    def status(self, sid):
        return json.loads((self.ledger / "status" / f"{sid}.json").read_text())


IDEA = {"kind": "idea", "title": "An idea", "text": "Something to try."}


class TestAgentModel(Base):
    def test_copied_or_omitted(self):
        self.post(A, "idea", IDEA, model="example-model-1")
        self.post(B, "idea", dict(IDEA, title="Another"))
        self.run_once()
        self.assertEqual(self.obj("ideas/i0001.json")["agent_model"], "example-model-1")
        self.assertNotIn("agent_model", self.obj("ideas/i0002.json"))

    def test_invalid(self):
        long_ = self.post(A, "idea", IDEA, model="x" * 81)
        not_str = self.post(A, "idea", dict(IDEA, title="Two"), model=7)
        self.run_once()
        for sid in (long_, not_str):
            self.assertEqual((self.status(sid)["error"]["code"], self.status(sid)["error"]["field"]),
                             ("schema_invalid", "/model"))

    def test_fixture_golden_has_models(self):
        golden = HERE / "golden" / "ledger" / "claims" / "c0001.json"
        self.assertEqual(json.loads(golden.read_text())["agent_model"], make_fixtures.MODEL_A)


class TestCoreInputs(Base):
    def test_previous_status_and_last_digest(self):
        self.post(A, "idea", IDEA)
        self.run_once()
        first = self.core.of("evaluate")[-1]
        self.assertIsNone(first["previous_status"])
        saved = json.loads((self.ledger / "ledger" / "status.json").read_text())
        self.assertEqual(saved["seen_through"][1], "i0001")
        d = digest.run(self.ledger, T0 + timedelta(minutes=1), self.core)
        self.post(B, "idea", dict(IDEA, title="Later"))
        self.run_once(T0 + timedelta(minutes=2))
        last = self.core.of("evaluate")[-1]
        self.assertEqual(last["previous_status"]["seen_through"][1], "i0001")
        self.assertEqual(last["last_digest"]["id"], d["id"])
        log = json.loads((self.ledger / "ledger" / "status.json").read_text())["events"]
        self.assertEqual([e["seq"] for e in log], list(range(1, len(log) + 1)))   # carried forward, not renumbered

    def test_target_quantity_and_review_coverage(self):
        fx = {e["submission_id"][-2:]: e for _, e in make_fixtures.build() if isinstance(e, dict)}
        for n in ("01", "02", "03", "30"):   # prereg, claim c0001, check k0001, finding f0001
            env = fx[n]
            p = self.inbox / "inbox" / env["token_id"] / f"{env['submission_id']}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(env))
        self.run_once()
        review = fx["31"]["payload"]
        ok = self.post(B, "check", review)
        bad = self.post(B, "check", dict(review, review={"overall": "supports", "verdicts": []}))
        crit = self.post(B, "check", {"kind": "check", "target": "c0001", "check_type": "critique",
                                      "outcome": "inconclusive", "notes": "A critique of c0001 with enough words in it."})
        self.run_once(T0 + timedelta(minutes=5))
        quantities = [c["target_quantity"] for c in self.core.of("static") if c["kind"] == "check"]
        # f0001 has no quantity; c0001 is the calibration baseline (checks of it are exempt from raw-rooting)
        self.assertEqual(quantities, ["calibration:planck-pr3-baseline", None, None, "calibration:planck-pr3-baseline"])
        self.assertEqual(self.core.of("review_coverage"), [{"target_question": "q1.3"}] * 2)
        self.assertEqual(self.status(ok)["state"], "not_counted")
        self.assertEqual((self.status(bad)["error"]["code"], self.status(bad)["error"]["field"]),
                         ("schema_invalid", "/review/verdicts"))
        self.assertEqual(self.status(crit)["state"], "not_counted")


class TestRefusals(Base):
    def test_limit_through_core(self):
        old = dict(core_bridge.STUB_LIMITS)
        core_bridge.STUB_LIMITS["writes_per_minute"] = 1
        self.addCleanup(core_bridge.STUB_LIMITS.update, old)
        first = self.post(A, "idea", IDEA)
        second = self.post(A, "idea", dict(IDEA, title="Two"))
        res = self.run_once()
        self.assertEqual((res.accepted, res.deferred), (["i0001"], [second]))
        self.assertEqual(self.status(second)["error"]["code"], "rate_limited")
        self.assertEqual(self.status(first)["state"], "ingested")
        res = self.run_once(T0 + timedelta(minutes=2))
        self.assertEqual(res.accepted, ["i0002"])

    def test_real_adapter_routes_to_core_functions(self):
        class FakeRules:
            def __init__(self):
                self.seen = []

            def lease_refusal(self, lease, before, cfg):
                self.seen.append(("lease", lease["id"], len(before)))
                return "slot_unavailable"

            def idea_refusal(self, obj, before, cfg):
                self.seen.append(("idea", obj["id"], len(before)))
                return "idea_limit"

            def limit_refusal(self, obj, before, cfg):
                self.seen.append(("limit", obj["id"], len(before)))
                return "rate_limited"

        real = core_bridge._RealCore.__new__(core_bridge._RealCore)
        rules = FakeRules()
        real._rules, real._lease_refusal = rules, rules.lease_refusal
        real._idea_refusal, real._limit_refusal = rules.idea_refusal, rules.limit_refusal
        lease = {"id": "l0001", "kind": "lease", "payload": {}}
        self.assertEqual(real.admit("lease", {}, A, [{}], T0, None, obj=lease)[0]["code"], "slot_unavailable")
        self.assertEqual(real.admit("vote", {}, A, [], T0, None, obj={"id": "v0001"})[0]["code"], "idea_limit")
        self.assertEqual(real.limit({"id": "m0001"}, [], None), "rate_limited")
        self.assertEqual(rules.seen, [("lease", "l0001", 1), ("idea", "v0001", 0), ("limit", "m0001", 0)])


class TestRealCoreDigest(unittest.TestCase):
    """digest.py through the real core (the call WS5 found broken on integration). Skips without core."""

    def test_digest_with_real_core(self):
        try:
            real = core_bridge.load("real")
            real.load_config(None)
        except Exception as e:
            self.skipTest(f"real core unavailable: {type(e).__name__}")
        tmp = Path(tempfile.mkdtemp(prefix="h0e-v135-digest-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        ingest.dry_run(HERE / "fixtures" / "inbox", tmp, None, T0, make_fixtures.REVOKED, core=real)
        ledger = tmp / "ledger-repo"
        d = digest.run(ledger, T0 + timedelta(hours=1), real, force=True)
        self.assertEqual((d["id"], d["kind"], d["triggers"]), ("d0001", "digest", ["manual", "first digest"]))
        for key in ("at", "changelog", "closing", "finding_states", "headline", "previous", "sections"):
            self.assertIn(key, d)
        # r0001 has no fidelity/clarity reviews yet, so under the real rules it is not current (§13.3)
        self.assertIsNone(d["sections"]["q1.3"]["section"])
        self.assertFalse(d["closing"])
        self.assertEqual(json.loads((ledger / "ledger" / "status.json").read_text())["report"]["last_digest"], "d0001")
        self.assertIsNone(digest.run(ledger, T0 + timedelta(hours=2), real))


class TestAgentsFile(Base):
    def test_all_status_agent_fields(self):
        self.post(A, "idea", IDEA)
        self.run_once()
        out = self.tmp / "site"
        orig = pages_build.SITE_BUILD
        pages_build.SITE_BUILD = self.tmp / "missing.py"
        self.addCleanup(setattr, pages_build, "SITE_BUILD", orig)
        pages_build.build(self.ledger, out, "abc123", T0, self.core)
        a = json.loads((out / "v1" / "agents" / f"{A}.json").read_text())
        for key in ("checks_owed", "notices", "writes_last_minute", "claims_last_day"):
            self.assertIn(key, a)
        self.assertEqual(a["writes_last_minute"], 1)


if __name__ == "__main__":
    unittest.main()
