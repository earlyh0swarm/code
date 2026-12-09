"""Heavy stages (rules.md §9.3-§9.6): slots, leases, liveness, refusals, the shard sample. Pure.

One need per heavy stage, `stage:<type>` (validate.stage_need_id). It has `heavy.slots`
slots: one producer slot (which several leases may share when they cover disjoint shards)
and `slots - 1` reproduction slots. A slot is held by
  - an admitted lease, from its start until it expires (no heartbeat within
    `heavy.heartbeat_hours`, or `heavy.max_days` after its start) or is fulfilled (a product
    claim / check citing it by `lease_id`, from the lease's token, while it is live). A
    fulfilled lease holds its slot for good;
  - unleased heavy work that found a free slot when it was ingested (it holds it for good).
Events are replayed in ledger order, so every decision depends only on earlier objects.
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta
from typing import Any, Optional

from . import vocab as V
from .config import RulesConfig, order_key, parse_ts
from .validate import need_stage, stage_need_id


def _p(o: dict) -> dict:
    p = o.get("payload")
    return p if isinstance(p, dict) else {}


# --------------------------------------------------------------------------- shard sample (§9.5)
def sample_seed(content_sha256: str, parent_commit: str, ingested_at: str) -> str:
    return hashlib.sha256(f"{content_sha256}|{parent_commit}|{ingested_at}".encode()).hexdigest()


def draw_sample(seed: str, shard_ids: list[str], fraction: float) -> list[str]:
    """The k = ceil(fraction × N) shard ids with the smallest sha256(seed + "|" + shard_id)."""
    ids = sorted(set(shard_ids))
    k = math.ceil(fraction * len(ids) - 1e-12) if ids else 0
    ranked = sorted(ids, key=lambda s: (hashlib.sha256(f"{seed}|{s}".encode()).hexdigest(), s))
    return sorted(ranked[:k], key=lambda s: hashlib.sha256(f"{seed}|{s}".encode()).hexdigest())


def product_shards(analysis: dict, ptype: str) -> list[str]:
    return [sh["shard_id"] for prod in (analysis.get("products") or []) if isinstance(prod, dict)
            and prod.get("product_type") == ptype for sh in (prod.get("shards") or [])
            if isinstance(sh, dict) and isinstance(sh.get("shard_id"), str)]


def product_sample(obj: dict, ptype: str, parent_commit: Optional[str], cfg: RulesConfig) -> Optional[dict]:
    """status.slots.<need>.sample for a heavy product claim; None until ingest supplies the commit."""
    if not parent_commit or not obj.get("content_sha256") or not obj.get("ingested_at"):
        return None
    seed = sample_seed(obj["content_sha256"], parent_commit, obj["ingested_at"])
    frac = float(cfg.get("heavy", "sample_fraction", ptype, default=0.1))
    analysis = _p(obj).get("analysis") or {}
    return {"product_claim": obj["id"], "seed": seed, "shards": draw_sample(seed, product_shards(analysis, ptype), frac)}


# --------------------------------------------------------------------------- leases
class Lease:
    def __init__(self, obj: dict, heartbeats: list[dict], cfg: RulesConfig) -> None:
        p = _p(obj)
        self.id, self.token, self.obj = obj["id"], obj.get("token_id"), obj
        self.slot = p.get("slot")
        self.shards = frozenset(p.get("shards") or [])
        self.facility = p.get("facility")
        self.fingerprint = (p.get("method") or {}).get("planned_fingerprint")
        self.start = parse_ts(obj.get("received_at"))
        beat = timedelta(hours=float(cfg.get("heavy", "heartbeat_hours", default=72)))
        cap = self.start + timedelta(days=float(cfg.get("heavy", "max_days", default=30)))
        last, self.progress = self.start, 0.0
        for hb in sorted(heartbeats, key=order_key):
            t = parse_ts(hb.get("received_at"))
            if t > last + beat or t >= cap:
                break  # the lease had already expired; later heartbeats cannot revive it
            last = t
            prog = _p(hb).get("progress")
            if isinstance(prog, (int, float)) and not isinstance(prog, bool):
                self.progress = float(prog)
        self.expires = min(last + beat, cap)
        self.fulfilled: Optional[datetime] = None

    def holds(self, t: datetime) -> bool:
        """Does this lease hold its slot at time t?"""
        # a lease is fulfilled only while live, so once fulfilled it holds its slot for good
        return self.start <= t and (t < self.expires or self.fulfilled is not None)

    def live(self, t: datetime) -> bool:
        return self.start <= t < self.expires and (self.fulfilled is None or t < self.fulfilled)

    def state(self, now: datetime) -> str:
        if self.fulfilled is not None and self.fulfilled <= now:
            return "fulfilled"
        return "active" if self.live(now) else "expired"


class Need:
    """Slot bookkeeping for one heavy stage need."""

    def __init__(self, ptype: str, cfg: RulesConfig) -> None:
        self.ptype, self.need_id = ptype, stage_need_id(ptype)
        self.total = int(cfg.get("heavy", "slots", default=3))
        self.leases: list[Lease] = []          # admitted
        self.refused: dict[str, str] = {}      # lease id -> refusal code
        self.unleased: list[tuple[datetime, str, str]] = []  # (time, kind, object id), admitted
        self.unadmitted: set[str] = set()      # unleased work that found no free slot

    def _held(self, kind: str, t: datetime) -> list[Lease]:
        return [ls for ls in self.leases if ls.slot == kind and ls.holds(t)]

    def _unleased_count(self, kind: str, t: datetime) -> int:
        return sum(1 for (u, k, _) in self.unleased if k == kind and u <= t)

    def free(self, kind: str, t: datetime) -> int:
        cap = 1 if kind == "producer" else self.total - 1
        if kind == "producer":
            used = 1 if (self._held("producer", t) or self._unleased_count("producer", t)) else 0
        else:
            used = len(self._held("reproduction", t)) + self._unleased_count("reproduction", t)
        return max(cap - used, 0)

    def refusal(self, lease: Lease) -> Optional[str]:
        t = lease.start
        if lease.fingerprint and any(ls.fingerprint == lease.fingerprint and ls.state(t) in ("active", "fulfilled")
                                     for ls in self.leases):
            return "duplicate_method"
        if lease.slot == "producer":
            holders = self._held("producer", t)
            if self._unleased_count("producer", t):
                return "slot_unavailable"
            if holders:  # shared production: every holder and the newcomer name disjoint shards
                if not lease.shards or any(not h.shards or h.shards & lease.shards for h in holders):
                    return "slot_unavailable"
                if any(h.fulfilled is not None and h.fulfilled <= t for h in holders):
                    return "slot_unavailable"
            return None
        if lease.slot == "reproduction":
            return None if self.free("reproduction", t) > 0 else "slot_unavailable"
        return "slot_unavailable"

    def summary(self, now: datetime) -> dict:
        return {
            "stage": self.ptype, "slots_total": self.total,
            "leases": [{"lease_id": ls.id, "slot": ls.slot, "state": ls.state(now), "progress": round(ls.progress, 6),
                        "token_id": ls.token, "facility": ls.facility, **({"shards": sorted(ls.shards)} if ls.shards else {})}
                       for ls in self.leases],
            "refused": dict(sorted(self.refused.items())),
            "free_producer": self.free("producer", now), "free_reproduction": self.free("reproduction", now),
            "in_progress": sum(1 for ls in self.leases if ls.state(now) == "active"),
        }


def heavy_needs(objects: list[dict], cfg: RulesConfig, product_stage: dict[str, str]) -> tuple[dict[str, Need], dict[str, dict]]:
    """Replay leases, heartbeats and heavy work in ledger order.

    product_stage: claim id -> product type, for product claims. Returns (needs by need id,
    admission by object id: {"need", "slot", "admitted", "lease_id"?, "unleased": bool}).
    """
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=order_key)
    needs = {stage_need_id(pt): Need(pt, cfg) for pt in sorted(V.HEAVY_STAGES)}
    beats: dict[str, list[dict]] = {}
    for o in objs:
        if o.get("kind") == "heartbeat":
            beats.setdefault(_p(o).get("lease_id"), []).append(o)
    lease_by_id: dict[str, Lease] = {}
    admission: dict[str, dict] = {}
    for o in objs:
        kind, p = o.get("kind"), _p(o)
        if kind == "lease" and need_stage(p.get("need_id")) in V.HEAVY_STAGES:
            need = needs[p["need_id"]]
            lease = Lease(o, [hb for hb in beats.get(o["id"], []) if hb.get("token_id") == o.get("token_id")], cfg)
            code = need.refusal(lease)
            if code:
                need.refused[o["id"]] = code
            else:
                need.leases.append(lease)
                lease_by_id[o["id"]] = lease
            continue
        if kind == "claim":
            ptype = product_stage.get(o["id"])
            slot = "producer"
        elif kind == "check":
            ptype = product_stage.get(p.get("target"))
            slot = "reproduction"
            if p.get("check_type") == "critique":
                continue
        else:
            continue
        if ptype not in V.HEAVY_STAGES:
            continue
        need, t = needs[stage_need_id(ptype)], parse_ts(o.get("received_at"))
        lease = lease_by_id.get(p.get("lease_id"))
        if lease is not None and lease.token == o.get("token_id") and lease.slot == slot and lease.live(t) \
                and lease in need.leases:
            lease.fulfilled = t
            admission[o["id"]] = {"need": need.need_id, "slot": slot, "admitted": True, "lease_id": lease.id,
                                  "unleased": False}
        elif need.free(slot, t) > 0:
            need.unleased.append((t, slot, o["id"]))
            admission[o["id"]] = {"need": need.need_id, "slot": slot, "admitted": True, "unleased": True}
        else:
            need.unadmitted.add(o["id"])
            admission[o["id"]] = {"need": need.need_id, "slot": slot, "admitted": False, "unleased": True}
    return needs, admission


def lease_refusal(lease: dict, objects: list[dict], config: Any, product_stage: Optional[dict[str, str]] = None) -> Optional[str]:
    """Ingest-time decision for a new lease (rules.md §9.3): None, 'slot_unavailable' or 'duplicate_method'.

    `objects` are the ledger objects ingested before it; `lease` is the new ledger object.
    """
    from .config import as_config
    cfg = as_config(config)
    stage = need_stage(_p(lease).get("need_id"))
    if stage not in V.HEAVY_STAGES:
        return None
    if product_stage is None:
        product_stage = {o["id"]: V.product_type(_p(o).get("quantity")) for o in objects
                         if isinstance(o, dict) and o.get("kind") == "claim" and V.product_type(_p(o).get("quantity"))}
    needs, _ = heavy_needs(list(objects) + [lease], cfg, product_stage)
    return needs[stage_need_id(stage)].refused.get(lease["id"])


def token_has_heavy_facility(objects: list[dict], token_id: str) -> bool:
    """§9.8: the token's latest lease declares a facility in vocab heavy_facilities."""
    mine = sorted((o for o in objects if isinstance(o, dict) and o.get("kind") == "lease"
                   and o.get("token_id") == token_id and _p(o).get("facility")), key=order_key)
    return bool(mine) and _p(mine[-1]).get("facility") in V.HEAVY_FACILITIES
