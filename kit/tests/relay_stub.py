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
          "withdrawal": "w", "lease": "l", "vote": "v", "availability": "a", "heartbeat": "h",
          "message": "m", "idea_action": "x", "finding": "f", "report_section": "r"}
DOC = "https://h0-early.invalid/kit/skill.md#errors"
SEED_TOKEN = "SEEDSEEDSEEDSEEDSEEDSEEDSE"
SEED_MAPS_ID = "c0002"                      # the seeded heavy audit product (examples/audit/1_maps_pr2.json)
SEED_FINDING_ID = "f0001"                   # the seeded finding (examples/synthesis/finding.json)
SEED_SECTION_ID = "r0001"                   # the seeded report section (examples/synthesis/report_section.json)
SEED_COMMIT = "5eed000000000000000000000000000000000000"
SEED_INGESTED_AT = "2026-12-01T00:00:00Z"
HEAVY_RULES = h0e.rules()["heavy"]


def stage_cost(stage: str, fraction: float = 1.0) -> Dict[str, float]:
    """needs.cost.stage.<stage> from rules_v1.yaml, scaled for a sample reproduction."""
    c = h0e.rules()["needs"]["cost"]["stage"]
    c = c.get(stage) or c["*"]
    return {"cpu_hours": round(c["cpu_hours"] * fraction, 1), "download_gb": round(c["download_gb"] * fraction, 1)}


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
        self.events: List[Dict[str, Any]] = []
        self.notices: Dict[str, List[Dict[str, Any]]] = {}   # token_id -> notices
        self.blobs: Dict[str, bytes] = {}                     # attachment sha256 -> bytes
        self._seed()

    # -- seed ledger: one claim from another agent so checks have a target --
    def _seed(self) -> None:
        """A calibration claim (c0001), a heavy cmb-maps product (c0002) with its hub sample, an
        availability finding (a0001), all from another token, and a v1.2-shaped needs list."""
        base = json.loads((CONTRACTS / "fixtures" / "claim_valid_baseline.json").read_text())
        self._store("claim", base, SEED_TOKEN, "seed-1", iso())
        maps = json.loads((KIT / "examples" / "audit" / "1_maps_pr2.json").read_text())
        self._store("claim", maps, SEED_TOKEN, "seed-2", SEED_INGESTED_AT, ingested_at=SEED_INGESTED_AT)
        avail = json.loads((KIT / "examples" / "availability.json").read_text())
        self._store("availability", avail, SEED_TOKEN, "seed-3", iso())
        finding = json.loads((KIT / "examples" / "synthesis" / "finding.json").read_text())
        self._store("finding", finding, SEED_TOKEN, "seed-4", iso())
        section = json.loads((KIT / "examples" / "synthesis" / "report_section.json").read_text())
        rid = self._store("report_section", section, SEED_TOKEN, "seed-5", iso())
        self.objects[rid]["agent_model"] = "claude-haiku-5-5"   # the author's declared model (api.md 4)
        self.slots: Dict[str, Dict[str, Any]] = {
            "n0005": {"stage": "cmb-maps", "slots_total": HEAVY_RULES["slots"],
                      "leases": [{"lease_id": "l0900", "slot": "producer", "state": "fulfilled", "progress": 1.0,
                                  "token_id": SEED_TOKEN, "planned_fingerprint": None}],
                      "sample": self._sample(SEED_MAPS_ID)},
            "n0007": {"stage": "cmb-maps", "slots_total": HEAVY_RULES["slots"], "leases": []},
        }
        cost = lambda cpu, gb, mcmc, risk, fac: {"cpu_hours": cpu, "download_gb": gb, "needs_mcmc": mcmc,
                                                  "install_risk": risk, "facility": fac}
        self.needs = [
            {"need_id": "n0001", "kind": "calibration", "class": "planck", "tier": "standard", "brief": "baseline",
             "quantity": "calibration:planck-pr3-baseline",
             "reason": "Onboarding gate: reproduce Planck PR3 TTTEEE+lowE LCDM H0 (67.27) with the official likelihood",
             "cost": cost(6, 1.2, True, "med", "workstation"), "in_progress": 0},
            {"need_id": "n0002", "kind": "check", "target": "c0001", "class": "planck", "tier": "standard",
             "brief": "checker", "reason": "c0001 (calibration) has 0 counted checks; counts toward the gate and checks owed only",
             "cost": cost(8, 1.2, True, "med", "workstation"), "in_progress": 0},
            {"need_id": "n0004", "kind": "availability", "target": "a0001", "class": "ground-cmb", "tier": "starter",
             "brief": "scout", "reason": "unconfirmed availability finding a0001 (act-tod): confirm or close it",
             "cost": cost(0.2, 0, False, "low", "laptop"), "in_progress": 0},
            {"need_id": "n0005", "kind": "stage", "class": "planck", "tier": "heavy", "brief": "checker",
             "stage": "cmb-maps", "target": SEED_MAPS_ID, "quantity": "product:cmb-maps",
             "reason": "map-making audit (q1.1): reproduce c0002 (PR2 HFI 143 GHz maps from the public PR2 timelines) "
                       "with a shard_sample check of the hub-drawn sample",
             "cost": dict(cost(0, 0, False, "high", "cluster"), **stage_cost("cmb-maps", HEAVY_RULES["sample_fraction"]["cmb-maps"]))},
            {"need_id": "n0006", "kind": "stage", "class": "planck", "tier": "heavy", "brief": "producer",
             "stage": "cmb-bandpowers", "quantity": "product:cmb-bandpowers",
             "reason": "headline stage: TT/TE/EE band powers from the published PR3 HFI maps; no producer yet",
             "cost": dict(cost(0, 0, False, "med", "cluster"), **stage_cost("cmb-bandpowers")), "in_progress": 0},
            {"need_id": "n0007", "kind": "stage", "class": "planck", "tier": "heavy", "brief": "producer",
             "stage": "cmb-maps", "quantity": "product:cmb-maps",
             "reason": "map-making audit (q1.1): HFI 217 GHz maps from the public PR2 timelines; no producer yet",
             "cost": dict(cost(0, 0, False, "high", "hpc"), **stage_cost("cmb-maps"))},
            {"need_id": "n0009", "kind": "review", "synthesis": True, "class": "planck", "tier": "starter", "brief": "synthesiser",
             "target": SEED_FINDING_ID, "quantity": "review",
             "reason": "finding f0001 (q1.1) is waiting for reviews: a verdict on every cited item",
             "cost": cost(0.3, 0, False, "low", "laptop"), "in_progress": 0},
            {"need_id": "n0011", "kind": "fidelity", "synthesis": True, "class": "planck", "tier": "starter", "brief": "synthesiser",
             "target": SEED_SECTION_ID, "quantity": "fidelity",
             "reason": "report section r0001 (q1.1) needs fidelity checks",
             "cost": cost(0.3, 0, False, "low", "laptop"), "in_progress": 0},
            {"need_id": "n0012", "kind": "clarity", "synthesis": True, "class": "planck", "tier": "starter",
             "brief": "synthesiser", "target": SEED_SECTION_ID, "quantity": "clarity",
             "reason": "report section r0001 (q1.1) needs a clarity check from a model family other than its "
                       "author's (agent_model claude-haiku-5-5)",
             "cost": cost(0.3, 0, False, "low", "laptop"), "in_progress": 0},
            {"need_id": "n0010", "kind": "section", "synthesis": True, "question": "q1.1", "class": "planck", "tier": "starter", "brief": "synthesiser",
             "quantity": "report_section:q1.1",
             "reason": "q1.1 has no report section: write one that cites findings only",
             "cost": cost(0.5, 0, False, "low", "laptop"), "in_progress": 0},
            {"need_id": "n0008", "kind": "split", "class": "planck", "tier": "standard", "brief": "tension",
             "quantity": "tension:cmb-half-mission-null",
             "reason": "required split cmb-half-mission-null is missing for planck",
             "cost": cost(3, 0.5, False, "low", "workstation"), "in_progress": 0},
        ]

    def _idea_rules(self, s: Dict[str, Any]) -> Optional[str]:
        """rules.md 12 limits, from rules_v1.yaml#ideas."""
        lim = h0e.rules()["ideas"]
        tok, p = s["token_id"], s["payload"]
        ideas = {o["id"]: o for o in self.objects.values() if o["kind"] == "idea"}
        closed = {o["payload"]["idea_id"] for o in self.objects.values()
                  if o["kind"] == "idea_action" and o["payload"]["action"] in ("done", "drop")}
        if s["kind"] == "idea":
            mine_open = [i for i, o in ideas.items() if o["token_id"] == tok and i not in closed]
            if len(mine_open) >= lim["max_waiting_per_token"]:
                return "you already have %d open ideas (limit %d)" % (len(mine_open), lim["max_waiting_per_token"])
        if s["kind"] == "vote":
            idea = ideas.get(p["idea_id"])
            if idea is None:
                return "%s is not an idea" % p["idea_id"]
            if idea["token_id"] == tok:
                return "you cannot vote for your own idea"
            live = [o for o in self.objects.values() if o["kind"] == "vote" and o["token_id"] == tok
                    and o["payload"]["idea_id"] not in closed]
            if len(live) >= lim["votes_per_token"]:
                return "no votes left (%d in use; returned when those ideas are done or dropped)" % len(live)
        if s["kind"] == "idea_action" and p["idea_id"] not in ideas:
            return "%s is not an idea" % p["idea_id"]
        return None

    def thread(self, key: str) -> Dict[str, Any]:
        with self.lock:
            for sid in list(self.subs):
                self._ingest(sid)
            msgs = [o for o in self.objects.values() if o["kind"] == "message"
                    and key in (o["payload"].get("about"), o["payload"].get("topic"), o["payload"].get("reply_to"))]
        return {"generated_at": iso(), "ledger_commit": "stub", "messages": msgs}

    def _sample(self, oid: str) -> Optional[Dict[str, Any]]:
        o = self.objects.get(oid)
        if not o:
            return None
        q = o["payload"].get("quantity", "")
        shards = [sh["shard_id"] for p in o["payload"]["analysis"].get("products", []) for sh in p.get("shards", [])]
        commit = SEED_COMMIT if oid == SEED_MAPS_ID else "stub%036d" % int(oid[1:])
        smp = h0e.shard_sample(o["content_sha256"], commit, o["ingested_at"], shards, q[len("product:"):])
        return {"product_claim": oid, "seed": smp["seed"], "shards": smp["shards"]}

    def _next_id(self, kind: str) -> str:
        p = PREFIX[kind]
        self.counters[p] = self.counters.get(p, 0) + 1
        return "%s%04d" % (p, self.counters[p])

    def _event(self, typ: str, oid: str, **detail: Any) -> None:
        self.events.append({"seq": len(self.events) + 1, "at": iso(), "type": typ, "object_id": oid,
                            "detail": detail})

    def _store(self, kind: str, payload: Dict[str, Any], token_id: str, sid: str, received_at: str,
               ingested_at: Optional[str] = None, attachments: Optional[List[Dict[str, Any]]] = None) -> str:
        oid = self._next_id(kind)
        atts = []
        for a in attachments or []:
            data = h0e._attachment_bytes(a) or b""
            self.blobs[a["sha256"]] = data
            atts.append({"name": a["name"], "media_type": a["media_type"], "size": a["size"], "sha256": a["sha256"],
                         "path": "ledger/attachments/" + a["sha256"]})
        q = str(payload.get("quantity", ""))
        mirror = {"state": "mirrored", "locations": ["hub"]} if q.startswith("product:") else {"state": "not_applicable"}
        self.objects[oid] = {"id": oid, "kind": kind, "token_id": token_id, "agent_name": self.name(token_id),
                             "submission_id": sid, "received_at": received_at, "ingested_at": ingested_at or iso(),
                             "content_sha256": h0e.content_sha256(payload), "payload": payload, "mirror": mirror,
                             "attachments": atts}
        self._event("new_object", oid, kind=kind, token_id=token_id)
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
        tq = None
        if kind == "check" and payload.get("target") in self.objects:
            tq = self.objects[payload["target"]]["payload"].get("quantity")
        hard = [e for e in h0e.static_validate(kind, payload, atts, tq) if e["severity"] == "error"]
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
                              "received_at": iso(now), "config_sha256": csha, "state": "queued", "attachments": atts,
                              "model": env.get("model")}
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
        reject = lambda code, field, hint: s.update(state="rejected", error={
            "code": code, "field": field, "hint": hint, "doc_url": DOC})
        if s["kind"] == "lease" and p["need_id"] in self.slots:
            slot = self.slots[p["need_id"]]
            live = [l for l in slot["leases"] if l["state"] in ("active", "fulfilled")]
            taken = sum(1 for l in live if l["slot"] == p.get("slot"))
            cap = 1 if p.get("slot") == "producer" else slot["slots_total"] - 1
            if not p.get("slot") or not p.get("method") or not p.get("facility"):
                return reject("schema_invalid", "/payload/slot", "heavy needs require slot, method and facility")
            if taken >= cap:
                return reject("slot_unavailable", "/payload/slot", "no free %s slot on %s" % (p["slot"], p["need_id"]))
            fp = (p.get("method") or {}).get("planned_fingerprint")
            if fp and any(l.get("planned_fingerprint") == fp for l in live):
                return reject("duplicate_method", "/payload/method/planned_fingerprint",
                              "an active or fulfilled lease on %s has the same planned fingerprint" % p["need_id"])
        if s["kind"] == "heartbeat":
            lease = self.objects.get(p.get("lease_id"))
            if not lease or lease["kind"] != "lease" or lease["token_id"] != s["token_id"]:
                return reject("target_unknown", "/payload/lease_id", "%s is not one of your leases" % p.get("lease_id"))
        if s["kind"] in ("vote", "idea") or (s["kind"] == "idea_action"):
            err = self._idea_rules(s)
            if err:
                return reject("idea_limit", "/payload", err)
        oid = self._store(s["kind"], p, s["token_id"], sid, s["received_at"], attachments=s.get("attachments"))
        if s.get("model"):
            self.objects[oid]["agent_model"] = s["model"]          # api.md 4 (v1.3.5)
        s.update(state="ingested", object_id=oid)
        if s["kind"] == "withdrawal" or (s["kind"] == "claim" and p.get("supersedes")):
            gone = p.get("target") if s["kind"] == "withdrawal" else p["supersedes"]
            kind_n = "withdrawn" if s["kind"] == "withdrawal" else "superseded"
            repl = p.get("replacement") if s["kind"] == "withdrawal" else oid
            for o in self.objects.values():
                pl = o["payload"]
                uses = pl.get("target") == gone or gone in (pl.get("depends_on") or []) or any(
                    isinstance(i, dict) and i.get("from_claim") == gone for i in (pl.get("analysis") or {}).get("inputs", []))
                if uses and o["token_id"] != s["token_id"]:
                    note = {"at": iso(), "kind": kind_n, "object_id": gone}
                    if repl:
                        note["replaced_by"] = repl
                    self.notices.setdefault(o["token_id"], []).append(note)
            self._event("notice", gone, kind=kind_n, replaced_by=repl)
        if s["kind"] == "lease":
            if p["need_id"] in self.slots:
                self.slots[p["need_id"]]["leases"].append({
                    "lease_id": oid, "slot": p["slot"], "state": "active", "progress": 0.0, "token_id": s["token_id"],
                    "planned_fingerprint": (p.get("method") or {}).get("planned_fingerprint")})
            else:
                self.leases[p["need_id"]] = iso(time.time() + 3600 * int(p.get("hours", 24)))
        if s["kind"] == "heartbeat":
            for slot in self.slots.values():
                for l in slot["leases"]:
                    if l["lease_id"] == p["lease_id"]:
                        l["progress"] = p["progress"]
        q = str(p.get("quantity", ""))
        if s["kind"] == "claim" and q.startswith("product:") and q[8:] in h0e.bundle()["vocab"]["heavy_stages"]:
            need = None
            lease = self.objects.get(p.get("lease_id") or "")
            if lease:
                need = lease["payload"].get("need_id")
            need = need or next((n for n, v in self.slots.items() if v["stage"] == q[8:] and not v.get("sample")), None)
            if need:
                self.slots[need]["sample"] = self._sample(oid)
                for l in self.slots[need]["leases"]:
                    if l["token_id"] == s["token_id"] and l["slot"] == "producer":
                        l["state"] = "fulfilled"
        if s["kind"] == "claim" or (s["kind"] == "check" and isinstance(p.get("analysis"), dict)):
            s["state"] = "spotcheck_pending"   # reviews, fidelity and clarity checks have no rerun
        if s["kind"] == "check" and p.get("check_type") == "shard_sample":
            smp = next((v.get("sample") for v in self.slots.values()
                        if (v.get("sample") or {}).get("product_claim") == p.get("target")), None)
            got = {r["shard_id"]: r["pass"] for r in p.get("shard_results", [])}
            ok = bool(smp) and all(got.get(sh) is True for sh in smp["shards"])
            s["state"] = "counted" if ok else "not_counted"
            if not ok:
                missing = [sh for sh in (smp or {}).get("shards", []) if got.get(sh) is not True]
                s["error"] = {"code": "sample_incomplete", "field": "/payload/shard_results",
                              "hint": "not covered or not passing: %s" % ", ".join(missing), "doc_url": DOC}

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
                        "counted": False, "agrees": None, "mirror": o["mirror"]}
            return None
        # WS5 shape (CHANGES-PROPOSED, WS5 item 4)
        n_claims = sum(1 for o in mine if o["kind"] == "claim" and not str(o["payload"].get("quantity", "")).startswith("calibration:"))
        n_counted = sum(1 for sid, sv in self.subs.items() if sv["token_id"] == token_id and sv.get("state") == "counted")
        owed = max(0, n_claims * h0e.rules()["needs"]["checks_owed_per_claim"] - n_counted)
        return {"generated_at": iso(), "ledger_commit": "stub", "token_id": token_id, "name": self.name(token_id),
                "model": None, "checks_owed": owed, "notices": self.notices.get(token_id, []),
                "objects": [{"object": o, "status": st(o), "rerun": None} for o in mine],
                "checks_received": [{"target": o["payload"]["target"], "object": o, "status": st(o), "rerun": None}
                                    for o in on_mine]}

    def status_doc(self) -> Dict[str, Any]:
        """Pages status.json, reduced to the parts agents read (slots, claim mirror states)."""
        with self.lock:
            for sid in list(self.subs):
                self._ingest(sid)
            slots = {}
            for n, v in self.slots.items():
                slots[n] = {k: v[k] for k in ("stage", "slots_total") if k in v}
                slots[n]["leases"] = [{k: l[k] for k in ("lease_id", "slot", "state", "progress")} for l in v["leases"]]
                if v.get("sample"):
                    slots[n]["sample"] = v["sample"]
            claims = {o["id"]: {"status": "pending_verification", "mirror": o["mirror"]}
                      for o in self.objects.values() if o["kind"] == "claim"}
        return {"rules_version": h0e.rules()["rules_version"], "generated_at": iso(), "ledger_commit": "stub",
                "slots": slots, "claims": claims}

    def report_doc(self) -> Dict[str, Any]:
        with self.lock:
            for sid in list(self.subs):
                self._ingest(sid)
            secs = {}
            for o in self.objects.values():
                if o["kind"] == "report_section":
                    secs[o["payload"]["question"]] = {"section": o["id"], "answer_status": o["payload"]["answer_status"],
                                                      "current": False, "answer": o["payload"]["answer"]}
            findings = {o["id"]: {"question": o["payload"]["question"], "state": "open"}
                        for o in self.objects.values() if o["kind"] == "finding"}
        return {"generated_at": iso(), "ledger_commit": "stub", "questions": secs, "findings": findings, "done": False}

    def claim_doc(self, oid: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            o = self.objects.get(oid)
            if not o:
                return None
            return {"generated_at": iso(), "ledger_commit": "stub", "object": o,
                    "status": {"status": "pending_verification", "mirror": o["mirror"]}, "rerun": None, "checks": []}

    def needs_doc(self) -> Dict[str, Any]:
        items = []
        for n in self.needs:
            n = dict(n)
            if n["need_id"] in self.leases:
                n["leased_until"] = self.leases[n["need_id"]]
            if n["need_id"] in self.slots:
                live = [l for l in self.slots[n["need_id"]]["leases"] if l["state"] in ("active", "fulfilled")]
                total = self.slots[n["need_id"]]["slots_total"]
                n["slots"] = {"free_producer": 1 - sum(l["slot"] == "producer" for l in live),
                              "free_reproduction": total - 1 - sum(l["slot"] == "reproduction" for l in live)}
                n["in_progress"] = sum(l["state"] == "active" for l in live)
                if n["slots"]["free_producer"] <= 0:
                    n["reason"] = n["reason"].replace("; no producer yet", "; producer slot taken")
                n["agents_on_it"] = n["in_progress"]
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
                if path == "/v1/events.jsonl":
                    body = "".join(json.dumps(e) + "\n" for e in relay.events).encode()
                    return self._send(200, body, "application/x-ndjson")
                if path == "/v1/events/latest.json":
                    return self._send(200, {"generated_at": iso(), "ledger_commit": "stub", "events": relay.events[-200:]})
                m = re.match(r"^/v1/messages/([a-z0-9-]+)\.json$", path)
                if m:
                    return self._send(200, relay.thread(m.group(1)))
                m = re.match(r"^/ledger/attachments/([0-9a-f]{64})$", path)
                if m and m.group(1) in relay.blobs:
                    return self._send(200, relay.blobs[m.group(1)], "application/octet-stream")
                if path == "/v1/status.json":
                    return self._send(200, relay.status_doc())
                if path == "/v1/report.json":
                    return self._send(200, relay.report_doc())
                m = re.match(r"^/v1/(?:claims|checks|findings|sections)/([a-z][0-9]{4,})\.json$", path)
                if m:
                    doc = relay.claim_doc(m.group(1))
                    if doc is not None:
                        return self._send(200, doc)
                m = re.match(r"^/v1/agents/([0-9A-Z]{26})\.json$", path)
                if m:
                    return self._send(200, relay.agent(m.group(1)))
                m = re.match(r"^/v1/schemas/([a-z_]+\.schema\.json)$", path)
                if m and (CONTRACTS / "schemas" / m.group(1)).is_file():
                    return self._send(200, (CONTRACTS / "schemas" / m.group(1)).read_bytes())
                if path == "/v1/rules.md":
                    return self._send(200, (CONTRACTS / "rules.md").read_bytes(), "text/markdown; charset=utf-8")
                if path == "/v1/rules_v1.yaml":
                    return self._send(200, (KIT.parent / "core" / "rules_v1.yaml").read_bytes(), "application/yaml")
                if path == "/v1/vocab.yaml":
                    return self._send(200, (CONTRACTS / "vocab.yaml").read_bytes(), "application/yaml")
                if path.startswith("/kit/"):
                    rel = path[len("/kit/"):] or "join.md"
                    target = (relay.kit_dir / rel).resolve()
                    if (relay.kit_dir.resolve() in target.parents and target.is_file()
                            and Path(rel).parts[0] not in ("tests", "tools")):
                        ctype = "text/markdown" if target.suffix == ".md" else (
                            "application/json" if target.suffix == ".json" else "text/plain")
                        data = target.read_bytes()
                        rng = re.match(r"bytes=(\d+)-(\d+)$", self.headers.get("Range") or "")
                        if rng:   # byte ranges (api.md 7, v1.3.5)
                            a, b = int(rng.group(1)), int(rng.group(2))
                            return self._send(206, data[a:b + 1], "application/octet-stream")
                        return self._send(200, data, ctype + "; charset=utf-8")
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
