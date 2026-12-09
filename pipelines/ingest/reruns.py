"""Rerun dispatch and result collection (api.md §7).

Two clients share one interface:

  dispatch(object_id) -> None
  latest_result(object_id) -> dict | None   # a rerun_result document

`LocalReruns` works on a folder (dry-run and tests). `GitHubReruns` calls the
GitHub REST API with stdlib urllib:

  dispatch  POST /repos/{repo}/actions/workflows/{workflow}/dispatches
            {"ref": REF, "inputs": {"object_id": ID}}
  collect   GET  /repos/{repo}/actions/artifacts?name=rerun_result-{ID}
            newest non-expired artifact -> zip -> rerun_result.json

Artifact naming (`rerun_result-<object_id>`, containing `rerun_result.json`)
is a convention shared with WS4; see contracts/CHANGES-PROPOSED.md.
"""
from __future__ import annotations

import io
import json
import os
import re
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

OBJECT_ID_RE = re.compile(r"^[ck][0-9]{4,}$")
ARTIFACT_PREFIX = "rerun_result-"
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024


def plausible_result(doc: object, object_id: str) -> bool:
    """Minimal shape check; the reruns repo is trusted only for its scoring step."""
    if not isinstance(doc, dict) or doc.get("object_id") != object_id:
        return False
    for key in ("bundle_sha256", "runner", "started_at", "finished_at", "tests", "pass"):
        if key not in doc:
            return False
    return isinstance(doc["pass"], bool)


class LocalReruns:
    """Results are read from `<root>/<object_id>.json`; dispatches go to `<root>/dispatched.jsonl`."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def dispatch(self, object_id: str) -> None:
        if not OBJECT_ID_RE.match(object_id):
            raise ValueError(object_id)
        with open(self.root / "dispatched.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"object_id": object_id}) + "\n")

    def dispatched(self) -> list[str]:
        p = self.root / "dispatched.jsonl"
        if not p.exists():
            return []
        return [json.loads(line)["object_id"] for line in p.read_text().splitlines() if line.strip()]

    def latest_result(self, object_id: str) -> dict | None:
        p = self.root / f"{object_id}.json"
        if not p.exists():
            return None
        doc = json.loads(p.read_text())
        return doc if plausible_result(doc, object_id) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # pragma: no cover - exercised against the live API
        return None


class GitHubReruns:
    def __init__(self, repo: str, token: str, workflow: str = "rerun.yml", ref: str = "main",
                 api: str = "https://api.github.com"):
        if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
            raise ValueError("repo must be owner/name")
        self.repo, self.token, self.workflow, self.ref, self.api = repo, token, workflow, ref, api.rstrip("/")

    @classmethod
    def from_env(cls) -> "GitHubReruns":
        return cls(os.environ["RERUNS_REPO"], os.environ["GH_TOKEN"],
                   os.environ.get("RERUNS_WORKFLOW", "rerun.yml"), os.environ.get("RERUNS_REF", "main"))

    def _req(self, method: str, path: str, body: dict | None = None, follow: bool = True):
        req = urllib.request.Request(self.api + path, method=method,
                                     data=None if body is None else json.dumps(body).encode())
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "h0e-ingest")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        opener = urllib.request.build_opener() if follow else urllib.request.build_opener(_NoRedirect)
        return opener.open(req, timeout=30)

    def dispatch(self, object_id: str) -> None:
        if not OBJECT_ID_RE.match(object_id):
            raise ValueError(object_id)
        with self._req("POST", f"/repos/{self.repo}/actions/workflows/{self.workflow}/dispatches",
                       {"ref": self.ref, "inputs": {"object_id": object_id}}) as r:
            if r.status != 204:
                raise RuntimeError(f"dispatch returned {r.status}")

    def latest_result(self, object_id: str) -> dict | None:
        if not OBJECT_ID_RE.match(object_id):
            raise ValueError(object_id)
        with self._req("GET", f"/repos/{self.repo}/actions/artifacts?name={ARTIFACT_PREFIX}{object_id}&per_page=10") as r:
            listing = json.load(r)
        arts = [a for a in listing.get("artifacts", []) if not a.get("expired")]
        if not arts:
            return None
        art = max(arts, key=lambda a: (a.get("created_at", ""), a.get("id", 0)))
        if art.get("size_in_bytes", 0) > MAX_ARTIFACT_BYTES:
            return None
        # The download URL redirects to blob storage, which must not receive our token.
        try:
            self._req("GET", f"/repos/{self.repo}/actions/artifacts/{art['id']}/zip", follow=False)
            return None
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise
            location = e.headers["Location"]
        with urllib.request.urlopen(location, timeout=60) as r:
            blob = r.read(MAX_ARTIFACT_BYTES + 1)
        if len(blob) > MAX_ARTIFACT_BYTES:
            return None
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            doc = json.loads(z.read("rerun_result.json"))
        run_id = (art.get("workflow_run") or {}).get("id")
        if not plausible_result(doc, object_id):
            return None
        if run_id is not None and doc["runner"].get("run_id") != run_id:
            return None
        return doc
