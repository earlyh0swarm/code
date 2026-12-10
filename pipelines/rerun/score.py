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
In sub-unit mode (heavy product stages, see subunit.py) the last two are
replaced by subunit_mismatch: the rerun output must equal the posted tile's
sha256 or, unless the declaration says match="hash", pass the stage metric.
Sub-unit results carry `mode` and `tests.subunit` and are validated against
the proposed additive schema in schemas/ until the contract adopts it.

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
import subunit  # noqa: E402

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

    if not failure and job.get("mode") == "subunit":
        failure = _score_subunit(job, status, spot_path.parent if spot_path else None,
                                 rules, tests, notes)
    elif not failure and job.get("mode") == "product":
        failure = _score_product(job, status, spot_path, tests, notes)
    elif not failure:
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

    if job.get("mode") in ("subunit", "product"):
        result_mode = {"mode": job["mode"]}
    else:
        result_mode = {}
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
        **result_mode,
    }
    if failure:
        result["failure"] = failure
    if log:
        result["log_tail"] = log[-LOG_TAIL_CHARS:]
    return result


def _score_product(job: dict, status: dict, spot_path: Path | None, tests: dict, notes: list[str]) -> str | None:
    """v1.3.11, light product stages: spotcheck.json must report `product_sha256` (a string or a list)
    covering every sha256 the object declares in analysis.products[]."""
    if status.get("exit_code") not in (0, None):
        notes.append(f"score: run.sh exited with status {status['exit_code']}")
        return "bad_bundle"
    try:
        st = os.lstat(spot_path) if spot_path else None
    except FileNotFoundError:
        st = None
    if st is None or not stat.S_ISREG(st.st_mode) or st.st_size > MAX_SPOTCHECK_BYTES:
        notes.append("score: run.sh wrote no regular /work/spotcheck.json")
        return "bad_bundle"
    try:
        obj = json.loads(spot_path.read_bytes())
    except ValueError as e:
        notes.append(f"score: spotcheck.json is not JSON: {e}")
        return "bad_bundle"
    got = obj.get("product_sha256") if isinstance(obj, dict) else None
    got = [got] if isinstance(got, str) else got
    if not isinstance(got, list) or not all(isinstance(g, str) for g in got):
        notes.append("score: spotcheck.json has no product_sha256 (a sha256 or a list of them)")
        return "bad_bundle"
    expected = list(job["expected_products"])
    entry = {"expected_sha256": expected, "got_sha256": sorted(set(got))[:16], "match_by": "hash", "pass": True}
    tests["product"] = entry
    missing = [s for s in expected if s not in set(got)]
    if not missing:
        return None
    # Numeric fallback: floating-point output differs in the last digits across platforms. A declared product
    # counts as reproduced if some regular file the rerun wrote in /work equals it number by number within
    # PRODUCT_RTOL (comment lines ignored, non-numeric tokens must match exactly).
    out_dir = spot_path.parent
    exp_dir = Path(job.get("work", out_dir.parent)) / "expected"
    cands = [p for p in sorted(out_dir.iterdir()) if p.is_file() and not p.is_symlink()
             and p.name != "spotcheck.json" and p.stat().st_size <= MAX_PRODUCT_COMPARE_BYTES]
    worst = 0.0
    for sha in missing:
        posted = exp_dir / sha
        if not posted.is_file():
            entry.update(match_by="none", **{"pass": False})
            notes.append(f"score: product {sha[:12]} not reproduced and its declared bytes are unavailable")
            return "product_mismatch"
        best = None
        for c in cands:
            d = numeric_rel_diff(c, posted)
            if d is not None and (best is None or d < best):
                best = d
        if best is None or best > PRODUCT_RTOL:
            entry.update(match_by="numeric", max_rel_diff=best, tolerance=PRODUCT_RTOL, **{"pass": False})
            notes.append("score: the rerun did not reproduce the declared product (bytes or numbers)")
            return "product_mismatch"
        worst = max(worst, best)
    entry.update(match_by="numeric", max_rel_diff=worst, tolerance=PRODUCT_RTOL)
    return None


