"""Minimal JSON Schema (draft 2020-12 subset) validator. Stdlib only, pure.

Supports exactly the keywords used by contracts/schemas: $ref, type, enum, const,
required, properties, additionalProperties, items, minItems, maxItems, minLength,
maxLength, pattern, minimum, maximum, exclusiveMinimum, format (uri, uuid,
date-time), allOf, anyOf, oneOf, not, if/then/else.

Errors are (json_pointer_into_instance, message) tuples, in a deterministic order.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from ._snapshot import CONTRACTS

_SCHEMAS: dict[str, dict] = CONTRACTS["schemas"]
_BASE = "https://h0-early.invalid/v1/schemas/"

_URI = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[^\s]+$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _esc(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _doc_name(ref_base: str) -> str:
    return ref_base[len(_BASE):] if ref_base.startswith(_BASE) else ref_base


def _resolve(ref: str, doc: str) -> tuple[dict, str]:
    base, _, frag = ref.partition("#")
    if base:
        doc = _doc_name(base)
    node: Any = _SCHEMAS[doc]
    for part in [p for p in frag.split("/") if p]:
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node, doc


def _type_ok(value: Any, t: str) -> bool:
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "null":
        return value is None
    if t == "integer":
        if isinstance(value, bool):
            return False
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return False


def _format_ok(value: Any, fmt: str) -> bool:
    if not isinstance(value, str):
        return True
    if fmt == "uri":
        return bool(_URI.match(value))
    if fmt == "uuid":
        return bool(_UUID.match(value))
    if fmt == "date-time":
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            return "T" in value
        except ValueError:
            return False
    return True


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def validate(instance: Any, schema: dict, doc: str, ptr: str = "") -> list[tuple[str, str]]:
    """Validate `instance` against `schema` (a node inside document `doc`)."""
    errs: list[tuple[str, str]] = []
    if schema is True or schema == {}:
        return errs
    if schema is False:
        return [(ptr, "not allowed")]

    if "$ref" in schema:
        target, tdoc = _resolve(schema["$ref"], doc)
        errs += validate(instance, target, tdoc, ptr)

    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(instance, t) for t in types):
            return errs + [(ptr, f"expected type {'|'.join(types)}")]

    if "const" in schema and not _equal(instance, schema["const"]):
        errs.append((ptr, f"must equal {schema['const']!r}"))
    if "enum" in schema and not any(_equal(instance, e) for e in schema["enum"]):
        errs.append((ptr, f"must be one of {schema['enum']}"))

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errs.append((ptr, f"shorter than {schema['minLength']} characters"))
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errs.append((ptr, f"longer than {schema['maxLength']} characters"))
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errs.append((ptr, f"does not match {schema['pattern']}"))
        if "format" in schema and not _format_ok(instance, schema["format"]):
            errs.append((ptr, f"not a valid {schema['format']}"))

    if _type_ok(instance, "number"):
        if "minimum" in schema and instance < schema["minimum"]:
            errs.append((ptr, f"below minimum {schema['minimum']}"))
        if "maximum" in schema and instance > schema["maximum"]:
            errs.append((ptr, f"above maximum {schema['maximum']}"))
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errs.append((ptr, f"must be > {schema['exclusiveMinimum']}"))

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errs.append((ptr, f"fewer than {schema['minItems']} items"))
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errs.append((ptr, f"more than {schema['maxItems']} items"))
        if "items" in schema:
            for i, item in enumerate(instance):
                errs += validate(item, schema["items"], doc, f"{ptr}/{i}")

    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                errs.append((f"{ptr}/{_esc(name)}", "required property missing"))
        props = schema.get("properties", {})
        for name in sorted(instance):
            sub = f"{ptr}/{_esc(name)}"
            if name in props:
                errs += validate(instance[name], props[name], doc, sub)
            elif "additionalProperties" in schema:
                ap = schema["additionalProperties"]
                if ap is False:
                    errs.append((sub, "additional property not allowed"))
                elif isinstance(ap, dict):
                    errs += validate(instance[name], ap, doc, sub)

    for sub in schema.get("allOf", []):
        errs += validate(instance, sub, doc, ptr)
    if "anyOf" in schema:
        if not any(not validate(instance, s, doc, ptr) for s in schema["anyOf"]):
            errs.append((ptr, "matches none of anyOf"))
    if "oneOf" in schema:
        n = sum(1 for s in schema["oneOf"] if not validate(instance, s, doc, ptr))
        if n != 1:
            errs.append((ptr, f"must match exactly one of oneOf (matched {n})"))
    if "not" in schema and not validate(instance, schema["not"], doc, ptr):
        errs.append((ptr, "matches a forbidden schema"))
    if "if" in schema:
        branch = "then" if not validate(instance, schema["if"], doc, ptr) else "else"
        if branch in schema:
            errs += validate(instance, schema[branch], doc, ptr)

    return errs


def validate_doc(instance: Any, doc: str, defname: str | None = None) -> list[tuple[str, str]]:
    """Validate against a whole schema document, or one of its $defs."""
    schema = _SCHEMAS[doc]
    if defname is not None:
        schema = schema["$defs"][defname]
    return validate(instance, schema, doc)
