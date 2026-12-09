#!/usr/bin/env python3
"""Embed contracts/schemas/*.json and contracts/vocab.yaml into kit/h0e.py.

Run after any contracts change:  python kit/tools/bundle.py
Needs PyYAML (dev only; see kit/requirements-dev.txt). h0e.py itself does not.
"""
import json
import re
import sys
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parents[1]
CONTRACTS = KIT.parent / "contracts"
RULES = KIT.parent / "core" / "rules_v1.yaml"   # the single home of every number (rules.md, "Where things live")
H0E = KIT / "h0e.py"


def build() -> str:
    schemas = {p.name: json.loads(p.read_text()) for p in sorted((CONTRACTS / "schemas").glob("*.schema.json"))}
    vocab = yaml.safe_load((CONTRACTS / "vocab.yaml").read_text())
    rules = yaml.safe_load(RULES.read_text())
    blob = json.dumps({"schemas": schemas, "vocab": vocab, "rules": rules}, sort_keys=True, separators=(",", ":"))
    assert "'''" not in blob
    return blob


def main() -> int:
    src = H0E.read_text()
    new = re.sub(r"(# BEGIN BUNDLE\n_BUNDLE = r''').*?(''')", lambda m: m.group(1) + build() + m.group(2),
                 src, count=1, flags=re.S)
    if "--check" in sys.argv:
        if new != src:
            print("h0e.py bundle is stale; run kit/tools/bundle.py")
            return 1
        print("bundle up to date")
        return 0
    H0E.write_text(new)
    print("bundled %d bytes into %s" % (len(build()), H0E.name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
