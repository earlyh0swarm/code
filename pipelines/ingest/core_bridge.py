"""Bridge to WS1 `core`, with a stub that keeps the api.md §6 signatures.

Selection is controlled by the environment variable `H0E_CORE`:
  auto (default)  use the real `core` package if it imports, else the stub
  real            require the real package (ImportError otherwise)
  stub            always use the stub (used by the golden tests, so the
                  golden files do not change when core lands)

The stub is deliberately small. It does what ingest needs to run end to end
(attachment and config-hash checks, a top-level required-field check, a
status document of the right shape) and nothing that belongs to the rules.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import inspect
import json
import math
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = REPO_ROOT / "contracts"

MAX_ATTACHMENT = 262144
MAX_ATTACHMENTS = 8


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# Stub implementation
# --------------------------------------------------------------------------- #


class _StubCore:
    name = "stub"

    _WORDS_A = ("amber", "brisk", "calm", "deft", "eager", "fair", "gentle", "hardy",
                "keen", "lucid", "mellow", "nimble", "plain", "quiet", "steady", "tidy")
    _WORDS_B = ("badger", "crane", "dingo", "egret", "ferret", "gecko", "heron", "ibis",
                "jackal", "koala", "lemur", "marten", "newt", "otter", "plover", "quail")

    def __init__(self) -> None:
        self._required: dict[str, list[str]] = {}
        for kind in ("claim", "check", "prereg"):
            p = CONTRACTS / "schemas" / f"{kind}.schema.json"
            try:
                self._required[kind] = list(json.loads(p.read_text())["required"])
            except (OSError, ValueError, KeyError):
                self._required[kind] = ["kind"]
        try:
            minor = json.loads((CONTRACTS / "schemas" / "minor.schema.json").read_text())["$defs"]
            for kind, d in minor.items():
                self._required[kind] = list(d.get("required", ["kind"]))
        except (OSError, ValueError, KeyError):
            pass
        for kind in ("availability",):
            p = CONTRACTS / "schemas" / f"{kind}.schema.json"
            if p.exists():
                self._required[kind] = list(json.loads(p.read_text()).get("required", ["kind"]))

    # core.names ------------------------------------------------------------
    def display_name(self, token_id: str) -> str:
        h = hashlib.sha256(token_id.encode()).digest()
        return f"{self._WORDS_A[h[0] % 16]}-{self._WORDS_B[h[1] % 16]}"

    # core.validate.static -----------------------------------------------------
    def review_coverage(self, check: dict, target: dict) -> list[dict]:
        return []

    def limit(self, obj: dict, objects_before: list[dict], config: Any) -> str | None:
        return stub_limit_refusal(obj, objects_before)

    def static(self, kind: str, payload: dict, attachments: list[dict], target_quantity: str | None = None) -> list[dict]:
        errs: list[dict] = []
        if not isinstance(payload, dict):
            return [{"code": "schema_invalid", "field": "", "hint": "payload must be an object"}]
        if payload.get("kind") != kind:
            errs.append({"code": "schema_invalid", "field": "/kind",
                         "hint": "payload kind differs from envelope kind"})
        for req in self._required.get(kind, ["kind"]):
            if req not in payload:
                errs.append({"code": "schema_invalid", "field": f"/{req}",
                             "hint": f"missing required field {req}"})
        analysis = payload.get("analysis") if kind in ("claim", "check") else None
        if isinstance(analysis, dict):
            cfg = analysis.get("config") or {}
            att = {a.get("name"): a for a in attachments}
            a = att.get(cfg.get("attachment"))
            if a is None:
                errs.append({"code": "config_hash_mismatch", "field": "/analysis/config/attachment",
                             "hint": "config attachment is missing"})
            elif a.get("sha256") != cfg.get("sha256"):
                errs.append({"code": "config_hash_mismatch", "field": "/analysis/config/sha256",
                             "hint": "config attachment sha256 differs from analysis.config.sha256"})
        return errs

    # core.fingerprint.fingerprint (rules.md §2 definition) --------------------
    def fingerprint(self, analysis: dict) -> str:
        doc = {
            "inputs": sorted(i.get("sha256", "") for i in analysis.get("inputs", [])),
            "knobs": analysis.get("knobs", {}),
            "model": analysis.get("model"),
            "likelihood_impl": analysis.get("likelihood_impl"),
        }
        return sha256_hex(canonical_json(doc))

    # core.rules ---------------------------------------------------------------
    def load_config(self, recipe_path: Path | None = None) -> dict:
        return {"rules_version": "stub", "recipe": str(recipe_path) if recipe_path else None}

    def rules_version(self, config: Any) -> str:
        return "stub"

    def storage_limits(self, config: Any) -> dict:
        return dict(STUB_STORAGE)

    def write_limits(self, config: Any) -> dict:
        return dict(STUB_LIMITS)

    def admit(self, kind: str, payload: dict, token_id: str, objects: list[dict], now: datetime,
              config: Any, obj: dict | None = None) -> list[dict]:
        return stub_admit(kind, payload, token_id, objects, now)

    def evaluate(self, objects: list[dict], reruns: dict[str, dict], now: datetime, config: Any,
                 mirrors: dict[str, dict] | None = None, ledger_commit: str = "", meta: dict | None = None,
                 previous_status: dict | None = None, last_digest: dict | None = None) -> dict:
        mirrors = mirrors or {}
        slots: dict[str, dict] = {}
        withdrawn = {o["payload"].get("target") for o in objects if o["kind"] == "withdrawal"}
        superseded = {o["payload"]["supersedes"] for o in objects
                      if o["kind"] == "claim" and o["payload"].get("supersedes")}
        claims: dict[str, dict] = {}
        checks: dict[str, dict] = {}
        level_mix: dict[str, int] = {}
        counts: dict[str, int] = {}
        for o in sorted(objects, key=lambda o: o["id"]):
            counts[o["kind"]] = counts.get(o["kind"], 0) + 1
            p = o["payload"]
            r = reruns.get(o["id"])
            verified = None if r is None else bool(r.get("pass"))
            if o["kind"] == "claim":
                an = p.get("analysis", {})
                level = an.get("level")
                level_mix[level] = level_mix.get(level, 0) + 1
                flags = []
                if level == "compressed":
                    flags.append("compressed")
                if not p.get("prereg_id"):
                    flags.append("post_hoc")
                if o["id"] in withdrawn:
                    status = "withdrawn"
                elif o["id"] in superseded:
                    status = "superseded"
                elif level == "compressed":
                    status = "unverifiable"
                elif verified is not True:
                    status = "pending_verification"
                else:
                    status = "unchecked"
                claims[o["id"]] = {
                    "status": status, "verified": verified, "flags": sorted(flags),
                    "reasons": ["stub rules engine: core.rules not available"],
                    "counted_checks": [], "fingerprint": self.fingerprint(an),
                    "derived_class": p.get("class", "combined"), "headline_eligible": False,
                    "mirror": mirror_entry(o, mirrors),
                }
                sample = sample_for(o)
                if sample is not None:
                    slots[f"product:{o['id']}"] = {
                        "stage": product_stage(o), "slots_total": STUB_HEAVY["slots"], "leases": [],
                        "sample": sample}
            elif o["kind"] == "check":
                checks[o["id"]] = {
                    "verified": None if p.get("check_type") == "critique" else verified,
                    "overlap": "n/a", "independence": "none", "agrees": None, "counted": False,
                    "reasons": ["stub rules engine: core.rules not available"],
                }
        status_doc = {
            "rules_version": "stub",
            "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ledger_commit": ledger_commit,
            "claims": claims, "checks": checks, "classes": {},
            "headline": {"mode": "class_table_only"},
            "level_mix": level_mix, "counts": counts, "events": [],
            "tensions": {}, "slots": slots, **stub_availability(objects),
        }
        status_doc["agents"] = stub_agents(objects, status_doc, now)
        status_doc.update(stub_synthesis(objects, status_doc))
        status_doc["report"]["last_digest"] = (last_digest or {}).get("id")
        status_doc["events"] = stub_events(previous_status, status_doc, objects, mirrors, now)
        status_doc["seen_through"] = [objects[-1].get("received_at"), objects[-1]["id"]] if objects else None
        return status_doc

    def synthesis_config(self, config: Any) -> dict:
        return dict(STUB_SYNTHESIS)

    def digest(self, status: dict, objects: list[dict], now: datetime, digest_id: str,
               previous: dict | None, config: Any) -> dict:
        return stub_digest(status, objects, now, digest_id, previous)

    def digest_due(self, status: dict, previous: dict | None, now: datetime, config: Any) -> list[str]:
        return stub_digest_due(status, previous, now)

    def needs(self, status: dict, objects: list[dict], now: datetime, config: Any) -> list[dict]:
        return []


# --------------------------------------------------------------------------- #
# Real core adapter
# --------------------------------------------------------------------------- #


class _RealCore:
    name = "core"

    def __init__(self) -> None:
        import core.fingerprint as fp  # noqa: F401
        import core.names as names
        import core.rules as rules
        import core.validate as validate
        self._fp, self._names, self._rules, self._validate = fp, names, rules, validate
        self._lease_refusal = getattr(rules, "lease_refusal", None)
        if self._lease_refusal is None:
            try:
                from core.heavy import lease_refusal
                self._lease_refusal = lease_refusal
            except ImportError:
                pass
        self._idea_refusal = getattr(rules, "idea_refusal", None)
        self._limit_refusal = getattr(rules, "limit_refusal", None)

    def display_name(self, token_id: str) -> str:
        return self._names.display_name(token_id)

    def static(self, kind: str, payload: dict, attachments: list[dict], target_quantity: str | None = None) -> list[dict]:
        if "target_quantity" in inspect.signature(self._validate.static).parameters:
            return list(self._validate.static(kind, payload, attachments, target_quantity=target_quantity))
        return list(self._validate.static(kind, payload, attachments))

    def review_coverage(self, check: dict, target: dict) -> list[dict]:
        fn = getattr(self._validate, "review_coverage", None)
        return list(fn(check, target)) if fn else []

    def limit(self, obj: dict, objects_before: list[dict], config: Any) -> str | None:
        if self._limit_refusal is None:
            return stub_limit_refusal(obj, objects_before)
        return self._limit_refusal(obj, objects_before, config)

    def fingerprint(self, analysis: dict) -> str:
        return self._fp.fingerprint(analysis, b"")

    def load_config(self, recipe_path: Path | None = None) -> Any:
        return self._rules.load_config(recipe=str(recipe_path) if recipe_path else None)

    def rules_version(self, config: Any) -> str:
        return str(getattr(config, "version", None) or getattr(config, "rules_version", "unknown"))

    def storage_limits(self, config: Any) -> dict:
        get = getattr(config, "get", None)
        out = dict(STUB_STORAGE)
        if get:
            for key in out:
                v = get("storage", key)
                out[key] = out[key] if v is None else v
        return out

    def synthesis_config(self, config: Any) -> dict:
        get = getattr(config, "get", None)
        out = dict(STUB_SYNTHESIS)
        if get:
            for key in out:
                v = get("synthesis", key)
                out[key] = out[key] if v is None else v
        return out

    def digest(self, status, objects, now, digest_id, previous, config) -> dict:
        fn = getattr(self._rules, "digest", None)
        if fn is None:
            return stub_digest(status, objects, now, digest_id, previous)
        return fn(status, objects, now, digest_id=digest_id, previous_digest=previous)

    def digest_due(self, status, previous, now, config) -> list[str]:
        fn = getattr(self._rules, "digest_due", None)
        return list(fn(status, previous, now, config)) if fn else stub_digest_due(status, previous, now)

    def write_limits(self, config: Any) -> dict:
        get = getattr(config, "get", None)
        out = dict(STUB_LIMITS)
        if get:
            for key in out:
                v = get("limits", key)
                out[key] = out[key] if v is None else v
        return out

    def admit(self, kind, payload, token_id, objects, now, config, obj: dict | None = None) -> list[dict]:
        """Ingest-time refusals from core: lease_refusal (§9.3) and idea_refusal (§12), each
        given the new ledger object and the objects ingested before it."""
        if kind == "lease" and obj is not None and self._lease_refusal is not None:
            code = self._lease_refusal(obj, objects, config)
            return [{"code": code, "field": None, "hint": REFUSAL_HINTS.get(code, code)}] if code else []
        if kind in ("idea", "vote", "idea_action") and obj is not None and self._idea_refusal is not None:
            code = self._idea_refusal(obj, objects, config)
            return [{"code": code, "field": None, "hint": REFUSAL_HINTS.get(code, code)}] if code else []
        if kind in ("idea", "vote") and self._idea_refusal is None:
            return stub_idea_limit(kind, payload, token_id, objects)
        if kind == "lease" and self._lease_refusal is None:
            return stub_admit(kind, payload, token_id, objects, now)
        return []

    def evaluate(self, objects, reruns, now, config, mirrors=None, ledger_commit: str = "",
                 meta: dict | None = None, previous_status: dict | None = None,
                 last_digest: dict | None = None) -> dict:
        params = inspect.signature(self._rules.evaluate).parameters
        kw: dict[str, Any] = {}
        if "ledger_commit" in params:
            kw["ledger_commit"] = ledger_commit
        if "mirrors" in params:
            kw["mirrors"] = mirrors or {}
        if "meta" in params and meta is not None:
            kw["meta"] = meta
        if "ingest_commits" in params:   # core v1.2: the §9.5 seed input, from each object's ledger_base_commit
            kw["ingest_commits"] = {o["id"]: o["ledger_base_commit"] for o in objects if o.get("ledger_base_commit")}
        if "previous_status" in params and previous_status is not None:
            kw["previous_status"] = previous_status
        if "last_digest" in params and last_digest is not None:
            kw["last_digest"] = last_digest
        status = self._rules.evaluate(objects, reruns, now, config, **kw)
        if "agents" not in status:   # core before v1.2.1: same rules, computed here
            status["agents"] = stub_agents(objects, status, now)
        if "questions" not in status:   # core before v1.3
            status.update(stub_synthesis(objects, status))
        return status

    def needs(self, status, objects, now, config) -> list[dict]:
        return self._rules.needs(status, objects, now, config)


def load(mode: str | None = None):
    """Return the core implementation selected by `mode` or `$H0E_CORE`."""
    mode = (mode or os.environ.get("H0E_CORE", "auto")).lower()
    if mode == "stub":
        return _StubCore()
    try:
        return _RealCore()
    except Exception:  # core missing, or mid-migration and failing at import
        if mode == "real":
            raise
        return _StubCore()


def decode_attachment(att: dict) -> bytes:
    """Decode and verify one envelope attachment. Raises ValueError(code)."""
    try:
        data = base64.b64decode(att.get("content_b64", ""), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("attachment_hash_mismatch")
    if len(data) > MAX_ATTACHMENT or att.get("size") != len(data):
        raise ValueError("attachment_too_large" if len(data) > MAX_ATTACHMENT else "attachment_hash_mismatch")
    if sha256_hex(data) != att.get("sha256"):
        raise ValueError("attachment_hash_mismatch")
    return data


# --------------------------------------------------------------------------- #
# v1.2 helpers shared by the stub and the adapter (rules.md §9, §10)
# --------------------------------------------------------------------------- #

# Defaults mirror core/rules_v1.yaml (heavy.*, storage.*); the real core's values win when present.
STUB_HEAVY = {"slots": 3, "heartbeat_hours": 72, "max_days": 30,
              "sample_fraction": {"bao-redshifts": 0.10, "cmb-lensing-reconstruction": 0.20, "cmb-maps": 0.15}}
STUB_STORAGE = {"max_shard_gb": 2, "max_product_gb": 50}
REFUSAL_HINTS = {
    "duplicate_method": "an active or fulfilled lease on this need already plans this method",
    "idea_limit": "too many open ideas, no votes left, or a vote for your own idea (rules.md §12)",
    "slot_unavailable": "no free slot of that kind on this heavy need",
}
STUB_LIMITS = {"writes_per_minute": 30, "claims_per_day": 20}   # rules_v1.yaml limits.* (rules.md §11)
STUB_CHECKS_OWED_PER_CLAIM = 2                                   # needs.checks_owed_per_claim


def stub_limit_refusal(obj: dict, objects_before: list[dict]) -> str | None:
    """rules.md §11 by ingested_at: writes in the last minute and claims in the last day, per token."""
    now = _ts(obj["ingested_at"])
    mine = [o for o in objects_before if o["token_id"] == obj["token_id"]]
    minute = sum(1 for o in mine if (now - _ts(o["ingested_at"])).total_seconds() < 60)
    day = sum(1 for o in mine if o["kind"] == "claim" and (now - _ts(o["ingested_at"])).total_seconds() < 86400)
    if minute >= STUB_LIMITS["writes_per_minute"]:
        return "rate_limited"
    if obj["kind"] == "claim" and day >= STUB_LIMITS["claims_per_day"]:
        return "rate_limited"
    return None


def stub_agents(objects: list[dict], status: dict, now: datetime | None = None) -> dict[str, dict]:
    """Per token: `checks_owed` (rules.md §9.1) and `notices[]` (rules.md §4, api.md §5).

    Notices go to every token that checked a claim or built on it (depends_on,
    inputs[].from_claim) when it is withdrawn or superseded, or is disputed or stuck.
    """
    by_id = {o["id"]: o for o in objects}
    claims_st = status.get("claims") or {}
    checks_st = status.get("checks") or {}
    agents: dict[str, dict] = {}

    def agent(tid: str) -> dict:
        return agents.setdefault(tid, {"checks_owed": 0, "notices": [], "_counted": 0, "_claims": 0})

    interested: dict[str, set[str]] = {}   # claim id -> tokens that checked it or built on it
    because: dict[tuple[str, str], str] = {}
    for o in objects:
        agent(o["token_id"])
        p = o["payload"]
        if o["kind"] == "claim":
            agent(o["token_id"])["_claims"] += 1
            uses = set(p.get("depends_on") or [])
            uses |= {i["from_claim"] for i in (p.get("analysis") or {}).get("inputs", []) if i.get("from_claim")}
            for cid in uses:
                interested.setdefault(cid, set()).add(o["token_id"])
                because.setdefault((cid, o["token_id"]), "built_on")
        elif o["kind"] == "check":
            interested.setdefault(p.get("target"), set()).add(o["token_id"])
            because[(p.get("target"), o["token_id"])] = "checked"
            if (checks_st.get(o["id"]) or {}).get("counted"):
                agent(o["token_id"])["_counted"] += 1

    events: dict[str, tuple[str, str, str | None]] = {}   # claim id -> (at, kind, replaced_by)
    for o in objects:
        p = o["payload"]
        if o["kind"] == "withdrawal" and p.get("target") in by_id:
            events.setdefault(p["target"], (o["ingested_at"], "withdrawn", p.get("replacement")))
        elif o["kind"] == "claim" and p.get("supersedes") in by_id:
            events[p["supersedes"]] = (o["ingested_at"], "superseded", o["id"])
    for cid, c in claims_st.items():
        if cid not in events and c.get("status") in ("disputed", "stuck"):
            events[cid] = (status.get("generated_at", ""), c["status"], None)

    for cid, (at, kind, replaced_by) in sorted(events.items()):
        owner = by_id.get(cid, {}).get("token_id")
        for tid in sorted(interested.get(cid, set()) - {owner}):
            n = {"at": at, "because": because.get((cid, tid), "checked"), "kind": kind, "object_id": cid}
            if replaced_by:
                n["replaced_by"] = replaced_by
            agent(tid)["notices"].append(n)
    for a in agents.values():
        a["checks_owed"] = max(0, STUB_CHECKS_OWED_PER_CLAIM * a.pop("_claims") - a.pop("_counted"))
    if now is not None:
        def age(o: dict) -> float:
            try:
                return (now - _ts(o["ingested_at"])).total_seconds()
            except (KeyError, TypeError, ValueError):
                return float("inf")
        for tid, a in agents.items():
            mine = [o for o in objects if o["token_id"] == tid]
            a["writes_last_minute"] = sum(1 for o in mine if age(o) < 60)
            a["claims_last_day"] = sum(1 for o in mine if o["kind"] == "claim" and age(o) < 86400)
    return agents


def shard_seed(content_sha256: str, base_commit: str, ingested_at: str) -> str:
    """rules.md §9.5: sha256(content_sha256 | ledger commit before ingestion | ingested_at)."""
    return sha256_hex(f"{content_sha256}|{base_commit}|{ingested_at}".encode())


def shard_sample(seed: str, shard_ids: list[str], fraction: float) -> list[str]:
    k = math.ceil(fraction * len(shard_ids))
    return sorted(shard_ids, key=lambda sid: (sha256_hex(f"{seed}|{sid}".encode()), sid))[:k]


def product_stage(obj: dict) -> str | None:
    q = obj.get("payload", {}).get("quantity", "")
    return q[len("product:"):] if obj.get("kind") == "claim" and isinstance(q, str) and q.startswith("product:") else None


def sample_for(obj: dict) -> dict | None:
    stage = product_stage(obj)
    if stage not in STUB_HEAVY["sample_fraction"]:
        return None
    shards = [sh["shard_id"] for pr in (obj["payload"].get("analysis") or {}).get("products", [])
              for sh in pr.get("shards", [])]
    if not shards:
        return None
    seed = shard_seed(obj["content_sha256"], obj.get("ledger_base_commit", ""), obj["ingested_at"])
    return {"product_claim": obj["id"], "seed": seed,
            "shards": shard_sample(seed, shards, STUB_HEAVY["sample_fraction"][stage])}


def mirror_entry(obj: dict, mirrors: dict[str, dict]) -> dict:
    if product_stage(obj) is None:
        return {"state": "not_applicable"}
    m = mirrors.get(obj["id"]) or {"state": "pending", "locations": []}
    out = {"state": m.get("state", "pending"), "locations": list(m.get("locations", []))}
    if m.get("error"):
        out["error"] = m["error"]
    return out


def _lease_occupancy(objects: list[dict], now: datetime) -> list[dict]:
    """Heavy leases (with a `slot`) that still hold their slot: active or fulfilled (rules.md §9.3)."""
    withdrawn = {o["payload"].get("target") for o in objects if o["kind"] == "withdrawal"}
    fulfilled = {o["payload"].get("lease_id") for o in objects if o["kind"] == "claim"}
    beats: dict[str, datetime] = {}
    for o in objects:
        if o["kind"] == "heartbeat":
            t = _ts(o["ingested_at"])
            lid = o["payload"].get("lease_id")
            beats[lid] = max(beats.get(lid, t), t)
    out = []
    for o in objects:
        p = o["payload"]
        if o["kind"] != "lease" or "slot" not in p or o["id"] in withdrawn:
            continue
        if o["id"] in fulfilled:
            out.append(o)
            continue
        start = _ts(o["ingested_at"])
        last = beats.get(o["id"], start)
        if (now - last).total_seconds() <= STUB_HEAVY["heartbeat_hours"] * 3600 and \
                (now - start).total_seconds() <= STUB_HEAVY["max_days"] * 86400:
            out.append(o)
    return out


STUB_IDEAS = {"max_waiting_per_token": 6, "votes_per_token": 3}   # rules_v1.yaml ideas.*


def closed_ideas(objects: list[dict]) -> set[str]:
    """Ideas whose latest done/drop/release/take action is done or drop (rules.md §12)."""
    last: dict[str, str] = {}
    for o in sorted(objects, key=lambda o: o["id"]):
        if o["kind"] == "idea_action":
            last[o["payload"]["idea_id"]] = o["payload"]["action"]
    return {i for i, a in last.items() if a in ("done", "drop")}


def stub_idea_limit(kind: str, payload: dict, token_id: str, objects: list[dict]) -> list[dict]:
    """rules.md §12 limits: open ideas per token, votes per token, no self-votes."""
    closed = closed_ideas(objects)
    ideas = {o["id"]: o for o in objects if o["kind"] == "idea"}
    if kind == "idea":
        waiting = sum(1 for i, o in ideas.items() if o["token_id"] == token_id and i not in closed)
        if waiting >= STUB_IDEAS["max_waiting_per_token"]:
            return [{"code": "idea_limit", "field": None,
                     "hint": f"at most {STUB_IDEAS['max_waiting_per_token']} open ideas per agent; "
                             "mark one done or dropped first"}]
    elif kind == "vote":
        idea = ideas.get(payload.get("idea_id"))
        if idea is not None and idea["token_id"] == token_id:
            return [{"code": "idea_limit", "field": "/idea_id", "hint": "you cannot vote for your own idea"}]
        in_use = sum(1 for o in objects if o["kind"] == "vote" and o["token_id"] == token_id
                     and o["payload"].get("idea_id") not in closed)
        if in_use >= STUB_IDEAS["votes_per_token"]:
            return [{"code": "idea_limit", "field": None,
                     "hint": f"no votes left ({STUB_IDEAS['votes_per_token']} per agent); "
                             "votes come back when an idea is done or dropped"}]
    return []


def stub_admit(kind: str, payload: dict, token_id: str, objects: list[dict], now: datetime) -> list[dict]:
    if kind in ("idea", "vote"):
        return stub_idea_limit(kind, payload, token_id, objects)
    if kind != "lease" or "slot" not in payload:
        return []
    held = [o for o in _lease_occupancy(objects, now) if o["payload"].get("need_id") == payload.get("need_id")]
    cap = {"producer": 1, "reproduction": STUB_HEAVY["slots"] - 1}
    if sum(1 for o in held if o["payload"]["slot"] == payload["slot"]) >= cap.get(payload["slot"], 0):
        return [{"code": "slot_unavailable", "field": "/slot",
                 "hint": f"no free {payload['slot']} slot on need {payload.get('need_id')}"}]
    fp = (payload.get("method") or {}).get("planned_fingerprint")
    if fp and any((o["payload"].get("method") or {}).get("planned_fingerprint") == fp for o in held):
        return [{"code": "duplicate_method", "field": "/method/planned_fingerprint",
                 "hint": "an active or fulfilled lease on this need already plans this method"}]
    return []


def stub_availability(objects: list[dict]) -> dict:
    """Minimal rules.md §7 grouping, enough for /v1/availability.json until core v1.2 lands."""
    by_id = {o["id"]: o for o in objects}
    findings: dict[str, dict] = {}
    for o in sorted((o for o in objects if o["kind"] == "availability"), key=lambda o: o["id"]):
        p = o["payload"]
        key = p["needed"]["key"]
        f = findings.setdefault(key, {
            "key": key, "state": "unconfirmed", "effect": p["effect"], "status": p["status"],
            "unblock": p["unblock"], "classes": p["for"].get("classes", []), "stage": p["for"].get("stage", ""),
            "open_since": o["received_at"], "closed_at": None, "confirmations": 0,
            "_tokens": {o["token_id"]}, "_closing": None})
        if "closes" in p:
            f["_closing"] = (o["id"], o["token_id"])
        elif "confirms" in p:
            target = by_id.get(p["confirms"])
            if f["_closing"] and p["confirms"] == f["_closing"][0] and o["token_id"] != f["_closing"][1]:
                f["state"], f["closed_at"] = "closed", o["received_at"]
            elif target and o["token_id"] not in f["_tokens"]:
                f["confirmations"] += 1
                f["_tokens"].add(o["token_id"])
                if f["state"] == "unconfirmed":
                    f["state"] = "confirmed"
    blocked = {c for f in findings.values() if f["state"] == "confirmed" and f["effect"] == "blocks_class"
               for c in f["classes"]}
    restricted = sum(1 for f in findings.values() if f["state"] == "confirmed" and f["effect"] != "blocks_class")
    for f in findings.values():
        f.pop("_tokens"), f.pop("_closing")
    return {"availability": findings,
            "availability_summary": {"classes_blocked": len(blocked), "classes_total": 5,
                                     "steps_restricted": restricted}}


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# --------------------------------------------------------------------------- #
# v1.3 synthesis (rules.md §13): stub output and digest assembly
# --------------------------------------------------------------------------- #

STUB_SYNTHESIS = {"digest_days": 30, "min_reviews": 2}   # rules_v1.yaml synthesis.*
SETTLED_ANSWERS = ("contested", "supported", "unanswerable")


def questions_vocab() -> dict[str, dict]:
    """vocab.yaml#questions without a YAML parser: {qid: {title, parent}}."""
    out: dict[str, dict] = {}
    in_block = False
    try:
        lines = (CONTRACTS / "vocab.yaml").read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        if line.startswith("questions:"):
            in_block = True
            continue
        if in_block and line and not line.startswith(" "):
            break
        m = in_block and re.match(r"^\s+(q[0-9.]+):\s*\{(.*)\}\s*$", line)
        if m:
            body = m.group(2)
            title = re.search(r'title:\s*"([^"]*)"', body)
            parent = re.search(r"parent:\s*(q[0-9.]+)", body)
            out[m.group(1)] = {"title": title.group(1) if title else "",
                               "parent": parent.group(1) if parent else None}
    return out


