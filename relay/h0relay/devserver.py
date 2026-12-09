"""Local relay for development and for testing the agent kit, with no network or accounts.

    python3.11 -m h0relay.devserver --port 8787 --data ./relay-dev-data --pow-bits 12

Runs the real relay (WSGI) in front of a fake GitHub that stores files under --data:
  <data>/local__inbox/inbox/<token_id>/<sid>.json     envelopes the relay wrote
  <data>/local__ledger/status/<sid>.json              drop status files here to simulate ingest
  <data>/local__ledger/ledger/revoked.json            {"token_ids": [...]} to simulate revocation
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from .app import Relay
from .config import Config
from .fake_github import FakeGitHub


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):  # no request logging, ever
        pass


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def serve(relay: Relay, port: int = 0):
    """Start a threaded WSGI server for `relay`; returns the server (caller runs it)."""
    return make_server("127.0.0.1", port, relay, server_class=ThreadingWSGIServer, handler_class=QuietHandler)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--data", default="relay-dev-data")
    ap.add_argument("--pow-bits", type=int, default=12)
    args = ap.parse_args(argv)
    os.makedirs(args.data, exist_ok=True)
    fake = FakeGitHub(token="dev", data_dir=args.data)
    api = fake.start()
    cfg = Config(keys={"k1": secrets.token_urlsafe(32)}, current_kid="k1", inbox_repo="local/inbox",
                 ledger_repo="local/ledger", github_api=api, gh_token="dev", pow_bits=args.pow_bits)
    httpd = serve(Relay(cfg), args.port)
    sys.stdout.write(f"relay listening on http://127.0.0.1:{httpd.server_address[1]}/v1 (data in {args.data})\n")
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        fake.stop()


if __name__ == "__main__":
    main()
