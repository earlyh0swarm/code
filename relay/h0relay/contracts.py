"""Locate and load the frozen contracts (schemas + vocab) and the core validator."""

from __future__ import annotations

import functools
import json
import os
import re
import sys

from .jsonschema_lite import SchemaStore
from .miniyaml import load_yaml

RELAY_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(RELAY_DIR)
VENDOR_DIR = os.path.join(RELAY_DIR, "_vendor")  # filled by scripts/stage.py before deploy

MINOR_KINDS = ("heartbeat", "idea", "idea_action", "lease", "message", "observation", "vote", "withdrawal")  # availability has its own schema file


def contracts_dir() -> str:
    for candidate in (os.environ.get("CONTRACTS_DIR"), os.path.join(VENDOR_DIR, "contracts"),
                      os.path.join(REPO_DIR, "contracts")):
        if candidate and os.path.isfile(os.path.join(candidate, "schemas", "envelope.schema.json")):
            return candidate
    raise RuntimeError("contracts directory not found; run relay/scripts/stage.py before deploying")


@functools.lru_cache(maxsize=None)
def schema_store() -> SchemaStore:
    sdir = os.path.join(contracts_dir(), "schemas")
    docs = {}
    for name in sorted(os.listdir(sdir)):
        if name.endswith(".schema.json"):
            with open(os.path.join(sdir, name), encoding="utf-8") as fh:
                docs[name] = json.load(fh)
    return SchemaStore(docs)


@functools.lru_cache(maxsize=None)
def vocab() -> dict:
    with open(os.path.join(contracts_dir(), "vocab.yaml"), encoding="utf-8") as fh:
        return load_yaml(fh.read())


# Numbers live only in core/rules_v1.yaml (api.md). Defaults are the bracketed values in rules.md.
RULE_NUMBER_DEFAULTS = {"max_shard_gb": 2.0, "max_product_gb": 50.0, "min_width_km_s_mpc": 40.0,
                        "writes_per_minute": 30.0, "claims_per_day": 20.0}


@functools.lru_cache(maxsize=None)
def rule_numbers() -> dict:
    out = dict(RULE_NUMBER_DEFAULTS)
    for root in (VENDOR_DIR, REPO_DIR):
        path = os.path.join(root, "core", "rules_v1.yaml")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            for key in out:
                m = re.search(rf"^\s*{key}:\s*([0-9.]+)", text, re.M)
                if m:
                    out[key] = float(m.group(1))
            break
    return out


def payload_schema(kind: str) -> tuple:
    """(document, fragment) for the payload schema of an envelope kind."""
    if kind in MINOR_KINDS:
        return "minor.schema.json", f"/$defs/{kind}"
    return f"{kind}.schema.json", ""


def _ensure_core_path():
    for root in (VENDOR_DIR, REPO_DIR):
        if os.path.isfile(os.path.join(root, "core", "validate.py")) and root not in sys.path:
            sys.path.insert(0, root)
            return


@functools.lru_cache(maxsize=None)
def static_validator():
    """Return (function, source) where source is 'core' or 'stub'.

    With REQUIRE_CORE=1 a missing core module is an error instead of a fallback.
    """
    _ensure_core_path()
    try:
        from core import validate as core_validate  # type: ignore
        static = core_validate.static
        warning_items = getattr(core_validate, "warning_items", None)
        if warning_items is None:
            return static, "core"

        def static_with_warnings(kind, payload, attachments):
            # core keeps rejections (static) and warnings (warning_items) apart; the relay wants both
            return list(static(kind, payload, attachments)) + list(warning_items(kind, payload, attachments))

        return static_with_warnings, "core"
    except Exception:
        # Not importable, or importable but built for other contracts (e.g. a v1.1 core
        # reading vocab keys that v1.2 removed): fall back unless core is required.
        _forget_core()
        if os.environ.get("REQUIRE_CORE") == "1":
            raise
    if RELAY_DIR not in sys.path:
        sys.path.insert(0, RELAY_DIR)
    from _core_stub import static  # type: ignore
    return static, "stub"


def _forget_core():
    for name in [m for m in sys.modules if m == "core" or m.startswith("core.")]:
        del sys.modules[name]


@functools.lru_cache(maxsize=None)
def name_function():
    _ensure_core_path()
    try:
        import core.names as names  # type: ignore
        for attr in ("name_for", "display_name", "name"):
            fn = getattr(names, attr, None)
            if callable(fn):
                return fn
    except Exception:
        _forget_core()
    if RELAY_DIR not in sys.path:
        sys.path.insert(0, RELAY_DIR)
    from _core_stub import name_for  # type: ignore
    return name_for
