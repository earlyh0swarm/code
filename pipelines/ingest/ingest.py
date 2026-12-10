#!/usr/bin/env python3
"""Ingest pipeline (WS3): inbox envelopes -> immutable ledger objects.

Contracts: api.md §1, §3 (status file, error codes), §4 (ledger layout),
§6 (core interface), §7 (reruns); rules.md §1.

The pipeline works on two directories:

  inbox root   contains inbox/<token_id>/<submission_id>.json
  ledger root  contains ledger/, status/, reruns/   (api.md §4)

In Actions both are git checkouts. Locally (`dry-run`) they are temp
folders. The only GitHub-specific parts are rerun dispatch and artifact
collection, which go through `reruns.LocalReruns` or `reruns.GitHubReruns`.

Subcommands
  run         ingest the inbox into the ledger (optionally one git commit)
  dispatch    dispatch the reruns listed by `run --dispatch-out` (after push)
  dry-run     copy a folder of envelopes into a temp inbox and ingest it into
              a fresh temp ledger, using a local reruns folder
  init-ledger create an empty ledger tree (meta.json, revoked.json)
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))  # code repo root, for `core`

import core_bridge  # noqa: E402
from core_bridge import canonical_json, decode_attachment, sha256_hex  # noqa: E402
from reruns import GitHubReruns, LocalReruns  # noqa: E402

KIND_PREFIX = {
    "availability": "a", "check": "k", "claim": "c", "finding": "f", "heartbeat": "h", "idea": "i",
    "idea_action": "x", "lease": "l", "message": "m", "observation": "o", "prereg": "p",
    "report_section": "r", "vote": "v", "withdrawal": "w",
}
NULL_COMMIT = "0" * 40   # base commit of a ledger that is not a git checkout (dry runs)


def kind_dir(kind: str) -> str:
    """api.md §4: ledger/<kind>s/ (so `availabilitys`; see CHANGES-PROPOSED)."""
    return f"{kind}s"
PREFIX_KIND = {v: k for k, v in KIND_PREFIX.items()}
MEDIA_TYPES = {
    "application/json", "application/yaml", "text/csv", "text/markdown",
    "text/plain", "text/x-python", "text/x-shellscript",
}
ENVELOPE_KEYS = {"schema_version", "submission_id", "token_id", "received_at", "kind", "payload", "attachments",
                 "model"}   # v1.3.5: optional self-reported model, copied onto ledger objects as agent_model
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
TOKEN_ID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
OBJECT_ID_RE = re.compile(r"^[ckpoiwlvahmxfr][0-9]{4,}$")
CITATION_RE = re.compile(r"\[([a-z][0-9]{4,})\]")   # report sections cite findings as [fNNNN]
CHECK_TARGETS = {"review": "f", "fidelity": "r", "clarity": "r"}   # v1.3; anything else: claim or observation
DOC_URL = "contracts/api.md#error-codes"

MAX_RERUN_ATTEMPTS = 2           # api.md §7: a timed-out run may be retried once
RERUN_STALE_AFTER = timedelta(hours=6)  # no artifact by then: treat the dispatch as lost


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def write_json(path: Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


class Defer(Exception):
    """Over a write limit (rules.md §11): leave the envelope in the inbox for a later run."""


class Reject(Exception):
    def __init__(self, code: str, field: str | None, hint: str):
        super().__init__(code)
        self.error = {"code": code, "field": field, "hint": hint, "doc_url": DOC_URL}


# --------------------------------------------------------------------------- #
# Ledger state
# --------------------------------------------------------------------------- #


@dataclass
class Ledger:
    root: Path
    objects: dict[str, dict] = field(default_factory=dict)      # id -> object
    by_sid: dict[str, str] = field(default_factory=dict)        # submission_id -> id
    by_content: dict[tuple, str] = field(default_factory=dict)  # (token_id, content_sha256) -> id
    by_config: dict[tuple, str] = field(default_factory=dict)   # (token, kind, config sha, target) -> id
    next_num: dict[str, int] = field(default_factory=dict)      # kind -> next number
    revoked: set[str] = field(default_factory=set)
    meta: dict = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path) -> "Ledger":
        led = cls(root=root)
        led.meta = read_json(root / "ledger" / "meta.json", {}) or {}
        led.revoked = set((read_json(root / "ledger" / "revoked.json", {}) or {}).get("token_ids", []))
        for kind in KIND_PREFIX:
            led.next_num[kind] = 1
            d = root / "ledger" / kind_dir(kind)
            if d.is_dir():
                for p in sorted(d.glob("*.json")):
                    led.add(read_json(p))
        return led

    def add(self, obj: dict) -> None:
        oid = obj["id"]
        self.objects[oid] = obj
        self.by_sid[obj["submission_id"]] = oid
        # v1.3.10: per token. Two tokens' identical payloads (e.g. leases of the same need) are not duplicates;
        # identical claims from different tokens are handled by core's fingerprints (rules.md §9).
        self.by_content[(obj["token_id"], obj["content_sha256"])] = oid
        cfg = config_hash(obj["kind"], obj["payload"])
        if cfg:
            # v1.3.11: the target is part of the key, so one config may be pre-registered once per checked claim
            self.by_config[(obj["token_id"], obj["kind"], cfg, (obj.get("payload") or {}).get("target"))] = oid
        kind = obj["kind"]
        self.next_num[kind] = max(self.next_num.get(kind, 1), int(oid[1:]) + 1)

    def peek(self, kind: str) -> str:
        return f"{KIND_PREFIX[kind]}{self.next_num.get(kind, 1):04d}"

    def allocate(self, kind: str) -> str:
        n = self.next_num.get(kind, 1)
        self.next_num[kind] = n + 1
        return f"{KIND_PREFIX[kind]}{n:04d}"

    def status_path(self, sid: str) -> Path:
        return self.root / "status" / f"{sid}.json"

    def rerun_path(self, oid: str) -> Path:
        return self.root / "reruns" / f"{oid}.json"

    def mirror_path(self, oid: str) -> Path:
        return self.root / "ledger" / "mirrors" / f"{oid}.json"


def config_hash(kind: str, payload: dict) -> str | None:
    if kind in ("claim", "check"):
        return ((payload.get("analysis") or {}).get("config") or {}).get("sha256")
    if kind == "prereg":
        return payload.get("config_sha256")
    return None


def content_sha256(kind: str, payload: dict, attachments: list[dict]) -> str:
    """sha256 over what the agent submitted, independent of token and submission id."""
    atts = sorted(({"media_type": a["media_type"], "name": a["name"], "sha256": a["sha256"]}
                   for a in attachments), key=lambda a: a["name"])
    return sha256_hex(canonical_json({"attachments": atts, "kind": kind, "payload": payload}))


def needs_rerun(obj: dict) -> bool:
    p = obj["payload"]
    if obj["kind"] not in ("claim", "check"):
        return False
    if obj["kind"] == "check" and p.get("check_type") == "critique":
        return False
    an = p.get("analysis")
    return isinstance(an, dict) and an.get("level") != "compressed" and "bundle" in an


# --------------------------------------------------------------------------- #
# Envelope checks
# --------------------------------------------------------------------------- #


def check_envelope(env: Any, token_dir: str, sid_file: str) -> None:
    if not isinstance(env, dict):
        raise Reject("schema_invalid", "", "envelope must be a JSON object")
    extra = set(env) - ENVELOPE_KEYS
    if extra:
        raise Reject("schema_invalid", "/" + sorted(extra)[0], "unknown envelope field")
    for key in ("schema_version", "submission_id", "token_id", "received_at", "kind", "payload", "attachments"):
        if key not in env:
            raise Reject("schema_invalid", f"/{key}", f"missing envelope field {key}")
    if env["schema_version"] != "1":
        raise Reject("schema_invalid", "/schema_version", "schema_version must be \"1\"")
    if env["submission_id"] != sid_file:
        raise Reject("schema_invalid", "/submission_id", "submission_id differs from the inbox file name")
    if env["token_id"] != token_dir:
        raise Reject("schema_invalid", "/token_id", "token_id differs from the inbox folder")
    try:
        parse_iso(env["received_at"])
    except (TypeError, ValueError):
        raise Reject("schema_invalid", "/received_at", "received_at must be an ISO 8601 date-time")
    if env["kind"] not in KIND_PREFIX:
        raise Reject("schema_invalid", "/kind", "unknown kind")
    if "model" in env and (not isinstance(env["model"], str) or len(env["model"]) > 80):
        raise Reject("schema_invalid", "/model", "model must be a string of at most 80 characters")
    if not isinstance(env["payload"], dict):
        raise Reject("schema_invalid", "/payload", "payload must be an object")
    atts = env["attachments"]
    if not isinstance(atts, list) or len(atts) > core_bridge.MAX_ATTACHMENTS:
        raise Reject("schema_invalid", "/attachments", "attachments must be a list of at most 8 items")
    names = set()
    for i, a in enumerate(atts):
        ptr = f"/attachments/{i}"
        if not isinstance(a, dict) or set(a) != {"name", "media_type", "size", "sha256", "content_b64"}:
            raise Reject("schema_invalid", ptr, "attachment needs exactly name, media_type, size, sha256, content_b64")
        if not isinstance(a["name"], str) or not NAME_RE.match(a["name"]) or a["name"] in names:
            raise Reject("schema_invalid", ptr + "/name", "attachment name invalid or repeated")
        names.add(a["name"])
        if a["media_type"] not in MEDIA_TYPES:
            raise Reject("schema_invalid", ptr + "/media_type", "media_type not allowed")
        if not isinstance(a["size"], int) or isinstance(a["size"], bool) or a["size"] > core_bridge.MAX_ATTACHMENT:
            raise Reject("attachment_too_large", ptr + "/size", "attachments are limited to 256 KB")
        if not isinstance(a["sha256"], str) or not re.match(r"^[0-9a-f]{64}$", a["sha256"]):
            raise Reject("schema_invalid", ptr + "/sha256", "sha256 must be 64 lowercase hex digits")


def check_targets(kind: str, payload: dict, token_id: str, led: Ledger) -> None:
    """Ingest-only reference checks (`target_unknown`)."""
    def need(ptr: str, oid: Any, prefixes: str, own: bool = False) -> None:
        obj = led.objects.get(oid) if isinstance(oid, str) else None
        if obj is None or oid[0] not in prefixes:
            raise Reject("target_unknown", ptr, f"{oid} is not a known object of the right kind")
        if own and obj["token_id"] != token_id:
            raise Reject("target_unknown", ptr, f"{oid} belongs to another agent")

    if kind == "check":
        need("/target", payload.get("target"), CHECK_TARGETS.get(payload.get("check_type"), "co"))
    elif kind == "finding":
        for i, ev in enumerate(payload.get("evidence") or []):
            need(f"/evidence/{i}/object_id", ev.get("object_id"), "ckoaf")
        for i, oid in enumerate(payload.get("contradicts") or []):
            need(f"/contradicts/{i}", oid, "f")
        if "supersedes" in payload:
            need("/supersedes", payload["supersedes"], "f")
    elif kind == "report_section":
        if "supersedes" in payload:
            need("/supersedes", payload["supersedes"], "r")
        for field in ("answer", "body_md", "dissent"):
            for oid in CITATION_RE.findall(payload.get(field) or ""):
                if oid[0] == "f":   # a non-finding citation is core's cites_non_finding
                    need(f"/{field}", oid, "f")
    elif kind == "withdrawal":
        need("/target", payload.get("target"), "ckpoifr", own=True)
        if "replacement" in payload:
            need("/replacement", payload["replacement"], "ck", own=True)
    elif kind == "vote":
        need("/idea_id", payload.get("idea_id"), "i")
    elif kind == "heartbeat":
        need("/lease_id", payload.get("lease_id"), "l", own=True)
    elif kind == "idea":
        for i, oid in enumerate(payload.get("from") or []):
            need(f"/from/{i}", oid, "".join(KIND_PREFIX.values()))
    elif kind == "idea_action":
        need("/idea_id", payload.get("idea_id"), "i")
        if "result" in payload:
            need("/result", payload["result"], "cko")
    elif kind == "message":
        if "about" in payload:
            need("/about", payload["about"], "".join(KIND_PREFIX.values()))
        if "reply_to" in payload:
            need("/reply_to", payload["reply_to"], "m")
    elif kind == "availability":
        for key in ("confirms", "closes"):
            if key in payload:
                need(f"/{key}", payload[key], "a")
    elif kind == "prereg":   # a prereg for a check must name a known claim or observation (seed run)
        if payload.get("target") is not None:
            need("/target", payload.get("target"), "co")
    elif kind == "observation":
        for i, oid in enumerate(payload.get("about") or []):
            need(f"/about/{i}", oid, "".join(KIND_PREFIX.values()))
        if "prereg_id" in payload:   # v1.3.22
            need("/prereg_id", payload["prereg_id"], "p", own=True)
    elif kind == "claim":
        if "supersedes" in payload:
            need("/supersedes", payload["supersedes"], "c", own=True)
        for i, dep in enumerate(payload.get("depends_on") or []):
            need(f"/depends_on/{i}", dep, "ckp")


# --------------------------------------------------------------------------- #
# Ingest run
# --------------------------------------------------------------------------- #


@dataclass
class RunResult:
    accepted: list[str] = field(default_factory=list)          # object ids
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (sid, code)
    processed: list[str] = field(default_factory=list)         # inbox-relative paths
    dispatch: list[str] = field(default_factory=list)          # object ids to dispatch after push
    mirror: list[str] = field(default_factory=list)            # product claims queued for mirroring
    deferred: list[str] = field(default_factory=list)          # sids over the write limits, kept in the inbox
    events: int = 0
    digest_due: bool = False
    rerun_updates: list[str] = field(default_factory=list)
    status_changes: int = 0
    committed: bool = False

    def summary(self) -> dict:
        return {
            "accepted": self.accepted, "committed": self.committed, "dispatch": self.dispatch,
            "mirror": self.mirror, "deferred": self.deferred, "events": self.events,
            "digest_due": self.digest_due,
            "processed": len(self.processed), "rejected": [list(r) for r in self.rejected],
            "rerun_updates": self.rerun_updates, "status_changes": self.status_changes,
        }


def list_inbox(inbox_root: Path) -> list[tuple[Path, str, str]]:
    base = inbox_root / "inbox" if (inbox_root / "inbox").is_dir() else inbox_root
    out = []
    for p in base.glob("*/*.json"):
        out.append((p, p.parent.name, p.stem))
    return out


def ingest(inbox_root: Path, ledger_root: Path, client: Any, now: datetime,
           core: Any = None, commit: bool = False, base_commit: str | None = None) -> RunResult:
    core = core or core_bridge.load()
    led = Ledger.load(ledger_root)
    # rules.md §9.5: the shard-sample seed uses the ledger commit from before this ingestion.
    base_commit = base_commit or ledger_head(ledger_root)
    config = core.load_config(recipe_path(led.meta.get("recipe")))
    deferred_tokens: dict[str, str] = {}   # token -> limit hit this run
    res = RunResult()
    statuses: dict[str, dict] = {}   # sid -> new status doc (written at the end)

    # Read and order envelopes: received_at, then submission_id.
    entries = []
    for path, token_dir, sid in list_inbox(inbox_root):
        try:
            env = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            env = None
        key = env.get("received_at", "") if isinstance(env, dict) and isinstance(env.get("received_at"), str) else ""
        entries.append((key, sid, token_dir, path, env))
    entries.sort(key=lambda e: (e[0], e[1]))

    for _, sid, token_dir, path, env in entries:
        rel = str(path.relative_to(inbox_root))
        res.processed.append(rel)
        try:
            valid_sid = str(uuid.UUID(sid)) == sid
        except ValueError:
            valid_sid = False
        if sid in led.by_sid:
            continue  # already ingested (an earlier run's inbox cleanup failed, or a replay)
        prior = statuses.get(sid) or read_json(led.status_path(sid))
        if prior and prior.get("token_id") != token_dir:
            # Another token already owns this submission id: never touch its status.
            res.rejected.append((sid, "duplicate_submission"))
            continue
        try:
            if env is None:
                raise Reject("schema_invalid", "", "envelope is not valid JSON")
            check_envelope(env, token_dir, sid)
            token_id, kind, payload, atts = env["token_id"], env["kind"], env["payload"], env["attachments"]
            if token_id in led.revoked:
                raise Reject("auth_revoked", None, "this token has been revoked")
            if token_id in deferred_tokens:
                # Keep each token's order: nothing after a deferred submission is ingested this run,
                # so a later post that refers to the deferred one is not rejected as target_unknown.
                raise Defer(deferred_tokens[token_id])
            blobs = {}
            for i, a in enumerate(atts):
                try:
                    blobs[a["sha256"]] = decode_attachment(a)
                except ValueError as e:
                    raise Reject(str(e), f"/attachments/{i}", "attachment content does not match its size or sha256")
            target = led.objects.get(payload.get("target")) if kind in ("check", "prereg") else None
            target_quantity = (target or {}).get("payload", {}).get("quantity") if target else None
            errs = core.static(kind, payload, atts, target_quantity=target_quantity)
            if errs:
                e = errs[0]
                raise Reject(e["code"], e.get("field"), e.get("hint", ""))
            check_targets(kind, payload, token_id, led)
            if kind == "check" and target is not None and target["kind"] == "finding":
                errs = core.review_coverage(payload, target["payload"])   # §13.2: a verdict on every cited item
                if errs:
                    e = errs[0]
                    raise Reject(e["code"], e.get("field"), e.get("hint", ""))
            # Ingest-time refusals that depend on ledger state (slot_unavailable, duplicate_method, idea_limit).
            provisional = {"id": led.peek(kind), "kind": kind, "token_id": token_id, "submission_id": sid,
                           "received_at": env["received_at"], "ingested_at": iso(now),
                           "ledger_base_commit": base_commit, "payload": payload}
            if "model" in env:
                provisional["agent_model"] = env["model"]
            before = [led.objects[k] for k in sorted(led.objects)]
            errs = core.admit(kind, payload, token_id, before, now, config, obj=provisional)
            if errs:
                e = errs[0]
                raise Reject(e["code"], e.get("field"), e.get("hint", ""))
            csha = content_sha256(kind, payload, atts)
            if (token_id, csha) in led.by_content:
                raise Reject("duplicate_submission", None, f"you already posted the same content as {led.by_content[(token_id, csha)]}")
            cfg = config_hash(kind, payload)
            ckey = (token_id, kind, cfg, payload.get("target"))
            # A claim that supersedes this token's own earlier claim may reuse its config (and its prereg):
            # e.g. a code fix that leaves the config unchanged (overnight seed run).
            superseding = kind == "claim" and isinstance(payload.get("supersedes"), str) \
                and led.by_config.get(ckey) == payload.get("supersedes")
            if cfg and ckey in led.by_config and not superseding:
                raise Reject("duplicate_config", None,
                             f"same token, kind, config hash and target as {led.by_config[ckey]}")
            # rules.md §11: ingest is authoritative. Over the limit -> leave it in the inbox for a later run.
            if core.limit(provisional, before, config) == "rate_limited":
                over = "limits.writes_per_minute or limits.claims_per_day"
                deferred_tokens[token_id] = over
                raise Defer(over)
        except Defer as d:
            res.processed.remove(rel)
            res.deferred.append(sid)
            statuses[sid] = {"submission_id": sid, "token_id": token_dir, "state": "queued",
                             "error": {"code": "rate_limited", "field": None, "doc_url": DOC_URL,
                                       "hint": f"over {d.args[0]}; deferred to a later ingest run, not dropped"}}
            continue
        except Reject as r:
            res.rejected.append((sid, r.error["code"]))
            if valid_sid:
                statuses[sid] = {"submission_id": sid, "token_id": token_dir, "state": "rejected", "error": r.error}
            continue

        oid = led.allocate(kind)
        att_records = []
        for a in atts:
            apath = ledger_root / "ledger" / "attachments" / a["sha256"]
            if not apath.exists():
                apath.parent.mkdir(parents=True, exist_ok=True)
                apath.write_bytes(blobs[a["sha256"]])
            att_records.append({"media_type": a["media_type"], "name": a["name"],
                                "path": f"ledger/attachments/{a['sha256']}",
                                "sha256": a["sha256"], "size": a["size"]})
        obj = {
            "id": oid, "kind": kind, "token_id": token_id,
            "agent_name": core.display_name(token_id),
            **({"agent_model": env["model"]} if "model" in env else {}),
            "submission_id": sid, "received_at": env["received_at"], "ingested_at": iso(now),
            "ledger_base_commit": base_commit,
            "content_sha256": csha, "payload": payload, "attachments": att_records,
        }
        opath = ledger_root / "ledger" / kind_dir(kind) / f"{oid}.json"
        if opath.exists():
            raise RuntimeError(f"refusing to overwrite immutable ledger object {oid}")
        write_json(opath, obj)
        led.add(obj)
        res.accepted.append(oid)
        statuses[sid] = {"submission_id": sid, "token_id": token_id, "state": "ingested", "object_id": oid}
        if kind == "heartbeat":
            record_handover(led, statuses, obj)
        if core_bridge.product_stage(obj) is not None:
            write_json(led.mirror_path(oid), {"attempts": 0, "locations": [], "state": "pending"})
            res.mirror.append(oid)

    # Reruns: collect results, schedule dispatches and retries.
    reruns: dict[str, dict] = {}
    for p in sorted((ledger_root / "reruns").glob("*.json")):
        reruns[p.stem] = read_json(p)
    for oid in sorted(led.objects):
        obj = led.objects[oid]
        if not needs_rerun(obj):
            continue
        sid = obj["submission_id"]
        st = statuses.get(sid) or read_json(led.status_path(sid), {}) or {}
        rr = dict(st.get("rerun") or {})
        def stale(doc: dict | None) -> bool:
            # A result that started before this object's rerun was requested belongs to an earlier object
            # with the same id (ids restart after a ledger reset): never attach it (overnight seed run).
            return bool(doc) and str(doc.get("started_at", "")) < str(rr.get("requested_at", ""))
        if rr and not rr.get("pending", True) and stale(reruns.get(oid)):
            rr["pending"] = True   # collected a stale result earlier: collect again
        if not rr:  # new object: dispatch after push
            rr = {"attempts": 1, "requested_at": iso(now)}
            res.dispatch.append(oid)
        elif rr.get("pending", True):
            got = client.latest_result(oid)
            if stale(got):
                got = None
            if got is not None and got != reruns.get(oid):
                write_json(led.rerun_path(oid), got)
                reruns[oid] = got
                res.rerun_updates.append(oid)
                if got.get("failure") == "timeout" and rr["attempts"] < MAX_RERUN_ATTEMPTS:
                    rr = {"attempts": rr["attempts"] + 1, "requested_at": iso(now)}
                    res.dispatch.append(oid)
                else:
                    rr["pending"] = False
            elif got is None and now - parse_iso(rr["requested_at"]) > RERUN_STALE_AFTER \
                    and rr["attempts"] < MAX_RERUN_ATTEMPTS:
                rr = {"attempts": rr["attempts"] + 1, "requested_at": iso(now)}
                res.dispatch.append(oid)
        rr.setdefault("pending", True)
        merged = dict(st) if st else {"submission_id": sid, "token_id": obj["token_id"], "object_id": oid}
        merged["rerun"] = rr
        statuses[sid] = merged

    # Rules engine, then derive each submission's state.
    objects = [led.objects[k] for k in sorted(led.objects)]
    mirrors = load_mirrors(ledger_root)
    previous_status = read_json(status_path(ledger_root))
    last_digest = latest_digest(ledger_root)
    status_doc = core.evaluate(objects, reruns, now, config, mirrors=mirrors, ledger_commit=base_commit,
                               meta=led.meta, previous_status=previous_status, last_digest=last_digest)
    attach_last_digest(status_doc, ledger_root)
    res.events = len(status_doc.get("events") or []) - len((previous_status or {}).get("events") or [])
    write_status(ledger_root, status_doc, previous_status)
    res.digest_due = bool(core.digest_due(status_doc, last_digest, now, config))   # rules.md §13.5
    core.needs(status_doc, objects, now, config)  # exercised every run so a broken allocator fails ingest
    for obj in objects:
        sid = obj["submission_id"]
        st = statuses.get(sid) or read_json(led.status_path(sid), {}) or \
            {"submission_id": sid, "token_id": obj["token_id"], "object_id": obj["id"]}
        st = dict(st)
        st["state"] = derive_state(obj, st.get("rerun"), reruns.get(obj["id"]), status_doc)
        statuses[sid] = st

    for sid, st in statuses.items():
        st.pop("updated_at", None)
        old = read_json(led.status_path(sid))
        old_cmp = dict(old or {})
        old_cmp.pop("updated_at", None)
        if old_cmp != st:
            st["updated_at"] = iso(now)
            write_json(led.status_path(sid), st)
            res.status_changes += 1

    if commit:
        res.committed = git_commit(ledger_root, res)
    return res


def status_path(ledger_root: Path) -> Path:
    """The last rules-engine output, kept so the next run can pass it to core as `previous_status`
    (event history with its running seq, and the §13 review memory). See CHANGES-PROPOSED."""
    return ledger_root / "ledger" / "status.json"


def write_status(ledger_root: Path, status: dict, previous: dict | None) -> bool:
    """Write status.json only when something besides the clock or the commit changed."""
    def strip(d: dict | None) -> dict:
        return {k: v for k, v in (d or {}).items() if k not in ("generated_at", "ledger_commit")}
    if previous is not None and strip(previous) == strip(status):
        return False
    write_json(status_path(ledger_root), status)
    return True


def latest_digest(ledger_root: Path) -> dict | None:
    ds = sorted((ledger_root / "ledger" / "digests").glob("d*.json"))
    return read_json(ds[-1]) if ds else None


def record_handover(led: Ledger, statuses: dict[str, dict], hb: dict) -> None:
    """Keep the latest heartbeat's handover note on the lease's status file (rules.md §9.3)."""
    lease = led.objects[hb["payload"]["lease_id"]]
    sid = lease["submission_id"]
    st = dict(statuses.get(sid) or read_json(led.status_path(sid), {}) or
              {"submission_id": sid, "token_id": lease["token_id"], "object_id": lease["id"]})
    st["handover"] = {"at": hb["ingested_at"], "heartbeat_id": hb["id"],
                      "progress": hb["payload"]["progress"], "text": hb["payload"]["handover"]}
    statuses[sid] = st


def derive_state(obj: dict, rr: dict | None, result: dict | None, status_doc: dict) -> str:
    """api.md §3 state for an ingested object (see README for the mapping)."""
    kind, oid = obj["kind"], obj["id"]
    if kind not in ("claim", "check"):
        return "ingested"
    if not needs_rerun(obj):
        if kind == "check" and obj["payload"].get("check_type") in CHECK_TARGETS:
            # v1.3 review / fidelity / clarity checks: no rerun; counted by §4 like any other check
            ev = status_doc.get("checks", {}).get(oid, {})
            return "counted" if ev.get("counted") else "not_counted"
        return "not_counted"   # compressed claim or critique check: never counted (rules.md §3)
    if rr and rr.get("pending", True):
        return "spotcheck_pending"
    if result is None:
        return "spotcheck_pending"
    if not result.get("pass"):
        return "spotcheck_fail"
    if kind == "check":
        ev = status_doc.get("checks", {}).get(oid, {})
        return "counted" if ev.get("counted") else "not_counted"
    ev = status_doc.get("claims", {}).get(oid, {})
    if ev.get("status") in ("withdrawn", "superseded"):
        return "not_counted"
    return "counted" if ev.get("headline_eligible") else "spotcheck_pass"


def recipe_path(name: str | None) -> Path | None:
    if not name:
        return None
    path = core_bridge.REPO_ROOT / "science" / "recipes" / f"{name}.yaml"
    return path if path.exists() else None


def load_mirrors(ledger_root: Path) -> dict[str, dict]:
    """ledger/mirrors/<claim_id>.json, written by mirror.py (rules.md §10)."""
    return {p.stem: read_json(p) for p in sorted((ledger_root / "ledger" / "mirrors").glob("*.json"))}


def attach_last_digest(status: dict, ledger_root: Path) -> dict:
    """Core cannot see digests (they are not ingested objects): fill `report.last_digest`."""
    ds = sorted(p.stem for p in (ledger_root / "ledger" / "digests").glob("d*.json"))
    status.setdefault("report", {})["last_digest"] = ds[-1] if ds else None
    return status


def ledger_head(ledger_root: Path) -> str:
    r = subprocess.run(["git", "-C", str(ledger_root), "rev-parse", "--verify", "-q", "HEAD"],
                       capture_output=True, text=True)
    head = r.stdout.strip()
    # Only trust HEAD when the ledger root is itself the top of a git checkout.
    top = subprocess.run(["git", "-C", str(ledger_root), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True).stdout.strip()
    if r.returncode == 0 and top and Path(top).resolve() == ledger_root.resolve():
        return head
    return NULL_COMMIT


def git_commit(ledger_root: Path, res: RunResult) -> bool:
    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(ledger_root), *args], check=check,
                              capture_output=True, text=True)

    git("add", "-A", "--", ".")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return False
    msg = (f"ingest: {len(res.accepted)} accepted, {len(res.rejected)} rejected, {len(res.deferred)} deferred, "
           f"{len(res.rerun_updates)} rerun results, {res.status_changes} status updates")
    git("commit", "--quiet", "-m", msg)
    return True


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def rules_version() -> str:
    """`rules_version` from core/rules_v1.yaml (read without a YAML parser; "unknown" if absent)."""
    try:
        text = (core_bridge.REPO_ROOT / "core" / "rules_v1.yaml").read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    m = re.search(r'^rules_version:\s*["\']?([0-9][0-9A-Za-z.+-]*)["\']?\s*(?:#.*)?$', text, re.M)
    return m.group(1) if m else "unknown"


def init_ledger(root: Path, revoked: list[str] | None = None) -> None:
    (root / "ledger").mkdir(parents=True, exist_ok=True)
    if not (root / "ledger" / "meta.json").exists():
        write_json(root / "ledger" / "meta.json",
                   {"recipe": None, "rules_version": rules_version(), "schema_version": "1"})
    if not (root / "ledger" / "revoked.json").exists():
        write_json(root / "ledger" / "revoked.json", {"token_ids": sorted(revoked or [])})


def make_client(args: argparse.Namespace) -> Any:
    if getattr(args, "reruns_github", False):
        return GitHubReruns.from_env()
    return LocalReruns(args.reruns_local)


def delete_processed(inbox_root: Path, processed: list[str]) -> None:
    for rel in processed:
        p = inbox_root / rel
        if p.exists():
            p.unlink()
        if p.parent.is_dir() and not any(p.parent.iterdir()):
            p.parent.rmdir()


def dry_run(fixtures: Path, work: Path | None, reruns_dir: Path | None, now: datetime,
            revoked: list[str], core: Any = None) -> tuple[Path, RunResult]:
    work = Path(work or tempfile.mkdtemp(prefix="h0e-ingest-"))
    inbox, ledger = work / "inbox-repo", work / "ledger-repo"
    shutil.copytree(fixtures, inbox / "inbox", dirs_exist_ok=True)
    init_ledger(ledger, revoked)
    client = LocalReruns(reruns_dir or work / "reruns")
    res = ingest(inbox, ledger, client, now, core=core)
    for oid in res.dispatch:
        client.dispatch(oid)
    delete_processed(inbox, res.processed)
    return work, res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def reruns_args(p: argparse.ArgumentParser) -> None:
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--reruns-local", type=Path, help="folder of <object_id>.json rerun results")
        g.add_argument("--reruns-github", action="store_true",
                       help="use the GitHub API (env RERUNS_REPO, GH_TOKEN, RERUNS_WORKFLOW, RERUNS_REF)")

    p = sub.add_parser("run")
    p.add_argument("--inbox", type=Path, required=True)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--now", help="ISO time (default: current time)")
    p.add_argument("--commit", action="store_true", help="make one git commit in the ledger checkout")
    p.add_argument("--processed-out", type=Path, help="write inbox-relative paths of processed files")
    p.add_argument("--dispatch-out", type=Path, help="write object ids to dispatch after the push")
    p.add_argument("--mirror-out", type=Path, help="write product claim ids queued for mirroring")
    p.add_argument("--digest-out", type=Path, help="write 1 if this run's events trigger a digest, else 0")
    p.add_argument("--base-commit", help="ledger commit before this ingestion (default: git HEAD)")
    p.add_argument("--delete-processed", action="store_true")
    reruns_args(p)

    p = sub.add_parser("dispatch")
    p.add_argument("--list", type=Path, required=True)
    reruns_args(p)

    p = sub.add_parser("dry-run")
    p.add_argument("--fixtures", type=Path, required=True, help="folder of <token_id>/<sid>.json envelopes")
    p.add_argument("--work", type=Path)
    p.add_argument("--reruns", type=Path, help="folder of rerun results (default: <work>/reruns)")
    p.add_argument("--revoked", default="", help="comma-separated token ids to revoke")
    p.add_argument("--now", default="2026-01-01T00:00:00Z")

    p = sub.add_parser("init-ledger")
    p.add_argument("root", type=Path)

    args = ap.parse_args(argv)
    if args.cmd == "init-ledger":
        init_ledger(args.root)
        return 0
    if args.cmd == "dispatch":
        client = make_client(args)
        for oid in args.list.read_text().split():
            client.dispatch(oid)
        return 0
    if args.cmd == "dry-run":
        revoked = [t for t in args.revoked.split(",") if t]
        work, res = dry_run(args.fixtures, args.work, args.reruns, parse_iso(args.now), revoked)
        print(json.dumps({"work": str(work), **res.summary()}, indent=2))
        return 0

    now = parse_iso(args.now) if args.now else datetime.now(timezone.utc)
    res = ingest(args.inbox, args.ledger, make_client(args), now, commit=args.commit,
                 base_commit=args.base_commit)
    if args.processed_out:
        args.processed_out.write_text("".join(f"{p}\n" for p in res.processed))
    if args.dispatch_out:
        args.dispatch_out.write_text("".join(f"{o}\n" for o in res.dispatch))
    if args.digest_out:
        args.digest_out.write_text("1\n" if res.digest_due else "0\n")
    if args.mirror_out:
        args.mirror_out.write_text("".join(f"{o}\n" for o in res.mirror))
    if args.delete_processed:
        delete_processed(args.inbox, res.processed)
    # Counts only: never echo submission content into public logs.
    print(json.dumps({"accepted": len(res.accepted), "committed": res.committed,
                      "deferred": len(res.deferred), "digest_due": res.digest_due,
                      "dispatch": len(res.dispatch), "events": res.events,
                      "mirror": len(res.mirror), "processed": len(res.processed),
                      "rejected": len(res.rejected), "rerun_updates": len(res.rerun_updates)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
