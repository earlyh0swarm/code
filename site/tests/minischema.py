"""A small JSON Schema (draft 2020-12 subset) validator, stdlib only.

Covers the keywords used in contracts/schemas: $ref, type, enum, const, required,
properties, additionalProperties, items, min/maxItems, pattern, min/maxLength,
minimum, maximum, exclusiveMinimum, anyOf, oneOf, allOf, if/then/else, not.
`format` is not checked. Used so the tests run offline without third-party
packages; if `jsonschema` is installed the tests use it as well.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_TYPES = {
    "object": lambda x: isinstance(x, dict),
    "array": lambda x: isinstance(x, list),
    "string": lambda x: isinstance(x, str),
    "integer": lambda x: isinstance(x, int) and not isinstance(x, bool),
    "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
    "boolean": lambda x: isinstance(x, bool),
    "null": lambda x: x is None,
}


class Registry:
    def __init__(self, schema_dir: Path):
        self.by_name: dict[str, dict] = {}
        for p in sorted(Path(schema_dir).glob("*.json")):
            self.by_name[p.name] = json.loads(p.read_text(encoding="utf-8"))

    def resolve(self, ref: str, current: dict) -> tuple[dict, dict]:
        doc_part, _, frag = ref.partition("#")
        doc = self.by_name[doc_part.rsplit("/", 1)[-1]] if doc_part else current
        node = doc
        for part in [p for p in frag.split("/") if p]:
            node = node[part.replace("~1", "/").replace("~0", "~")]
        return node, doc

    def errors(self, schema_name: str, instance) -> list[str]:
        root = self.by_name[schema_name]
        out: list[str] = []
        self._v(root, instance, root, "", out)
        return out

    def _v(self, s, x, doc, path, out) -> None:
        if s is True or s == {}:
            return
        if s is False:
            out.append(f"{path}: not allowed")
            return
        if "$ref" in s:
            target, tdoc = self.resolve(s["$ref"], doc)
            self._v(target, x, tdoc, path, out)
        t = s.get("type")
        if t is not None:
            ts = t if isinstance(t, list) else [t]
            if not any(_TYPES[k](x) for k in ts):
                out.append(f"{path}: expected {t}, got {type(x).__name__}")
                return
        if "enum" in s and x not in s["enum"]:
            out.append(f"{path}: {x!r} not in enum")
        if "const" in s and x != s["const"]:
            out.append(f"{path}: {x!r} != const {s['const']!r}")
        if isinstance(x, str):
            if "pattern" in s and not re.search(s["pattern"], x):
                out.append(f"{path}: {x!r} does not match {s['pattern']}")
            if "minLength" in s and len(x) < s["minLength"]:
                out.append(f"{path}: shorter than {s['minLength']}")
            if "maxLength" in s and len(x) > s["maxLength"]:
                out.append(f"{path}: longer than {s['maxLength']}")
        if _TYPES["number"](x):
            if "minimum" in s and x < s["minimum"]:
                out.append(f"{path}: below minimum")
            if "maximum" in s and x > s["maximum"]:
                out.append(f"{path}: above maximum")
            if "exclusiveMinimum" in s and x <= s["exclusiveMinimum"]:
                out.append(f"{path}: not above exclusiveMinimum")
        if isinstance(x, dict):
            for r in s.get("required", []):
                if r not in x:
                    out.append(f"{path}: missing required {r!r}")
            props = s.get("properties", {})
            for k, v in x.items():
                if k in props:
                    self._v(props[k], v, doc, f"{path}/{k}", out)
                elif "additionalProperties" in s:
                    self._v(s["additionalProperties"], v, doc, f"{path}/{k}", out)
        if isinstance(x, list):
            if "minItems" in s and len(x) < s["minItems"]:
                out.append(f"{path}: fewer than {s['minItems']} items")
            if "maxItems" in s and len(x) > s["maxItems"]:
                out.append(f"{path}: more than {s['maxItems']} items")
            if "items" in s:
                for i, v in enumerate(x):
                    self._v(s["items"], v, doc, f"{path}/{i}", out)
        for sub in s.get("allOf", []):
            self._v(sub, x, doc, path, out)
        if "anyOf" in s and not any(self._ok(sub, x, doc) for sub in s["anyOf"]):
            out.append(f"{path}: matches none of anyOf")
        if "oneOf" in s and sum(self._ok(sub, x, doc) for sub in s["oneOf"]) != 1:
            out.append(f"{path}: does not match exactly one of oneOf")
        if "not" in s and self._ok(s["not"], x, doc):
            out.append(f"{path}: matches 'not'")
        if "if" in s:
            branch = s.get("then") if self._ok(s["if"], x, doc) else s.get("else")
            if branch is not None:
                self._v(branch, x, doc, path, out)

    def _ok(self, s, x, doc) -> bool:
        tmp: list[str] = []
        self._v(s, x, doc, "", tmp)
        return not tmp
