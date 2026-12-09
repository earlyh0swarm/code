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
        got = validate.static(payload["kind"], payload, [])
        # contracts v1.1 (rules.md §8.1) did not update this v1 fixture: its H0 claim uses
        # published likelihoods/BAO distances, so each of its inputs is also `not_raw_rooted`.
        # Exact match on everything else; proposed fix in CHANGES-PROPOSED.md (WS1 item 2).
        assert [e for e in got if e["code"] != "not_raw_rooted"] == doc["expected_errors"]
        extra = [e for e in got if e["code"] == "not_raw_rooted"]
        assert [e["field"] for e in extra] == [f"/analysis/inputs/{i}/role" for i in range(len(payload["analysis"]["inputs"]))]
        cal = dict(payload, quantity="calibration:fixture")  # as a calibration run: exactly the expected errors
        assert validate.static("claim", cal, []) == doc["expected_errors"]
    elif "schema_version" in doc:
        assert validate.envelope(doc) == []
    else:
        assert validate.static(doc["kind"], doc, []) == []
        assert validate.warnings(doc["kind"], doc, []) == []
