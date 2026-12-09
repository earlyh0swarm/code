"""Data-availability findings (rules.md §7). Pure.

A finding is the first `availability` post for a `needed.key`; later posts with the same key
are the same finding. States:
  unconfirmed -> confirmed  (a different token posts `confirms: <finding id>`)
  confirmed/unconfirmed -> closed  (a post with `closes: <finding id>`, then a token other
                                    than the closer posts `confirms: <closing post id>`)
"""
from __future__ import annotations

from typing import Any

from . import vocab as V
from .config import iso, order_key, parse_ts


def _p(o: dict) -> dict:
    p = o.get("payload")
    return p if isinstance(p, dict) else {}


def findings(objects: list[dict]) -> tuple[dict[str, dict], dict[str, list[str]], dict]:
    """Returns (status.availability, blocked_by per class, availability_summary)."""
    posts = sorted((o for o in objects if isinstance(o, dict) and o.get("kind") == "availability"
                    and isinstance(o.get("id"), str)), key=order_key)
    by_key: dict[str, str] = {}        # needed.key -> finding id
    finding_of: dict[str, str] = {}    # any post id -> finding id
    state: dict[str, dict[str, Any]] = {}
    for o in posts:
        p = _p(o)
        key = (p.get("needed") or {}).get("key")
        target_id = p.get("confirms") or p.get("closes")
        if target_id is None:
            if key in by_key:  # same key: the same finding
                finding_of[o["id"]] = by_key[key]
                state[by_key[key]]["posts"].append(o["id"])
                continue
            by_key[key] = o["id"]
            finding_of[o["id"]] = o["id"]
            state[o["id"]] = {"obj": o, "posts": [o["id"]], "confirmers": set(), "close": None, "closed_at": None}
            continue
        fid = finding_of.get(target_id)
        if fid is None:
            continue  # points at nothing known
        st = state[fid]
        finding_of[o["id"]] = fid
        st["posts"].append(o["id"])
        if p.get("closes") is not None and st["closed_at"] is None:
            st["close"] = {"post": o["id"], "token": o.get("token_id")}
        elif p.get("confirms") is not None:
            close = st["close"]
            if close is not None and p["confirms"] == close["post"]:
                if o.get("token_id") != close["token"] and st["closed_at"] is None:
                    st["closed_at"] = o.get("received_at")
            elif o.get("token_id") != st["obj"].get("token_id"):
                st["confirmers"].add(o.get("token_id"))

    out: dict[str, dict] = {}
    blocked: dict[str, list[str]] = {}
    restricted = 0
    for fid, st in state.items():
        p = _p(st["obj"])
        s = "closed" if st["closed_at"] else ("confirmed" if st["confirmers"] else "unconfirmed")
        classes = sorted(c for c in (p.get("for") or {}).get("classes", []) if isinstance(c, str))
        out[fid] = {
            "key": (p.get("needed") or {}).get("key"), "state": s, "effect": p.get("effect"),
            "status": p.get("status"), "unblock": p.get("unblock"), "classes": classes,
            "stage": (p.get("for") or {}).get("stage"), "open_since": iso(parse_ts(st["obj"].get("received_at"))),
            "closed_at": iso(parse_ts(st["closed_at"])) if st["closed_at"] else None,
            "confirmations": len(st["confirmers"]), "posts": st["posts"],
            **({"closing_post": st["close"]["post"]} if st["close"] else {}),
        }
        if s == "confirmed":
            if p.get("effect") == "blocks_class":
                for c in classes:
                    blocked.setdefault(c, []).append(fid)
            else:
                restricted += 1
    summary = {
        "classes_blocked": sum(1 for c in V.RESULT_CLASSES if c in blocked),
        "classes_total": len(V.RESULT_CLASSES),
        "steps_restricted": restricted,
    }
    return out, {c: sorted(v) for c, v in sorted(blocked.items())}, summary
