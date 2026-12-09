"""Offline test for ops/mirror.py against a local bare repository."""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Load ops/mirror.py under a unique name: pipelines/ingest has its own top-level `mirror`
# module, and whichever is imported first would otherwise shadow the other in a full run.
import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location("ops_mirror", HERE.parent / "mirror.py")
mirror = importlib.util.module_from_spec(_spec)
sys.modules["ops_mirror"] = mirror
_spec.loader.exec_module(mirror)

ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
       "GIT_AUTHOR_NAME": "bot", "GIT_AUTHOR_EMAIL": "1+bot@users.noreply.github.com",
       "GIT_COMMITTER_NAME": "bot", "GIT_COMMITTER_EMAIL": "1+bot@users.noreply.github.com"}


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True)


class MirrorTest(unittest.TestCase):
    def test_clone_update_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = d / "org" / "ledger"
            src.mkdir(parents=True)
            git(src, "init", "-q", "-b", "main")
            (src / "a.json").write_text("{}")
            git(src, "add", ".")
            git(src, "commit", "-q", "-m", "one")
            dest = d / "mirror"
            url = src.as_uri()
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                self.assertEqual(0, mirror.main(["--dest", str(dest), "--today", "2026-12-08", url]))  # Tuesday
            self.assertIn("cloned", out.getvalue())
            (src / "b.json").write_text("{}")
            git(src, "add", ".")
            git(src, "commit", "-q", "-m", "two")
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                self.assertEqual(0, mirror.main(["--dest", str(dest), "--today", "2026-12-13", url]))  # Sunday
            self.assertIn("updated + bundle", out.getvalue())
            m = dest / mirror.repo_dirname(url)
            log = subprocess.run(["git", "log", "--oneline", "main"], cwd=m, capture_output=True, text=True).stdout
            self.assertEqual(2, len(log.splitlines()))
            self.assertEqual(1, len(list((dest / "bundles").glob("*.bundle"))))

    def test_failure_reported(self):
        with tempfile.TemporaryDirectory() as d:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = mirror.main(["--dest", d, (Path(d) / "missing" / "repo").as_uri()])
            self.assertEqual(1, code)

    def test_dirname(self):
        self.assertEqual("org__ledger.git", mirror.repo_dirname("https://github.com/org/ledger.git"))


if __name__ == "__main__":
    unittest.main()
