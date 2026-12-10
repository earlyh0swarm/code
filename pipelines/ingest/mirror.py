#!/usr/bin/env python3
"""Product mirroring (rules.md §10): copy each product shard to hub storage.

For every `ledger/mirrors/<claim_id>.json` in state `pending`, this:
  1. checks the declared product size against `storage.max_product_gb`;
  2. downloads one shard at a time to a temp file, hashing as it streams and
     stopping at `storage.max_shard_gb` (the runner disk is about 14 GB);
  3. compares the sha256 with the ledger, uploads the shard, deletes the file;
  4. writes `{state, locations[], error?, attempts, updated_at}` back.

A failure that may be transient (unreachable URL, hash mismatch, disk) is
retried once on the next run; the second failure, or a size-limit failure,
marks the mirror `failed` with the reason. `core` reads the mirror files.

A product with `shards` is mirrored shard by shard (each shard needs a `url`). A shard that
declares `size` (v1.3.5) must copy exactly that many bytes, or it fails as `size_mismatch`,
retried once like a hash mismatch;
a product without shards is mirrored as one unit from its own `url`.

Storage backends share one interface, `put(claim_id, name, path, sha256, size) -> location`:
  FsStore              a folder (dry runs, tests)
  GitHubReleasesStore  one release per claim on the hub's `products` repo
  HuggingFaceStore     the hub's dataset repo (pinned huggingface_hub, imported lazily)
Products go to Releases unless they have more than RELEASE_MAX_ASSETS shards or
exceed RELEASE_MAX_PRODUCT_GB in total ("large map sets"), which go to Hugging Face.

    python3.11 mirror.py run --ledger L --fetch-local DIR --store-fs DIR       # dry run
    python3.11 mirror.py run --ledger L --store-github --commit --push        # Actions
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

import core_bridge  # noqa: E402
from ingest import iso, parse_iso, read_json, write_json  # noqa: E402

GiB = 1024 ** 3
CHUNK = 1024 * 1024
MAX_ATTEMPTS = 2                 # first try + one retry
DISK_MARGIN = 1 * GiB
RELEASE_MAX_ASSETS = 1000        # GitHub release asset cap
RELEASE_MAX_PRODUCT_GB = 20      # beyond this a product is a "large map set" -> Hugging Face
NAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class Limits:
    max_shard_bytes: int
    max_product_bytes: int

    @classmethod
    def from_gb(cls, shard_gb: float, product_gb: float) -> "Limits":
        return cls(int(shard_gb * GiB), int(product_gb * GiB))


class MirrorError(Exception):
    def __init__(self, code: str, detail: str, retryable: bool):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail, self.retryable = code, detail, retryable


# --------------------------------------------------------------------------- #
# Fetchers
# --------------------------------------------------------------------------- #


class Fetcher(Protocol):
    def open(self, url: str) -> BinaryIO: ...


def _check_url(url: str) -> urllib.parse.SplitResult:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise MirrorError("bad_url", f"only https URLs are fetched: {url[:200]}", False)
    return u


def _public_host(host: str) -> None:
    """Refuse hosts that resolve to loopback, private, link-local or reserved addresses."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise MirrorError("unreachable", f"cannot resolve {host}: {e}", True)
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise MirrorError("bad_url", f"{host} resolves to a non-public address", False)


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = _check_url(newurl)
        _public_host(u.hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HttpFetcher:
    """Plain HTTPS GET with no credentials; every hop must be https to a public address."""

    def __init__(self, timeout: int = 60):
        self.timeout = timeout
        self.opener = urllib.request.build_opener(_CheckedRedirect)

    def open(self, url: str) -> BinaryIO:
        u = _check_url(url)
        _public_host(u.hostname)
        req = urllib.request.Request(url, headers={"User-Agent": "h0e-mirror"})
        try:
            return self.opener.open(req, timeout=self.timeout)
        except (urllib.error.URLError, OSError) as e:
            raise MirrorError("unreachable", f"{u.hostname}: {e}", True)


class AttachmentFetcher:
    """v1.3.9 (rules.md §10): `attachment:<name>` is read from the claim's own stored attachment
    (ledger/attachments/<sha256>); any other URL goes to the wrapped fetcher."""

    def __init__(self, ledger_root: Path, claim: dict, inner: "Fetcher"):
        self.root, self.inner = Path(ledger_root), inner
        self.atts = {a.get("name"): a for a in (claim or {}).get("attachments") or [] if isinstance(a, dict)}

    def open(self, url: str) -> BinaryIO:
        if not url.startswith("attachment:"):
            return self.inner.open(url)
        a = self.atts.get(url[len("attachment:"):])
        if a is None or not isinstance(a.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", a["sha256"]):
            raise MirrorError("bad_url", f"{url[:200]} names no attachment of this claim", False)
        try:
            return open(self.root / "ledger" / "attachments" / a["sha256"], "rb")
        except OSError as e:
            raise MirrorError("unreachable", f"attachment {a['sha256'][:12]}: {e.strerror}", True)


class LocalFetcher:
    """Dry runs: https://<host>/<path> is read from <root>/<host>/<path>."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def open(self, url: str) -> BinaryIO:
        u = _check_url(url)
        path = (self.root / u.hostname / u.path.lstrip("/")).resolve()
        if self.root.resolve() not in path.parents:
            raise MirrorError("bad_url", "path escapes the fetch root", False)
        try:
            return open(path, "rb")
        except OSError as e:
            raise MirrorError("unreachable", f"{u.hostname}: {e.strerror}", True)


# --------------------------------------------------------------------------- #
# Stores
# --------------------------------------------------------------------------- #


class Store(Protocol):
    name: str

    def put(self, claim_id: str, name: str, path: Path, sha256: str, size: int) -> str: ...


class FsStore:
    name = "fs"

    def __init__(self, root: str | Path, label: str = "hub-fs"):
        self.root, self.label = Path(root), label

    def put(self, claim_id: str, name: str, path: Path, sha256: str, size: int) -> str:
        dest = self.root / claim_id / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        return f"{self.label}://{claim_id}/{name}"


class GitHubReleasesStore:
    """One release per claim (tag = claim id) on the hub's `products` repo.
    The repo needs at least one commit so a tag can be created."""

    name = "github"

    def __init__(self, repo: str, token: str, api: str = "https://api.github.com",
                 uploads: str = "https://uploads.github.com"):
        if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
            raise ValueError("repo must be owner/name")
        self.repo, self.token, self.api, self.uploads = repo, token, api.rstrip("/"), uploads.rstrip("/")

    def _req(self, method: str, url: str, body: Any = None, headers: dict | None = None):
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        req = urllib.request.Request(url, method=method, data=data)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "h0e-mirror")
        if isinstance(body, dict):
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        return urllib.request.urlopen(req, timeout=600)

    def _release(self, claim_id: str) -> dict:
        try:
            with self._req("GET", f"{self.api}/repos/{self.repo}/releases/tags/{claim_id}") as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        with self._req("POST", f"{self.api}/repos/{self.repo}/releases",
                       {"tag_name": claim_id, "name": claim_id,
                        "body": f"Hub copy of the products of ledger claim {claim_id}."}) as r:
            return json.load(r)

    def put(self, claim_id: str, name: str, path: Path, sha256: str, size: int) -> str:
        try:
            rel = self._release(claim_id)
            for asset in rel.get("assets", []):
                if asset["name"] == name:   # left over from a failed attempt
                    self._req("DELETE", f"{self.api}/repos/{self.repo}/releases/assets/{asset['id']}").close()
            url = f"{self.uploads}/repos/{self.repo}/releases/{rel['id']}/assets?name={urllib.parse.quote(name)}"
            with open(path, "rb") as fh, self._req("POST", url, fh, {
                    "Content-Type": "application/octet-stream", "Content-Length": str(size)}) as r:
                return json.load(r)["browser_download_url"]
        except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
            raise MirrorError("upload_failed", f"github releases: {e}", True)


class HuggingFaceStore:
    name = "hf"

    def __init__(self, repo: str, token: str):
        self.repo, self.token = repo, token

    def put(self, claim_id: str, name: str, path: Path, sha256: str, size: int) -> str:
        try:
            from huggingface_hub import HfApi  # pinned in requirements-mirror.txt
        except ImportError as e:
            raise MirrorError("upload_failed", f"huggingface_hub not installed: {e}", False)
        dest = f"{claim_id}/{name}"
        try:
            HfApi(token=self.token).upload_file(
                path_or_fileobj=str(path), path_in_repo=dest, repo_id=self.repo, repo_type="dataset",
                commit_message=f"Hub copy of {claim_id}/{name}")
        except Exception as e:  # the client raises many types
            raise MirrorError("upload_failed", f"hugging face: {type(e).__name__}", True)
        return f"https://huggingface.co/datasets/{self.repo}/resolve/main/{dest}"


def route(units: list[dict], declared_total: int) -> str:
    """Which store a product goes to: `github` (Releases) or `hf`."""
    if len(units) > RELEASE_MAX_ASSETS or declared_total > RELEASE_MAX_PRODUCT_GB * GiB:
        return "hf"
    return "github"


# --------------------------------------------------------------------------- #
# Mirroring
# --------------------------------------------------------------------------- #


def product_units(claim: dict) -> list[tuple[int, dict, list[dict]]]:
    """[(product index, product, [{name, url, sha256}])] for every product of the claim."""
    out = []
    products = (claim["payload"].get("analysis") or {}).get("products") or []
    for i, pr in enumerate(products):
        if pr.get("shards"):
            units = []
            for sh in pr["shards"]:
                if not sh.get("url"):
                    raise MirrorError("bad_url", f"shard {sh['shard_id']} has no url", False)
                unit = {"name": sh["shard_id"], "url": sh["url"], "sha256": sh["sha256"]}
                if "size" in sh:   # v1.3.5: optional declared size, verified against the bytes copied
                    unit["size"] = sh["size"]
                units.append(unit)
        else:
            units = [{"name": pr["product_type"], "url": pr["url"], "sha256": pr["sha256"]}]
        out.append((i, pr, units))
    if not out:
        raise MirrorError("bad_product", "product claim lists no products", False)
    return out


def asset_name(index: int, unit_name: str) -> str:
    return f"p{index:02d}-{NAME_SAFE.sub('_', unit_name)}"[:200]


def download(fetcher: Fetcher, unit: dict, dest: Path, max_bytes: int, budget: int) -> int:
    """Stream one unit to `dest`, hashing; returns its size. Stops at the size limits."""
    limit = min(max_bytes, budget)
    h = hashlib.sha256()
    n = 0
    src = fetcher.open(unit["url"])
    try:
        with open(dest, "wb") as out:
            while True:
                try:
                    chunk = src.read(CHUNK)
                except OSError as e:
                    raise MirrorError("unreachable", f"read failed for {unit['name']}: {e}", True)
                if not chunk:
                    break
                n += len(chunk)
                if "size" in unit and n > unit["size"]:   # stop early: it can no longer match
                    raise MirrorError("size_mismatch", f"size mismatch on {unit['name']}: declared {unit['size']}, "
                                                       f"got more than {unit['size']}", True)
                if n > limit:
                    if n > max_bytes:
                        raise MirrorError("shard_too_large",
                                          f"{unit['name']} exceeds {max_bytes} bytes", False)
                    raise MirrorError("product_too_large", "product exceeds the total size limit", False)
                h.update(chunk)
                out.write(chunk)
    finally:
        src.close()
    if "size" in unit and n != unit["size"]:   # handled like a hash mismatch: one retry, then failed
        raise MirrorError("size_mismatch", f"size mismatch on {unit['name']}: declared {unit['size']}, got {n}", True)
    if h.hexdigest() != unit["sha256"]:
        raise MirrorError("hash_mismatch", f"{unit['name']}: sha256 differs from the ledger", True)
    return n


def mirror_claim(claim: dict, fetcher: Fetcher, stores: dict[str, Store], limits: Limits,
                 tmpdir: Path) -> list[str]:
    plan = product_units(claim)
    for _, pr, _ in plan:
        if pr.get("size", 0) > limits.max_product_bytes:
            raise MirrorError("product_too_large",
                              f"{pr['product_type']} declares {pr['size']} bytes; split it into several products",
                              False)
    locations = []
    for index, pr, units in plan:
        store = stores[route(units, pr.get("size", 0))]
        used = 0
        for unit in units:
            if shutil.disk_usage(tmpdir).free < min(limits.max_shard_bytes, limits.max_product_bytes) + DISK_MARGIN:
                raise MirrorError("runner_disk_full", "not enough free disk for one shard", True)
            name = asset_name(index, unit["name"])
            path = tmpdir / name
            try:
                size = download(fetcher, unit, path, limits.max_shard_bytes, limits.max_product_bytes - used)
                used += size
                locations.append(store.put(claim["id"], name, path, unit["sha256"], size))
            finally:
                path.unlink(missing_ok=True)
    return locations


@dataclass
class MirrorRun:
    mirrored: list[str]
    failed: list[str]
    retrying: list[str]


def run(ledger_root: Path, fetcher: Fetcher, stores: dict[str, Store], limits: Limits, now: datetime,
        commit: bool = False, push: bool = False, deadline: float | None = None) -> MirrorRun:
    res = MirrorRun([], [], [])
    mdir = ledger_root / "ledger" / "mirrors"
    for mpath in sorted(mdir.glob("*.json")):
        if deadline is not None and time.monotonic() > deadline:
            break
        state = read_json(mpath)
        if state.get("state") != "pending":
            continue
        cid = mpath.stem
        claim = read_json(ledger_root / "ledger" / "claims" / f"{cid}.json")
        attempts = int(state.get("attempts", 0))
        with tempfile.TemporaryDirectory(prefix="h0e-mirror-") as tmp:
            try:
                if claim is None:
                    raise MirrorError("bad_product", "claim not found in the ledger", False)
                locations = mirror_claim(claim, AttachmentFetcher(ledger_root, claim, fetcher), stores, limits, Path(tmp))
                new = {"attempts": attempts + 1, "locations": locations, "state": "mirrored"}
                res.mirrored.append(cid)
            except MirrorError as e:
                attempts += 1
                final = not e.retryable or attempts >= MAX_ATTEMPTS
                new = {"attempts": attempts, "error": str(e), "locations": [],
                       "state": "failed" if final else "pending"}
                (res.failed if final else res.retrying).append(cid)
        new["updated_at"] = iso(now)
        write_json(mpath, new)
        if commit:
            git_commit_one(ledger_root, mpath, f"mirror: {cid} {new['state']}", push)
    return res


def git_commit_one(ledger_root: Path, path: Path, message: str, push: bool) -> None:
    def git(*args: str, check: bool = True):
        return subprocess.run(["git", "-C", str(ledger_root), *args], check=check, capture_output=True, text=True)

    git("add", "--", str(path.relative_to(ledger_root)))
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return
    git("commit", "--quiet", "-m", message)
    if not push:
        return
    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    for _ in range(5):   # ingest pushes to the same repo; our files never overlap with its
        if git("push", "--quiet", "origin", "HEAD", check=False).returncode == 0:
            return
        git("pull", "--quiet", "--rebase", "origin", branch)
    raise RuntimeError("could not push the mirror commit")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--ledger", type=Path, required=True)
    f = p.add_mutually_exclusive_group()
    f.add_argument("--fetch-local", type=Path, help="dry run: read https://<host>/<path> from this folder")
    s = p.add_mutually_exclusive_group(required=True)
    s.add_argument("--store-fs", type=Path, help="dry run: store copies in this folder")
    s.add_argument("--store-github", action="store_true",
                   help="env PRODUCTS_REPO + GH_TOKEN (Releases), HF_DATASET_REPO + HF_TOKEN (large sets)")
    p.add_argument("--max-shard-gb", type=float)
    p.add_argument("--max-product-gb", type=float)
    p.add_argument("--deadline-minutes", type=float, help="start no new claim after this long")
    p.add_argument("--commit", action="store_true", help="one ledger commit per claim")
    p.add_argument("--push", action="store_true")
    p.add_argument("--now")
    a = ap.parse_args(argv)

    core = core_bridge.load()
    lim = core.storage_limits(core.load_config(None))
    limits = Limits.from_gb(a.max_shard_gb or lim["max_shard_gb"], a.max_product_gb or lim["max_product_gb"])
    fetcher: Fetcher = LocalFetcher(a.fetch_local) if a.fetch_local else HttpFetcher()
    if a.store_fs:
        fs = FsStore(a.store_fs)
        stores: dict[str, Store] = {"github": fs, "hf": fs}
    else:
        stores = {"github": GitHubReleasesStore(os.environ["PRODUCTS_REPO"], os.environ["GH_TOKEN"]),
                  "hf": HuggingFaceStore(os.environ["HF_DATASET_REPO"], os.environ["HF_TOKEN"])}
    now = parse_iso(a.now) if a.now else datetime.now(timezone.utc)
    deadline = time.monotonic() + a.deadline_minutes * 60 if a.deadline_minutes else None
    res = run(a.ledger, fetcher, stores, limits, now, a.commit, a.push, deadline)
    # Counts only: no URLs or claim content in public logs.
    print(json.dumps({"failed": len(res.failed), "mirrored": len(res.mirrored), "retrying": len(res.retrying)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
