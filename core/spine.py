"""v1.3.14: the spine, the one chain from raw data to the early-universe H0 (rules.md §14).

Each link has a key quantity and a status:
  open          no informative value yet
  unreplicated  at least one informative value, none replicated (disputed and stuck values count here)
  replicated    at least one informative value of the key quantity is replicated

Only informative values count: an active claim or observation that is not flagged `uninformative` or
`failed_self_test`. Needs are served upstream-first along the spine (rules.md §9.1).
"""
from __future__ import annotations

from typing import Any, Optional

EXCLUDED_STATUS = ("superseded", "withdrawn")
HELD_FLAGS = ("uninformative", "failed_self_test")
STATUS_RANK = {"open": 0, "unreplicated": 1, "replicated": 2}


def links(cfg: Any) -> list[dict]:
    raw = cfg.get("spine", "links", default=[]) or []
    return [x for x in raw if isinstance(x, dict) and isinstance(x.get("id"), str) and x.get("key")]


def link_of_quantity(cfg: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in links(cfg):
        for q in [ln["key"]] + list(ln.get("also") or []):
            out.setdefault(q, ln["id"])
    return out


def _value(o: dict) -> tuple[Any, Any]:
    p = o.get("payload") or {}
    a = p.get("analysis") if o.get("kind") == "claim" else p
    a = a if isinstance(a, dict) else {}
    return a.get("value"), a.get("sigma")


def spine_status(objs: list[dict], claim_out: dict, cfg: Any) -> dict:
    """Status of every spine link, in chain order, and the weakest (first not replicated) link."""
    wip = int(cfg.get("spine", "wip_cap", default=2))
    rows = []
    for ln in links(cfg):
        qs = [ln["key"]] + list(ln.get("also") or [])
        values, held = [], []
        for o in objs:
            oid = o.get("id")
            if o.get("kind") not in ("claim", "observation") or oid not in claim_out:
                continue
            st = claim_out[oid]
            q = (o.get("payload") or {}).get("quantity")
            if q not in qs or st.get("status") in EXCLUDED_STATUS:
                continue
            v, s = _value(o)
            row = {"id": oid, "quantity": q, "key": q == ln["key"], "status": st.get("status"),
                   **({"value": v} if isinstance(v, (int, float)) and not isinstance(v, bool) else {}),
                   **({"sigma": s} if isinstance(s, (int, float)) and not isinstance(s, bool) else {})}
            hold = [f for f in HELD_FLAGS if f in (st.get("flags") or [])]
            if hold:
                held.append({**row, "held_for": hold})
            else:
                values.append(row)
        key_vals = [r for r in values if r["key"]]
        replicated = [r["id"] for r in key_vals if r["status"] == "replicated"]
        unrep = [r["id"] for r in key_vals if r["status"] != "replicated"]
        status = "replicated" if replicated else ("unreplicated" if key_vals else "open")
        rows.append({"id": ln["id"], "label": ln.get("label", ln["id"]), "key": ln["key"],
                     "also": list(ln.get("also") or []), "status": status, "values": values, "held": held,
                     "replicated": replicated, "unreplicated": unrep,
                     "disputed": [r["id"] for r in key_vals if r["status"] in ("disputed", "stuck")],
                     "at_wip_cap": len(unrep) >= wip})
    weakest = next((r["id"] for r in rows if r["status"] != "replicated"), None)
    return {"links": rows, "weakest": weakest, "wip_cap": wip}


def need_link(item: dict, by_id: dict, lq: dict[str, str]) -> Optional[str]:
    """The spine link a need serves, from its quantity or its target's quantity."""
    q = item.get("quantity")
    if q in lq:
        return lq[q]
    t = by_id.get(item.get("target")) if item.get("target") else None
    if t is not None:
        tq = (t.get("payload") or {}).get("quantity")
        if tq in lq:
            return lq[tq]
    return None


def idea_link(idea: dict, by_id: dict, lq: dict[str, str], order: list[str]) -> tuple[Optional[str], set[str]]:
    """An idea is on the spine when an object it came from is (a check counts through its target)."""
    p = idea.get("payload") or {}
    hits: dict[str, set[str]] = {}
    for ref in p.get("from") or []:
        o = by_id.get(ref)
        if o is None:
            continue
        if o.get("kind") == "check":
            o = by_id.get((o.get("payload") or {}).get("target")) or o
        q = (o.get("payload") or {}).get("quantity")
        if q in lq:
            hits.setdefault(lq[q], set()).add(o["id"])
    if not hits:
        return None, set()
    first = min(hits, key=lambda x: order.index(x) if x in order else len(order))
    return first, hits[first]
