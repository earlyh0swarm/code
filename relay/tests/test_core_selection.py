"""The relay uses real core when it imports cleanly, and falls back otherwise."""

import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

import helpers  # noqa: F401  (sets sys.path)

from h0relay import contracts


class CoreSelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, "core"))
        open(os.path.join(self.tmp, "core", "__init__.py"), "w").close()
        self._clear()

    def tearDown(self):
        shutil.rmtree(self.tmp)
        self._clear()

    def _clear(self):
        contracts.static_validator.cache_clear()
        contracts._forget_core()

    def _write_validate(self, body):
        with open(os.path.join(self.tmp, "core", "validate.py"), "w") as fh:
            fh.write(textwrap.dedent(body))

    def _select(self, env=None):
        with mock.patch.object(contracts, "REPO_DIR", self.tmp), \
             mock.patch.object(contracts, "VENDOR_DIR", os.path.join(self.tmp, "_none")), \
             mock.patch.object(sys, "path", [p for p in sys.path if not os.path.isfile(os.path.join(p, "core", "validate.py"))]), \
             mock.patch.dict(os.environ, env or {}, clear=False):
            return contracts.static_validator()

    def test_uses_core_and_merges_warnings(self):
        self._write_validate('''
            def static(kind, payload, attachments):
                return [{"code": "vocab_unknown", "field": "/x", "hint": "h"}]
            def warning_items(kind, payload, attachments):
                return [{"code": "personal_host", "field": "/y", "hint": "w"}]
        ''')
        fn, source = self._select()
        self.assertEqual(source, "core")
        self.assertEqual([e["code"] for e in fn("claim", {}, [])], ["vocab_unknown", "personal_host"])

    def test_broken_core_falls_back_to_stub(self):
        # e.g. a v1.1 core reading VOCAB["anchors"], which v1.2 removed: KeyError at import
        self._write_validate('''
            VOCAB = {}
            ANCHORS = VOCAB["anchors"]
            def static(kind, payload, attachments):
                return []
        ''')
        fn, source = self._select({"REQUIRE_CORE": ""})
        self.assertEqual(source, "stub")
        self.assertNotIn("core.validate", sys.modules)

    def test_broken_core_with_require_core_raises(self):
        self._write_validate('raise KeyError("anchors")\n')
        with self.assertRaises(KeyError):
            self._select({"REQUIRE_CORE": "1"})


if __name__ == "__main__":
    unittest.main()