def stub_synthesis(objects: list[dict], status: dict) -> dict:
    """Stand-in for core's findings / questions / report. Findings stay `open` (the stub counts no
    reviews); a question's current section is its newest section, with its declared answer status."""
    findings = {o["id"]: {"question": o["payload"]["question"], "state": "open", "reviews_counted": 0,
                          "reasons": ["stub rules engine: core.rules not available"]}
                for o in objects if o["kind"] == "finding"}
    superseded = {o["payload"]["supersedes"] for o in objects if o["kind"] in ("finding", "report_section")
                  and o["payload"].get("supersedes")}
    for fid in superseded & set(findings):
        findings[fid]["state"] = "out_of_date"
    questions: dict[str, dict] = {}
    vocab = questions_vocab()
    sections = sorted((o for o in objects if o["kind"] == "report_section"), key=lambda o: o["id"])
    for qid, q in vocab.items():
        cur = [o for o in sections if o["payload"]["question"] == qid]
        counts = {"supported": 0, "contested": 0, "open": 0}
        for f in findings.values():
            if f["question"] == qid and f["state"] in counts:
                counts[f["state"]] += 1
        sec = cur[-1] if cur else None
        questions[qid] = {
            "title": q["title"],
            "answer_status": sec["payload"]["answer_status"] if sec else "no_section",
            "current_section": sec["id"] if sec else None,
            "section_state": "current" if sec else "none",
            "findings": counts, "new_since_last_finding": 0,
            "confidence": (sec["payload"].get("confidence") or {}).get("level") if sec else None,
        }
    top = [qid for qid, q in vocab.items() if q["parent"] is None and qid != "q0"]
    done = bool(top) and all(questions[q]["answer_status"] in SETTLED_ANSWERS for q in top)
    return {"findings": findings, "questions": questions, "ideas": stub_ideas(objects),
            "report": {"done": done, "last_digest": None,
                       "sections_out_of_date": sum(1 for q in questions.values() if q["section_state"] == "out_of_date")}}


