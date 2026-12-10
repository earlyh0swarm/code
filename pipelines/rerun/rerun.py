#!/usr/bin/env python3
"""Trusted side of the spot-check rerun (api.md section 7).

Stages, each a subcommand so rerun.yml can run them as separate steps:

  ledger-paths  print the ledger paths a sparse checkout needs for one object
  prepare       load the object, copy and hash-check its attachments into
                <work>/bundle, write <work>/job.json, print the data cache key
  fetch         download data_manifest entries into a content-addressed
                cache, re-verify every sha256 (also after a cache restore),
                and link them into <data>
  run           build or pull the environment and run `run.sh spotcheck`
                (or `run.sh subunit` for heavy product stages, see subunit.py)
                in a networkless, read-only, resource-limited container
  all           prepare + fetch + run + score, for local use and tests

Untrusted code only ever runs inside the container. Everything here treats
the bundle as hostile input: names, paths, URLs and sizes are checked, and
the container sees a fresh empty /work, never job.json.

Python 3.11, stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import subunit  # noqa: E402

OBJECT_ID_RE = re.compile(r"^[ck][0-9]{4,}$")  # only claims and checks carry an analysis
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
ATTACH_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
IMAGE_RE = re.compile(r"^image:(?P<ref>[a-z0-9][a-z0-9._/:-]{0,254}@sha256:[0-9a-f]{64})$")
KIND_DIR = {"c": "claims", "k": "checks"}

MAX_ATTACHMENT_BYTES = 256 * 1024        # relay limit (api.md section 3)
MAX_MANIFEST_ENTRIES = 200
MAX_DATA_BYTES = 12 * 1024**3            # hosted runners have ~14 GB free disk
MAX_SPOTCHECK_BYTES = 64 * 1024
LOG_TAIL_CHARS = 20000
DOWNLOAD_TIMEOUT_S = 60
DOWNLOAD_RETRIES = 3

# Kit base images used to wrap an environment.yml. Digests are filled in when
# the images are first published (see images/README.md); until then a bundle
# that relies on environment.yml fails with build_failed rather than running
# on an unpinned image.
KIT_IMAGES_FILE = HERE / "images" / "kit-images.json"
CLASS_TO_KIT = {"planck": "cmb", "ground-cmb": "cmb", "bao-early-rd": "bao",
                "rd-free": "bao", "combined": "cmb"}


class BundleError(Exception):
    """The bundle itself is malformed (maps to failure=bad_bundle)."""


# ---------------------------------------------------------------- helpers

def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_rules(path: str | None) -> dict:
    """Tolerances and timeouts. Reads core/rules_v1.yaml when it exists and
    PyYAML is importable; otherwise the local stub mirroring rules.md."""
    stub = json.loads((HERE / "rules_stub.json").read_text())
    candidates = [Path(path)] if path else [HERE.parent.parent / "core" / "rules_v1.yaml"]
    for p in candidates:
        if not p.is_file():
            continue
        if p.suffix == ".json":
            loaded = json.loads(p.read_text())
        else:
            try:
                import yaml  # type: ignore
            except ImportError:
                continue
            loaded = yaml.safe_load(p.read_text()) or {}
        # Accept either our flat layout or a nested `spotcheck:` block.
        loaded = loaded.get("spotcheck", loaded)
        for key in stub:
            if key in loaded:
                stub[key] = loaded[key]
    return stub


def safe_rel(dest: str) -> Path:
    p = Path(dest)
    if (not dest or p.is_absolute() or any(part in ("..", "") for part in p.parts)
            or dest.startswith("~") or "\\" in dest or "\x00" in dest):
        raise BundleError(f"unsafe manifest dest: {dest!r}")
    return p


def read_job(work: Path) -> dict:
    return json.loads((work / "job.json").read_text())


def write_job(work: Path, job: dict) -> None:
    tmp = work / "job.json.tmp"
    tmp.write_text(json.dumps(job, indent=2, sort_keys=True))
    tmp.replace(work / "job.json")


def gh_output(key: str, value: str) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"{key}={value}\n")


# ---------------------------------------------------------------- ledger

def object_path(object_id: str) -> str:
    if not OBJECT_ID_RE.match(object_id):
        raise BundleError(f"object_id {object_id!r} is not a claim or check id")
    return f"ledger/{KIND_DIR[object_id[0]]}/{object_id}.json"


def load_object(ledger: Path, object_id: str) -> dict:
    p = ledger / object_path(object_id)
    if not p.is_file():
        raise BundleError(f"object {object_id} not found in ledger")
    rec = json.loads(p.read_text())
    if rec.get("id") != object_id:
        raise BundleError("ledger object id does not match its path")
    return rec


def attachment_source(ledger: Path, att: dict) -> Path:
    sha = att.get("sha256", "")
    if not SHA_RE.match(sha):
        raise BundleError(f"attachment {att.get('name')!r} has no valid sha256")
    # Content-addressed store (api.md section 4). We ignore att["path"] beyond
    # checking it agrees, so a crafted path cannot point outside the store.
    expected = f"ledger/attachments/{sha}"
    if att.get("path", expected) != expected:
        raise BundleError(f"attachment path {att.get('path')!r} is not {expected}")
    return ledger / expected


def ledger_paths(object_id: str, ledger: Path | None) -> list[str]:
    """Paths to sparse-checkout. Without a ledger dir only the object itself."""
    paths = [object_path(object_id)]
    if ledger is not None and (ledger / paths[0]).is_file():
        rec = load_object(ledger, object_id)
        for att in rec.get("attachments", []):
            paths.append(f"ledger/attachments/{att['sha256']}")
        tgt = (rec.get("payload") or {}).get("target")   # v1.3.11: a check's mode follows its target's quantity
        if isinstance(tgt, str) and OBJECT_ID_RE.match(tgt):
            paths.append(object_path(tgt))
    return paths


def bundle_digest(attachments: list[dict]) -> str:
    """bundle_sha256: sha256 of canonical JSON of the sorted [name, sha256]
    pairs of every attachment. Proposed for the contract in CHANGES-PROPOSED."""
    pairs = sorted([a["name"], a["sha256"]] for a in attachments)
    return hashlib.sha256(canonical(pairs)).hexdigest()


# ---------------------------------------------------------------- prepare

def parse_manifest(raw: bytes, allow_file_urls: bool) -> list[dict]:
    try:
        entries = json.loads(raw)
    except ValueError as e:
        raise BundleError(f"data_manifest is not JSON: {e}") from None
    if not isinstance(entries, list) or len(entries) > MAX_MANIFEST_ENTRIES:
        raise BundleError("data_manifest must be a list of at most "
                          f"{MAX_MANIFEST_ENTRIES} entries")
    seen: set[str] = set()
    out = []
    for i, e in enumerate(entries):
        # `note` is free text (the kit's examples use it) and is ignored.
        if not isinstance(e, dict) or set(e) - {"url", "sha256", "dest", "range", "note"} or \
                not all(isinstance(e.get(k), str) for k in ("url", "sha256", "dest")):
            raise BundleError(f"data_manifest[{i}] must be {{url, sha256, dest}} strings "
                              "with optional range and note")
        try:
            rng = parse_range(e.get("range"))
        except ValueError as err:
            raise BundleError(f"data_manifest[{i}].range {err}") from None
        if not SHA_RE.match(e["sha256"]):
            raise BundleError(f"data_manifest[{i}].sha256 is not lowercase hex sha256")
        scheme = urllib.parse.urlsplit(e["url"]).scheme
        if scheme != "https" and not (allow_file_urls and scheme == "file"):
            raise BundleError(f"data_manifest[{i}].url must be https")
        dest = str(safe_rel(e["dest"]))
        if dest in seen or any(dest.startswith(s + "/") or s.startswith(dest + "/") for s in seen):
            raise BundleError(f"data_manifest dest {dest!r} collides with another entry")
        seen.add(dest)
        entry = {"url": e["url"], "sha256": e["sha256"], "dest": dest}
        if rng is not None:
            entry["range"] = rng
        out.append(entry)
    return out


def parse_range(value) -> list[int] | None:
    """Optional byte range [start, end) of a data_manifest entry (WS7 proposal 11)."""
    if value is None:
        return None
    if not (isinstance(value, list) and len(value) == 2
            and all(isinstance(v, int) and not isinstance(v, bool) for v in value)):
        raise ValueError("must be [start, end) integers or null")
    start, end = value
    if not 0 <= start < end:
        raise ValueError("must satisfy 0 <= start < end")
    return [start, end]


def cache_key(manifest: list[dict]) -> str:
    """Cache key derived from data sha256s only (api.md section 7)."""
    joined = "\n".join(sorted({e["sha256"] for e in manifest}))
    return "h0e-data-v1-" + hashlib.sha256(joined.encode()).hexdigest()


def expected_h0(params: dict) -> float:
    if isinstance(params.get("H0"), (int, float)):
        return float(params["H0"])
    if isinstance(params.get("h"), (int, float)):
        return 100.0 * float(params["h"])
    raise BundleError("analysis.bestfit.params has neither H0 nor h")


def env_spec(bundle_env: str, names: set[str], cls: str) -> dict:
    m = IMAGE_RE.match(bundle_env)
    if m:
        return {"type": "image", "ref": m.group("ref")}
    if bundle_env.startswith("image:"):
        raise BundleError("bundle.env image must be pinned as image:<ref>@sha256:<digest>")
    if bundle_env not in names:
        raise BundleError(f"bundle.env attachment {bundle_env!r} is missing")
    if bundle_env.endswith((".yml", ".yaml")):
        return {"type": "conda", "file": bundle_env, "kit": CLASS_TO_KIT.get(cls, "cmb")}
    return {"type": "dockerfile", "file": bundle_env}


def prepare(ledger: Path, object_id: str, work: Path, rules: dict,
            allow_file_urls: bool = False) -> dict:
    """Never raises for bundle problems: records failure=bad_bundle in job.json."""
    work.mkdir(parents=True, exist_ok=True)
    job: dict = {
        "object_id": object_id,
        "started_at": now_iso(),
        "bundle_sha256": "0" * 64,
        "failure": None,
        "log": [],
        "allow_file_urls": allow_file_urls,
    }
    try:
        rec = load_object(ledger, object_id)
        payload = rec.get("payload") or {}
        analysis = payload.get("analysis")
        if not isinstance(analysis, dict):
            raise BundleError("object has no analysis (critique checks are never rerun)")
        if analysis.get("level") == "compressed":
            raise BundleError("compressed-level analyses are unverifiable")
        bundle = analysis.get("bundle")
        if not isinstance(bundle, dict):
            raise BundleError("analysis.bundle is missing")
        atts = rec.get("attachments") or []
        job["bundle_sha256"] = bundle_digest(atts) if atts else "0" * 64

        bdir = work / "bundle"
        if bdir.exists():
            shutil.rmtree(bdir)
        bdir.mkdir()
        names: set[str] = set()
        for att in atts:
            name = att.get("name", "")
            if not ATTACH_NAME_RE.match(name) or name in names or name == "object.json":
                raise BundleError(f"bad or duplicate attachment name {name!r}")
            src = attachment_source(ledger, att)
            if not src.is_file() or src.is_symlink():
                raise BundleError(f"attachment {name} missing from ledger store")
            data = src.read_bytes()
            if len(data) > MAX_ATTACHMENT_BYTES:
                raise BundleError(f"attachment {name} exceeds {MAX_ATTACHMENT_BYTES} bytes")
            if hashlib.sha256(data).hexdigest() != att["sha256"]:
                raise BundleError(f"attachment {name} does not match its sha256")
            (bdir / name).write_bytes(data)
            names.add(name)
        # The payload is visible to run.sh so it can read analysis.bestfit.
        (bdir / "object.json").write_text(json.dumps(payload, indent=2, sort_keys=True))

        for key in ("run", "data_manifest"):
            if bundle.get(key) not in names:
                raise BundleError(f"bundle.{key} attachment {bundle.get(key)!r} is missing")
        cls = payload.get("class", "")
        job["class"] = cls
        job["env"] = env_spec(bundle.get("env", ""), names, cls)
        job["run"] = bundle["run"]
        manifest = parse_manifest((bdir / bundle["data_manifest"]).read_bytes(), allow_file_urls)
        job["manifest"] = manifest
        job["cache_key"] = cache_key(manifest)
        timeouts = rules["timeout_minutes"]
        class_timeout = timeouts.get(cls, timeouts["default"])
        job["offset_seed"] = int(hashlib.sha256(
            f"{object_id}:{job['bundle_sha256']}".encode()).hexdigest()[:8], 16)

        quantity = payload.get("quantity", "")
        if not quantity and isinstance(payload.get("target"), str):   # a check: its target's quantity
            try:
                quantity = (load_object(ledger, payload["target"]).get("payload") or {}).get("quantity", "") or ""
            except (BundleError, OSError, ValueError):
                quantity = ""
        quantity = quantity if isinstance(quantity, str) else ""
        ptype = quantity[len("product:"):] if quantity.startswith("product:") else None
        decl_name = bundle.get("subunit") or ("subunit.json" if "subunit.json" in names else None)
        if ptype in subunit.HEAVY_STAGES or decl_name:
            job["mode"] = "subunit"  # set first so a rejected declaration still reports its mode
            if not decl_name or decl_name not in names:
                raise BundleError(f"{quantity} needs a sub-unit declaration attachment (subunit.json)")
            decl = subunit.parse_declaration((bdir / decl_name).read_bytes(), analysis, allow_file_urls)
            if ptype != decl["product_type"]:
                raise BundleError(f"sub-unit product_type {decl['product_type']} does not match {quantity!r}")
            subunit.check_manifest_against_declaration(decl, manifest, analysis,
                                                       {a["sha256"] for a in atts})
            job["mode"] = "subunit"
            job["subunit"] = decl
            job["timeout_s"] = int(60 * min(class_timeout, rules["subunit_timeout_minutes"]))
            write_job(work, job)
            return job

        if ptype:   # v1.3.11: a light product stage: run.sh spotcheck must reproduce the declared product bytes
            shas = sorted({p.get("sha256") for p in analysis.get("products") or []
                           if isinstance(p, dict) and isinstance(p.get("sha256"), str)})
            if not shas:
                raise BundleError(f"{quantity} declares no analysis.products[].sha256")
            job["mode"] = "product"
            job["expected_products"] = shas
            # Where the declared bytes come from, for the numeric fallback (score.py): an attachment already
            # in the bundle, or the declared https URL (fetched and sha-checked; never mounted in the container).
            refs = []
            for p in analysis.get("products") or []:
                if not (isinstance(p, dict) and isinstance(p.get("sha256"), str)):
                    continue
                url = p.get("url") if isinstance(p.get("url"), str) else ""
                if url.startswith("attachment:") and url[len("attachment:"):] in names:
                    refs.append({"sha256": p["sha256"], "bundle": url[len("attachment:"):]})
                elif url.startswith("https://"):
                    refs.append({"sha256": p["sha256"], "url": url})
            job["product_refs"] = refs
            job["timeout_s"] = int(60 * class_timeout)
            write_job(work, job)
            return job

        job["mode"] = "spotcheck"
        bestfit = analysis.get("bestfit") or {}
        sigma = analysis.get("sigma")
        if not isinstance(bestfit.get("chi2_total"), (int, float)) or \
                not isinstance(sigma, (int, float)) or sigma <= 0:
            raise BundleError("analysis.bestfit.chi2_total or analysis.sigma missing")
        job["expected"] = {
            "chi2": float(bestfit["chi2_total"]),
            "h0": expected_h0(bestfit.get("params") or {}),
            "sigma": float(sigma),
        }
        job["timeout_s"] = int(60 * class_timeout)
    except (BundleError, subunit.DeclarationError) as e:
        job["failure"] = "bad_bundle"
        job["log"].append(f"prepare: {e}")
    write_job(work, job)
    return job


# ---------------------------------------------------------------- fetch

def _download(url: str, dest: Path, limit: int, rng: list[int] | None = None) -> None:
    """Download url (or bytes [start, end) of it) to dest, within limit bytes."""
    tmp = dest.with_name(dest.name + f".part-{uuid.uuid4().hex[:8]}")
    last: Exception | None = None
    want = None if rng is None else rng[1] - rng[0]
    if want is not None and want > limit:
        raise BundleError(f"download exceeds data budget: {url}")
    for attempt in range(DOWNLOAD_RETRIES):
        try:
            headers = {"User-Agent": "h0e-rerun/1"}
            if rng is not None:
                headers["Range"] = f"bytes={rng[0]}-{rng[1] - 1}"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as r, open(tmp, "wb") as f:
                local = urllib.parse.urlsplit(url).scheme == "file"
                if rng is not None:
                    if local:
                        r.read(rng[0])  # test-only file:// URLs ignore Range
                    elif getattr(r, "status", None) != 206 or not str(
                            r.headers.get("Content-Range", "")).startswith(
                            f"bytes {rng[0]}-{rng[1] - 1}/"):
                        # A server that ignores Range would send the whole
                        # file; never fall back to that.
                        raise BundleError(f"server did not honour byte range {rng}: {url}")
                n = 0
                cap = limit if want is None else want
                while True:
                    # Ask for one byte past the end to detect an over-long
                    # response, except for file:// slices of a larger file.
                    step = cap - n if (local and want is not None) else cap - n + 1
                    if step <= 0:
                        break
                    chunk = r.read(min(1 << 20, step))
                    if not chunk:
                        break
                    n += len(chunk)
                    if n > cap:
                        if want is not None:
                            raise BundleError(f"byte range response longer than {want}: {url}")
                        raise BundleError(f"download exceeds data budget: {url}")
                    f.write(chunk)
                if want is not None and n != want:
                    raise OSError(f"short byte-range read ({n} of {want}): {url}")
            tmp.replace(dest)
            return
        except BundleError:
            tmp.unlink(missing_ok=True)
            raise
        except Exception as e:  # network errors: retry with backoff
            last = e
            tmp.unlink(missing_ok=True)
            time.sleep(2 ** attempt)
    raise OSError(f"download failed after {DOWNLOAD_RETRIES} tries: {url}: {last}")


def fetch(work: Path, cache: Path, data: Path) -> dict:
    """Populate the cache, verify every sha256, link into data/.

    The cache may have been restored from actions/cache, so nothing in it is
    trusted: every cached file is hashed again before use. A cached file that
    fails is discarded and downloaded once more; a fresh download that fails
    is a data_hash_mismatch.
    """
    job = read_job(work)
    if job.get("failure"):
        return job
    cache.mkdir(parents=True, exist_ok=True)
    if data.exists():
        shutil.rmtree(data)
    data.mkdir(parents=True)
    mismatches: list[str] = []
    budget = MAX_DATA_BYTES
    try:
        for e in job["manifest"]:
            cpath = cache / e["sha256"]
            ok = False
            if cpath.is_file() and not cpath.is_symlink():
                if sha256_file(cpath) == e["sha256"]:
                    ok = True
                else:
                    job["log"].append(f"fetch: cached copy of {e['dest']} failed sha256; re-downloading")
                    cpath.unlink()
            if not ok:
                _download(e["url"], cpath, budget, e.get("range"))
                if sha256_file(cpath) != e["sha256"]:
                    mismatches.append(e["dest"])
                    job["log"].append(f"fetch: {e['dest']} sha256 mismatch after download")
                    cpath.unlink()
                    continue
            budget -= cpath.stat().st_size
            target = data / e["dest"]
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(cpath, target)
            except OSError:
                shutil.copyfile(cpath, target)
            # Final check on the bytes the container will actually see.
            if sha256_file(target) != e["sha256"]:
                mismatches.append(e["dest"])
        if job.get("mode") == "subunit":
            # The posted tile goes to <work>/expected, which is never mounted
            # into the container: the bundle must not be able to copy it.
            tile = job["subunit"]["tile"]
            cpath = cache / tile["sha256"]
            if cpath.is_file() and sha256_file(cpath) != tile["sha256"]:
                cpath.unlink()
            if not cpath.is_file():
                _download(tile["url"], cpath, MAX_DATA_BYTES)
            if sha256_file(cpath) != tile["sha256"]:
                mismatches.append("posted-tile")
                cpath.unlink()
            else:
                exp = work / "expected"
                exp.mkdir(exist_ok=True)
                shutil.copyfile(cpath, exp / ("posted" + Path(job["subunit"]["output"]).suffix))
        if job.get("mode") == "product":
            # Declared product bytes for the numeric fallback; <work>/expected is never mounted in the container.
            exp = work / "expected"
            exp.mkdir(exist_ok=True)
            for ref in job.get("product_refs") or []:
                dest = exp / ref["sha256"]
                try:
                    if "bundle" in ref:
                        shutil.copyfile(work / "bundle" / ref["bundle"], dest)
                    else:
                        _download(ref["url"], dest, MAX_DATA_BYTES)
                except (BundleError, OSError) as e:   # no fallback for this product; the hash test still applies
                    job["log"].append(f"fetch: declared product {ref['sha256'][:12]} unavailable ({e})")
                    dest.unlink(missing_ok=True)
                    continue
                if sha256_file(dest) != ref["sha256"]:
                    job["log"].append(f"fetch: declared product {ref['sha256'][:12]} sha256 mismatch; no numeric fallback")
                    dest.unlink()
        job["data_hashes"] = {"pass": not mismatches, "mismatches": mismatches}
        if mismatches:
            job["failure"] = "data_hash_mismatch"
    except BundleError as e:
        job["failure"] = "bad_bundle"
        job["log"].append(f"fetch: {e}")
    except OSError as e:
        job["failure"] = "runner_error"
        job["log"].append(f"fetch: {e}")
    write_job(work, job)
    return job


# ---------------------------------------------------------------- run

def docker_available() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _kit_ref(kit: str) -> str | None:
    try:
        refs = json.loads(KIT_IMAGES_FILE.read_text())
    except (OSError, ValueError):
        return None
    ref = (refs.get(kit) or {}).get("ref")
    return ref if ref and "@sha256:" in ref else None


def resolve_image(job: dict, bdir: Path, log: list[str], build_timeout: int) -> str:
    """Return an image reference to run, or raise RuntimeError (build_failed)."""
    env = job["env"]
    if env["type"] == "image":
        r = subprocess.run(["docker", "pull", "--quiet", env["ref"]],
                           capture_output=True, text=True, timeout=build_timeout)
        log.append(r.stdout[-2000:] + r.stderr[-4000:])
        if r.returncode != 0:
            raise RuntimeError("docker pull failed")
        return env["ref"]
    tag = f"h0e-rerun/{job['object_id']}:{job['bundle_sha256'][:12]}"
    if env["type"] == "conda":
        base = _kit_ref(env["kit"])
        if not base:
            raise RuntimeError(f"kit image '{env['kit']}' has no pinned digest yet")
        (bdir / "Dockerfile.h0e").write_text(
            f"FROM {base}\n"
            f"COPY --chown=$MAMBA_USER:$MAMBA_USER {env['file']} /tmp/env.yml\n"
            "RUN micromamba install -y -n base -f /tmp/env.yml && micromamba clean -a -y\n")
        dockerfile = "Dockerfile.h0e"
    else:
        dockerfile = env["file"]
    # Builds may use the network (installing packages is the point); the job
    # holds no secrets and GITHUB_TOKEN has no permissions. Only the spot
    # check itself is networkless.
    r = subprocess.run(["docker", "build", "--pull", "-f", str(bdir / dockerfile), "-t", tag, str(bdir)],
                       capture_output=True, text=True, timeout=build_timeout)
    log.append(r.stdout[-4000:] + r.stderr[-6000:])
    if r.returncode != 0:
        raise RuntimeError("docker build failed")
    return tag


def image_digest(ref: str) -> str:
    if "@sha256:" in ref:
        return ref.split("@", 1)[1]
    r = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", ref],
                       capture_output=True, text=True)
    return r.stdout.strip() or "unknown"


def _sandbox_prefix() -> list[str] | None:
    """Network denial for the local test engine. None if unavailable."""
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return ["sandbox-exec", "-p",
                "(version 1)(allow default)(deny network-outbound)(deny network-inbound)"
                "(allow network-outbound (remote unix-socket))"]
    if sys.platform.startswith("linux") and shutil.which("unshare"):
        probe = subprocess.run(["unshare", "--user", "--map-root-user", "--net", "true"],
                               capture_output=True)
        if probe.returncode == 0:
            return ["unshare", "--user", "--map-root-user", "--net"]
    return None


def local_sandbox_available() -> bool:
    return _sandbox_prefix() is not None


def run(work: Path, data: Path, engine: str = "docker", cpus: str = "4", memory: str = "14g",
        timeout_s: int | None = None, build_timeout: int = 1800) -> dict:
    job = read_job(work)
    status = {"engine": engine, "exit_code": None, "timed_out": False,
              "image_digest": "none", "elapsed_s": 0.0, "log": ""}
    out = work / "out"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    if job.get("failure"):
        _write_status(work, status)
        return status
    bdir = work / "bundle"
    limit = timeout_s if timeout_s is not None else job["timeout_s"]
    verb = "subunit" if job.get("mode") == "subunit" else "spotcheck"
    env_vars = {
        "H0E_MODE": verb,
        "H0E_OFFSET_SEED": str(job["offset_seed"]),
        "H0E_OBJECT_ID": job["object_id"],
        "H0E_THREADS": cpus,
        "H0E_NPROC": "1",  # MPI chains are for `run`; spot checks use threads
        "OMP_NUM_THREADS": cpus,
    }
    if verb == "subunit":
        env_vars["H0E_SUBUNIT_KIND"] = job["subunit"]["kind"]
        env_vars["H0E_SUBUNIT_ID"] = job["subunit"]["id"]
        env_vars["H0E_SUBUNIT_OUTPUT"] = job["subunit"]["output"]
    log: list[str] = []
    t0 = time.monotonic()
    try:
        if engine == "docker":
            try:
                image = resolve_image(job, bdir, log, build_timeout)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                status["build_failed"] = True
                log.append(f"env: {e}")
                return _finish(work, status, log, t0)
            status["image_digest"] = image_digest(image)
            name = f"h0e-rerun-{uuid.uuid4().hex[:12]}"
            os.chmod(out, 0o777)  # container runs as an unprivileged uid
            cmd = ["docker", "run", "--rm", "--name", name,
                   "--network", "none", "--read-only",
                   "--tmpfs", "/tmp:rw,exec,size=4g",
                   "--cpus", cpus, "--memory", memory, "--memory-swap", memory,
                   "--pids-limit", "1024", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges",
                   "--user", f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "1000:1000",
                   "-e", "HOME=/tmp", "-e", "H0E_WORK=/work", "-e", "H0E_DATA=/data",
                   "-e", "H0E_BUNDLE=/bundle", "-e", "MPLCONFIGDIR=/tmp",
                   "-e", "H0E_SCRATCH=/tmp/h0e", "-e", "H0E_BESTFIT=/bundle/object.json",
                   "-v", f"{data.resolve()}:/data:ro",
                   "-v", f"{bdir.resolve()}:/bundle:ro",
                   "-v", f"{out.resolve()}:/work",
                   "-w", "/work"]
            for k, v in env_vars.items():
                cmd += ["-e", f"{k}={v}"]
            cmd += [image, "bash", f"/bundle/{job['run']}", verb]
            kill = ["docker", "kill", name]
        elif engine == "local":
            prefix = _sandbox_prefix()
            if prefix is None:
                raise RuntimeError("local engine needs sandbox-exec (macOS) or unprivileged unshare (Linux)")
            status["image_digest"] = "local"
            scratch = work / "scratch"
            if scratch.exists():
                shutil.rmtree(scratch)
            scratch.mkdir()
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(out),
                   "H0E_WORK": str(out.resolve()), "H0E_DATA": str(data.resolve()),
                   "H0E_BUNDLE": str(bdir.resolve()), "H0E_SCRATCH": str(scratch.resolve()),
                   "H0E_BESTFIT": str((bdir / "object.json").resolve()), **env_vars}
            cmd = prefix + ["bash", str(bdir / job["run"]), verb]
            kill = None
        else:
            raise RuntimeError(f"unknown engine {engine}")

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                cwd=str(out), env=env if engine == "local" else None,
                                start_new_session=True)
        try:
            stdout, _ = proc.communicate(timeout=limit)
            status["exit_code"] = proc.returncode
        except subprocess.TimeoutExpired:
            status["timed_out"] = True
            if kill:
                subprocess.run(kill, capture_output=True)
            try:
                os.killpg(proc.pid, 9)
            except (ProcessLookupError, PermissionError):
                pass
            stdout, _ = proc.communicate()
            log.append(f"run: exceeded {limit}s limit; killed")
        log.insert(0, stdout.decode("utf-8", "replace"))
    except (OSError, RuntimeError) as e:
        status["runner_error"] = str(e)
        log.append(f"runner: {e}")
    return _finish(work, status, log, t0)


def _finish(work: Path, status: dict, log: list[str], t0: float) -> dict:
    status["elapsed_s"] = round(time.monotonic() - t0, 2)
    status["log"] = "\n".join(x for x in log if x)[-LOG_TAIL_CHARS:]
    _write_status(work, status)
    return status


def _write_status(work: Path, status: dict) -> None:
    (work / "run_status.json").write_text(json.dumps(status, indent=2, sort_keys=True))


# ---------------------------------------------------------------- cli

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ledger-paths")
    p.add_argument("--object-id", required=True)
    p.add_argument("--ledger")

    for name in ("prepare", "all"):
        p = sub.add_parser(name)
        p.add_argument("--ledger", required=True)
        p.add_argument("--object-id", required=True)
        p.add_argument("--work", required=True)
        p.add_argument("--rules")
        p.add_argument("--allow-file-urls", action="store_true", help="tests only")
        if name == "all":
            p.add_argument("--cache", required=True)
            p.add_argument("--data", required=True)
            p.add_argument("--engine", default="docker", choices=["docker", "local"])
            p.add_argument("--cpus", default="4")
            p.add_argument("--memory", default="14g")
            p.add_argument("--timeout-s", type=int)
            p.add_argument("--out")

    p = sub.add_parser("fetch")
    p.add_argument("--work", required=True)
    p.add_argument("--cache", required=True)
    p.add_argument("--data", required=True)

    p = sub.add_parser("run")
    p.add_argument("--work", required=True)
    p.add_argument("--data", required=True)
    p.add_argument("--engine", default="docker", choices=["docker", "local"])
    p.add_argument("--cpus", default="4")
    p.add_argument("--memory", default="14g")
    p.add_argument("--timeout-s", type=int)

    a = ap.parse_args(argv)
    if a.cmd == "ledger-paths":
        try:
            print("\n".join(ledger_paths(a.object_id, Path(a.ledger) if a.ledger else None)))
        except BundleError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0
    if a.cmd in ("prepare", "all"):
        job = prepare(Path(a.ledger), a.object_id, Path(a.work), load_rules(a.rules), a.allow_file_urls)
        gh_output("cache_key", job.get("cache_key", "h0e-data-v1-none"))
        if a.cmd == "prepare":
            return 0
        fetch(Path(a.work), Path(a.cache), Path(a.data))
        run(Path(a.work), Path(a.data), a.engine, a.cpus, a.memory, a.timeout_s)
        import score  # same directory
        result = score.score_work(Path(a.work), load_rules(a.rules))
        out = Path(a.out) if a.out else Path(a.work) / "rerun_result.json"
        out.write_text(json.dumps(result, indent=2))
        print(json.dumps({k: result.get(k) for k in ("object_id", "pass", "failure")}))
        return 0
    if a.cmd == "fetch":
        fetch(Path(a.work), Path(a.cache), Path(a.data))
        gh_output("data_ok", "true" if read_job(Path(a.work)).get("data_hashes", {}).get("pass") else "false")
        return 0
    if a.cmd == "run":
        run(Path(a.work), Path(a.data), a.engine, a.cpus, a.memory, a.timeout_s)
        return 0
    return 1


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    sys.exit(main())
