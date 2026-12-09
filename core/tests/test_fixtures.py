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
        # v1.2 §1.6 (lowl_EE_official only in calibration runs) postdates this fixture: its H0 claim
        # uses lowl_EE_official, so core also reports that. Everything the fixture lists matches
        # exactly, hints included (core is the reference); the extra finding is asserted explicitly.
        # Proposed fixture update: CHANGES-PROPOSED, WS1 v1.2 item 1.
        assert [e for e in got if e["field"] != "/analysis/knobs/cmb/tau"] == doc["expected_errors"]
        assert [(e["code"], e["field"]) for e in got if e["field"] == "/analysis/knobs/cmb/tau"] == \
            [("not_raw_rooted", "/analysis/knobs/cmb/tau")]
    elif "schema_version" in doc:
        assert validate.envelope(doc) == []
    else:
        assert validate.static(doc["kind"], doc, []) == []
        assert validate.warnings(doc["kind"], doc, []) == []
