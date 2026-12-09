"""GitHub Contents API client with a hard time budget, 409/422 retry and jitter."""

from __future__ import annotations

import base64
import datetime as _dt
import json
import random
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .errors import RelayError
from .rsa_jwt import app_jwt

USER_AGENT = "h0e-relay"
MIN_REQUEST_S = 0.25  # don't start a request with less budget than this


class Deadline:
    def __init__(self, budget_s: float, clock=time.monotonic):
        self.clock = clock
        self.end = clock() + budget_s

    def remaining(self) -> float:
        return self.end - self.clock()


def budget_exceeded():
    return RelayError("upstream_unavailable", None, "time budget exceeded; retry later", retry_after=5)


def upstream(hint="storage backend unavailable; retry later"):
    return RelayError("upstream_unavailable", None, hint, retry_after=30)


class TokenAuth:
    def __init__(self, token: str):
        self.token = token

    def header(self, client, deadline) -> str:
        return f"Bearer {self.token}"


class AppAuth:
    """GitHub App installation token, cached until 5 minutes before it expires."""

    def __init__(self, app_id: str, private_key_pem: str, installation_id: str, wall=time.time):
        self.app_id, self.pem, self.installation_id, self.wall = app_id, private_key_pem, installation_id, wall
        self._token, self._exp = None, 0.0
        self._lock = threading.Lock()

    def header(self, client, deadline) -> str:
        with self._lock:
            if self._token is None or self.wall() > self._exp - 300:
                jwt = app_jwt(self.app_id, self.pem, int(self.wall()))
                status, _, body = client.request(
                    "POST", f"/app/installations/{self.installation_id}/access_tokens", deadline,
                    auth=f"Bearer {jwt}", body=b"{}")
                if status != 201:
                    raise upstream("could not obtain an installation token")
                data = json.loads(body)
                self._token = data["token"]
                exp = _dt.datetime.strptime(data["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)
                self._exp = exp.timestamp()
            return f"Bearer {self._token}"


class GitHub:
    def __init__(self, api_base: str, auth, *, max_retries=5, retry_base_s=0.1, sleep=time.sleep, rng=None):
        self.api_base = api_base.rstrip("/")
        self.auth = auth
        self.max_retries = max_retries
        self.retry_base_s = retry_base_s
        self.sleep = sleep
        self.rng = rng or random.SystemRandom()

    # -- transport ------------------------------------------------------------------
    def request(self, method, path, deadline, *, body=None, accept="application/vnd.github+json", auth=None):
        remaining = deadline.remaining()
        if remaining < MIN_REQUEST_S:
            raise budget_exceeded()
        if auth is None:
            auth = self.auth.header(self, deadline) if self.auth else None
            remaining = deadline.remaining()
            if remaining < MIN_REQUEST_S:
                raise budget_exceeded()
        headers = {"Accept": accept, "User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28"}
        if auth:
            headers["Authorization"] = auth
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.api_base + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=remaining) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers or {}), e.read()
        except (socket.timeout, TimeoutError):
            raise budget_exceeded() if deadline.remaining() < MIN_REQUEST_S else upstream()
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            if isinstance(getattr(e, "reason", None), (socket.timeout, TimeoutError)) and deadline.remaining() < MIN_REQUEST_S:
                raise budget_exceeded()
            raise upstream()

    @staticmethod
    def _contents_path(repo: str, path: str) -> str:
        return f"/repos/{repo}/contents/" + urllib.parse.quote(path)

    # -- operations -----------------------------------------------------------------
    def get_file(self, repo, path, deadline, ref=None):
        """Raw file bytes, or None if the file does not exist."""
        url = self._contents_path(repo, path)
        if ref:
            url += "?ref=" + urllib.parse.quote(ref)
        status, _, body = self.request("GET", url, deadline, accept="application/vnd.github.raw+json")
        if status == 200:
            return body
        if status == 404:
            return None
        raise upstream()

    def create_file(self, repo, path, content: bytes, message, deadline, branch=None) -> str:
        """PUT a new file. Returns 'created' or 'exists'. Retries 409/422 with jitter."""
        doc = {"message": message, "content": base64.b64encode(content).decode("ascii")}
        if branch:
            doc["branch"] = branch
        payload = json.dumps(doc).encode("utf-8")
        for attempt in range(self.max_retries + 1):
            status, _, _ = self.request("PUT", self._contents_path(repo, path), deadline, body=payload)
            if status in (200, 201):
                return "created"
            if status == 422:
                # GitHub answers 422 when the path exists and no sha was given.
                if self.get_file(repo, path, deadline, ref=branch) is not None:
                    return "exists"
            elif status != 409:
                raise upstream()
            if attempt == self.max_retries:
                break
            delay = min(1.5, self.retry_base_s * (2 ** attempt)) * self.rng.uniform(0.5, 1.5)
            if deadline.remaining() < delay + MIN_REQUEST_S:
                raise budget_exceeded()
            self.sleep(delay)
        raise upstream("storage backend busy; retry later")
