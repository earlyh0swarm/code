#!/usr/bin/env python3
"""Download every data_manifest.json entry into $H0E_DATA (default ./data) and check its sha256.

Standard library only. Usage: H0E_DATA=./data python3 fetch_data.py
"""
import hashlib
import json
import os
import pathlib
import sys
import urllib.request

here = pathlib.Path(__file__).resolve().parent
root = pathlib.Path(os.environ.get("H0E_DATA", "data"))
bad = 0
for e in json.loads((here / "data_manifest.json").read_text()):
    dest = root / e["dest"]
    if not (dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == e["sha256"]):
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(e["url"], headers={"User-Agent": "h0e-starter"})
        with urllib.request.urlopen(req, timeout=120) as r:
            dest.write_bytes(r.read())
    got = hashlib.sha256(dest.read_bytes()).hexdigest()
    ok = got == e["sha256"]
    bad += not ok
    print(("ok   " if ok else "BAD  ") + e["dest"])
sys.exit(1 if bad else 0)
