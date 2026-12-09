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
import json
import os
from datetime import datetime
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

    # core.names ------------------------------------------------------------
    def display_name(self, token_id: str) -> str:
        h = hashlib.sha256(token_id.encode()).digest()
        return f"{self._WORDS_A[h[0] % 16]}-{self._WORDS_B[h[1] % 16]}"

    # core.validate.static -----------------------------------------------------
    def static(self, kind: str, payload: dict, attachments: list[dict]) -> list[dict]:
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
    def load_config(self, recipe: dict | None = None) -> dict:
        return {"rules_version": "stub", "recipe": recipe}

    def rules_version(self, config: Any) -> str:
        return "stub"

    def evaluate(self, objects: list[dict], reruns: dict[str, dict], now: datetime, config: Any) -> dict:
        withdrawn = {o["payload"].get("target") for o in objects if o["kind"] == "withdrawal"}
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
                }
            elif o["kind"] == "check":
                checks[o["id"]] = {
                    "verified": None if p.get("check_type") == "critique" else verified,
                    "overlap": "n/a", "independence": "none", "agrees": None, "counted": False,
                    "reasons": ["stub rules engine: core.rules not available"],
                }
        return {
            "rules_version": "stub",
            "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ledger_commit": "",
            "claims": claims, "checks": checks, "classes": {},
            "headline": {"mode": "class_table_only"},
            "level_mix": level_mix, "counts": counts, "events": [],
        }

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
        try:
            import core.contracts as contracts
            self._contracts = contracts
        except ImportError:
            self._contracts = None

    def display_name(self, token_id: str) -> str:
        return self._names.display_name(token_id)

    def static(self, kind: str, payload: dict, attachments: list[dict]) -> list[dict]:
        return list(self._validate.static(kind, payload, attachments))

    def fingerprint(self, analysis: dict) -> str:
        return self._fp.fingerprint(analysis, b"")

    def load_config(self, recipe: dict | None = None) -> Any:
        for mod in (self._contracts, self._rules):
            fn = getattr(mod, "load_config", None) if mod else None
            if fn:
                return fn(recipe=recipe)
        raise ImportError("core exposes no load_config")

    def rules_version(self, config: Any) -> str:
        return str(getattr(config, "rules_version", "unknown"))

    def evaluate(self, objects, reruns, now, config) -> dict:
        return self._rules.evaluate(objects, reruns, now, config)

    def needs(self, status, objects, now, config) -> list[dict]:
        return self._rules.needs(status, objects, now, config)


def load(mode: str | None = None):
    """Return the core implementation selected by `mode` or `$H0E_CORE`."""
    mode = (mode or os.environ.get("H0E_CORE", "auto")).lower()
    if mode == "stub":
        return _StubCore()
    try:
        return _RealCore()
    except ImportError:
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
