"""An in-process fake of the parts of the GitHub REST API the relay uses.

Used by the tests and by the local dev server. Serves:
  GET  /repos/<owner>/<repo>/contents/<path>   raw (Accept: ...raw+json) or JSON with base64
  PUT  /repos/<owner>/<repo>/contents/<path>   create only: 422 if it exists and no sha
  POST /app/installations/<id>/access_tokens   returns a fixed token (records the JWT)

Commits to one repo are serialized like a branch head: a PUT that arrives while another
PUT to the same repo is in flight gets 409, as GitHub does under concurrent commits.
"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeGitHub:
    def __init__(self, token=None, hold_s=0.0, data_dir=None):
        self.token = token            # required bearer token, or None to accept anything
        self.hold_s = hold_s          # simulated commit duration
        self.data_dir = data_dir      # optional on-disk mirror (dev server)
        self.files = {}               # (repo, path) -> bytes
        self.lock = threading.Lock()
        self.busy = set()             # repos with a PUT in flight
        self.inject = []              # status codes to return for the next PUTs
        self.delay_s = 0.0            # added to every request
        self.conflicts = 0
        self.puts = 0
        self.requests = []            # (method, path) log for assertions
        self.app_jwts = []
        self.server = None

    # -- storage --------------------------------------------------------------------
    def _disk(self, repo, path):
        return os.path.join(self.data_dir, repo.replace("/", "__"), *path.split("/"))

    def read(self, repo, path):
        with self.lock:
            if (repo, path) in self.files:
                return self.files[(repo, path)]
        if self.data_dir and os.path.isfile(self._disk(repo, path)):
            with open(self._disk(repo, path), "rb") as fh:
                return fh.read()
        return None

    def write(self, repo, path, content: bytes):
        with self.lock:
            self.files[(repo, path)] = content
        if self.data_dir:
            p = self._disk(repo, path)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(content)

    def delete(self, repo, path):
        with self.lock:
            self.files.pop((repo, path), None)
        if self.data_dir and os.path.isfile(self._disk(repo, path)):
            os.remove(self._disk(repo, path))

    def listing(self, repo, prefix=""):
        with self.lock:
            return sorted(p for (r, p) in self.files if r == repo and p.startswith(prefix))

    # -- server ---------------------------------------------------------------------
    def start(self) -> str:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, doc=None, raw=None):
                body = raw if raw is not None else json.dumps(doc or {}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def _auth_ok(self):
                return fake.token is None or self.headers.get("Authorization") == f"Bearer {fake.token}"

            def _target(self):
                parsed = urllib.parse.urlparse(self.path)
                parts = parsed.path.split("/", 5)  # '', repos, owner, repo, contents, path
                if len(parts) < 6 or parts[1] != "repos" or parts[4] != "contents":
                    return None, None
                return f"{parts[2]}/{parts[3]}", urllib.parse.unquote(parts[5])

            def do_GET(self):
                time.sleep(fake.delay_s)
                fake.requests.append(("GET", self.path))
                if not self._auth_ok():
                    return self._send(401, {"message": "Bad credentials"})
                repo, path = self._target()
                content = fake.read(repo, path) if repo else None
                if content is None:
                    return self._send(404, {"message": "Not Found"})
                if "raw" in (self.headers.get("Accept") or ""):
                    return self._send(200, raw=content)
                return self._send(200, {"type": "file", "path": path, "encoding": "base64",
                                        "content": base64.b64encode(content).decode()})

            def do_PUT(self):
                time.sleep(fake.delay_s)
                fake.requests.append(("PUT", self.path))
                n = int(self.headers.get("Content-Length") or 0)
                doc = json.loads(self.rfile.read(n) or b"{}")
                if not self._auth_ok():
                    return self._send(401, {"message": "Bad credentials"})
                repo, path = self._target()
                if repo is None:
                    return self._send(404, {"message": "Not Found"})
                with fake.lock:
                    fake.puts += 1
                    if fake.inject:
                        code = fake.inject.pop(0)
                        if code == 409:
                            fake.conflicts += 1
                        return self._send(code, {"message": "injected"})
                    if repo in fake.busy:
                        fake.conflicts += 1
                        return self._send(409, {"message": "is at abc but expected def"})
                    fake.busy.add(repo)
                try:
                    time.sleep(fake.hold_s)
                    if fake.read(repo, path) is not None and "sha" not in doc:
                        return self._send(422, {"message": "Invalid request.\n\n\"sha\" wasn't supplied."})
                    fake.write(repo, path, base64.b64decode(doc["content"]))
                    return self._send(201, {"content": {"path": path}})
                finally:
                    with fake.lock:
                        fake.busy.discard(repo)

            def do_POST(self):
                fake.requests.append(("POST", self.path))
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                if self.path.startswith("/app/installations/") and self.path.endswith("/access_tokens"):
                    fake.app_jwts.append((self.headers.get("Authorization") or "")[7:])
                    exp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
                    return self._send(201, {"token": fake.token or "installation-token", "expires_at": exp})
                return self._send(404, {"message": "Not Found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
