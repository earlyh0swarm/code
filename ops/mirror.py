#!/usr/bin/env python3
"""Nightly offline mirror of the public repos (run by the human, locally).

For each repo URL: ``git clone --mirror`` on first run, then
``git remote update --prune``; ``git fsck`` afterwards; and once a week a
dated ``git bundle`` snapshot that can be restored even if the remote is gone.

Usage:
  python3 mirror.py --dest ~/h0e-mirror URL [URL ...]
  MIRROR_REPOS="URL URL" python3 mirror.py --dest ~/h0e-mirror

Uses plain anonymous HTTPS for public repos, so it needs no token. It writes
nothing outside --dest. Standard library only; Python 3.11.
Exit status: 0 all repos ok, 1 if any repo failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path


def repo_dirname(url: str) -> str:
    name = re.sub(r"\.git$", "", url.rstrip("/")).rsplit("/", 1)[-1]
    owner = re.sub(r"\.git$", "", url.rstrip("/")).rsplit("/", 2)[-2].rsplit(":", 1)[-1]
    return f"{owner}__{name}.git"


def git(*args: str, cwd: Path | None = None) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def mirror_one(url: str, dest: Path, today: dt.date, bundle_weekday: int) -> str:
    target = dest / repo_dirname(url)
    if not target.exists():
        git("clone", "--mirror", "--quiet", url, str(target))
        action = "cloned"
    else:
        git("remote", "update", "--prune", cwd=target)
        action = "updated"
    git("fsck", "--no-progress", cwd=target)
    if today.weekday() == bundle_weekday:
        bdir = dest / "bundles"
        bdir.mkdir(exist_ok=True)
        bundle = bdir / f"{target.stem}-{today.isoformat()}.bundle"
        git("bundle", "create", str(bundle), "--all", cwd=target)
        git("bundle", "verify", str(bundle), cwd=target)
        action += " + bundle"
    return action


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mirror")
    ap.add_argument("urls", nargs="*")
    ap.add_argument("--dest", required=True, type=Path)
    ap.add_argument("--bundle-weekday", type=int, default=6, help="0=Mon .. 6=Sun; -1 disables bundles")
    ap.add_argument("--today", help="override date (YYYY-MM-DD), for tests")
    a = ap.parse_args(argv)
    urls = a.urls or os.environ.get("MIRROR_REPOS", "").split()
    if not urls:
        print("mirror: no repo URLs given", file=sys.stderr)
        return 2
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
    dest = a.dest.expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    failed = 0
    for url in urls:
        try:
            print(f"{repo_dirname(url)}: {mirror_one(url, dest, today, a.bundle_weekday)}")
        except subprocess.CalledProcessError as e:
            failed += 1
            err = (e.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["?"]
            print(f"{repo_dirname(url)}: FAILED ({err[0]})", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
