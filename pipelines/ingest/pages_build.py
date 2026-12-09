#!/usr/bin/env python3
"""Pages build for the ledger repo (api.md §5).

  build  run core.rules.evaluate/needs over the ledger, write status.json and
         needs.json, then hand over to WS5's `site/build.py`. Until that file
         exists, a stub writes the /v1/*.json read API and a plain index page.
  wait   print how many seconds to wait so deploys are at least
         --interval seconds apart (the debounce used by pages.yml)

Aggregates are written only to the output folder, never committed.
"""
from __future__ import annotations

import argparse
import html
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

import core_bridge  # noqa: E402
import events as events_feed  # noqa: E402
from ingest import (KIND_PREFIX, attach_last_digest, iso, kind_dir, latest_digest, load_mirrors,  # noqa: E402
                    parse_iso, read_json, recipe_path, status_path)  # noqa: E402

SITE_BUILD = core_bridge.REPO_ROOT / "site" / "build.py"


def dump(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def load_ledger(root: Path) -> tuple[list[dict], dict[str, dict], dict]:
    objects = []
    for kind in KIND_PREFIX:
        for p in sorted((root / "ledger" / kind_dir(kind)).glob("*.json")):
            objects.append(read_json(p))
    objects.sort(key=lambda o: o["id"])
    reruns = {p.stem: read_json(p) for p in sorted((root / "reruns").glob("*.json"))}
    meta = read_json(root / "ledger" / "meta.json", {}) or {}
    return objects, reruns, meta


def aggregate(ledger: Path, work: Path, commit: str, now: datetime, core=None) -> tuple[dict, dict]:
    core = core or core_bridge.load()
    objects, reruns, meta = load_ledger(ledger)
    config = core.load_config(recipe_path(meta.get("recipe")))
    # Publish what ingest recorded (ledger/status.json, core's last output), so status.json, the
    # events feed and the agent files agree with each other and with the ledger commit. A ledger
    # that has none yet (a fresh or test ledger) is evaluated here.
    status = read_json(status_path(ledger))
    if status is None:
        status = core.evaluate(objects, reruns, now, config, mirrors=load_mirrors(ledger), ledger_commit=commit,
                               meta=meta, last_digest=latest_digest(ledger))
    attach_last_digest(status, ledger)
    status["generated_at"], status["ledger_commit"] = iso(now), commit
    needs = {"generated_at": iso(now), "ledger_commit": commit,
             "needs": core.needs(status, objects, now, config)}
    dump(work / "status.json", status)
    dump(work / "needs.json", needs)
    return status, needs


def stub_site(ledger: Path, out: Path, status: dict, needs: dict) -> None:
    """Fallback until site/build.py lands: the /v1 read API and a minimal page."""
    objects, reruns, _ = load_ledger(ledger)
    stamp = {"generated_at": status["generated_at"], "ledger_commit": status["ledger_commit"]}
    v1 = out / "v1"
    dump(v1 / "status.json", status)
    dump(v1 / "needs.json", needs)
    checks_on: dict[str, list[str]] = {}
    for o in objects:
        if o["kind"] == "check":
            checks_on.setdefault(o["payload"].get("target"), []).append(o["id"])
    index = []
    for o in objects:
        if o["kind"] not in ("claim", "check"):
            continue
        section = "claims" if o["kind"] == "claim" else "checks"
        entry = status.get(section, {}).get(o["id"])
        dump(v1 / section / f"{o['id']}.json", {**stamp, "object": o, "status": entry,
                                                 "checks": checks_on.get(o["id"], []),
                                                 "rerun": reruns.get(o["id"])})
        if o["kind"] == "claim":
            an = o["payload"].get("analysis", {})
            index.append({"id": o["id"], "quantity": o["payload"].get("quantity"),
                          "value": an.get("value"), "sigma": an.get("sigma"),
                          "class": (entry or {}).get("derived_class", o["payload"].get("class")),
                          "level": an.get("level"), "status": (entry or {}).get("status"),
                          "flags": (entry or {}).get("flags", [])})
    dump(v1 / "claims.json", {**stamp, "claims": index})
    by_token: dict[str, list[str]] = {}
    for o in objects:
        by_token.setdefault(o["token_id"], []).append(o["id"])
    for tid, ids in by_token.items():
        mine = set(ids)
        against = sorted(o["id"] for o in objects
                         if o["kind"] == "check" and o["payload"].get("target") in mine)
        dump(v1 / "agents" / f"{tid}.json", {**stamp, "token_id": tid, "objects": ids, "checks_against": against})
    with open(v1 / "export.jsonl", "w", encoding="utf-8") as fh:
        for o in objects:
            fh.write(json.dumps(o, sort_keys=True, ensure_ascii=False) + "\n")
    contracts = core_bridge.CONTRACTS
    shutil.copytree(contracts / "schemas", v1 / "schemas", dirs_exist_ok=True)
    shutil.copy(contracts / "vocab.yaml", v1 / "vocab.yaml")
    rows = "".join(
        f"<tr><td>{html.escape(c['id'])}</td><td>{html.escape(str(c['class']))}</td>"
        f"<td>{c['value']} ± {c['sigma']}</td><td>{html.escape(str(c['status']))}</td></tr>"
        for c in index)
    (out / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><title>h0-early ledger</title>"
        "<h1>h0-early ledger</h1><p>Placeholder page; the full site is not built yet.</p>"
        f"<table><tr><th>id</th><th>class</th><th>H0</th><th>status</th></tr>{rows}</table>"
        f"<footer>ledger commit {html.escape(status['ledger_commit'])}, "
        f"{html.escape(status['generated_at'])}</footer>\n", encoding="utf-8")


def publish_v12(out: Path, status: dict) -> None:
    """api.md §5 (v1.2): /v1/tensions.json and /v1/availability.json. WS5 renders the HTML."""
    stamp = {"generated_at": status["generated_at"], "ledger_commit": status["ledger_commit"]}
    classes = status.get("classes", {})
    dump(out / "v1" / "tensions.json", {
        **stamp,
        "tensions": status.get("tensions", {}),
        "class_consistency": {c: v["consistency"] for c, v in sorted(classes.items()) if "consistency" in v},
    })
    findings = status.get("availability", {})
    dump(out / "v1" / "availability.json", {
        **stamp,
        "summary": status.get("availability_summary",
                              {"classes_blocked": 0, "classes_total": 0, "steps_restricted": 0}),
        "open": {k: v for k, v in sorted(findings.items()) if v.get("state") != "closed"},
        "closed": {k: v for k, v in sorted(findings.items()) if v.get("state") == "closed"},
    })


def build(ledger: Path, out: Path, commit: str, now: datetime, core=None) -> str:
    out.mkdir(parents=True, exist_ok=True)
    work = out.parent / (out.name + ".work")
    status, needs = aggregate(ledger, work, commit, now, core)
    if SITE_BUILD.exists():
        subprocess.run([sys.executable, str(SITE_BUILD), "--ledger", str(ledger),
                        "--status", str(work / "status.json"), "--needs", str(work / "needs.json"),
                        "--out", str(out)], check=True)
        used = "site"
    else:
        stub_site(ledger, out, status, needs)
        used = "stub"
    publish_v12(out, status)
    publish_v121(ledger, out, status)
    publish_v13(ledger, out, status)
    return used


def message_threads(objects: list[dict]) -> dict[str, list[dict]]:
    """api.md §5 (v1.2.2): threads keyed by the object a message is about, or its topic; a reply
    joins its parent's thread. Oldest first."""
    key_of: dict[str, str] = {}
    threads: dict[str, list[dict]] = {}
    for o in sorted((o for o in objects if o["kind"] == "message"), key=lambda o: o["id"]):
        p = o["payload"]
        key = p.get("about") or key_of.get(p.get("reply_to", "")) or p.get("topic") or "general"
        key_of[o["id"]] = key
        threads.setdefault(key, []).append(o)
    return threads


def publish_v13(ledger: Path, out: Path, status: dict) -> None:
    """api.md §5: ideas.json and messages/* (v1.2.2); report.json, findings/<id>.json and
    digests/* (v1.3). WS5 renders the HTML."""
    objects, _, _ = load_ledger(ledger)
    stamp = {"generated_at": status["generated_at"], "ledger_commit": status["ledger_commit"]}
    v1 = out / "v1"
    by_id = {o["id"]: o for o in objects}
    dump(v1 / "ideas.json", {**stamp, "ideas": status.get("ideas", {})})
    for key, msgs in message_threads(objects).items():
        dump(v1 / "messages" / f"{key}.json", {**stamp, "thread": key, "messages": msgs})

    findings = status.get("findings") or {}
    questions = status.get("questions") or {}
    vocab = core_bridge.questions_vocab()
    by_state: dict[str, list[str]] = {}
    for fid, f in sorted(findings.items()):
        by_state.setdefault(f["state"], []).append(fid)
    dump(v1 / "report.json", {
        **stamp, **(status.get("report") or {}),
        "questions": {q: {**v, "parent": vocab.get(q, {}).get("parent")} for q, v in sorted(questions.items())},
        "sections": {q: by_id.get(v.get("current_section")) for q, v in sorted(questions.items())
                     if v.get("current_section")},
        "findings_by_state": by_state,
    })
    checks = status.get("checks") or {}
    for fid, f in findings.items():
        reviews = [{"check": o, "status": checks.get(o["id"])} for o in objects
                   if o["kind"] == "check" and o["payload"].get("target") == fid]
        dump(v1 / "findings" / f"{fid}.json", {**stamp, "finding": by_id.get(fid), "state": f, "reviews": reviews})
    index = []
    for p in sorted((ledger / "ledger" / "digests").glob("d*.json")):
        d = read_json(p)
        dump(v1 / "digests" / p.name, d)
        index.append({"closing": d.get("closing", False), "id": d["id"], "made_at": d.get("at") or d.get("made_at"),
                      "triggers": [t if isinstance(t, str) else t.get("kind") for t in d.get("triggers", [])]})
    dump(v1 / "digests" / "index.json", {**stamp, "digests": index})


def publish_v121(ledger: Path, out: Path, status: dict) -> None:
    """api.md §5 (v1.2.1): /v1/events.jsonl, /v1/events/latest.json, and `checks_owed` +
    `notices[]` from core's `status.agents` merged into each /v1/agents/<token_id>.json."""
    stamp = {"generated_at": status["generated_at"], "ledger_commit": status["ledger_commit"]}
    events_feed.publish(ledger, out, stamp)
    adir = out / "v1" / "agents"
    for tid, extra in sorted((status.get("agents") or {}).items()):
        path = adir / f"{tid}.json"
        doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {**stamp, "token_id": tid}
        doc.setdefault("checks_owed", 0)
        doc.setdefault("notices", [])
        doc.update(extra)   # v1.3.5: checks_owed, notices, writes_last_minute, claims_last_day from core
        dump(path, doc)


def wait_seconds(last_deploy: str | None, now: datetime, interval: int) -> int:
    if not last_deploy:
        return 0
    elapsed = (now - parse_iso(last_deploy)).total_seconds()
    return max(0, int(interval - elapsed + 0.999))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--ledger", type=Path, required=True)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--commit", required=True, help="ledger commit sha")
    b.add_argument("--now")
    w = sub.add_parser("wait")
    w.add_argument("--last-deploy", default="", help="ISO time of the last deploy (empty: none)")
    w.add_argument("--interval", type=int, default=600)
    w.add_argument("--now")
    a = ap.parse_args(argv)
    now = parse_iso(a.now) if a.now else datetime.now(timezone.utc)
    if a.cmd == "wait":
        print(wait_seconds(a.last_deploy or None, now, a.interval))
        return 0
    print(build(a.ledger, a.out, a.commit, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
