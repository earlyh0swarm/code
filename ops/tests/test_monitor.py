"""Offline tests for ops/monitor.py using synthetic inbox and ledger trees."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import monitor  # noqa: E402

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class Tree:
    def __init__(self, root: Path):
        self.inbox = root / "inbox_repo"
        self.ledger = root / "ledger_repo"
        (self.inbox / "inbox").mkdir(parents=True)
        (self.ledger / "ledger" / "claims").mkdir(parents=True)
        (self.ledger / "status").mkdir(parents=True)
        (self.ledger / "reruns").mkdir(parents=True)
        self.n = 0

    def envelope(self, token: str, age: timedelta):
        self.n += 1
        d = self.inbox / "inbox" / token
        d.mkdir(exist_ok=True)
        (d / f"s{self.n}.json").write_text(json.dumps({"received_at": iso(NOW - age)}))

    def obj(self, token: str, age: timedelta):
        self.n += 1
        (self.ledger / "ledger" / "claims" / f"c{self.n}.json").write_text(
            json.dumps({"kind": "claim", "token_id": token, "received_at": iso(NOW - age)}))

    def product_claim(self, oid: str, products: list[tuple[str, int]]):
        doc = {"id": oid, "kind": "claim", "token_id": "P", "received_at": iso(NOW - timedelta(days=30)),
               "payload": {"analysis": {"products": [{"sha256": h * 64, "size": n} for h, n in products]}}}
        (self.ledger / "ledger" / "claims" / f"{oid}.json").write_text(json.dumps(doc))

    def status(self, state: str, age: timedelta):
        self.n += 1
        (self.ledger / "status" / f"s{self.n}.json").write_text(
            json.dumps({"submission_id": f"s{self.n}", "state": state, "updated_at": iso(NOW - age)}))

    def rerun(self, ok: bool, age: timedelta, failure: str | None = None):
        self.n += 1
        doc = {"object_id": f"C-{self.n}", "pass": ok, "finished_at": iso(NOW - age)}
        if failure:
            doc["failure"] = failure
        (self.ledger / "reruns" / f"C-{self.n}.json").write_text(json.dumps(doc))


def run(tree: Tree, *extra: str, runs=None, status=None) -> dict:
    args = monitor.build_parser().parse_args(["--inbox", str(tree.inbox), "--ledger", str(tree.ledger), *extra])
    return monitor.evaluate(tree.inbox, tree.ledger, NOW, args, runs, status)


def mirror_status(states: dict[str, str]) -> dict:
    return {"claims": {cid: {"mirror": {"state": st}} for cid, st in states.items()}}


GB = 10**9


def checks(report: dict) -> set[str]:
    return {a["check"] for a in report["alerts"]}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Tree(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_quiet_ledger_is_clear(self):
        self.t.envelope("A", timedelta(minutes=5))
        for d in range(8):
            self.t.obj("B", timedelta(days=d, hours=1))
        self.t.rerun(True, timedelta(hours=2))
        self.t.status("spotcheck_pending", timedelta(hours=1))
        r = run(self.t)
        self.assertFalse(r["alert"], r)

    def test_empty_trees(self):
        self.assertFalse(run(self.t)["alert"])

    def test_ingest_stuck(self):
        self.t.envelope("A", timedelta(minutes=90))
        self.assertEqual({"ingest_stuck"}, checks(run(self.t)))

    def test_ingest_failing(self):
        runs = [{"conclusion": "failure", "status": "completed", "createdAt": iso(NOW - timedelta(minutes=15 * i))}
                for i in range(3)]
        self.assertEqual({"ingest_failing"}, checks(run(self.t, runs=runs)))
        runs[0]["conclusion"] = "success"
        self.assertEqual(set(), checks(run(self.t, runs=runs)))

    def test_spotcheck_stuck(self):
        self.t.status("spotcheck_pending", timedelta(hours=7))
        self.assertEqual({"spotcheck_stuck"}, checks(run(self.t)))

    def test_rerun_failure_rate(self):
        for _ in range(4):
            self.t.rerun(False, timedelta(hours=1), "chi2_mismatch")
        self.t.rerun(True, timedelta(hours=1))
        self.assertEqual({"rerun_failures"}, checks(run(self.t)))

    def test_rerun_failures_below_min_count(self):
        for _ in range(3):
            self.t.rerun(False, timedelta(hours=1), "chi2_mismatch")
        self.assertEqual(set(), checks(run(self.t)))

    def test_rerun_infra_failures(self):
        for f in ("timeout", "runner_error", "build_failed"):
            self.t.rerun(False, timedelta(hours=1), f)
        for _ in range(10):
            self.t.rerun(True, timedelta(hours=1))
        self.assertEqual({"rerun_failures"}, checks(run(self.t)))

    def test_old_failures_ignored(self):
        for _ in range(6):
            self.t.rerun(False, timedelta(days=3), "timeout")
        self.assertEqual(set(), checks(run(self.t)))

    def test_volume_spike_over_baseline(self):
        for d in range(1, 8):
            for i in range(10):
                self.t.obj(f"T{i}", timedelta(days=d, hours=1))
        for i in range(60):
            self.t.obj(f"T{i % 30}", timedelta(hours=2))
        r = run(self.t)
        self.assertEqual({"volume_spike"}, checks(r))
        self.assertEqual(10, r["metrics"]["volume_baseline_daily"])

    def test_volume_scaled_baseline_not_spike(self):
        for d in range(1, 8):
            for i in range(30):
                self.t.obj(f"T{i}", timedelta(days=d, hours=1))
        for i in range(60):
            self.t.obj(f"T{i}", timedelta(hours=2))
        self.assertEqual(set(), checks(run(self.t)))

    def test_single_token_spike(self):
        for _ in range(41):
            self.t.obj("SPAM", timedelta(hours=1))
        r = run(self.t, "--min-volume", "1000")
        self.assertEqual({"volume_spike"}, checks(r))
        self.assertIn("SPAM", r["alerts"][0]["detail"])

    def test_backlog(self):
        for i in range(5):
            self.t.envelope(f"T{i}", timedelta(minutes=1))
        self.assertEqual({"volume_spike"}, checks(run(self.t, "--backlog-max", "4", "--min-volume", "1000")))

    def test_mirror_failures(self):
        st = mirror_status({"C-1": "failed", "C-2": "failed", "C-3": "mirrored", "C-4": "not_applicable"})
        self.assertEqual(set(), checks(run(self.t, status=st)))
        st["claims"]["C-5"] = {"mirror": {"state": "failed"}}
        r = run(self.t, status=st)
        self.assertEqual({"mirror_failures"}, checks(r))
        self.assertEqual(3, r["metrics"]["mirror_states"]["failed"])

    def test_storage_below_soft_limit(self):
        self.t.product_claim("C-1", [("a", 40 * GB), ("b", 40 * GB)])
        r = run(self.t)
        self.assertEqual(set(), checks(r))
        self.assertEqual(80.0, r["metrics"]["storage_total_gb"])

    def test_storage_soft_limit_counts_distinct_products(self):
        self.t.product_claim("C-1", [("a", 45 * GB), ("b", 45 * GB)])
        self.t.product_claim("C-2", [("a", 45 * GB), ("c", 45 * GB)])  # "a" is shared: counted once
        self.assertEqual(set(), checks(run(self.t)))                    # 135 GB
        self.t.product_claim("C-3", [("d", 45 * GB), ("e", 25 * GB)])
        r = run(self.t)                                                  # 205 GB
        self.assertEqual({"storage_soft_limit"}, checks(r))
        self.assertEqual("listed", r["metrics"]["storage_basis"])

    def test_storage_uses_mirrored_only_when_status_known(self):
        self.t.product_claim("C-1", [("a", 150 * GB)])
        self.t.product_claim("C-2", [("b", 60 * GB)])
        st = mirror_status({"C-1": "mirrored", "C-2": "failed"})
        r = run(self.t, "--mirror-fail-max", "5", status=st)
        self.assertEqual(set(), checks(r))
        self.assertEqual("mirrored", r["metrics"]["storage_basis"])
        st["claims"]["C-2"]["mirror"]["state"] = "mirrored"
        self.assertEqual({"storage_soft_limit"}, checks(run(self.t, status=st)))

    def test_cli_writes_outputs(self):
        self.t.envelope("A", timedelta(minutes=90))
        out = Path(self.tmp.name)
        gh = out / "gh_output"
        import os
        old = os.environ.get("GITHUB_OUTPUT")
        os.environ["GITHUB_OUTPUT"] = str(gh)
        try:
            with redirect_stdout(io.StringIO()):
                code = monitor.main(["--inbox", str(self.t.inbox), "--ledger", str(self.t.ledger), "--now", iso(NOW),
                                     "--json-out", str(out / "r.json"), "--md-out", str(out / "r.md")])
        finally:
            if old is None:
                os.environ.pop("GITHUB_OUTPUT", None)
            else:
                os.environ["GITHUB_OUTPUT"] = old
        self.assertEqual(0, code)
        self.assertIn("alert=true", gh.read_text())
        self.assertTrue(json.loads((out / "r.json").read_text())["alert"])
        self.assertIn("ingest_stuck", (out / "r.md").read_text())


if __name__ == "__main__":
    unittest.main()
