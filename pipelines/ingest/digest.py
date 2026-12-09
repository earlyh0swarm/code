#!/usr/bin/env python3
"""Digests (rules.md §13.5): the hub freezes the current report as `ledger/digests/dNNNN.json`.

Core decides and builds: `core.digest_due(status, previous_digest, now, config)` gives the reasons
(first digest, `synthesis.digest_days` elapsed, a class's whole main chain reproduced, a question's
answer status changed), and `core.digest(status, objects, now, digest_id=, previous_digest=)` the
content (sections, headline table, finding states, changelog, `closing`). This job adds a small
frame and stores the result:
  - `triggers`: the reasons (plus `manual` when forced);
  - `events_seq`: the last event `seq` the digest covers;
  - `classes_reproduced`: classes whose main chain was fully reproduced, which `digest_due` reads
    from the previous digest so that reason fires once per class.
It then re-runs `evaluate` with the new digest as `last_digest` and writes `ledger/status.json`.
No agent writes digests; they are not ingested objects.

    python3.11 digest.py run --ledger L [--force] [--commit] [--push]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

import core_bridge  # noqa: E402
from ingest import (Ledger, attach_last_digest, latest_digest, ledger_head, load_mirrors, parse_iso,  # noqa: E402
                    read_json, recipe_path, status_path, write_json, write_status)


def digest_dir(ledger_root: Path) -> Path:
    return ledger_root / "ledger" / "digests"


def list_digests(ledger_root: Path) -> list[dict]:
    return [read_json(p) for p in sorted(digest_dir(ledger_root).glob("d*.json"))]


def evaluate(ledger_root: Path, now: datetime, core: Any, last_digest: dict | None = None,
             previous_status: dict | None = None) -> tuple[dict, list[dict], dict, Any, dict | None]:
    led = Ledger.load(ledger_root)
    objects = [led.objects[k] for k in sorted(led.objects)]
    reruns = {p.stem: read_json(p) for p in sorted((ledger_root / "reruns").glob("*.json"))}
    mirrors = load_mirrors(ledger_root)
    config = core.load_config(recipe_path((led.meta or {}).get("recipe")))
    previous_status = previous_status if previous_status is not None else read_json(status_path(ledger_root))
    status = core.evaluate(objects, reruns, now, config, mirrors=mirrors, ledger_commit=ledger_head(ledger_root),
                           meta=led.meta, previous_status=previous_status,
                           last_digest=last_digest if last_digest is not None else latest_digest(ledger_root))
    return attach_last_digest(status, ledger_root), objects, mirrors, config, previous_status


def reproduced_classes(status: dict) -> list[str]:
    return sorted(c for c, e in (status.get("classes") or {}).items() if core_bridge._main_chain_reproduced(e))


def run(ledger_root: Path, now: datetime, core: Any = None, force: bool = False,
        commit: bool = False, push: bool = False) -> dict | None:
    core = core or core_bridge.load()
    status, objects, _, config, previous_status = evaluate(ledger_root, now, core)
    previous_all = list_digests(ledger_root)
    previous = previous_all[-1] if previous_all else None
    reasons = list(core.digest_due(status, previous, now, config))
    if force:
        reasons.insert(0, "manual")
    if not reasons:
        return None
    did = f"d{len(previous_all) + 1:04d}"
    path = digest_dir(ledger_root) / f"{did}.json"
    if path.exists():
        raise RuntimeError(f"refusing to overwrite digest {did}")
    doc = dict(core.digest(status, objects, now, did, previous, config))
    doc.update({"id": did, "kind": "digest", "triggers": reasons,
                "events_seq": max((e.get("seq", 0) for e in status.get("events") or []), default=0),
                "classes_reproduced": reproduced_classes(status)})
    write_json(path, doc)
    # Record the digest in the status core keeps (report.last_digest, event history).
    status2, _, _, _, _ = evaluate(ledger_root, now, core, last_digest=doc, previous_status=status)
    write_status(ledger_root, status2, previous_status)
    if commit:
        git_commit(ledger_root, f"digest: {did} ({'; '.join(reasons)})", push)
    return doc


def git_commit(ledger_root: Path, message: str, push: bool) -> None:
    def git(*args: str, check: bool = True):
        return subprocess.run(["git", "-C", str(ledger_root), *args], check=check, capture_output=True, text=True)

    git("add", "--", "ledger/digests", "ledger/status.json")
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
    print(json.dumps({"digest": doc["id"] if doc else None, "triggers": doc["triggers"] if doc else []}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
