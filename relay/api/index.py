"""Vercel entry point. vercel.json rewrites /v1/(.*) here; Vercel serves the WSGI `app`."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from h0relay.app import create_app  # noqa: E402

app = create_app()