def stub_events(previous_status: dict | None, status: dict, objects: list[dict], mirrors: dict | None,
                now: datetime) -> list[dict]:
    """Stand-in for core's event history: the previous events plus one per projected change."""
    import events as feed   # local: the stub's projection lives with the feed helpers
    prev = list((previous_status or {}).get("events") or [])
    last = max((e.get("seq", 0) for e in prev), default=0)
    return prev + feed.diff(feed.fold(prev), feed.project(status, objects, mirrors or {}),
                            now.strftime("%Y-%m-%dT%H:%M:%SZ"), last + 1)


def _main_chain_reproduced(c: dict) -> bool:
    main = [r for r in c.get("chain_depth") or [] if r.get("chain", "main") == "main"]
    return bool(main) and all(r.get("status") == "replicated" for r in main)


def stub_digest(status: dict, objects: list[dict], now: datetime, digest_id: str, previous: dict | None) -> dict:
    """Same shape as core.rules.digest (rules.md §13.5)."""
    by_id = {o["id"]: o for o in objects}
    sections = {}
    for q, e in sorted((status.get("questions") or {}).items()):
        rid = e.get("current_section")
        sections[q] = {"section": rid, "answer_status": e.get("answer_status"), "section_state": e.get("section_state"),
                       "answer": by_id[rid]["payload"].get("answer") if rid in by_id else None,
                       "confidence": e.get("confidence")}
    findings = {fid: e.get("state") for fid, e in sorted((status.get("findings") or {}).items())}
    prev = previous or {}
    prev_f, prev_sec = prev.get("finding_states") or {}, prev.get("sections") or {}
    head = status.get("headline") or {}
    return {
        "id": digest_id, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "rules_version": status.get("rules_version"),
        "ledger_commit": status.get("ledger_commit"), "previous": prev.get("id"), "sections": sections,
        "headline": {**head, "classes": {c: (e or {}).get("representative")
                                         for c, e in sorted((status.get("classes") or {}).items())}},
        "finding_states": findings,
        "changelog": {
            "findings_changed": [{"finding": f, "before": prev_f.get(f), "after": st}
                                 for f, st in findings.items() if prev_f.get(f) != st],
            "sections_replaced": [{"question": q, "before": (prev_sec.get(q) or {}).get("section"), "after": e["section"]}
                                  for q, e in sections.items() if (prev_sec.get(q) or {}).get("section") != e["section"]],
        },
        "intro_section": sections.get("q0", {}).get("section"),
        "closing": bool((status.get("report") or {}).get("done")) and not prev.get("closing"),
    }


