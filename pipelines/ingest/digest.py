#!/usr/bin/env python3
"""Digests (rules.md §13.5): the hub freezes the current report as `ledger/digests/dNNNN.json`.

A digest is due when any of these holds:
  - `synthesis.digest_days` have passed since the previous digest (or since the ledger's
    first event, for the first one);
  - since the previous digest, the events log shows a class's whole chain becoming reproduced
    (`chain_reproduced`) or a question's answer status changing (`answer_changed`);
  - it is forced (manual dispatch).

Core supplies the content (`core.digest(status, objects, events, previous, now, config)`):
every current section, the headline table, and a changelog generated from events. This job
adds the frame: id, time, ledger commit, previous digest, the last event `seq` it covers,
the triggers, and `closing` (the first digest made when `status.report.done` is true).
No agent writes digests; they are not ingested objects.

    python3.11 digest.py run --ledger L [--force] [--commit] [--push]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

import core_bridge  # noqa: E402
import events as events_feed  # noqa: E402
from ingest import (Ledger, attach_last_digest, iso, ledger_head, load_mirrors, parse_iso,  # noqa: E402
                    read_json, recipe_path, write_json)


def digest_dir(ledger_root: Path) -> Path:
    return ledger_root / "ledger" / "digests"


def list_digests(ledger_root: Path) -> list[dict]:
    return [read_json(p) for p in sorted(digest_dir(ledger_root).glob("d*.json"))]


def evaluate(ledger_root: Path, now: datetime, core: Any) -> tuple[dict, list[dict], dict, Any]:
    led = Ledger.load(ledger_root)
    objects = [led.objects[k] for k in sorted(led.objects)]
    reruns = {p.stem: read_json(p) for p in sorted((ledger_root / "reruns").glob("*.json"))}
    mirrors = load_mirrors(ledger_root)
    config = core.load_config(recipe_path((led.meta or {}).get("recipe")))
    status = core.evaluate(objects, reruns, now, config, mirrors=mirrors, ledger_commit=ledger_head(ledger_root),
                           meta=led.meta)
    return attach_last_digest(status, ledger_root), objects, mirrors, config


def due(log: list[dict], previous: dict | None, now: datetime, digest_days: float, force: bool) -> list[dict]:
    triggers = events_feed.digest_triggers(log, (previous or {}).get("events_seq", 0))
    start = parse_iso(previous["made_at"]) if previous else (parse_iso(log[0]["at"]) if log else None)
    if start is not None and now - start >= timedelta(days=digest_days):
        triggers.insert(0, {"kind": "scheduled", "days": digest_days})
    if force:
        triggers.insert(0, {"kind": "manual"})
    return triggers


def run(ledger_root: Path, now: datetime, core: Any = None, force: bool = False,
        commit: bool = False, push: bool = False) -> dict | None:
    core = core or core_bridge.load()
    status, objects, mirrors, config = evaluate(ledger_root, now, core)
    previous_all = list_digests(ledger_root)
    previous = previous_all[-1] if previous_all else None
    log = events_feed.read_log(ledger_root)
    triggers = due(log, previous, now, core.synthesis_config(config)["digest_days"], force)
    if not triggers:
        return None
    did = f"d{len(previous_all) + 1:04d}"
    content = core.digest(status, objects, log, previous, now, config)
    doc = {
        **content,
        "id": did, "kind": "digest", "made_at": iso(now),
        "ledger_commit": status.get("ledger_commit", ""),
        "rules_version": status.get("rules_version", ""),
        "previous": previous["id"] if previous else None,
        "events_seq": log[-1]["seq"] if log else 0,
        "triggers": triggers,
        "closing": bool(content.get("done")) and not any(d.get("done") for d in previous_all),
    }
    path = digest_dir(ledger_root) / f"{did}.json"
    if path.exists():
        raise RuntimeError(f"refusing to overwrite digest {did}")
    write_json(path, doc)
    status["report"]["last_digest"] = did
    events_feed.append(ledger_root, status, objects, mirrors, iso(now))   # emits digest_made
    if commit:
        git_commit(ledger_root, f"digest: {did} ({', '.join(sorted({t['kind'] for t in triggers}))})", push)
    return doc


def git_commit(ledger_root: Path, message: str, push: bool) -> None:
    def git(*args: str, check: bool = True):
        return subprocess.run(["git", "-C", str(ledger_root), *args], check=check, capture_output=True, text=True)

    git("add", "--", "ledger/digests", "ledger/events.jsonl")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return
    git("commit", "--quiet", "-m", message)
    if not push:
        return
    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    for _ in range(5):
        if git("push", "--quiet", "origin", "HEAD", check=False).returncode == 0:
            return
        git("pull", "--quiet", "--rebase", "origin", branch)
    raise RuntimeError("could not push the digest commit")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--force", action="store_true", help="make a digest even if none is due")
    p.add_argument("--commit", action="store_true")
    p.add_argument("--push", action="store_true")
    p.add_argument("--now")
    a = ap.parse_args(argv)
    now = parse_iso(a.now) if a.now else datetime.now(timezone.utc)
    doc = run(a.ledger, now, force=a.force, commit=a.commit, push=a.push)
    print(json.dumps({"digest": doc["id"] if doc else None,
                      "triggers": sorted({t["kind"] for t in doc["triggers"]}) if doc else []}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
