"""A small JSON Schema (draft 2020-12) validator covering the keywords used in contracts/schemas.

Supported: $ref (same-document and cross-file, ``file.json#/json/pointer``), type, enum,
const, required, properties, additionalProperties, items, minItems, maxItems, minLength,
maxLength, pattern, minimum, maximum, exclusiveMinimum, exclusiveMaximum, allOf, anyOf,
oneOf, not, if/then/else, and the formats uuid, uri and date-time (asserted).

Errors are (json_pointer, message) pairs in document order. A missing required property
is reported at the pointer of the property that is missing.
"""

from __future__ import annotations

import re

_FORMATS = {
    "uuid": re.compile(r"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"),
    "uri": re.compile(r"\A[A-Za-z][A-Za-z0-9+.-]*:[^\s]+\Z"),
    "date-time": re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})\Z"),
}


def escape(token: str) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def _is_type(value, t: str) -> bool:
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
    if isinstance(value, bool):
        return False
    if t == "integer":
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if t == "number":
        return isinstance(value, (int, float))
    return False


def json_equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


_pattern_cache: dict = {}


def _pattern(p: str):
    rx = _pattern_cache.get(p)
    if rx is None:
        # ECMA-262 '$' matches only at the very end; Python's also matches before a final '\n'.
        q = p[:-1] + r"\Z" if p.endswith("$") and not p.endswith("\\$") else p
        rx = _pattern_cache[p] = re.compile(q)
    return rx


class SchemaStore:
    def __init__(self, documents: dict):
        """documents: file name (e.g. 'common.schema.json') -> parsed schema."""
        self.documents = documents

    def resolve(self, ref: str, base: str):
        doc_name, _, fragment = ref.partition("#")
        doc_name = doc_name.rsplit("/", 1)[-1] or base
        node = self.documents[doc_name]
        for token in [t for t in fragment.split("/") if t]:
            node = node[token.replace("~1", "/").replace("~0", "~")]
        return node, doc_name

    def validate(self, instance, doc_name: str, fragment: str = "") -> list:
        schema, base = self.resolve(doc_name + "#" + fragment, doc_name)
        errors: list = []
        self._check(schema, instance, "", base, errors)
        return errors

    def _check(self, schema, inst, path, base, errors):
        if schema is True or schema == {}:
            return
        if schema is False:
            errors.append((path, "no value allowed here"))
            return
        if "$ref" in schema:
            target, target_base = self.resolve(schema["$ref"], base)
            self._check(target, inst, path, target_base, errors)

        t = schema.get("type")
        if t is not None:
            types = t if isinstance(t, list) else [t]
            if not any(_is_type(inst, x) for x in types):
                errors.append((path, "expected type " + "/".join(types)))
                return

        if "const" in schema and not json_equal(inst, schema["const"]):
            errors.append((path, f"must equal {schema['const']!r}"))
        if "enum" in schema and not any(json_equal(inst, e) for e in schema["enum"]):
            errors.append((path, "must be one of " + ", ".join(map(str, schema["enum"]))))

        if isinstance(inst, str):
            if "minLength" in schema and len(inst) < schema["minLength"]:
                errors.append((path, f"shorter than {schema['minLength']} characters"))
            if "maxLength" in schema and len(inst) > schema["maxLength"]:
                errors.append((path, f"longer than {schema['maxLength']} characters"))
            if "pattern" in schema and not _pattern(schema["pattern"]).search(inst):
                errors.append((path, f"does not match {schema['pattern']}"))
            fmt = _FORMATS.get(schema.get("format", ""))
            if fmt is not None and not fmt.match(inst):
                errors.append((path, f"not a valid {schema['format']}"))

        if _is_type(inst, "number"):
            if "minimum" in schema and inst < schema["minimum"]:
                errors.append((path, f"below minimum {schema['minimum']}"))
            if "maximum" in schema and inst > schema["maximum"]:
                errors.append((path, f"above maximum {schema['maximum']}"))
            if "exclusiveMinimum" in schema and inst <= schema["exclusiveMinimum"]:
                errors.append((path, f"must be greater than {schema['exclusiveMinimum']}"))
            if "exclusiveMaximum" in schema and inst >= schema["exclusiveMaximum"]:
                errors.append((path, f"must be less than {schema['exclusiveMaximum']}"))

        if isinstance(inst, list):
            if "minItems" in schema and len(inst) < schema["minItems"]:
                errors.append((path, f"needs at least {schema['minItems']} items"))
            if "maxItems" in schema and len(inst) > schema["maxItems"]:
                errors.append((path, f"allows at most {schema['maxItems']} items"))
            if "items" in schema:
                for i, item in enumerate(inst):
                    self._check(schema["items"], item, f"{path}/{i}", base, errors)

        if isinstance(inst, dict):
            for key in schema.get("required", []):
                if key not in inst:
                    errors.append((f"{path}/{escape(key)}", "required property is missing"))
            props = schema.get("properties", {})
            for key, sub in props.items():
                if key in inst:
                    self._check(sub, inst[key], f"{path}/{escape(key)}", base, errors)
            extra = schema.get("additionalProperties")
            if extra is not None:
                for key in inst:
                    if key in props:
                        continue
                    if extra is False:
                        errors.append((f"{path}/{escape(key)}", "property not allowed"))
                    elif isinstance(extra, dict):
                        self._check(extra, inst[key], f"{path}/{escape(key)}", base, errors)

        for sub in schema.get("allOf", []):
            self._check(sub, inst, path, base, errors)
        if "anyOf" in schema:
            if not any(self._passes(s, inst, base) for s in schema["anyOf"]):
                errors.append((path, "matches none of the allowed shapes"))
        if "oneOf" in schema:
            n = sum(1 for s in schema["oneOf"] if self._passes(s, inst, base))
            if n != 1:
                errors.append((path, "must match exactly one allowed shape"))
        if "not" in schema and self._passes(schema["not"], inst, base):
            errors.append((path, "matches a forbidden shape"))
        if "if" in schema:
            branch = "then" if self._passes(schema["if"], inst, base) else "else"
            if branch in schema:
                self._check(schema[branch], inst, path, base, errors)

    def _passes(self, schema, inst, base) -> bool:
        errs: list = []
        self._check(schema, inst, "", base, errs)
        return not errs
