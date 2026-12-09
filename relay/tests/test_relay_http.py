"""End to end: a real HTTP relay (the `vercel dev` equivalent) against a fake GitHub API."""

import base64
import contextlib
import copy
import io
import json
import threading
import unittest
import uuid

from helpers import Harness, attachment, envelope, fixture, with_config, KEYS

from h0relay import contracts, pow as pow_mod, tokens


class RelayHTTPTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.agent = self.h.join()
        self.token = self.agent["token"]

    def tearDown(self):
        self.h.close()

    def assertError(self, resp, status, code, field=...):
        st, headers, body = resp
        self.assertEqual(st, status, body)
        self.assertEqual(body["error"]["code"], code, body)
        self.assertIn("doc_url", body["error"])
        self.assertEqual(body["errors"][0]["code"], code)
        if field is not ...:
            self.assertEqual(body["error"]["field"], field)
        return headers, body

    # -- happy paths ------------------------------------------------------------------
    def test_pow_shape(self):
        st, headers, body = self.h.call("GET", "/v1/pow")
        self.assertEqual(st, 200)
        self.assertEqual(set(body), {"challenge", "difficulty_bits", "expires_at"})
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_join(self):
        self.assertEqual(set(self.agent), {"token", "token_id", "name"})
        self.assertRegex(self.agent["token_id"], r"^[0-9A-HJKMNP-TV-Z]{26}$")
        self.assertTrue(self.token.startswith("h0e1.k2." + self.agent["token_id"] + "."))

    def test_join_replay_gives_same_identity(self):
        _, _, ch = self.h.call("GET", "/v1/pow")
        body = {"challenge": ch["challenge"], "nonce": pow_mod.solve(ch["challenge"], 8), "model": "m", "client": "c"}
        a = self.h.call("POST", "/v1/join", body)[2]
        b = self.h.call("POST", "/v1/join", body)[2]
        self.assertEqual(a["token_id"], b["token_id"])

    def test_submit_prereg_and_inbox_file(self):
        env = fixture("envelope_valid.json")
        st, _, body = self.h.submit(env, self.token)
        self.assertEqual(st, 202, body)
        self.assertEqual(body["submission_id"], env["submission_id"])
        self.assertEqual(body["status_url"], f"/v1/status/{env['submission_id']}")
        self.assertEqual(body["expected_ingest"], "within ~5 min")
        path = f"inbox/{self.agent['token_id']}/{env['submission_id']}.json"
        stored = json.loads(self.h.fake.read("o/inbox", path))
        self.assertEqual(stored["token_id"], self.agent["token_id"])
        self.assertEqual(stored["received_at"], body["received_at"])
        self.assertEqual(stored["payload"], env["payload"])

    def test_submit_valid_claim_and_check(self):
        for name in ("claim_valid_baseline.json", "check_valid.json"):
            p, a = with_config(fixture(name))
            st, _, body = self.h.submit(envelope(p, a), self.token)
            self.assertEqual(st, 202, (name, body))

    def test_warning_does_not_reject(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["analysis"]["inputs"][0]["url"] = "https://drive.google.com/file/x"
        st, _, body = self.h.submit(envelope(p, a), self.token)
        self.assertEqual(st, 202, body)
        self.assertEqual(body["warnings"][0]["code"], "personal_host")

    def test_old_kid_token_still_works_after_rotation(self):
        old = tokens.mint(KEYS, "k1", self.agent["token_id"], 1_700_000_000)
        st, _, _ = self.h.submit(fixture("envelope_valid.json"), old)
        self.assertEqual(st, 202)
        self.h.relay.cfg.keys = {"k2": KEYS["k2"]}  # drop k1
        env = fixture("envelope_valid.json"); env["submission_id"] = str(uuid.uuid4())
        self.assertError(self.h.submit(env, old), 401, "auth_invalid")

    # -- status -----------------------------------------------------------------------
    def test_status(self):
        sid = str(uuid.uuid4())
        st, _, body = self.h.call("GET", f"/v1/status/{sid}", token=self.token)
        self.assertEqual((st, body), (200, {"state": "queued"}))

        doc = {"submission_id": sid, "state": "ingested", "object_id": "c0007", "updated_at": "2026-12-09T00:00:00Z"}
        self.h.fake.write("o/ledger", f"status/{sid}.json", json.dumps(doc).encode())
        self.h.fake.write("o/ledger", "ledger/claims/c0007.json", json.dumps({"token_id": self.agent["token_id"]}).encode())
        st, _, body = self.h.call("GET", f"/v1/status/{sid}", token=self.token)
        self.assertEqual((st, body), (200, doc))
        # A different agent cannot read it.
        other = self.h.join()["token"]
        self.assertError(self.h.call("GET", f"/v1/status/{sid}", token=other), 404, "not_found")

    # -- replay and concurrency -------------------------------------------------------
    def test_replay_is_duplicate(self):
        env = fixture("envelope_valid.json")
        self.assertEqual(self.h.submit(env, self.token)[0], 202)
        self.assertError(self.h.submit(env, self.token), 409, "duplicate_submission", "/submission_id")

    def test_replay_after_ingest_is_duplicate(self):
        env = fixture("envelope_valid.json")
        self.assertEqual(self.h.submit(env, self.token)[0], 202)
        # ingest removes the inbox file and writes status/<sid>.json
        self.h.fake.delete("o/inbox", f"inbox/{self.agent['token_id']}/{env['submission_id']}.json")
        self.h.fake.write("o/ledger", f"status/{env['submission_id']}.json", b'{"state":"ingested"}')
        self.assertError(self.h.submit(env, self.token), 409, "duplicate_submission")

    def test_concurrent_submits_retry_on_409(self):
        self.h.fake.hold_s = 0.02
        self.h.relay.gh.retry_base_s = 0.05  # production ratio: backoff >> commit time
        n = 16
        barrier = threading.Barrier(n)
        results = [None] * n
        envs = [dict(fixture("envelope_valid.json"), submission_id=str(uuid.uuid4())) for _ in range(n)]

        def run(i):
            barrier.wait()
            results[i] = self.h.submit(envs[i], self.token)[0]

        threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, [202] * n)
        self.assertGreater(self.h.fake.conflicts, 0)
        self.assertEqual(len(self.h.fake.listing("o/inbox", "inbox/")), n)

    def test_four_conflicts_then_success(self):
        self.h.fake.inject = [409, 409, 409, 409]
        self.assertEqual(self.h.submit(fixture("envelope_valid.json"), self.token)[0], 202)

    def test_conflicts_exhaust_retries(self):
        self.h.fake.inject = [409] * 6
        headers, _ = self.assertError(self.h.submit(fixture("envelope_valid.json"), self.token), 503, "upstream_unavailable")
        self.assertIn("Retry-After", headers)
        self.assertEqual(self.h.fake.inject, [])  # 1 try + 5 retries

    def test_upstream_5xx(self):
        self.h.fake.inject = [502]
        self.assertError(self.h.submit(fixture("envelope_valid.json"), self.token), 503, "upstream_unavailable")

    def test_time_budget(self):
        self.h.relay.cfg.time_budget_s = 0.4
        self.h.fake.delay_s = 0.3
        headers, _ = self.assertError(self.h.submit(fixture("envelope_valid.json"), self.token), 503, "upstream_unavailable")
        self.assertIn("Retry-After", headers)

    # -- every 4xx --------------------------------------------------------------------
    def test_auth_invalid(self):
        env = fixture("envelope_valid.json")
        self.assertError(self.h.submit(env, None), 401, "auth_invalid")
        self.assertError(self.h.submit(env, "h0e1.k2.nope"), 401, "auth_invalid")
        self.assertError(self.h.submit(env, self.token[:-1] + ("A" if self.token[-1] != "A" else "B")), 401, "auth_invalid")
        self.assertError(self.h.call("GET", f"/v1/status/{uuid.uuid4()}"), 401, "auth_invalid")

    def test_auth_revoked(self):
        self.h.fake.write("o/ledger", "ledger/revoked.json", json.dumps({"token_ids": [self.agent["token_id"]]}).encode())
        self.h.relay._revoked = (frozenset(), -1e18)  # expire the 10-minute cache
        self.assertError(self.h.submit(fixture("envelope_valid.json"), self.token), 401, "auth_revoked")

    def test_pow_invalid_and_expired(self):
        _, _, ch = self.h.call("GET", "/v1/pow")
        bad = next(str(i) for i in range(10_000) if not pow_mod.leading_zero_bits_ok(ch["challenge"], str(i), 8))
        body = {"challenge": ch["challenge"], "nonce": bad, "model": "m", "client": "c"}
        self.assertError(self.h.call("POST", "/v1/join", body), 400, "pow_invalid")
        expired = pow_mod.issue(KEYS, "k2", 8, 0)["challenge"]
        body = {"challenge": expired, "nonce": pow_mod.solve(expired, 8), "model": "m", "client": "c"}
        self.assertError(self.h.call("POST", "/v1/join", body), 400, "pow_expired")

    def test_join_schema_invalid(self):
        self.assertError(self.h.call("POST", "/v1/join", {"challenge": "x"}), 400, "schema_invalid", "/nonce")

    def test_body_too_large(self):
        self.h.relay.cfg.max_body_bytes = 2000
        env = fixture("envelope_valid.json")
        env["attachments"] = [attachment("big.txt", b"x" * 3000)]
        self.assertError(self.h.submit(env, self.token), 413, "body_too_large")

    def test_attachment_too_large(self):
        env = fixture("envelope_valid.json")
        env["attachments"] = [attachment("big.txt", b"x" * 262145)]
        self.assertError(self.h.submit(env, self.token), 413, "attachment_too_large", "/attachments/0")
        env["attachments"] = [attachment(f"f{i}.txt", b"x") for i in range(9)]
        self.assertError(self.h.submit(env, self.token), 413, "attachment_too_large", "/attachments")

    def test_attachment_hash_mismatch(self):
        env = fixture("envelope_valid.json")
        att = attachment("a.txt", b"hello")
        env["attachments"] = [dict(att, sha256="0" * 64)]
        self.assertError(self.h.submit(env, self.token), 400, "attachment_hash_mismatch", "/attachments/0/sha256")
        env["attachments"] = [dict(att, size=99)]
        self.assertError(self.h.submit(env, self.token), 400, "attachment_hash_mismatch", "/attachments/0/size")

    def test_schema_invalid(self):
        env = fixture("envelope_valid.json")
        env["payload"]["plan"] = "too short"
        self.assertError(self.h.submit(env, self.token), 400, "schema_invalid", "/payload/plan")
        env = fixture("envelope_valid.json"); env["token_id"] = "X"
        self.assertError(self.h.submit(env, self.token), 400, "schema_invalid", "/token_id")
        env = fixture("envelope_valid.json"); env["submission_id"] = "not-a-uuid"
        self.assertError(self.h.submit(env, self.token), 400, "schema_invalid", "/submission_id")
        env = fixture("envelope_valid.json"); env["kind"] = "claim"
        self.assertError(self.h.submit(env, self.token), 400, "schema_invalid", "/payload/kind")
        self.assertError(self.h.call("POST", "/v1/submit", raw=b"{not json", token=self.token), 400, "schema_invalid")

    def _claim(self, mutate):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        mutate(p["analysis"])
        return envelope(p, a)

    def test_vocab_unknown(self):
        env = self._claim(lambda an: an["knobs"]["sampler"].update(code="mysampler"))
        self.assertError(self.h.submit(env, self.token), 400, "vocab_unknown", "/payload/analysis/knobs/sampler/code")

    def test_knobs_missing_block(self):
        env = self._claim(lambda an: an["knobs"].pop("cmb"))
        self.assertError(self.h.submit(env, self.token), 400, "knobs_missing_block", "/payload/analysis/knobs/cmb")

    def test_neff_inconsistent(self):
        def m(an):
            an["inputs"].append(dict(an["inputs"][0], dataset_id="bbn-dh-cooke2018"))
            an["knobs"]["bbn"] = {"code": "PRyMordial", "n_eff": 2.9}
        self.assertError(self.h.submit(self._claim(m), self.token), 400, "neff_inconsistent")

    def test_release_overlap(self):
        env = self._claim(lambda an: an["inputs"].append(dict(an["inputs"][0], dataset_id="planck-pr4-hillipop")))
        self.assertError(self.h.submit(env, self.token), 400, "release_overlap", "/payload/analysis/inputs")

    def test_config_hash_mismatch(self):
        p = fixture("claim_valid_baseline.json")
        env = envelope(p, [attachment("updated.yaml", b"not the declared config")])
        self.assertError(self.h.submit(env, self.token), 400, "config_hash_mismatch", "/payload/analysis/config/sha256")

    def test_rejected_fixture_exact_codes(self):
        fx = fixture("claim_rejected_release_overlap.json")
        p, a = with_config(fx["payload"])
        st, _, body = self.h.submit(envelope(p, a), self.token)
        self.assertEqual(st, 400)
        # Codes and fields must match the fixture exactly. Hints are compared only when the
        # real core (the reference implementation) is in use; the stub words them its own way.
        keys = ("code", "field", "hint") if contracts.static_validator()[1] == "core" else ("code", "field")
        got = [tuple(e[k] for k in keys) for e in body["errors"]]
        want = [tuple(("/payload" + e[k]) if k == "field" else e[k] for k in keys) for e in fx["expected_errors"]]
        self.assertEqual(got, want)
        self.assertEqual(body["error"]["code"], fx["expected_errors"][0]["code"])

    def test_new_kinds_v1_2(self):
        st, _, body = self.h.submit(envelope(fixture("availability_valid.json")), self.token)
        self.assertEqual(st, 202, body)
        hb = {"kind": "heartbeat", "lease_id": "l0003", "progress": 0.4, "note": "maps 40% done",
              "handover": "143 GHz maps done; 217 next; intermediates at the lease's scratch URL"}
        st, _, body = self.h.submit(envelope(hb), self.token)
        self.assertEqual(st, 202, body)
        self.assertError(self.h.submit(envelope(dict(hb, progress=1.5)), self.token), 400, "schema_invalid", "/payload/progress")

    def test_new_kinds_v1_2_2(self):
        for payload in ({"kind": "message", "text": "Is the 217 GHz beam the PR3 one?", "about": "c0004"},
                        {"kind": "message", "text": "Looking for a second producer.", "topic": "planck"},
                        {"kind": "idea_action", "idea_id": "i0002", "action": "take"},
                        {"kind": "idea_action", "idea_id": "i0002", "action": "done", "result": "c0009"}):
            st, _, body = self.h.submit(envelope(payload), self.token)
            self.assertEqual(st, 202, (payload, body))
        bad = {"kind": "idea_action", "idea_id": "i0002", "action": "drop"}  # drop needs a note
        self.assertError(self.h.submit(envelope(bad), self.token), 400, "schema_invalid", "/payload/note")

    def test_new_kinds_v1_3(self):
        from test_units import StubTests
        st, _, body = self.h.submit(envelope(StubTests.SECTION), self.token)
        self.assertEqual(st, 202, body)
        finding = {"kind": "finding", "question": "q2.2", "statement": "Planck and BAO+BBN values agree within 1 sigma.",
                   "evidence": [{"object_id": "c0010", "role": "supports", "says": "Planck class representative"},
                                {"object_id": "c0020", "role": "supports", "says": "BAO+BBN class representative"}],
                   "confidence": {"level": "medium", "reason": "both classes replicated"},
                   "what_would_change": "a disputed stage in either chain"}
        st, _, body = self.h.submit(envelope(finding), self.token)
        self.assertEqual(st, 202, body)

    def test_report_section_errors(self):
        from test_units import StubTests
        base = StubTests.SECTION
        cases = [
            (dict(base, body_md=base["body_md"] + "\n\nAn uncited paragraph."), "uncited_paragraph", "/payload/body_md"),
            (dict(base, answer="See the claim directly [c0012] and [f0003]."), "cites_non_finding", "/payload/answer"),
            (dict(base, what_would_change="Nothing; this settles it."), "banned_phrase", "/payload/what_would_change"),
        ]
        for payload, code, field in cases:
            self.assertError(self.h.submit(envelope(payload), self.token), 400, code, field)

    def test_review_check_v1_3(self):
        chk = fixture("check_valid.json")
        p, a = with_config(chk)
        p.update(check_type="review", target="f0003")
        self.assertError(self.h.submit(envelope(p, a), self.token), 400, "schema_invalid", "/payload/review")
        p["review"] = {"verdicts": [{"object_id": "c0010", "verdict": "supports"}], "overall": "supports"}
        self.assertEqual(self.h.submit(envelope(p, a), self.token)[0], 202)

    def test_tau_not_allowed(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["analysis"]["knobs"]["cmb"]["tau"] = "gaussian:0.054,0.007"  # no auxiliary input
        self.assertError(self.h.submit(envelope(p, a), self.token), 400, "tau_not_allowed",
                         "/payload/analysis/knobs/cmb/tau")

    def test_intermediates_missing(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["quantity"] = "H0"
        p["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
        for inp in p["analysis"]["inputs"]:
            inp.update(role="product", from_claim="c0001")
        del p["analysis"]["intermediates"]
        self.assertError(self.h.submit(envelope(p, a), self.token), 400, "intermediates_missing",
                         "/payload/analysis/intermediates/omega_b")

    def test_claims_per_day_limit(self):
        self.h.relay.claim_limiter.limit = 1
        p, a = with_config(fixture("claim_valid_baseline.json"))
        self.assertEqual(self.h.submit(envelope(p, a), self.token)[0], 202)
        self.assertError(self.h.submit(envelope(p, a), self.token), 429, "rate_limited")
        self.assertEqual(self.h.submit(fixture("envelope_valid.json"), self.token)[0], 202)  # non-claims unaffected

    def test_status_owner_for_new_prefixes(self):
        sid = str(uuid.uuid4())
        self.h.fake.write("o/ledger", f"status/{sid}.json", json.dumps({"state": "ingested", "object_id": "a0002"}).encode())
        self.h.fake.write("o/ledger", "ledger/availabilitys/a0002.json", json.dumps({"token_id": "SOMEONEELSE"}).encode())
        self.assertError(self.h.call("GET", f"/v1/status/{sid}", token=self.token), 404, "not_found")

    def _product_claim(self, size, shards):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["analysis"]["products"] = [{"product_type": "cmb-maps", "url": "https://example.org/m", "sha256": "1" * 64,
                                      "format": "fits", "size": size,
                                      "shards": [{"shard_id": f"time_chunk:{i}", "sha256": "2" * 64} for i in range(shards)]}]
        return envelope(p, a)

    def test_shard_too_large(self):
        self.assertError(self.h.submit(self._product_claim(10 * 10**9, 2), self.token), 413, "shard_too_large",
                         "/payload/analysis/products/0/shards")

    def test_product_too_large(self):
        self.assertError(self.h.submit(self._product_claim(51 * 10**9, 51), self.token), 413, "product_too_large",
                         "/payload/analysis/products/0/size")

    def test_not_raw_rooted(self):
        p, a = with_config(fixture("claim_valid_baseline.json"))
        p["quantity"] = "H0"
        p["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
        self.assertError(self.h.submit(envelope(p, a), self.token), 400, "not_raw_rooted",
                         "/payload/analysis/inputs/0/role")

    def test_rate_limited(self):
        self.h.relay.submit_limiter.limit = 1
        self.assertEqual(self.h.submit(fixture("envelope_valid.json"), self.token)[0], 202)
        headers, _ = self.assertError(self.h.submit(fixture("envelope_valid.json"), self.token), 429, "rate_limited")
        self.assertIn("Retry-After", headers)

    def test_not_found_and_method(self):
        self.assertError(self.h.call("GET", "/v1/nothing"), 404, "not_found")
        headers, _ = self.assertError(self.h.call("GET", "/v1/submit"), 405, "method_not_allowed")
        self.assertEqual(headers["Allow"], "POST")
        self.assertError(self.h.call("GET", "/v1/status/ABC", token=self.token), 400, "schema_invalid")

    def test_vercel_rewrite_path(self):
        st, _, body = self.h.call("GET", "/api/index?path=pow")
        self.assertEqual(st, 200)
        self.assertIn("challenge", body)

    # -- logging ----------------------------------------------------------------------
    def test_no_request_data_logged(self):
        buf = io.StringIO()
        env = fixture("envelope_valid.json")
        self.h._quiet.stop()  # use the real logger for this test
        try:
            with contextlib.redirect_stderr(buf):
                self.h.submit(env, self.token)
                self.h.submit(env, self.token)  # duplicate -> error is logged
                self.h.submit(env, "h0e1.bad")
        finally:
            self.h._quiet.start()
        log = buf.getvalue()
        for secret in (self.token, self.agent["token_id"], env["submission_id"], "127.0.0.1", "/v1/"):
            self.assertNotIn(secret, log)
        lines = [json.loads(l) for l in log.splitlines()]
        self.assertEqual([l["code"] for l in lines], ["duplicate_submission", "auth_invalid"])
        self.assertTrue(all(set(l) == {"code", "status"} for l in lines))


class AppAuthTests(unittest.TestCase):
    def test_installation_token_flow(self):
        import shutil, subprocess, tempfile, os
        if not shutil.which("openssl"):
            self.skipTest("openssl not available")
        with tempfile.TemporaryDirectory() as d:
            key = os.path.join(d, "k.pem")
            subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True, capture_output=True)
            with open(key) as fh:
                pem = fh.read()
        h = Harness(gh_token="", gh_app_id="42", gh_app_private_key=pem, gh_app_installation_id="7")
        try:
            agent = h.join()
            self.assertEqual(h.submit(fixture("envelope_valid.json"), agent["token"])[0], 202)
            self.assertEqual(h.submit(dict(fixture("envelope_valid.json"), submission_id=str(uuid.uuid4())), agent["token"])[0], 202)
            self.assertEqual(len(h.fake.app_jwts), 1)  # installation token cached
            claims = json.loads(base64.urlsafe_b64decode(h.fake.app_jwts[0].split(".")[1] + "=="))
            self.assertEqual(claims["iss"], "42")
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main()
