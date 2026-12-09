"""Validate rerun_result.json against contracts/schemas/rerun_result.schema.json.

Uses `jsonschema` when it is installed; otherwise a small stdlib validator
covering the keywords the contract schemas use (type, required, properties,
additionalProperties, enum, const, pattern, min/maxLength, min/maxItems,
items, exclusiveMinimum, format=date-time, $ref to common.schema.json).
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

SCHEMAS = Path(__file__).resolve().parent.parent.parent / "contracts" / "schemas"

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


# WS4-local schemas proposed for the contract (CHANGES-PROPOSED.md); they
# $ref the contract's common.schema.json, so they are resolved from SCHEMAS.
PROPOSED = Path(__file__).resolve().parent / "schemas"


def _load(name: str) -> dict:
    local = PROPOSED / name
    return json.loads((local if local.is_file() else SCHEMAS / name).read_text())


def _resolve(ref: str, root: dict) -> tuple[dict, dict]:
    file, _, frag = ref.partition("#")
    doc = _load(file) if file else root
    node = doc
    for part in [p for p in frag.split("/") if p]:
        node = node[part]
    return node, doc


def _check(v, s: dict, root: dict, path: str, errs: list[str]) -> None:
    if "$ref" in s:
        node, doc = _resolve(s["$ref"], root)
        _check(v, node, doc, path, errs)
    t = s.get("type")
    if t and not any(_TYPES[x](v) for x in ([t] if isinstance(t, str) else t)):
        errs.append(f"{path or '/'}: expected {t}")
        return
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{path}: {v!r} not in enum")
    if "const" in s and v != s["const"]:
        errs.append(f"{path}: must equal {s['const']!r}")
    if isinstance(v, str):
        if "pattern" in s and not re.search(s["pattern"], v):
            errs.append(f"{path}: does not match {s['pattern']}")
        if len(v) > s.get("maxLength", 1 << 62) or len(v) < s.get("minLength", 0):
            errs.append(f"{path}: length out of range")
        if s.get("format") == "date-time":
            try:
                datetime.fromisoformat(v.replace("Z", "+00:00"))
                if "T" not in v:
                    raise ValueError
            except ValueError:
                errs.append(f"{path}: not a date-time")
    if _TYPES["number"](v) and "exclusiveMinimum" in s and not v > s["exclusiveMinimum"]:
        errs.append(f"{path}: must be > {s['exclusiveMinimum']}")
    if isinstance(v, list):
        if len(v) < s.get("minItems", 0) or len(v) > s.get("maxItems", 1 << 62):
            errs.append(f"{path}: item count out of range")
        if isinstance(s.get("items"), dict):
            for i, item in enumerate(v):
                _check(item, s["items"], root, f"{path}/{i}", errs)
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}/{k}: required")
        props = s.get("properties", {})
        for k, item in v.items():
            if k in props:
                _check(item, props[k], root, f"{path}/{k}", errs)
            elif s.get("additionalProperties") is False:
                errs.append(f"{path}/{k}: additional property not allowed")
            elif isinstance(s.get("additionalProperties"), dict):
                _check(item, s["additionalProperties"], root, f"{path}/{k}", errs)


def validate(instance, schema_name: str) -> list[str]:
    schema = _load(schema_name)
    return _validate(instance, schema)


def _validate(instance, schema: dict) -> list[str]:
    try:
        import jsonschema  # type: ignore
        from referencing import Registry, Resource  # type: ignore
    except ImportError:
        errs: list[str] = []
        _check(instance, schema, schema, "", errs)
        return errs
    registry = Registry().with_resources(
        (p.name, Resource.from_contents(json.loads(p.read_text()))) for p in SCHEMAS.glob("*.json"))
    v = jsonschema.Draft202012Validator(schema, registry=registry,
                                        format_checker=jsonschema.FormatChecker())
    return [f"/{'/'.join(map(str, e.path))}: {e.message}" for e in v.iter_errors(instance)]


def validate_rerun_result(result: dict, proposed: bool = False) -> list[str]:
    """Contract schema by default; the proposed additive v1.2 schema for
    sub-unit results (it accepts every v1 result too)."""
    name = "rerun_result.v1_2-proposed.schema.json" if proposed else "rerun_result.schema.json"
    return validate(result, name)
