#!/usr/bin/env python3
"""Score a spot-check run and emit rerun_result.json (rerun_result.schema.json).

Inputs, all written by trusted steps of rerun.py into <work>:
  job.json         object id, bundle hash, expected chi2/H0/sigma, data hashes
  run_status.json  exit code, timeout flag, image digest, log
  out/spotcheck.json  written by the untrusted container; parsed defensively

Failure precedence (first that applies):
  bad_bundle (prepare) > data_hash_mismatch > runner_error > build_failed
  > timeout > bad_bundle (run.sh failed or wrote no/invalid spotcheck.json)
  > chi2_mismatch > reminimise_mismatch

Tolerances (rules.md section 3): |dchi2| <= 0.1 and |dH0| <= 0.1 sigma, read
from core/rules_v1.yaml when present, else rules_stub.json.

Python 3.11, stdlib only.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rerun  # noqa: E402
import schema_check  # noqa: E402

MAX_SPOTCHECK_BYTES = rerun.MAX_SPOTCHECK_BYTES
LOG_TAIL_CHARS = rerun.LOG_TAIL_CHARS


def _read_spotcheck(path: Path) -> tuple[dict | None, str | None]:
    """Return (values, error). Refuses symlinks, oversize files, non-finite numbers."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, "run.sh wrote no /work/spotcheck.json"
    if not stat.S_ISREG(st.st_mode):
        return None, "spotcheck.json is not a regular file"
    if st.st_size > MAX_SPOTCHECK_BYTES:
        return None, "spotcheck.json is too large"
    try:
        obj = json.loads(path.read_bytes(), parse_constant=lambda c: float("nan"))
    except ValueError as e:
        return None, f"spotcheck.json is not JSON: {e}"
    if not isinstance(obj, dict):
        return None, "spotcheck.json is not an object"
    vals = {}
    for k in ("chi2_at_bestfit", "h0_reminimised"):
        v = obj.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None, f"spotcheck.json field {k} missing or not a finite number"
        vals[k] = float(v)
    return vals, None


def score(job: dict, status: dict, spot_path: Path | None, rules: dict,
          repo: str = "local", run_id: int = 0) -> dict:
    tests: dict = {}
    failure = job.get("failure")
    notes = list(job.get("log") or [])

    if "data_hashes" in job:
        tests["data_hashes"] = job["data_hashes"]

    if not failure and status.get("runner_error"):
        failure = "runner_error"
    if not failure and status.get("build_failed"):
        failure = "build_failed"
    if not failure and status.get("timed_out"):
        failure = "timeout"

    if not failure:
        vals, err = _read_spotcheck(spot_path) if spot_path else (None, "no output dir")
        if status.get("exit_code") not in (0, None):
            err = f"run.sh exited with status {status['exit_code']}" + (f" ({err})" if err else "")
        if err:
            failure = "bad_bundle"
            notes.append(f"score: {err}")
        else:
            exp = job["expected"]
            chi2_tol = float(rules["chi2_abs_tolerance"])
            d_chi2 = abs(vals["chi2_at_bestfit"] - exp["chi2"])
            tests["chi2_at_bestfit"] = {
                "expected": exp["chi2"], "got": vals["chi2_at_bestfit"],
                "tolerance": chi2_tol, "pass": d_chi2 <= chi2_tol,
            }
            h0_tol = float(rules["h0_sigma_tolerance"])
            d_h0 = abs(vals["h0_reminimised"] - exp["h0"]) / exp["sigma"]
            tests["cosmo_reminimise"] = {
                "h0_expected": exp["h0"], "h0_got": vals["h0_reminimised"],
                "sigma": exp["sigma"], "tolerance_sigma": h0_tol, "pass": d_h0 <= h0_tol,
            }
            if not tests["chi2_at_bestfit"]["pass"]:
                failure = "chi2_mismatch"
            elif not tests["cosmo_reminimise"]["pass"]:
                failure = "reminimise_mismatch"

    log = "\n".join(notes + ([status["log"]] if status.get("log") else []))
    result = {
        "object_id": job["object_id"],
        "bundle_sha256": job["bundle_sha256"],
        "runner": {"repo": repo, "run_id": int(run_id),
                   "image_digest": status.get("image_digest") or "none"},
        "started_at": job["started_at"],
        "finished_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "tests": tests,
        "pass": failure is None,
    }
    if failure:
        result["failure"] = failure
    if log:
        result["log_tail"] = log[-LOG_TAIL_CHARS:]
    return result


def score_work(work: Path, rules: dict) -> dict:
    job = rerun.read_job(work)
    sp = work / "run_status.json"
    if sp.is_file():
        status = json.loads(sp.read_text())
    elif job.get("failure"):
        status = {}  # run was skipped because prepare/fetch already failed
    else:
        status = {"runner_error": "run step did not complete"}
    run_id = os.environ.get("GITHUB_RUN_ID", "0")
    result = score(job, status, work / "out" / "spotcheck.json", rules,
                   repo=os.environ.get("GITHUB_REPOSITORY", "local"),
                   run_id=int(run_id) if run_id.isdigit() else 0)
    errors = schema_check.validate_rerun_result(result)
    if errors:  # our own bug: never emit an invalid artifact silently
        raise SystemExit("rerun_result failed schema validation: " + "; ".join(errors))
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True)
    ap.add_argument("--rules")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    result = score_work(Path(a.work), rerun.load_rules(a.rules))
    Path(a.out).write_text(json.dumps(result, indent=2))
    print(json.dumps({k: result.get(k) for k in ("object_id", "pass", "failure")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
