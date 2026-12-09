"""Synchronous submission checks (contracts/api.md section 3, POST /v1/submit steps 2-4).

All error fields are JSON pointers into the body the client sent (the envelope), so
payload findings start with ``/payload``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re

from . import contracts
from .errors import NON_FATAL, RelayError

MAX_ATTACHMENTS = 8
MAX_ATTACHMENT_BYTES = 262144
SID_RE = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


def _raise_all(items):
    first, rest = items[0], items[1:]
    raise RelayError(first["code"], first.get("field"), first.get("hint", ""), more=rest)


def _norm(err) -> dict:
    """Accept dicts or objects with code/field/hint attributes (whatever core returns)."""
    get = err.get if isinstance(err, dict) else (lambda k, d=None: getattr(err, k, d))
    return {"code": get("code"), "field": get("field"), "hint": get("hint", "") or "",
            "severity": get("severity")}


def check_attachments(attachments):
    """Step 2: count, size and sha256 of every well-formed attachment."""
    if not isinstance(attachments, list):
        return
    if len(attachments) > MAX_ATTACHMENTS:
        raise RelayError("attachment_too_large", "/attachments", f"at most {MAX_ATTACHMENTS} attachments")
    seen = set()
    for i, att in enumerate(attachments):
        if not isinstance(att, dict) or not isinstance(att.get("content_b64"), str):
            continue  # left to the schema check
        try:
            raw = base64.b64decode(att["content_b64"], validate=True)
        except (binascii.Error, ValueError):
            raise RelayError("schema_invalid", f"/attachments/{i}/content_b64", "content_b64 is not valid base64")
        if len(raw) > MAX_ATTACHMENT_BYTES:
            raise RelayError("attachment_too_large", f"/attachments/{i}", f"each attachment must be at most {MAX_ATTACHMENT_BYTES} bytes")
        if att.get("size") != len(raw):
            raise RelayError("attachment_hash_mismatch", f"/attachments/{i}/size", "size differs from the decoded content length")
        if att.get("sha256") != hashlib.sha256(raw).hexdigest():
            raise RelayError("attachment_hash_mismatch", f"/attachments/{i}/sha256", "sha256 differs from the decoded content")
        name = att.get("name")
        if name in seen:
            raise RelayError("schema_invalid", f"/attachments/{i}/name", "attachment names must be unique")
        seen.add(name)


def validate_envelope(env) -> list:
    """Run steps 2-4. Returns non-fatal warnings; raises RelayError on rejection."""
    if not isinstance(env, dict):
        raise RelayError("schema_invalid", "", "body must be a JSON object (an envelope)")
    for relay_field in ("token_id", "received_at"):
        if relay_field in env:
            raise RelayError("schema_invalid", f"/{relay_field}", f"{relay_field} is set by the relay; do not send it")
    check_attachments(env.get("attachments"))

    store = contracts.schema_store()
    errs = store.validate(env, "envelope.schema.json")
    if errs:
        _raise_all([{"code": "schema_invalid", "field": p, "hint": m} for p, m in errs])
    if not SID_RE.match(env["submission_id"]):
        raise RelayError("schema_invalid", "/submission_id", "submission_id must be a lower-case UUID")
    kind, payload = env["kind"], env["payload"]
    if payload.get("kind") != kind:
        raise RelayError("schema_invalid", "/payload/kind", "payload.kind must equal the envelope kind")
    doc, frag = contracts.payload_schema(kind)
    errs = store.validate(payload, doc, frag)
    if errs:
        _raise_all([{"code": "schema_invalid", "field": "/payload" + p, "hint": m} for p, m in errs])

    static, _ = contracts.static_validator()
    fatal, warnings = [], []
    for raw in static(kind, payload, env["attachments"]) or []:
        e = _norm(raw)
        field = e["field"]
        if isinstance(field, str) and not field.startswith("/attachments"):
            field = "/payload" + field
        item = {"code": e["code"], "field": field, "hint": e["hint"]}
        (warnings if e["code"] in NON_FATAL or e["severity"] == "warning" else fatal).append(item)
    if fatal:
        _raise_all(fatal)
    return warnings
