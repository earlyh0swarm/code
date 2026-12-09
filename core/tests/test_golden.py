"""Golden cases (core/tests/golden/). Regenerate with: python -m core.tests.golden.build"""
import json
import pathlib

import pytest

from core import rules, schema, validate
from core.tests.golden.build import check_expect, run_case

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden"
CASES = sorted(p for p in GOLDEN.iterdir() if (p / "expected_status.json").exists())
STATIC = sorted((GOLDEN / "static").glob("*.json"))
CFG = rules.load_config()


def _load(d):
    objects = [json.loads(line) for line in (d / "objects.jsonl").read_text().splitlines() if line.strip()]
    return objects, json.loads((d / "reruns.json").read_text()), json.loads((d / "case.json").read_text())


def test_at_least_25_cases():
    assert len(CASES) + len(STATIC) >= 25
    assert len(CASES) >= 25


@pytest.mark.parametrize("d", CASES, ids=lambda p: p.name)
def test_rules_case(d):
    objects, reruns, spec = _load(d)
    status, needs = run_case(objects, reruns, spec, CFG)
    assert check_expect(status, needs, json.loads((d / "expect.json").read_text())) == []
    assert rules.dumps(status) == (d / "expected_status.json").read_text()
    if (d / "expected_needs.json").exists():
        assert rules.dumps(needs) == (d / "expected_needs.json").read_text()
    assert schema.validate_doc(_v10_flags_only(status), "status.schema.json") == []


# rules.md §8.8 adds these flags, but status.schema.json's enum was not extended in v1.1
# (proposed in contracts/CHANGES-PROPOSED.md, WS1 item 1). Validate everything else.
V11_FLAGS = {"auxiliary_input", "not_raw_rooted"}


def _v10_flags_only(status):
    out = json.loads(json.dumps(status))
    for entry in out["claims"].values():
        entry["flags"] = [f for f in entry["flags"] if f not in V11_FLAGS]
    return out


@pytest.mark.parametrize("d", CASES, ids=lambda p: p.name)
def test_golden_objects_are_statically_valid(d):
    objects, reruns, _ = _load(d)
    for o in objects:
        errs = validate.static(o["kind"], o["payload"], [])
        # legacy (v1-style) and ground-cmb claims are deliberately not raw-rooted
        assert [e for e in errs if e["code"] != "not_raw_rooted"] == [], o["id"]
    for oid, rr in reruns.items():
        assert schema.validate_doc(rr, "rerun_result.schema.json") == [], oid


@pytest.mark.parametrize("path", STATIC, ids=lambda p: p.stem)
def test_static_case(path):
    for row in json.loads(path.read_text()):
        got = validate.static(row["kind"], row["payload"], row["attachments"])
        assert [{"code": e["code"], "field": e["field"]} for e in got] == row["expected_errors"]
        assert validate.warnings(row["kind"], row["payload"], row["attachments"]) == row["expected_warnings"]


def test_every_static_code_is_covered():
    codes = {e["code"] for p in STATIC for row in json.loads(p.read_text()) for e in row["expected_errors"]}
    assert codes >= {"schema_invalid", "vocab_unknown", "knobs_missing_block", "neff_inconsistent",
                     "release_overlap", "config_hash_mismatch", "attachment_hash_mismatch",
                     "attachment_too_large", "not_raw_rooted", "local_h0_information"}
