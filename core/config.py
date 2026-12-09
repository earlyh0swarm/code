"""RulesConfig, the config loader (the only I/O helper) and shared time/serialisation helpers."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

RULES_FILE = "rules_v1.yaml"


@dataclass(frozen=True)
class RulesConfig:
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> "RulesConfig":
        return cls(raw=json.loads(json.dumps(d)))  # private deep copy

    def get(self, *path: str, default: Any = None) -> Any:
        node: Any = self.raw
        for p in path:
            if not isinstance(node, dict) or p not in node:
                return default
            node = node[p]
        return node

    @property
    def version(self) -> str:
        return str(self.get("rules_version", default="1.2.0"))

    def timeout_min(self, cls: str) -> int:
        t = self.get("spotcheck", "timeout_minutes", default={}) or {}
        return int(t.get(cls, t.get("default", 45)))


def load_config(path: Optional[str] = None, recipe: Optional[str] = None) -> RulesConfig:
    """Read rules_v1.yaml and, optionally, the headline recipe YAML.

    This is the I/O boundary: call it outside the engine and pass the result in. A loaded
    recipe is stored under `recipe` and used by evaluate() when ledger/meta.json names one.
    """
    import pathlib

    import yaml  # PyYAML, pinned in core/requirements.txt

    p = pathlib.Path(path) if path else pathlib.Path(__file__).with_name(RULES_FILE)
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if recipe:
        from .recipe import normalize  # validates the format (core/recipe.py)
        raw["recipe"] = normalize(yaml.safe_load(pathlib.Path(recipe).read_text(encoding="utf-8")))
    return RulesConfig.from_dict(raw)


def as_config(config: Any) -> RulesConfig:
    if isinstance(config, RulesConfig):
        return config
    if isinstance(config, dict):
        return RulesConfig.from_dict(config)
    raise TypeError("config must be a RulesConfig or dict")


def parse_ts(s: Any) -> datetime:
    if isinstance(s, datetime):
        dt = s
    elif isinstance(s, str) and s:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    else:
        return datetime.min.replace(tzinfo=timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def order_key(o: dict) -> tuple:
    """Ledger order: received_at, then id."""
    return (parse_ts(o.get("received_at")), str(o.get("id")))


def dumps(status: Any) -> str:
    """Canonical serialisation of engine output (byte-for-byte stable)."""
    return json.dumps(status, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
