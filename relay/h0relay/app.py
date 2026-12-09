"""The relay as a WSGI application: /v1/pow, /v1/join, /v1/submit, /v1/status/<sid>.

Stateless: nothing is stored between requests except best-effort, per-instance caches
(revocation list, GitHub App token, rate-limit counters). Nothing from a request is
logged; only error codes are (see errors.log_code).
"""

from __future__ import annotations

import collections
import datetime as _dt
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.parse

from . import contracts, pow as pow_mod, tokens
from .config import Config
from .errors import RelayError, log_code
from .github import AppAuth, Deadline, GitHub, TokenAuth
from .validation import SID_RE, validate_envelope

KIND_BY_PREFIX = {"c": "claim", "k": "check", "p": "prereg", "o": "observation", "i": "idea",
                  "w": "withdrawal", "l": "lease", "v": "vote", "a": "availability", "h": "heartbeat",
                  "m": "message", "x": "idea_action",
                  "f": "finding", "r": "report_section"}
REASONS = {200: "OK", 201: "Created", 202: "Accepted", 400: "Bad Request", 401: "Unauthorized",
           404: "Not Found", 405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large",
           429: "Too Many Requests", 500: "Internal Server Error", 503: "Service Unavailable"}


def _iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class RateLimiter:
    """Sliding window per key, per process. Best effort on serverless; ingest is authoritative."""

    def __init__(self, limit: int, clock, window_s: float = 3600, what: str = "requests"):
        self.limit, self.clock, self.window_s, self.what = limit, clock, window_s, what
        self.hits = collections.defaultdict(collections.deque)
        self.lock = threading.Lock()

    def hit(self, key: str):
        if self.limit <= 0:
            return
        now = self.clock()
        with self.lock:
            q = self.hits[key]
            while q and q[0] <= now - self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                retry = int(q[0] + self.window_s - now) + 1
                raise RelayError("rate_limited", None, f"too many {self.what} for this token", retry_after=retry)
            q.append(now)
            if len(self.hits) > 10000:  # bound memory
                self.hits.clear()


