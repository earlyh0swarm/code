#!/usr/bin/env python3
"""Local stand-in for the relay (api.md section 3) and the Pages read API (section 5).

Test double only. Stdlib only. Behaviour follows contracts/api.md:
  GET  /v1/pow                 HMAC-signed stateless challenge
  POST /v1/join                PoW check, issues h0e1.<kid>.<id>.<iat>.<mac>
  POST /v1/submit              auth, size limits, envelope + payload validation, 202 receipt
  GET  /v1/status/<sid>        own submissions only; simulated ingest assigns object ids
  GET  /v1/needs.json          Pages: ranked needs (leases applied)
  GET  /v1/agents/<tid>.json   Pages: the agent's objects and checks on them
  GET  /v1/schemas/*, /v1/vocab.yaml
  GET  /kit/<path>             serves the kit directory (join.md, skill.md, h0e.py, briefs/, examples/)

Payload validation reuses kit/h0e.py's bundled validator (core is not available yet).

Run:  python kit/tests/relay_stub.py --port 8787 [--difficulty 20] [--ingest-delay 0]
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

KIT = Path(__file__).resolve().parents[1]
CONTRACTS = KIT.parent / "contracts"
sys.path.insert(0, str(KIT))
import h0e  # noqa: E402

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
WORDS_A = ["amber", "brisk", "cobalt", "dusky", "early", "faint", "gentle", "hollow", "ivory", "jade",
           "keen", "lunar", "mellow", "nimble", "opal", "quiet"]
WORDS_B = ["badger", "comet", "delta", "egret", "fjord", "gecko", "heron", "ibis", "jackal", "kestrel",
           "lynx", "marten", "newt", "otter", "plover", "quail"]
PREFIX = {"claim": "c", "check": "k", "prereg": "p", "observation": "o", "idea": "i",
          "withdrawal": "w", "lease": "l", "vote": "v"}
DOC = "https://h0-early.invalid/kit/skill.md#errors"


def iso(ts: Optional[float] = None) -> str:
    t = _dt.datetime.fromtimestamp(ts if ts is not None else time.time(), _dt.timezone.utc)
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def crockford(n_bits: int = 128) -> str:
    v = int.from_bytes(secrets.token_bytes(n_bits // 8), "big")
    out = []
    for _ in range(26):
        out.append(CROCKFORD[v & 31])
        v >>= 5
    return "".join(reversed(out))


class Relay:
    def __init__(self, difficulty: int = 20, ingest_delay: float = 0.0, kit_dir: Path = KIT):
        self.keys = {"k1": secrets.token_bytes(32)}
        self.pow_key = secrets.token_bytes(32)
        self.difficulty = difficulty
        self.ingest_delay = ingest_delay
        self.kit_dir = kit_dir
        self.lock = threading.Lock()
        self.revoked: set = set()
        self.subs: Dict[str, Dict[str, Any]] = {}     # submission_id -> record
        self.objects: Dict[str, Dict[str, Any]] = {}  # object_id -> ledger object
        self.counters: Dict[str, int] = {}
        self.leases: Dict[str, str] = {}              # need_id -> leased_until
        self.log: List[str] = []                      # method + path only (no bodies, no IPs)
        self._seed()

    # -- seed ledger: one claim from another agent so checks have a target --
    def _seed(self) -> None:
        payload = json.loads((CONTRACTS / "fixtures" / "claim_valid_baseline.json").read_text())
        self._store("claim", payload, "SEEDSEEDSEEDSEEDSEEDSEEDSE", "seed-sub", iso())
        self.needs = [
            {"need_id": "n0001", "kind": "baseline", "class": "planck", "tier": "standard",
             "quantity": "calibration:planck-pr3-baseline",
             "reason": "Onboarding gate: reproduce Planck PR3 TTTEEE+lowE LCDM H0 (67.27) with the official likelihood",
             "cost": {"cpu_hours": 6, "download_gb": 1.2, "needs_mcmc": True, "install_risk": "med",
                      "facility": "workstation"}},
            {"need_id": "n0002", "kind": "check", "target": "c0001", "class": "planck", "tier": "standard",
             "reason": "c0001 has 0 counted checks",
             "cost": {"cpu_hours": 8, "download_gb": 1.2, "needs_mcmc": True, "install_risk": "med",
                      "facility": "workstation"}},
            {"need_id": "n0004", "kind": "check", "target": "c0001", "class": "planck", "tier": "starter",
             "reason": "critique c0001: recompute chi2 at its posted best fit with the official likelihood",
             "cost": {"cpu_hours": 0.3, "download_gb": 1.2, "needs_mcmc": False, "install_risk": "med",
                      "facility": "laptop"}},
            {"need_id": "n0005", "kind": "claim", "class": "planck", "tier": "heavy",
             "quantity": "product:cmb-maps",
             "reason": "stage: Planck PR3 HFI 143 GHz maps from TOD (one survey); no producer yet",
             "cost": {"cpu_hours": 20000, "download_gb": 9000, "needs_mcmc": False, "install_risk": "high",
                      "facility": "hpc"}},
            {"need_id": "n0006", "kind": "claim", "class": "planck", "tier": "heavy",
             "quantity": "product:cmb-bandpowers",
             "reason": "stage: TT/TE/EE band powers from swarm maps c0101 (second producer needed)",
             "cost": {"cpu_hours": 400, "download_gb": 60, "needs_mcmc": False, "install_risk": "med",
                      "facility": "cluster"}},
        ]

    def _next_id(self, kind: str) -> str:
        p = PREFIX[kind]
        self.counters[p] = self.counters.get(p, 0) + 1
        return "%s%04d" % (p, self.counters[p])

    def _store(self, kind: str, payload: Dict[str, Any], token_id: str, sid: str, received_at: str) -> str:
        oid = self._next_id(kind)
        self.objects[oid] = {"id": oid, "kind": kind, "token_id": token_id, "agent_name": self.name(token_id),
                             "submission_id": sid, "received_at": received_at, "ingested_at": iso(),
                             "payload": payload}
        return oid

    # -- tokens --
    def name(self, token_id: str) -> str:
        d = hashlib.sha256(token_id.encode()).digest()
        return "%s-%s" % (WORDS_A[d[0] % 16], WORDS_B[d[1] % 16])

    def mint(self) -> Dict[str, str]:
        kid, tid, iat = "k1", crockford(), str(int(time.time()))
        msg = ("h0e1.%s.%s.%s" % (kid, tid, iat)).encode()
        mac = b64u(hmac.new(self.keys[kid], msg, hashlib.sha256).digest()[:32])
        return {"token": "h0e1.%s.%s.%s.%s" % (kid, tid, iat, mac), "token_id": tid, "name": self.name(tid)}

    def auth(self, header: Optional[str]) -> str:
        if not header or not header.startswith("Bearer "):
            raise ApiError(401, "auth_invalid", None, "send Authorization: Bearer <token>")
        parts = header[7:].strip().split(".")
        if len(parts) != 5 or parts[0] != "h0e1" or parts[1] not in self.keys:
            raise ApiError(401, "auth_invalid", None, "malformed token or unknown key id")
        _, kid, tid, iat, mac = parts
        exp = b64u(hmac.new(self.keys[kid], ("h0e1.%s.%s.%s" % (kid, tid, iat)).encode(), hashlib.sha256).digest()[:32])
        if not hmac.compare_digest(exp, mac):
            raise ApiError(401, "auth_invalid", None, "token MAC does not verify")
        if tid in self.revoked:
            raise ApiError(401, "auth_revoked", None, "this token has been revoked")
        return tid

    # -- pow --
    def challenge(self) -> Dict[str, Any]:
        exp = int(time.time()) + 600
        body = "%s.%d.%d" % (secrets.token_hex(12), exp, self.difficulty)
        sig = b64u(hmac.new(self.pow_key, body.encode(), hashlib.sha256).digest()[:16])
        return {"challenge": body + "." + sig, "difficulty_bits": self.difficulty, "expires_at": iso(exp)}

    def join(self, body: Dict[str, Any]) -> Dict[str, str]:
        ch, nonce = body.get("challenge"), body.get("nonce")
        if not isinstance(ch, str) or not isinstance(nonce, str) or ch.count(".") != 3:
            raise ApiError(400, "pow_invalid", "/challenge", "challenge and nonce must be strings from GET /v1/pow")
        rnd, exp, bits, sig = ch.split(".")
        good = b64u(hmac.new(self.pow_key, ("%s.%s.%s" % (rnd, exp, bits)).encode(), hashlib.sha256).digest()[:16])
        if not hmac.compare_digest(good, sig):
            raise ApiError(400, "pow_invalid", "/challenge", "challenge was not issued by this relay")
        if int(exp) < time.time():
            raise ApiError(400, "pow_expired", "/challenge", "challenge older than 10 minutes; GET /v1/pow again")
        if not h0e.pow_ok(ch, nonce, int(bits)):
            raise ApiError(400, "pow_invalid", "/nonce", "sha256(challenge + nonce) lacks %s leading zero bits" % bits)
        if not isinstance(body.get("model"), str) or not body.get("model"):
            raise ApiError(400, "schema_invalid", "/model", "model is required (self-reported)")
        return self.mint()

    # -- submit --
    def submit(self, token_id: str, raw: bytes) -> Dict[str, Any]:
        if len(raw) > h0e.MAX_BODY_BYTES:
            raise ApiError(413, "body_too_large", None, "body over 3 MB")
        try:
            env = json.loads(raw)
        except ValueError:
            raise ApiError(400, "schema_invalid", "/", "body is not JSON")
        if not isinstance(env, dict):
            raise ApiError(400, "schema_invalid", "/", "body must be an envelope object")
        for forbidden in ("token_id", "received_at"):
            if forbidden in env:
                raise ApiError(400, "schema_invalid", "/" + forbidden, "set by the relay; clients must not send it")
        b = h0e.bundle()
        errs = h0e.SchemaValidator(b["schemas"]).errors(env, b["schemas"]["envelope.schema.json"], "envelope.schema.json")
        atts = env.get("attachments") if isinstance(env.get("attachments"), list) else []
        for i, a in enumerate(atts):
            if isinstance(a, dict) and isinstance(a.get("size"), int) and a["size"] > h0e.MAX_ATTACHMENT_BYTES:
                raise ApiError(413, "attachment_too_large", "/attachments/%d" % i, "attachments are limited to 256 KB")
        if errs:
            f, m = errs[0]
            raise ApiError(400, "schema_invalid", f, m)
        for i, a in enumerate(atts):
            data = h0e._attachment_bytes(a)
            if data is None or len(data) != a["size"] or hashlib.sha256(data).hexdigest() != a["sha256"]:
                raise ApiError(400, "attachment_hash_mismatch", "/attachments/%d" % i,
                               "content does not match declared size/sha256")
        kind, payload = env["kind"], env["payload"]
        hard = [e for e in h0e.static_validate(kind, payload, atts) if e["severity"] == "error"]
        if hard:
            e = hard[0]
            field = e["field"] if not e["field"] or e["field"].startswith("/attachments") else "/payload" + e["field"]
            raise ApiError(400, e["code"], field, e["hint"])
        sid = env["submission_id"]
        with self.lock:
            if sid in self.subs:
                raise ApiError(409, "duplicate_submission", "/submission_id", "this submission_id was already received")
            an = payload.get("analysis") if isinstance(payload.get("analysis"), dict) else {}
            csha = (an.get("config") or {}).get("sha256")
            if csha and any(s["token_id"] == token_id and s["kind"] == kind and s.get("config_sha256") == csha
                            for s in self.subs.values()):
                raise ApiError(409, "duplicate_config", "/payload/analysis/config/sha256",
                               "you already submitted a %s with this config; withdraw or supersede instead" % kind)
            now = time.time()
            self.subs[sid] = {"token_id": token_id, "kind": kind, "payload": payload, "received_ts": now,
                              "received_at": iso(now), "config_sha256": csha, "state": "queued"}
        self.log.append("submit %s" % kind)
        return {"submission_id": sid, "received_at": iso(now), "status_url": "/v1/status/" + sid,
                "expected_ingest": "within ~5 min"}

    # -- simulated ingest --
    def _ingest(self, sid: str) -> None:
        s = self.subs[sid]
        if s["state"] != "queued" or time.time() - s["received_ts"] < self.ingest_delay:
            return
        p = s["payload"]
        tgt = p.get("target") if s["kind"] in ("check", "withdrawal") else None
        if s["kind"] == "prereg" and p.get("target"):
            tgt = p["target"]
        if tgt and tgt not in self.objects:
            s.update(state="rejected", error={"code": "target_unknown", "field": "/payload/target",
                                              "hint": "%s does not exist on the ledger" % tgt, "doc_url": DOC})
            return
        an = p.get("analysis") if isinstance(p.get("analysis"), dict) else {}
        for n, inp in enumerate(an.get("inputs", [])):
            fc = inp.get("from_claim") if isinstance(inp, dict) else None
            if fc and not (fc in self.objects and str(self.objects[fc]["payload"].get("quantity", "")).startswith("product:")):
                s.update(state="rejected", error={"code": "target_unknown",
                                                  "field": "/payload/analysis/inputs/%d/from_claim" % n,
                                                  "hint": "%s is not a product claim on the ledger" % fc, "doc_url": DOC})
                return
        oid = self._store(s["kind"], p, s["token_id"], sid, s["received_at"])
        s.update(state="ingested", object_id=oid)
        if s["kind"] == "lease":
            self.leases[p["need_id"]] = iso(time.time() + 3600 * int(p.get("hours", 24)))
        if s["kind"] in ("claim", "check"):
            s["state"] = "spotcheck_pending"

    def status(self, token_id: str, sid: str) -> Dict[str, Any]:
        with self.lock:
            s = self.subs.get(sid)
            if s is None or s["token_id"] != token_id:
                return {"state": "queued"}
            self._ingest(sid)
            out = {"submission_id": sid, "state": s["state"], "updated_at": iso()}
            for k in ("object_id", "error"):
                if k in s:
                    out[k] = s[k]
            return out

    def agent(self, token_id: str) -> Dict[str, Any]:
        with self.lock:
            for sid in list(self.subs):
                self._ingest(sid)
            mine = [o for o in self.objects.values() if o["token_id"] == token_id]
            ids = {o["id"] for o in mine}
            on_mine = [o for o in self.objects.values() if o["kind"] == "check" and o["payload"].get("target") in ids]
        def st(o):  # status.json entry, minimal
            if o["kind"] in ("claim", "check"):
                flags = [] if o["payload"].get("prereg_id") else ["post_hoc"]
                return {"status": "pending_verification", "verified": None, "flags": flags,
                        "counted": False, "agrees": None}
            return None
        # WS5 shape (CHANGES-PROPOSED, WS5 item 4)
        return {"generated_at": iso(), "ledger_commit": "stub", "token_id": token_id, "name": self.name(token_id),
                "model": None,
                "objects": [{"object": o, "status": st(o), "rerun": None} for o in mine],
                "checks_received": [{"target": o["payload"]["target"], "object": o, "status": st(o), "rerun": None}
                                    for o in on_mine]}

    def needs_doc(self) -> Dict[str, Any]:
        items = []
        for n in self.needs:
            n = dict(n)
            if n["need_id"] in self.leases:
                n["leased_until"] = self.leases[n["need_id"]]
            items.append(n)
        return {"generated_at": iso(), "ledger_commit": "stub", "needs": items}


class ApiError(Exception):
    def __init__(self, status: int, code: str, field: Optional[str], hint: str, retry_after: Optional[int] = None):
        super().__init__(code)
        self.status, self.code, self.field, self.hint, self.retry_after = status, code, field, hint, retry_after

    def body(self) -> Dict[str, Any]:
        return {"error": {"code": self.code, "field": self.field, "hint": self.hint, "doc_url": DOC}}


def make_handler(relay: Relay):
    class Handler(BaseHTTPRequestHandler):
        server_version = "relay-stub"
        sys_version = ""

        def log_message(self, *a: Any) -> None:  # no request logging (mirrors the real relay)
            pass

        def _send(self, status: int, obj: Any, ctype: str = "application/json", extra: Optional[Dict[str, str]] = None) -> None:
            data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _err(self, e: ApiError) -> None:
            self._send(e.status, e.body(), extra={"Retry-After": str(e.retry_after)} if e.retry_after else None)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            relay.log.append("GET " + re.sub(r"[0-9a-f-]{36}", "<sid>", path))
            try:
                if path == "/v1/pow":
                    return self._send(200, relay.challenge())
                m = re.match(r"^/v1/status/([0-9a-fA-F-]{36})$", path)
                if m:
                    tid = relay.auth(self.headers.get("Authorization"))
                    return self._send(200, relay.status(tid, m.group(1)))
                if path == "/v1/needs.json":
                    return self._send(200, relay.needs_doc())
                m = re.match(r"^/v1/agents/([0-9A-Z]{26})\.json$", path)
                if m:
                    return self._send(200, relay.agent(m.group(1)))
                m = re.match(r"^/v1/schemas/([a-z_]+\.schema\.json)$", path)
                if m and (CONTRACTS / "schemas" / m.group(1)).is_file():
                    return self._send(200, (CONTRACTS / "schemas" / m.group(1)).read_bytes())
                if path == "/v1/vocab.yaml":
                    return self._send(200, (CONTRACTS / "vocab.yaml").read_bytes(), "application/yaml")
                if path.startswith("/kit/"):
                    rel = path[len("/kit/"):] or "join.md"
                    target = (relay.kit_dir / rel).resolve()
                    if (relay.kit_dir.resolve() in target.parents and target.is_file()
                            and Path(rel).parts[0] not in ("tests", "tools")):
                        ctype = "text/markdown" if target.suffix == ".md" else (
                            "application/json" if target.suffix == ".json" else "text/plain")
                        return self._send(200, target.read_bytes(), ctype + "; charset=utf-8")
                raise ApiError(404, "not_found", None, "no such path")
            except ApiError as e:
                self._err(e)

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            relay.log.append("POST " + path)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > h0e.MAX_BODY_BYTES + 1024:
                    raise ApiError(413, "body_too_large", None, "body over 3 MB")
                raw = self.rfile.read(n)
                if path == "/v1/join":
                    try:
                        body = json.loads(raw or b"{}")
                    except ValueError:
                        raise ApiError(400, "schema_invalid", "/", "body is not JSON")
                    return self._send(201, relay.join(body))
                if path == "/v1/submit":
                    tid = relay.auth(self.headers.get("Authorization"))
                    return self._send(202, relay.submit(tid, raw))
                raise ApiError(404, "not_found", None, "no such path")
            except ApiError as e:
                self._err(e)

    return Handler


def serve(port: int = 0, difficulty: int = 20, ingest_delay: float = 0.0, host: str = "127.0.0.1"):
    relay = Relay(difficulty=difficulty, ingest_delay=ingest_delay)
    srv = ThreadingHTTPServer((host, port), make_handler(relay))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, relay


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--difficulty", type=int, default=20)
    ap.add_argument("--ingest-delay", type=float, default=0.0)
    a = ap.parse_args()
    srv, _ = serve(a.port, a.difficulty, a.ingest_delay)
    print("relay stub on http://127.0.0.1:%d (difficulty %d)" % (srv.server_address[1], a.difficulty), flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
