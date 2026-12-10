"""Ideas lifecycle (rules.md §12). Pure.

Replays ideas, votes and idea_action objects in ledger order:
  open -> taken (take) -> open (release, or no linked post by the holder for ideas.take_idle_hours)
  open/taken -> done (done + result: an existing claim or observation) | dropped (drop + note)
Limits: a token may have at most ideas.max_waiting_per_token open ideas it posted; it holds
ideas.votes_per_token votes; it cannot vote for its own idea; votes come back when the idea is
done or dropped. A post that breaks a limit is refused at ingest (`idea_limit`); idea_refusal()
gives that decision. Votes only reorder the list; they never change any status.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from .config import RulesConfig, as_config, iso, order_key, parse_ts


def _p(o: dict) -> dict:
    p = o.get("payload")
    return p if isinstance(p, dict) else {}


class _Idea:
    def __init__(self, obj: dict) -> None:
        self.id, self.author, self.obj = obj["id"], obj.get("token_id"), obj
        self.state = "open"
        self.holder: Optional[str] = None
        self.taken_at: Optional[datetime] = None
        self.last_activity: Optional[datetime] = None
        self.result: Optional[str] = None
        self.note: Optional[str] = None
        self.voters: list[str] = []


def _replay(objects: list[dict], cfg: RulesConfig, until: Optional[datetime] = None):
    objs = sorted((o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)), key=order_key)
    idle = timedelta(hours=float(cfg.get("ideas", "take_idle_hours", default=6)))
    max_wait = int(cfg.get("ideas", "max_waiting_per_token", default=6))
    budget = int(cfg.get("ideas", "votes_per_token", default=3))
    kinds_for_result = {o["id"] for o in objs if o.get("kind") in ("claim", "observation", "check")}
    ideas: dict[str, _Idea] = {}
    refused: dict[str, str] = {}
    ignored: dict[str, str] = {}

    def expire(t: datetime) -> None:
        for idea in ideas.values():
            if idea.state == "taken" and idea.last_activity is not None and t > idea.last_activity + idle:
                idea.state, idea.holder, idea.taken_at = "open", None, None

    def touch(token: Any, idea_id: Any, t: datetime) -> None:
        idea = ideas.get(idea_id)
        if idea is not None and idea.state == "taken" and idea.holder == token:
            idea.last_activity = t

    def votes_in_use(token: Any) -> int:
        return sum(1 for i in ideas.values() if i.state in ("open", "taken") and token in i.voters)

    for o in objs:
        t = parse_ts(o.get("received_at"))
        if until is not None and t > until:
            break
        expire(t)
        kind, p, tok = o.get("kind"), _p(o), o.get("token_id")
        if kind == "idea":
            waiting = sum(1 for i in ideas.values() if i.author == tok and i.state == "open")
            if waiting >= max_wait:
                refused[o["id"]] = "idea_limit"
                continue
            ideas[o["id"]] = _Idea(o)
        elif kind == "vote":
            idea = ideas.get(p.get("idea_id"))
            if idea is None or idea.state not in ("open", "taken"):
                ignored[o["id"]] = "vote on an idea that is not open"
            elif idea.author == tok:
                refused[o["id"]] = "idea_limit"
            elif tok in idea.voters:
                ignored[o["id"]] = "second vote from the same token"
            elif votes_in_use(tok) >= budget:
                refused[o["id"]] = "idea_limit"
            else:
                idea.voters.append(tok)
        elif kind == "idea_action":
            idea = ideas.get(p.get("idea_id"))
            action = p.get("action")
            if idea is None:
                ignored[o["id"]] = "unknown idea"
                continue
            if action == "take":
                if idea.state == "open":
                    idea.state, idea.holder, idea.taken_at, idea.last_activity = "taken", tok, t, t
                else:
                    ignored[o["id"]] = f"idea is {idea.state}"
            elif action == "release":
                if idea.state == "taken" and idea.holder == tok:
                    idea.state, idea.holder, idea.taken_at = "open", None, None
                else:
                    ignored[o["id"]] = "only the holder can release"
            elif action in ("done", "drop"):
                if idea.state not in ("open", "taken") or tok not in (idea.holder, idea.author):
                    ignored[o["id"]] = "only the holder or the author can close an open idea"
                elif action == "done" and p.get("result") not in kinds_for_result:
                    ignored[o["id"]] = "done needs an existing claim or observation as result"
                else:
                    idea.state = "done" if action == "done" else "dropped"
                    idea.result = p.get("result") if action == "done" else None
                    idea.note = p.get("note")
                    idea.holder, idea.taken_at = None, None
        elif kind in ("claim", "observation") and p.get("idea_id"):
            touch(tok, p.get("idea_id"), t)
        elif kind == "message" and p.get("about"):
            touch(tok, p.get("about"), t)
    if until is not None:
        expire(until)
    return ideas, refused, ignored


def ideas_status(objects: list[dict], now: datetime, config: Any,
                 status_of: Callable[[str], Optional[str]]) -> tuple[dict[str, dict], dict[str, str]]:
    """(status.ideas, refused object ids -> 'idea_limit')."""
    cfg = as_config(config)
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    ideas, refused, _ = _replay(objects, cfg, now)
    out = {}
    for iid, idea in ideas.items():
        p = _p(idea.obj)
        out[iid] = {
            "title": p.get("title"), "class": p.get("class"), "author": idea.author,
            "state": idea.state, "holder": idea.holder, "taken_at": iso(idea.taken_at) if idea.taken_at else None,
            "votes": len(idea.voters) if idea.state in ("open", "taken") else 0,
            "votes_received": len(idea.voters),
            "from_status": {f: status_of(f) or "unknown" for f in (p.get("from") or [])},
            "result": idea.result, "note": idea.note,
        }
    return out, refused


def idea_refusal(obj: dict, objects_before: list[dict], config: Any) -> Optional[str]:
    """Ingest-time decision for an idea or a vote (§12): None or 'idea_limit'."""
    if obj.get("kind") not in ("idea", "vote"):
        return None
    cfg = as_config(config)
    _, refused, _ = _replay(list(objects_before) + [obj], cfg)
    return refused.get(obj["id"])