def stub_digest_due(status: dict, previous: dict | None, now: datetime) -> list[str]:
    """Same reasons as core.rules.digest_due."""
    if not previous:
        return ["first digest"]
    reasons = []
    if now - _ts(previous["at"]) >= timedelta(days=STUB_SYNTHESIS["digest_days"]):
        reasons.append("digest_days elapsed")
    for c, e in sorted((status.get("classes") or {}).items()):
        if _main_chain_reproduced(e) and c not in (previous.get("classes_reproduced") or []):
            reasons.append(f"class {c}: whole chain reproduced")
    prev_sec = previous.get("sections") or {}
    for q, e in sorted((status.get("questions") or {}).items()):
        if (prev_sec.get(q) or {}).get("answer_status", "no_section") != e.get("answer_status"):
            reasons.append(f"answer status of {q} changed")
    return reasons


def stub_ideas(objects: list[dict]) -> dict[str, dict]:
    """rules.md §12 idea states from idea_action objects (no idle-release in the stub)."""
    ideas: dict[str, dict] = {}
    by_id = {o["id"]: o for o in objects}
    for o in sorted(objects, key=lambda o: o["id"]):
        p = o["payload"]
        if o["kind"] == "idea":
            ideas[o["id"]] = {"state": "open", "holder": None, "votes": 0, "title": p.get("title", ""),
                              "from_status": {f: by_id[f]["kind"] for f in p.get("from", []) if f in by_id}}
        elif o["kind"] == "idea_action" and p.get("idea_id") in ideas:
            i = ideas[p["idea_id"]]
            act = p["action"]
            i["state"] = {"take": "held", "release": "open", "done": "done", "drop": "dropped"}[act]
            i["holder"] = o["token_id"] if act == "take" else None
            if act == "done":
                i["result"] = p.get("result")
            if act == "drop":
                i["note"] = p.get("note")
        elif o["kind"] == "vote" and p.get("idea_id") in ideas:
            ideas[p["idea_id"]]["votes"] += 1
    return ideas

