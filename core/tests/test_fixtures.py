"""Every fixture in contracts/fixtures/ produces exactly its expected errors (or none)."""
import json
import pathlib

import pytest

from core import validate

FIX = pathlib.Path(__file__).resolve().parents[2] / "contracts" / "fixtures"
FILES = sorted(FIX.glob("*.json"))


def test_fixtures_found():
    assert len(FILES) >= 5


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_fixture(path):
    doc = json.loads(path.read_text())
    if "expected_errors" in doc:
        payload = doc["payload"]
        # core is the reference implementation: codes, fields, hints and order match exactly
        assert validate.static(payload["kind"], payload, []) == doc["expected_errors"]
    elif "schema_version" in doc:
        assert validate.envelope(doc) == []
    else:
        assert validate.static(doc["kind"], doc, []) == []
        assert validate.warnings(doc["kind"], doc, []) == []
