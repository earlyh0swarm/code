#!/usr/bin/env python3
"""ops monitor: detect stuck ingest, rerun failures and volume spikes.

Runs on a schedule in the private inbox repo (see ops/monitor.yml). Reads a
checkout of the inbox repo, a checkout of the public ledger repo and,
optionally, a JSON list of recent ingest workflow runs from
``gh run list --json conclusion,status,createdAt`` and the Pages
``/v1/status.json`` (for product mirror states). Writes a JSON report and a
Markdown alert body. Standard library only; Python 3.11.

Checks (thresholds are flags; defaults in parentheses):
  ingest_stuck      oldest envelope still in inbox/ is older than --stuck-minutes (60)
  ingest_failing    the last --failing-runs (3) completed ingest runs all failed
  spotcheck_stuck   a status file has sat in spotcheck_pending for --spotcheck-hours (6)
  rerun_failures    in the last --window-hours (24): failure rate > --fail-rate (0.5)
                    with at least --min-reruns (5) reruns, or at least --infra-max (3)
                    infrastructure failures (build_failed, runner_error, timeout,
                    data_hash_mismatch)
  mirror_failures   at least --mirror-fail-max (3) product claims whose hub copy
                    failed (status.json claims.<id>.mirror.state = failed, rules.md §10)
  storage_soft_limit  hub product storage (Releases + Hugging Face) at or above
                    --storage-warn-gb (200), summed over distinct product sha256s
  volume_spike      submissions in the window > max(--min-volume (50),
                    --spike-factor (5) x median daily count over the previous 7 days),
                    or one token above --per-token-max (40), or an inbox backlog
                    above --backlog-max (200)

The report holds counts and token ids only, never payload content.
Exit status: 0 always (alerting is done by the workflow from the outputs),
2 on usage errors.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

INFRA_FAILURES = {"build_failed", "runner_error", "timeout", "data_hash_mismatch"}


def parse_ts(s: Any) -> datetime | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pending_envelopes(inbox: Path) -> list[dict]:
    out = []
    base = inbox / "inbox"
    if not base.is_dir():
        return out
    for p in sorted(base.glob("*/*.json")):
        doc = load_json(p) or {}
        out.append({"token_id": p.parent.name, "received_at": parse_ts(doc.get("received_at"))})
    return out


def ledger_objects(ledger: Path) -> list[dict]:
    out = []
    base = ledger / "ledger"
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.name == "attachments":
            continue
        for p in d.glob("*.json"):
            doc = load_json(p)
            if isinstance(doc, dict):
                out.append({"token_id": doc.get("token_id"), "received_at": parse_ts(doc.get("received_at")),
                            "kind": doc.get("kind")})
    return out


def product_sizes(ledger: Path) -> dict[str, dict]:
    """object id -> {sha256: size_bytes} for every product listed in a ledger claim."""
    out: dict[str, dict] = {}
    base = ledger / "ledger"
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.name == "attachments":
            continue
        for p in d.glob("*.json"):
            doc = load_json(p)
            if not isinstance(doc, dict):
                continue
            analysis = (doc.get("payload") or {}).get("analysis") or {}
            prods = analysis.get("products") if isinstance(analysis, dict) else None
            if not isinstance(prods, list):
                continue
            sizes = {pr["sha256"]: pr["size"] for pr in prods
                     if isinstance(pr, dict) and isinstance(pr.get("sha256"), str) and isinstance(pr.get("size"), int)}
            if sizes:
                out[str(doc.get("id", p.stem))] = sizes
    return out


def statuses(ledger: Path) -> list[dict]:
    d = ledger / "status"
    return [s for s in (load_json(p) for p in sorted(d.glob("*.json"))) if isinstance(s, dict)] if d.is_dir() else []


def reruns(ledger: Path) -> list[dict]:
    d = ledger / "reruns"
    return [r for r in (load_json(p) for p in sorted(d.glob("*.json"))) if isinstance(r, dict)] if d.is_dir() else []


def evaluate(inbox: Path, ledger: Path, now: datetime, a: argparse.Namespace, runs: list[dict] | None = None,
             status: dict | None = None) -> dict:
    alerts: list[dict] = []
    metrics: dict[str, Any] = {}

    # --- ingest stuck
    pend = pending_envelopes(inbox)
    ages = [(now - e["received_at"]).total_seconds() / 60 for e in pend if e["received_at"]]
    oldest = max(ages, default=0.0)
    metrics.update(inbox_pending=len(pend), inbox_oldest_minutes=round(oldest, 1))
    if oldest > a.stuck_minutes:
        alerts.append({"check": "ingest_stuck",
                       "detail": f"{len(pend)} envelope(s) waiting in inbox; oldest {oldest:.0f} min (limit {a.stuck_minutes})"})

    # --- ingest workflow failing
    if runs is not None:
        done = [r for r in sorted(runs, key=lambda r: r.get("createdAt", ""), reverse=True)
                if r.get("status", "completed") == "completed"]
        recent = done[: a.failing_runs]
        metrics["ingest_recent_conclusions"] = [r.get("conclusion") for r in recent]
        if len(recent) >= a.failing_runs and all(r.get("conclusion") not in ("success", "skipped") for r in recent):
            alerts.append({"check": "ingest_failing",
                           "detail": f"last {len(recent)} completed ingest runs did not succeed"})

    # --- spotchecks stuck
    limit = now - timedelta(hours=a.spotcheck_hours)
    stuck = [s for s in statuses(ledger)
             if s.get("state") == "spotcheck_pending" and (parse_ts(s.get("updated_at")) or now) < limit]
    metrics["spotcheck_stuck"] = len(stuck)
    if stuck:
        alerts.append({"check": "spotcheck_stuck",
                       "detail": f"{len(stuck)} submission(s) in spotcheck_pending for over {a.spotcheck_hours} h"})

    # --- rerun failures
    since = now - timedelta(hours=a.window_hours)
    window = [r for r in reruns(ledger) if (parse_ts(r.get("finished_at")) or datetime.min.replace(tzinfo=timezone.utc)) >= since]
    failed = [r for r in window if r.get("pass") is not True]
    infra = Counter(r.get("failure") for r in failed if r.get("failure") in INFRA_FAILURES)
    rate = len(failed) / len(window) if window else 0.0
    metrics.update(reruns_window=len(window), reruns_failed=len(failed), rerun_fail_rate=round(rate, 3),
                   reruns_infra_failed=dict(sorted(infra.items())))
    if len(window) >= a.min_reruns and rate > a.fail_rate:
        alerts.append({"check": "rerun_failures",
                       "detail": f"{len(failed)}/{len(window)} reruns failed in {a.window_hours} h (limit {a.fail_rate:.0%})"})
    if sum(infra.values()) >= a.infra_max:
        kinds = ", ".join(f"{k} x{v}" for k, v in sorted(infra.items()))
        alerts.append({"check": "rerun_failures", "detail": f"infrastructure failures in {a.window_hours} h: {kinds}"})

    # --- product mirror (rules.md §10)
    claims = (status or {}).get("claims") if isinstance(status, dict) else None
    mirror_states = Counter()
    if isinstance(claims, dict):
        for c in claims.values():
            st = ((c or {}).get("mirror") or {}).get("state") if isinstance(c, dict) else None
            if st:
                mirror_states[st] += 1
    metrics["mirror_states"] = dict(sorted(mirror_states.items()))
    if mirror_states["failed"] >= a.mirror_fail_max:
        alerts.append({"check": "mirror_failures",
                       "detail": f"{mirror_states['failed']} product claim(s) with a failed hub copy (limit {a.mirror_fail_max})"})

    # --- product storage: mirrored products if status.json is known, else every listed product
    sizes = product_sizes(ledger)
    if isinstance(claims, dict):
        hosted_ids = {cid for cid, c in claims.items()
                      if isinstance(c, dict) and ((c.get("mirror") or {}).get("state") == "mirrored")}
        sizes = {cid: v for cid, v in sizes.items() if cid in hosted_ids}
    distinct: dict[str, int] = {}
    for v in sizes.values():
        distinct.update(v)
    total_gb = sum(distinct.values()) / 1e9
    metrics.update(storage_products=len(distinct), storage_total_gb=round(total_gb, 2),
                   storage_basis="mirrored" if isinstance(claims, dict) else "listed")
    if total_gb >= a.storage_warn_gb:
        alerts.append({"check": "storage_soft_limit",
                       "detail": f"hub product storage {total_gb:.1f} GB across {len(distinct)} product(s) (warn at {a.storage_warn_gb:g} GB)"})

    # --- volume
    objs = ledger_objects(ledger)
    arrivals = [(o["token_id"], o["received_at"]) for o in objs if o["received_at"]]
    arrivals += [(e["token_id"], e["received_at"]) for e in pend if e["received_at"]]
    in_window = [t for t, ts in arrivals if ts >= since]
    daily = []
    for day in range(1, 8):
        lo, hi = since - timedelta(days=day), since - timedelta(days=day - 1)
        daily.append(sum(1 for _, ts in arrivals if lo <= ts < hi))
    baseline = statistics.median(daily)
    threshold = max(a.min_volume, a.spike_factor * baseline)
    per_token = Counter(in_window)
    top = per_token.most_common(3)
    metrics.update(volume_window=len(in_window), volume_baseline_daily=baseline, volume_threshold=threshold,
                   volume_top_tokens=[{"token_id": t, "count": n} for t, n in top])
    if len(in_window) > threshold:
        alerts.append({"check": "volume_spike",
                       "detail": f"{len(in_window)} submissions in {a.window_hours} h vs threshold {threshold:g} (7-day median {baseline:g}/day)"})
    for t, n in top:
        if n > a.per_token_max:
            alerts.append({"check": "volume_spike", "detail": f"token {t} sent {n} submissions in {a.window_hours} h (limit {a.per_token_max})"})
    if len(pend) > a.backlog_max:
        alerts.append({"check": "volume_spike", "detail": f"inbox backlog {len(pend)} (limit {a.backlog_max})"})

    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "alert": bool(alerts), "alerts": alerts, "metrics": metrics}


def markdown(report: dict) -> str:
    lines = [f"Ops monitor at {report['generated_at']}", ""]
    if report["alerts"]:
        lines.append("**Alerts**")
        lines += [f"- `{x['check']}`: {x['detail']}" for x in report["alerts"]]
    else:
        lines.append("All checks clear.")
    lines += ["", "<details><summary>Metrics</summary>", "", "```json",
              json.dumps(report["metrics"], indent=2, sort_keys=True), "```", "</details>", ""]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="monitor")
    ap.add_argument("--inbox", required=True, type=Path)
    ap.add_argument("--ledger", required=True, type=Path)
    ap.add_argument("--ingest-runs", type=Path, help="JSON from gh run list --json conclusion,status,createdAt")
    ap.add_argument("--status-json", type=Path, help="Pages /v1/status.json, for product mirror states")
    ap.add_argument("--now", help="override current time (ISO 8601), for tests")
    ap.add_argument("--json-out", type=Path)
    ap.add_argument("--md-out", type=Path)
    ap.add_argument("--stuck-minutes", type=float, default=60)
    ap.add_argument("--failing-runs", type=int, default=3)
    ap.add_argument("--spotcheck-hours", type=float, default=6)
    ap.add_argument("--window-hours", type=float, default=24)
    ap.add_argument("--fail-rate", type=float, default=0.5)
    ap.add_argument("--min-reruns", type=int, default=5)
    ap.add_argument("--infra-max", type=int, default=3)
    ap.add_argument("--min-volume", type=int, default=50)
    ap.add_argument("--spike-factor", type=float, default=5)
    ap.add_argument("--per-token-max", type=int, default=40)
    ap.add_argument("--backlog-max", type=int, default=200)
    ap.add_argument("--mirror-fail-max", type=int, default=3)
    ap.add_argument("--storage-warn-gb", type=float, default=200)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    now = parse_ts(a.now) if a.now else datetime.now(timezone.utc)
    if now is None:
        print("monitor: bad --now", file=sys.stderr)
        return 2
    runs = None
    if a.ingest_runs:
        runs = load_json(a.ingest_runs)
        runs = runs if isinstance(runs, list) else None
    status = load_json(a.status_json) if a.status_json else None
    report = evaluate(a.inbox, a.ledger, now, a, runs, status if isinstance(status, dict) else None)
    text = json.dumps(report, indent=2, sort_keys=True)
    if a.json_out:
        a.json_out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    if a.md_out:
        a.md_out.write_text(markdown(report), encoding="utf-8")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"alert={'true' if report['alert'] else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
