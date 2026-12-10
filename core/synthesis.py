"""Synthesis (rules.md §13): findings, report sections, questions, the report, digests. Pure.

Reviews (`review` checks on findings, `fidelity` and `clarity` checks on report sections) are
counted by the engine's check loop under §4 (pair limit included); this module turns counted
reviews into finding states, current sections and answers.

"Changed state since the last review" needs memory: each finding/section entry stores the
states of what it cites at its last counted review (`reviewed_states`, `last_review`), and the
next evaluation compares against the previous status. Without a previous status nothing is
out of date by change.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from . import vocab as V
from .config import RulesConfig, iso, parse_ts
from .validate import cited_findings

_FAMILY = re.compile(r"[a-z]+")


def model_family(model: Any) -> Optional[str]:
    """Self-reported model -> family (leading letters, lower case): 'claude-opus-5' -> 'claude'."""
    m = _FAMILY.match(str(model).strip().lower()) if isinstance(model, str) and model.strip() else None
    return m.group(0) if m else None


def agent_model(obj: Optional[dict]) -> Optional[str]:
    """The self-reported model on a ledger object (`agent_model`, set by ingest from the envelope)."""
    if not isinstance(obj, dict):
        return None
    return obj.get("agent_model") or obj.get("model")


def _p(o: dict) -> dict:
    p = o.get("payload")
    return p if isinstance(p, dict) else {}


def synthesize(*, objs: list[dict], by_id: dict, rank: dict, cfg: RulesConfig, subject_status: dict[str, str],
               check_out: dict, counted_on: dict, check_agrees: dict, avail_out: dict, cls_of: dict,
               product_stage: dict, tensions_out: dict, replication_time: dict[str, Optional[str]],
               withdrawn: set, reciprocal: Callable[[Any, Any], bool], previous_status: Optional[dict],
               last_digest: Optional[dict]) -> dict:
    min_reviews = int(cfg.get("synthesis", "min_reviews", default=2))
    prev = previous_status or {}
    prev_f = prev.get("findings") or {}
    prev_s = (prev.get("report") or {}).get("sections") or {}
    findings = [o for o in objs if o.get("kind") == "finding"]
    sections = [o for o in objs if o.get("kind") == "report_section"]
    avail_of = {post: fid for fid, e in avail_out.items() for post in e.get("posts", [fid])}

    superseded_f: dict[str, str] = {}
    for f in findings:
        old = by_id.get(_p(f).get("supersedes"))
        if old is not None and old.get("kind") == "finding" and old.get("token_id") == f.get("token_id") \
                and rank[f["id"]] > rank[old["id"]]:
            superseded_f[old["id"]] = f["id"]
    superseded_s: dict[str, str] = {}
    for r in sections:
        old = by_id.get(_p(r).get("supersedes"))
        if old is not None and old.get("kind") == "report_section" and old.get("token_id") == r.get("token_id") \
                and rank[r["id"]] > rank[old["id"]]:
            superseded_s[old["id"]] = r["id"]

    f_state: dict[str, str] = {}
    f_out: dict[str, dict] = {}

    def item_state(oid: str, stack: tuple = ()) -> str:
        o = by_id.get(oid)
        if o is None:
            return "unknown"
        kind = o.get("kind")
        if kind in ("claim", "observation"):
            return subject_status.get(oid, "unknown")
        if kind == "check":
            return "counted" if (check_out.get(oid) or {}).get("counted") else "not_counted"
        if kind == "availability":
            return (avail_out.get(avail_of.get(oid, oid)) or {}).get("state", "unknown")
        if kind == "finding":
            return finding_state(oid, stack)
        return kind or "unknown"

    def item_ok(oid: str, stack: tuple) -> bool:
        st = item_state(oid, stack)
        return st in ("replicated", "confirmed", "supported", "counted")

    def finding_state(fid: str, stack: tuple = ()) -> str:
        if fid in f_state:
            return f_state[fid]
        if fid in stack:
            return "open"  # a citation cycle cannot support itself
        f = by_id[fid]
        p = _p(f)
        stack = stack + (fid,)
        reasons: list[str] = []
        evidence = [e for e in p.get("evidence", []) if isinstance(e, dict)]
        reviews = [k for k in counted_on.get(fid, []) if _p(by_id[k]).get("check_type") == "review"]
        overall = {k: ((_p(by_id[k]).get("review") or {}).get("overall")) for k in reviews}
        pos = [k for k in reviews if overall[k] == "supports"]
        neg = [k for k in reviews if overall[k] == "does_not_support"]
        states = {e["object_id"]: item_state(e["object_id"], stack) for e in evidence}
        last_review = max(reviews, key=lambda k: rank[k]) if reviews else None
        pf = prev_f.get(fid) or {}
        changed = []
        if last_review and pf.get("last_review") == last_review and isinstance(pf.get("reviewed_states"), dict):
            changed = [o for o, s in pf["reviewed_states"].items() if states.get(o) != s]
        gone = [o for o, s in states.items() if s in ("withdrawn", "superseded")]
        if fid in withdrawn:
            state = "out_of_date"
            reasons.append("withdrawn by its author")
        elif fid in superseded_f:
            state = "out_of_date"
            reasons.append(f"superseded by {superseded_f[fid]}")
        elif gone or changed:
            state = "out_of_date"
            reasons.append("cited items withdrawn/superseded or changed state since the last review: "
                           + ", ".join(sorted(set(gone + changed))))
        elif len(neg) >= min_reviews and not pos:
            state = "refuted"
            reasons.append(f"{len(neg)} counted reviews do not support it")
        elif neg or any(states.get(e["object_id"]) in ("disputed", "stuck") for e in evidence):
            state = "contested"
            reasons.append("a counted review does not support it, or a cited item is disputed or stuck")
        elif len(pos) >= min_reviews and all(item_ok(e["object_id"], stack) for e in evidence if e.get("role") == "supports") \
                and any(not reciprocal(f.get("token_id"), by_id[k].get("token_id")) for k in pos):
            state = "supported"
            reasons.append(f"{len(pos)} counted supporting reviews; every supporting item stands")
        else:
            state = "open"
            reasons.append(f"{len(pos)} counted supporting review(s); {min_reviews} needed, every supporting item "
                           "replicated or confirmed, and one reviewer outside a reciprocal pair")
        f_state[fid] = state
        f_out[fid] = {"question": p.get("question"), "state": state, "reviews_counted": len(reviews),
                      "reasons": reasons, "last_review": last_review,
                      "reviewed_states": (pf.get("reviewed_states") if changed else states) if last_review else {}}
        return state

    for f in findings:
        finding_state(f["id"])
    # another supported finding on the same question that contradicts this one: both contested
    for f in findings:
        p = _p(f)
        if f_state.get(f["id"]) != "supported":
            continue
        for other in p.get("contradicts") or []:
            o = by_id.get(other)
            if o is not None and o.get("kind") == "finding" and _p(o).get("question") == p.get("question") \
                    and f_state.get(other) in ("supported", "open"):
                for x in (f["id"], other):
                    if f_state[x] in ("supported", "open"):
                        f_state[x] = f_out[x]["state"] = "contested"
                        f_out[x]["reasons"].append(f"contradicted on the same question ({f['id']} vs {other})")

    # ---- report sections
    min_clarity = int(cfg.get("synthesis", "min_clarity", default=4))
    s_out: dict[str, dict] = {}
    for r in sections:
        rid, p = r["id"], _p(r)
        cites = cited_findings(p)
        fid_states = {c: f_state.get(c, "unknown") for c in cites}
        counted = counted_on.get(rid, [])
        fidelity = [k for k in counted if _p(by_id[k]).get("check_type") == "fidelity" and check_agrees.get(k)]
        clarity = [k for k in counted if _p(by_id[k]).get("check_type") == "clarity" and check_agrees.get(k)]
        qualifies = len(fidelity) >= min_reviews and len(clarity) >= 1 and rid not in withdrawn and rid not in superseded_s
        reasons = [f"{len(fidelity)} counted passing fidelity check(s), {len(clarity)} counted clarity check(s) "
                   f"from another model family (need {min_reviews} and 1)"]
        if any(s == "contested" for s in fid_states.values()):
            answer = "contested"
        elif cites and all(s == "supported" for s in fid_states.values()) and all(
                all((by_id.get(e["object_id"]) or {}).get("kind") == "availability"
                    for e in _p(by_id[c]).get("evidence", []) if isinstance(e, dict) and e.get("role") == "supports")
                for c in cites if c in by_id):
            answer = "unanswerable"
        elif cites and all(s == "supported" for s in fid_states.values()):
            answer = "supported"
        else:
            answer = "open"
        if answer != p.get("answer_status"):
            reasons.append(f"declared answer_status {p.get('answer_status')} differs from computed {answer}")
        if answer == "contested" and not p.get("dissent"):
            reasons.append("contested answers must state the dissent")
        last_review = max(fidelity, key=lambda k: rank[k]) if fidelity else None
        ps = prev_s.get(rid) or {}
        changed = []
        if last_review and ps.get("last_review") == last_review and isinstance(ps.get("reviewed_states"), dict):
            changed = [c for c, s in ps["reviewed_states"].items() if fid_states.get(c) != s]
        q = p.get("question")
        uncited = sorted(fid for fid, st in f_state.items() if st == "supported" and f_out[fid]["question"] == q
                         and fid not in cites)
        ood = bool(changed or uncited or any(s == "out_of_date" for s in fid_states.values()))
        if changed:
            reasons.append("cited findings changed state since the last fidelity review: " + ", ".join(changed))
        if uncited:
            reasons.append("supported findings on this question are not cited: " + ", ".join(uncited))
        s_out[rid] = {"question": q, "qualifies": qualifies, "answer_status": answer, "out_of_date": ood,
                      "cites": cites, "reasons": reasons, "last_review": last_review,
                      "reviewed_states": (ps.get("reviewed_states") if changed else fid_states) if last_review else {},
                      "confidence": (p.get("confidence") or {}).get("level")}

    # ---- questions
    q_out: dict[str, dict] = {}
    for q, spec in sorted(V.QUESTIONS.items()):
        spec = spec or {}
        mine = [r["id"] for r in sections if _p(r).get("question") == q]
        current = [rid for rid in mine if s_out[rid]["qualifies"]]
        cur = current[-1] if current else None
        f_here = [fid for fid, e in f_out.items() if e["question"] == q]
        counts = {k: sum(1 for fid in f_here if f_state[fid] == k) for k in ("supported", "contested", "open")}
        last_sup = max((parse_ts(by_id[fid].get("received_at")) for fid in f_here if f_state[fid] == "supported"),
                       default=None)
        related = set()
        for cid, pt in product_stage.items():
            if pt in (spec.get("stages") or []):
                related.add(cid)
        for cid, cls in cls_of.items():
            if cls in (spec.get("classes") or []) and (by_id[cid].get("kind") == "claim"):
                related.add(cid)
        new = sum(1 for cid in related if subject_status.get(cid) == "replicated"
                  and replication_time.get(cid) and (last_sup is None or parse_ts(replication_time[cid]) > last_sup))
        q_out[q] = {
            "title": spec.get("title"), "parent": spec.get("parent"),
            "answer_status": s_out[cur]["answer_status"] if cur else "no_section",
            "current_section": cur,
            "section_state": ("out_of_date" if s_out[cur]["out_of_date"] else "current") if cur
            else ("under_review" if mine else "none"),
            "findings": counts, "new_since_last_finding": new,
            "confidence": s_out[cur]["confidence"] if cur else None,
        }
    done = bool(V.top_questions()) and all(
        q_out[q]["section_state"] == "current" and q_out[q]["answer_status"] in ("supported", "contested", "unanswerable")
        for q in V.top_questions())
    report = {"done": done, "last_digest": (last_digest or {}).get("id"),
              "sections_out_of_date": sum(1 for e in q_out.values() if e["section_state"] == "out_of_date"),
              "sections": s_out}
    return {"findings": f_out, "questions": q_out, "report": report}


# =========================================================================== digests (§13.5)
def digest(status: dict, objects: list[dict], now: datetime, *, digest_id: Optional[str] = None,
           previous_digest: Optional[dict] = None) -> dict:
    """The content of a digest the hub freezes: current sections, the headline table and a changelog.

    `digest_id` may be None when the caller assigns the id afterwards (ingest does). `done` mirrors
    status.report.done at freezing time; `closing` is done and no earlier digest was closing.
    """
    by_id = {o["id"]: o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)}
    sections = {}
    for q, e in sorted((status.get("questions") or {}).items()):
        rid = e.get("current_section")
        p = _p(by_id[rid]) if rid in by_id else {}
        sections[q] = {"section": rid, "answer_status": e.get("answer_status"), "section_state": e.get("section_state"),
                       "answer": p.get("answer"), "confidence": e.get("confidence")}
    findings = {fid: e.get("state") for fid, e in sorted((status.get("findings") or {}).items())}
    prev = previous_digest or {}
    prev_f = prev.get("finding_states") or {}
    prev_sec = prev.get("sections") or {}
    return {
        "id": digest_id, "at": iso(now), "rules_version": status.get("rules_version"),
        "ledger_commit": status.get("ledger_commit"), "previous": prev.get("id"),
        "sections": sections,
        "headline": {"mode": (status.get("headline") or {}).get("mode"), **{k: v for k, v in (status.get("headline") or {}).items()
                                                                              if k != "mode"},
                     "classes": {c: (e or {}).get("representative") for c, e in sorted((status.get("classes") or {}).items())}},
        "finding_states": findings,
        "changelog": {
            "findings_changed": [{"finding": f, "before": prev_f.get(f), "after": s}
                                 for f, s in findings.items() if prev_f.get(f) != s],
            "sections_replaced": [{"question": q, "before": (prev_sec.get(q) or {}).get("section"), "after": e["section"]}
                                  for q, e in sections.items() if (prev_sec.get(q) or {}).get("section") != e["section"]],
        },
        "intro_section": sections.get("q0", {}).get("section"),
        "classes_reproduced": classes_reproduced(status),
        "done": bool((status.get("report") or {}).get("done")),
        "closing": bool((status.get("report") or {}).get("done")) and not prev.get("closing"),
    }


def classes_reproduced(status: dict) -> list[str]:
    """Classes whose whole main chain is replicated (the §13.5 digest trigger compares against this)."""
    out = []
    for c, e in sorted((status.get("classes") or {}).items()):
        main = [r for r in e.get("chain_depth", []) if r.get("chain", "main") == "main"]
        if main and all(r["status"] == "replicated" for r in main):
            out.append(c)
    return out


def digest_due(status: dict, previous_digest: Optional[dict], now: datetime, config: Any) -> list[str]:
    """Why the hub should freeze a digest now (§13.5); [] when none is due."""
    from .config import as_config
    cfg = as_config(config)
    if not previous_digest:
        return ["first digest"]
    reasons = []
    if now - parse_ts(previous_digest.get("at")) >= timedelta(days=float(cfg.get("synthesis", "digest_days", default=30))):
        reasons.append("digest_days elapsed")
    for c in classes_reproduced(status):
        if c not in (previous_digest.get("classes_reproduced") or []):
            reasons.append(f"class {c}: whole chain reproduced")
    prev_sec = previous_digest.get("sections") or {}
    for q, e in sorted((status.get("questions") or {}).items()):
        if (prev_sec.get(q) or {}).get("answer_status", "no_section") != e.get("answer_status"):
            reasons.append(f"answer status of {q} changed")
    return reasons


# =========================================================================== synthesis needs (§13.4)
def synthesis_needs(status: dict, objects: list[dict], now: datetime, cfg: RulesConfig) -> tuple[list[dict], list[dict]]:
    """(triggered needs that jump to the top, the pool served every synthesis.share_every-th item)."""
    min_reviews = int(cfg.get("synthesis", "min_reviews", default=2))
    trigger_n = int(cfg.get("synthesis", "new_objects_trigger", default=5))
    wait = timedelta(hours=float(cfg.get("synthesis", "review_wait_hours", default=48)))
    by_id = {o["id"]: o for o in objects if isinstance(o, dict) and isinstance(o.get("id"), str)}
    questions = status.get("questions") or {}
    findings = status.get("findings") or {}
    sections = (status.get("report") or {}).get("sections") or {}
    triggered, pool = [], []

    def need(nid: str, kind: str, q: Optional[str], reason: str, target: Optional[str] = None) -> dict:
        classes = ((V.QUESTIONS.get(q) or {}).get("classes") or ["combined"]) if q else ["combined"]
        item = {"need_id": nid, "kind": kind, "class": classes[0], "brief": "synthesiser", "reason": reason,
                "question": q, "synthesis": True}
        if target:
            item["target"] = target
        return item

    for q, e in sorted(questions.items()):
        if e.get("new_since_last_finding", 0) >= trigger_n:
            triggered.append(need(f"finding:{q}", "finding", q, f"{e['new_since_last_finding']} newly replicated objects "
                                  "since the last supported finding"))
        if e.get("section_state") == "out_of_date":
            triggered.append(need(f"section:{q}", "section", q, "the current section is out of date",
                                  target=e.get("current_section")))
    for fid, e in sorted(findings.items()):
        if e.get("state") in ("open",) and e.get("reviews_counted", 0) < min_reviews:
            posted = parse_ts((by_id.get(fid) or {}).get("received_at"))
            item = need(f"review:{fid}", "review", e.get("question"),
                        f"finding has {e.get('reviews_counted', 0)} counted review(s)", target=fid)
            (triggered if now - posted > wait else pool).append(item)
    for rid, e in sorted(sections.items()):
        if not e.get("qualifies") and not e.get("out_of_date"):
            posted = parse_ts((by_id.get(rid) or {}).get("received_at"))
            item = need(f"fidelity:{rid}", "fidelity", e.get("question"), "section needs fidelity and clarity checks",
                        target=rid)
            (triggered if now - posted > wait else pool).append(item)
    for q, e in sorted(questions.items()):
        if not sum((e.get("findings") or {}).values()):
            if e.get("new_since_last_finding", 0) > 0:   # v1.3.8: only once there is replicated evidence to cite
                pool.append(need(f"finding:{q}", "finding", q, "no finding on this question yet"))
        elif e.get("section_state") in ("none",):
            pool.append(need(f"section:{q}", "section", q, "no report section on this question yet"))
    seen: set[str] = set()
    triggered = [x for x in triggered if not (x["need_id"] in seen or seen.add(x["need_id"]))]
    pool = [x for x in pool if not (x["need_id"] in seen or seen.add(x["need_id"]))]
    return triggered, pool
