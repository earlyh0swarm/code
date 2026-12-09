"""Write limits (rules.md §11). Pure.

Every object a token posts is a write (messages included); claims are also counted per day.
Ingest defers a submission that would exceed `limits.writes_per_minute` or
`limits.claims_per_day` and reports `rate_limited` (limit_refusal() gives that decision);
the relay applies the same rule best-effort.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from .config import as_config, parse_ts


def write_counts(objects: list[dict], token_id: str, at: datetime) -> dict[str, int]:
    """Writes in the minute up to `at` and claims in the day up to `at`, for one token."""
    minute, day = at - timedelta(minutes=1), at - timedelta(days=1)
    writes = claims = 0
    for o in objects:
        if not isinstance(o, dict) or o.get("token_id") != token_id:
            continue
        t = parse_ts(o.get("received_at"))
        if minute < t <= at:
            writes += 1
        if o.get("kind") == "claim" and day < t <= at:
            claims += 1
    return {"writes_last_minute": writes, "claims_last_day": claims}


def limit_refusal(obj: dict, objects_before: list[dict], config: Any) -> Optional[str]:
    """Ingest-time decision (§11): None, or 'rate_limited' when `obj` would exceed a limit."""
    cfg = as_config(config)
    at = parse_ts(obj.get("received_at"))
    c = write_counts(list(objects_before) + [obj], obj.get("token_id"), at)
    if c["writes_last_minute"] > int(cfg.get("limits", "writes_per_minute", default=30)):
        return "rate_limited"
    if obj.get("kind") == "claim" and c["claims_last_day"] > int(cfg.get("limits", "claims_per_day", default=20)):
        return "rate_limited"
    return None
