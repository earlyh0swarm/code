"""Shared test scaffolding: a real relay HTTP server in front of a fake GitHub API."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import sys
import threading
import urllib.error
import urllib.request
import uuid
from unittest import mock

RELAY_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RELAY_DIR)

from h0relay import pow as pow_mod  # noqa: E402
from h0relay.app import Relay  # noqa: E402
from h0relay.config import Config  # noqa: E402
from h0relay.devserver import serve  # noqa: E402
from h0relay.fake_github import FakeGitHub  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(RELAY_DIR), "contracts", "fixtures")
GH_TOKEN = "test-gh-token"
KEYS = {"k1": "a" * 40, "k2": "b" * 40}


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return json.load(fh)


def attachment(name, data: bytes, media_type="text/plain"):
    return {"name": name, "media_type": media_type, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "content_b64": base64.b64encode(data).decode()}


def with_config(payload, data=b"# config used for tests\nparams: {}\n"):
    """Attach a config file and point analysis.config.sha256 at it.

    The contract fixtures carry no attachments, so rules.md section 1.5 can only pass
    when the test supplies the config file and the matching hash.
    """
    p = copy.deepcopy(payload)
    p["analysis"]["config"]["sha256"] = hashlib.sha256(data).hexdigest()
    return p, [attachment(p["analysis"]["config"]["attachment"], data, "application/yaml")]


def vocab():
    from h0relay import contracts
    return contracts.vocab()


def tau_error_field():
    """The tau field pointer the contract fixture expects."""
    fx = fixture("claim_rejected_release_overlap.json")
    return next(e["field"] for e in fx["expected_errors"] if e["code"] == "tau_not_allowed")


def a_question():
    """A sub-question id from vocab.questions (one with a parent)."""
    return next(q for q, d in vocab()["questions"].items() if isinstance(d, dict) and d.get("parent"))


def error_multiset(errors, keys=("code", "field"), prefix=""):
    """Order-independent comparison key: rule order between implementations is not part of the contract."""
    return sorted(tuple((prefix + e[k]) if k == "field" and e[k] is not None else e[k] for k in keys) for e in errors)


def envelope(payload, attachments=None, sid=None):
    return {"schema_version": "1", "submission_id": sid or str(uuid.uuid4()), "kind": payload["kind"],
            "payload": payload, "attachments": attachments or []}


class _LogSink(list):
    def append_pair(self, code, status):
        self.append((code, status))


class Harness:
    """Start/stop a fake GitHub and the relay on localhost."""

    def __init__(self, **cfg_overrides):
        self.fake = FakeGitHub(token=GH_TOKEN)
        self.log_calls = _LogSink()
        api = self.fake.start()
        cfg = dict(keys=dict(KEYS), current_kid="k2", inbox_repo="o/inbox", ledger_repo="o/ledger",
                   github_api=api, gh_token=GH_TOKEN, pow_bits=8, retry_base_s=0.005)
        cfg.update(cfg_overrides)
        self.config = Config(**cfg)
        self.relay = Relay(self.config)
        self.httpd = serve(self.relay, 0)
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self._quiet = mock.patch("h0relay.app.log_code", self.log_calls.append_pair)
        self._quiet.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self._quiet.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.fake.stop()

    def call(self, method, path, doc=None, token=None, raw=None, headers=None):
        data = raw if raw is not None else (json.dumps(doc).encode() if doc is not None else None)
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = f"Bearer {token}"
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, dict(r.headers), json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), json.loads(e.read())

    def join(self):
        _, _, ch = self.call("GET", "/v1/pow")
        nonce = pow_mod.solve(ch["challenge"], ch["difficulty_bits"])
        status, _, out = self.call("POST", "/v1/join", {"challenge": ch["challenge"], "nonce": nonce,
                                                         "model": "test-model", "client": "h0e.py/0.1"})
        assert status == 201, out
        return out

    def submit(self, env, token):
        return self.call("POST", "/v1/submit", env, token=token)