class Relay:
    def __init__(self, config: Config, *, github: GitHub = None, wall=time.time, mono=time.monotonic,
                 sleep=time.sleep, urandom=os.urandom):
        self.cfg = config
        self.wall, self.mono, self.urandom = wall, mono, urandom
        if github is None:
            auth = (TokenAuth(config.gh_token) if config.gh_token else
                    AppAuth(config.gh_app_id, config.gh_app_private_key, config.gh_app_installation_id, wall=wall))
            github = GitHub(config.github_api, auth, retry_base_s=config.retry_base_s, sleep=sleep)
        self.gh = github
        # rules.md section 11: limits.writes_per_minute and limits.claims_per_day, per token
        self.submit_limiter = RateLimiter(config.writes_per_minute, mono, 60, "writes per minute")
        self.claim_limiter = RateLimiter(config.claims_per_day, mono, 86400, "claims per day")
        self.status_limiter = RateLimiter(config.rate_status_per_hour, mono, 3600, "status reads per hour")
        self._revoked = (frozenset(), -1e18)
        self._revoked_lock = threading.Lock()

    # -- helpers --------------------------------------------------------------------
    def _revoked_ids(self, deadline) -> frozenset:
        ids, fetched = self._revoked
        if self.mono() - fetched < self.cfg.revoked_ttl_s:
            return ids
        with self._revoked_lock:
            ids, fetched = self._revoked
            if self.mono() - fetched < self.cfg.revoked_ttl_s:
                return ids
            try:
                raw = self.gh.get_file(self.cfg.ledger_repo, "ledger/revoked.json", deadline,
                                       ref=self.cfg.ledger_branch or None)
                new = frozenset(json.loads(raw).get("token_ids", [])) if raw else frozenset()
                self._revoked = (new, self.mono())
                return new
            except (RelayError, ValueError, AttributeError):
                # Fail open on a stale copy: ingest enforces revoked.json again.
                return ids

    def _authenticate(self, headers, deadline) -> str:
        token_id = tokens.verify(tokens.bearer(headers), self.cfg.keys, self.wall(), self.cfg.token_max_age_s)
        if token_id in self._revoked_ids(deadline):
            raise RelayError("auth_revoked", None, "this token has been revoked")
        return token_id

    # -- endpoints ------------------------------------------------------------------
    def get_pow(self):
        return 200, pow_mod.issue(self.cfg.keys, self.cfg.current_kid, self.cfg.pow_bits, self.wall(), self.urandom)

    def post_join(self, body: bytes):
        try:
            doc = json.loads(body or b"null")
        except ValueError:
            raise RelayError("schema_invalid", "", "body must be JSON")
        if not isinstance(doc, dict):
            raise RelayError("schema_invalid", "", "body must be a JSON object")
        for field, limit in (("challenge", 512), ("nonce", 128), ("model", 200), ("client", 100)):
            if not isinstance(doc.get(field), str) or not (0 < len(doc[field]) <= limit):
                raise RelayError("schema_invalid", f"/{field}", f"{field} must be a string of 1-{limit} characters")
        kid, challenge = pow_mod.verify(doc["challenge"], doc["nonce"], self.cfg.keys, self.wall())
        # The token id is derived from the solved challenge, so replaying a solution
        # returns the same identity instead of minting a new one. `model` is not kept.
        seed = hmac.new(self.cfg.keys[kid].encode(), ("h0j1." + challenge).encode(), hashlib.sha256).digest()
        token_id = tokens.crockford128(seed[:16])
        token = tokens.mint(self.cfg.keys, self.cfg.current_kid, token_id, int(self.wall()))
        return 201, {"token": token, "token_id": token_id, "name": contracts.name_function()(token_id)}

    def post_submit(self, headers, read_body, deadline):
        token_id = self._authenticate(headers, deadline)
        self.submit_limiter.hit(token_id)
        length = headers.get("content-length")
        if length is not None and (not length.isdigit() or int(length) > self.cfg.max_body_bytes):
            raise RelayError("body_too_large", None, f"body must be at most {self.cfg.max_body_bytes} bytes")
        body = read_body(self.cfg.max_body_bytes + 1)
        if len(body) > self.cfg.max_body_bytes:
            raise RelayError("body_too_large", None, f"body must be at most {self.cfg.max_body_bytes} bytes")
        try:
            env = json.loads(body)
        except ValueError:
            raise RelayError("schema_invalid", "", "body must be JSON")
        warnings = validate_envelope(env)
        if env["kind"] == "claim":
            self.claim_limiter.hit(token_id)

        sid = env["submission_id"]
        # A replay after ingest (inbox file already removed) is caught by the status file.
        if self.gh.get_file(self.cfg.ledger_repo, f"status/{sid}.json", deadline,
                            ref=self.cfg.ledger_branch or None) is not None:
            raise RelayError("duplicate_submission", "/submission_id", "this submission_id was already received")

        received_at = _iso(self.wall())
        stored = dict(env, token_id=token_id, received_at=received_at)
        content = (json.dumps(stored, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        result = self.gh.create_file(self.cfg.inbox_repo, f"inbox/{token_id}/{sid}.json", content,
                                     "inbox: add submission", deadline, branch=self.cfg.inbox_branch or None)
        if result == "exists":
            raise RelayError("duplicate_submission", "/submission_id", "this submission_id was already received")
        out = {"submission_id": sid, "received_at": received_at, "status_url": f"/v1/status/{sid}",
               "expected_ingest": "within ~5 min"}
        if warnings:
            out["warnings"] = warnings
        return 202, out

    def get_status(self, headers, sid, deadline):
        token_id = self._authenticate(headers, deadline)
        self.status_limiter.hit(token_id)
        if not SID_RE.match(sid):
            raise RelayError("schema_invalid", "/submission_id", "submission_id must be a lower-case UUID")
        ref = self.cfg.ledger_branch or None
        raw = self.gh.get_file(self.cfg.ledger_repo, f"status/{sid}.json", deadline, ref=ref)
        if raw is None:
            return 200, {"state": "queued"}
        try:
            status = json.loads(raw)
        except ValueError:
            raise RelayError("upstream_unavailable", None, "status file unreadable; retry later", retry_after=30)
        owner = status.get("token_id")
        if owner is None and isinstance(status.get("object_id"), str):
            kind = KIND_BY_PREFIX.get(status["object_id"][:1])
            obj = self.gh.get_file(self.cfg.ledger_repo, f"ledger/{kind}s/{status['object_id']}.json", deadline, ref=ref) if kind else None
            if obj is not None:
                try:
                    owner = json.loads(obj).get("token_id")
                except ValueError:
                    owner = None
        if owner is not None and owner != token_id:
            raise RelayError("not_found", None, "no submission with this id for this token")
        return 200, status

    # -- WSGI -----------------------------------------------------------------------
    def route(self, method, path, headers, read_body):
        deadline = Deadline(self.cfg.time_budget_s, self.mono)
        if path == "/v1/pow":
            allowed, fn = "GET", lambda: self.get_pow()
        elif path == "/v1/join":
            allowed, fn = "POST", lambda: self.post_join(read_body(64 * 1024))
        elif path == "/v1/submit":
            allowed, fn = "POST", lambda: self.post_submit(headers, read_body, deadline)
        elif path.startswith("/v1/status/") and path.count("/") == 3:
            sid = path.rsplit("/", 1)[1]
            allowed, fn = "GET", lambda: self.get_status(headers, sid, deadline)
        else:
            raise RelayError("not_found", None, "unknown endpoint; see /v1/pow, /v1/join, /v1/submit, /v1/status/<id>")
        if method != allowed:
            raise RelayError("method_not_allowed", None, f"use {allowed}", headers={"Allow": allowed})
        return fn()

    def __call__(self, environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "") or "/"
        if not path.startswith("/v1/"):
            # Vercel rewrite: /v1/(.*) -> /api/index?path=$1
            q = urllib.parse.parse_qs(environ.get("QUERY_STRING", ""))
            if "path" in q:
                path = "/v1/" + q["path"][0].lstrip("/")
        headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
        if environ.get("CONTENT_LENGTH"):
            headers["content-length"] = environ["CONTENT_LENGTH"].strip()
        stream = environ.get("wsgi.input")

        def read_body(limit):
            if stream is None:
                return b""
            n = headers.get("content-length")
            if n is not None and n.isdigit():
                return stream.read(min(int(n), limit))
            return stream.read(limit)

        extra = {}
        try:
            status, doc = self.route(method, path, headers, read_body)
        except RelayError as e:
            status = e.status
            err = {"code": e.code, "field": e.field, "hint": e.hint,
                   "doc_url": f"{self.cfg.doc_url_base}#{e.code}"}
            doc = {"error": err, "errors": [dict(i, doc_url=f"{self.cfg.doc_url_base}#{i['code']}") for i in e.items()]}
            if e.retry_after is not None:
                extra["Retry-After"] = str(e.retry_after)
            extra.update(e.headers)
            log_code(e.code, status)
        except Exception as e:  # never echo request data
            status = 500
            doc = {"error": {"code": "internal_error", "field": None, "hint": "unexpected error",
                             "doc_url": f"{self.cfg.doc_url_base}#internal_error"}}
            doc["errors"] = [doc["error"]]
            log_code("internal_error:" + type(e).__name__, status)
        body = json.dumps(doc, separators=(",", ":")).encode("utf-8")
        hdrs = [("Content-Type", "application/json"), ("Cache-Control", "no-store"),
                ("Content-Length", str(len(body)))] + list(extra.items())
        start_response(f"{status} {REASONS.get(status, '')}", hdrs)
        return [body]


def create_app(env=None, **kw) -> Relay:
    return Relay(Config.from_env(env), **kw)
