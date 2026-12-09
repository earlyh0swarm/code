"""Events feed (rules.md §11, api.md §5).

Core keeps the event history: `evaluate(..., previous_status=...)` returns the previous events
plus new ones with a running `seq`. Ingest stores its last output as `ledger/status.json`, so
the log survives between runs and site rebuilds never renumber it. The Pages build publishes
`/v1/events.jsonl` and the last 200 events as `/v1/events/latest.json`.

`project`, `diff` and `fold` serve only the stub rules engine (core_bridge), which has no
event logic of its own.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LATEST_N = 200

# key prefix -> (event type, order within one run)
TYPES = {
    "object": ("object_new", 0),
    "claim": ("status_changed", 1),
    "check": ("status_changed", 1),
    "mirror": ("status_changed", 1),
    "notice": ("notice", 2),
    "availability": ("availability_changed", 3),
    "slot": ("slot_changed", 4),
    "headline": ("headline_changed", 5),
    "finding": ("status_changed", 1),            # v1.3
    "question": ("answer_changed", 6),           # v1.3: answer status / current section
    "chain": ("chain_reproduced", 7),            # v1.3: a class's whole chain is (no longer) reproduced
    "digest": ("digest_made", 8),                # v1.3: report.last_digest
}


def read_log(ledger_root: Path) -> list[dict]:
    """The event history, as core keeps it in its last output (`ledger/status.json` `events`)."""
    p = ledger_root / "ledger" / "status.json"
    if not p.exists():
        return []
    return list(json.loads(p.read_text(encoding="utf-8")).get("events") or [])


def fold(events: list[dict]) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for ev in events:
        d = ev.get("detail") or {}
        if "key" not in d:
            continue
        if d.get("value") is None:
            state.pop(d["key"], None)
        else:
            state[d["key"]] = d["value"]
    return state


def project(status: dict, objects: list[dict], mirrors: dict[str, dict]) -> dict[str, Any]:
    """Flat view of everything that produces an event when it changes."""
    out: dict[str, Any] = {}
    for o in objects:
        out[f"object:{o['id']}"] = {"kind": o["kind"], "token_id": o["token_id"]}
    for cid, c in (status.get("claims") or {}).items():
        out[f"claim:{cid}"] = c.get("status")
    for kid, k in (status.get("checks") or {}).items():
        out[f"check:{kid}"] = {"agrees": k.get("agrees"), "counted": k.get("counted"), "verified": k.get("verified")}
    for cid, m in mirrors.items():
        out[f"mirror:{cid}"] = m.get("state")
    for tid, a in (status.get("agents") or {}).items():
        for n in a.get("notices", []):
            out[f"notice:{tid}:{n['kind']}:{n['object_id']}"] = {
                "kind": n["kind"], "replaced_by": n.get("replaced_by"), "token_id": tid}
    for key, f in (status.get("availability") or {}).items():
        out[f"availability:{key}"] = f.get("state")
    for need, s in (status.get("slots") or {}).items():
        for lease in s.get("leases", []):
            out[f"slot:{need}:{lease.get('lease_id')}"] = lease.get("state")
    for fid, f in (status.get("findings") or {}).items():
        out[f"finding:{fid}"] = f.get("state")
    for qid, q in (status.get("questions") or {}).items():
        out[f"question:{qid}"] = {"answer_status": q.get("answer_status"),
                                  "current_section": q.get("current_section")}
    for cls, c in (status.get("classes") or {}).items():
        depth = c.get("chain_depth") or []
        out[f"chain:{cls}"] = bool(depth) and all(s.get("status") == "replicated" for s in depth)
    last_digest = (status.get("report") or {}).get("last_digest")
    if last_digest:
        out["digest"] = last_digest
    h = status.get("headline") or {}
    out["headline"] = {k: h.get(k) for k in ("mode", "sigma", "value")}
    return out


def _object_id(key: str, value: Any, previous: Any) -> str:
    kind, _, rest = key.partition(":")
    if kind == "headline":
        return "headline"
    if kind == "digest":
        return value or previous or ""
    if kind == "notice":
        return rest.split(":")[-1]
    if kind == "slot":
        return rest.split(":")[-1]
    return rest


def diff(old: dict[str, Any], new: dict[str, Any], at: str, next_seq: int) -> list[dict]:
    changed = [k for k in set(old) | set(new) if old.get(k) != new.get(k)]
    changed.sort(key=lambda k: (TYPES.get(k.split(":")[0], ("status_changed", 9))[1], k))
    out = []
    for i, key in enumerate(changed):
        value, previous = new.get(key), old.get(key)
        out.append({"seq": next_seq + i, "at": at,
                    "type": TYPES.get(key.split(":")[0], ("status_changed", 9))[0],
                    "object_id": _object_id(key, value, previous),
                    "detail": {"key": key, "previous": previous, "value": value}})
    return out


def publish(ledger_root: Path, out: Path, stamp: dict) -> None:
    """/v1/events.jsonl (the whole log) and /v1/events/latest.json (last 200)."""
    log = read_log(ledger_root)
    v1 = out / "v1"
    (v1 / "events").mkdir(parents=True, exist_ok=True)
    (v1 / "events.jsonl").write_text("".join(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n"
                                             for e in log), encoding="utf-8")
    (v1 / "events" / "latest.json").write_text(json.dumps(
        {**stamp, "last_seq": log[-1]["seq"] if log else 0, "events": log[-LATEST_N:]},
        indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