PRODUCT_RTOL = 1e-6                      # relative; far below any stage tolerance (rules_v1.yaml stages)
PRODUCT_ATOL = 1e-12                     # absolute floor for values near zero
MAX_PRODUCT_COMPARE_BYTES = 50 * 1024 * 1024


def _tokens(path: Path) -> list[str] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    toks: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        toks += [t for t in s.replace(",", " ").split() if t]
    return toks


def numeric_rel_diff(a: Path, b: Path) -> float | None:
    """Largest relative difference between two text tables, or None if they differ in shape or in a
    non-numeric token. Comment lines (#) are ignored."""
    ta, tb = _tokens(a), _tokens(b)
    if ta is None or tb is None or len(ta) != len(tb) or not ta:
        return None
    worst = 0.0
    for x, y in zip(ta, tb):
        try:
            fx, fy = float(x), float(y)
        except ValueError:
            if x != y:
                return None
            continue
        if not (math.isfinite(fx) and math.isfinite(fy)):
            if x != y:
                return None
            continue
        diff = abs(fx - fy)
        if diff <= PRODUCT_ATOL:
            continue
        worst = max(worst, diff / max(abs(fx), abs(fy)))
    return worst


def _score_subunit(job: dict, status: dict, out_dir: Path | None, rules: dict,
                   tests: dict, notes: list[str]) -> str | None:
    decl = job["subunit"]
    if status.get("exit_code") not in (0, None):
        notes.append(f"score: run.sh exited with status {status['exit_code']}")
        return "bad_bundle"
    got = (out_dir / decl["output"]) if out_dir else None
    if got is None or not got.exists() or got.is_symlink() or not got.is_file():
        notes.append(f"score: run.sh wrote no regular file /work/{decl['output']}")
        return "bad_bundle"
    posted = Path(job["work"]) / "expected" / ("posted" + got.suffix)
    expected_sha = decl["tile"]["sha256"]
    got_sha = rerun.sha256_file(got)
    entry = {
        "product_type": decl["product_type"], "subunit_kind": decl["kind"],
        "subunit_id": decl["id"], "match_policy": decl["match"],
        "expected_sha256": expected_sha, "got_sha256": got_sha,
        "match_by": "none", "pass": False,
    }
    tests["subunit"] = entry
    if got_sha == expected_sha:
        entry.update(match_by="hash", **{"pass": True})
        return None
    if decl["match"] == "hash":
        notes.append("score: sub-unit output differs from the posted tile and the declaration requires a hash match")
        return "subunit_mismatch"
    try:
        metrics, tols, ok = subunit.compare(decl["product_type"], got, posted, rules)
    except (ValueError, KeyError, OSError, SyntaxError) as e:
        notes.append(f"score: could not compare sub-unit output: {e}")
        return "bad_bundle"
    entry.update(match_by="metric", metrics=metrics, tolerances=tols, **{"pass": ok})
    return None if ok else "subunit_mismatch"


def score_work(work: Path, rules: dict) -> dict:
    job = rerun.read_job(work)
    sp = work / "run_status.json"
    if sp.is_file():
        status = json.loads(sp.read_text())
    elif job.get("failure"):
        status = {}  # run was skipped because prepare/fetch already failed
    else:
        status = {"runner_error": "run step did not complete"}
    job.setdefault("work", str(work))
    run_id = os.environ.get("GITHUB_RUN_ID", "0")
    result = score(job, status, work / "out" / "spotcheck.json", rules,
                   repo=os.environ.get("GITHUB_REPOSITORY", "local"),
                   run_id=int(run_id) if run_id.isdigit() else 0)
    errors = schema_check.validate_rerun_result(result, proposed=result.get("mode") in ("subunit", "product"))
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
