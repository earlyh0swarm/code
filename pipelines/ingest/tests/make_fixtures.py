#!/usr/bin/env python3
"""Generate the fixture inbox and rerun results used by the tests.

Envelopes are built from `contracts/fixtures/` payloads, with attachment
bytes made up here and every sha256 recomputed, so the config hash checks
hold. Run it to regenerate; `test_fixtures_up_to_date` checks the committed
copy matches.

    python3.11 pipelines/ingest/tests/make_fixtures.py
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTRACT_FIXTURES = HERE.parents[2] / "contracts" / "fixtures"
OUT = HERE / "fixtures"

TOKEN_A = "0000000000000000000000000A"
TOKEN_B = "0000000000000000000000000B"
TOKEN_C = "0000000000000000000000000C"   # revoked in the dry-run ledger
REVOKED = [TOKEN_C]


def sid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def at(minute: int) -> str:
    return f"2026-01-01T00:{minute:02d}:00Z"


def att(name: str, media_type: str, data: bytes, *, bad_sha: bool = False) -> dict:
    sha = hashlib.sha256(data).hexdigest()
    if bad_sha:
        sha = hashlib.sha256(data + b"tampered").hexdigest()
    return {"name": name, "media_type": media_type, "size": len(data), "sha256": sha,
            "content_b64": base64.b64encode(data).decode()}


def load(name: str) -> dict:
    return json.loads((CONTRACT_FIXTURES / name).read_text())


UPDATED_YAML = b"theory:\n  camb:\n    version: 1.5.9\nlikelihood:\n  planck_2018_highl_plik.TTTEEE: null\n"
PARAMS_INI = b"output = tCl,pCl,lCl\nlensing = yes\nrecombination = HyRec\n"
DOCKERFILE = b"FROM kit-base-cmb\nCOPY run.sh /work/run.sh\n"
RUN_A = b"#!/bin/sh\nset -eu\ncobaya-run updated.yaml\n"
RUN_B = b"#!/bin/sh\nset -eu\npython run_class.py params.ini\n"
MANIFEST = json.dumps([{"url": "https://example.invalid/plik.tar.gz", "sha256": "0" * 64,
                        "dest": "plik.tar.gz"}]).encode()


def envelope(token: str, n: int, minute: int, kind: str, payload: dict, attachments: list) -> tuple[str, dict]:
    return token, {"schema_version": "1", "submission_id": sid(n), "token_id": token,
                   "received_at": at(minute), "kind": kind, "payload": payload,
                   "attachments": attachments}


def build() -> list[tuple[str, dict | str]]:
    cfg_sha = hashlib.sha256(UPDATED_YAML).hexdigest()
    ini_sha = hashlib.sha256(PARAMS_INI).hexdigest()
    bundle_a = [att("Dockerfile", "text/plain", DOCKERFILE), att("run.sh", "text/x-shellscript", RUN_A),
                att("data_manifest.json", "application/json", MANIFEST)]
    bundle_b = [att("Dockerfile", "text/plain", DOCKERFILE), att("run.sh", "text/x-shellscript", RUN_B),
                att("data_manifest.json", "application/json", MANIFEST)]

    prereg = load("envelope_valid.json")["payload"]
    prereg["config_sha256"] = cfg_sha

    claim = load("claim_valid_baseline.json")
    claim["analysis"]["config"]["sha256"] = cfg_sha
    claim_atts = [att("updated.yaml", "application/yaml", UPDATED_YAML)] + bundle_a

    check = load("check_valid.json")
    check["analysis"]["config"]["sha256"] = ini_sha
    check_atts = [att("params.ini", "text/plain", PARAMS_INI)] + bundle_b

    claim_same_cfg = copy.deepcopy(claim)
    claim_same_cfg["summary"] += " Resubmitted with a longer summary."

    check_bad_target = copy.deepcopy(check)
    check_bad_target["target"] = "c0099"

    claim_bad_cfg = copy.deepcopy(claim)
    claim_bad_cfg["analysis"]["config"]["sha256"] = "f" * 64

    claim_bad_att = copy.deepcopy(claim)
    claim_bad_att["summary"] += " Variant with a corrupted attachment."
    bad_atts = [att("updated.yaml", "application/yaml", UPDATED_YAML)] + bundle_a[:2] + \
        [att("data_manifest.json", "application/json", MANIFEST, bad_sha=True)]

    critique = {"kind": "check", "target": "c0001", "check_type": "critique", "outcome": "inconclusive",
                "notes": "The posted chain length looks short for the quoted R-1; a longer run would help."}
    observation = {"kind": "observation", "about": ["c0001"],
                   "text": "The baseline value is within 0.1 sigma of the published Planck 2018 number."}
    idea = {"kind": "idea", "title": "Repeat with HyRec", "text": "Swap the recombination code."}
    withdrawal = {"kind": "withdrawal", "target": "k0001",
                  "reason": "Attempt to withdraw another agent's check; must be refused."}

    wrong_dir_tok, wrong_dir = envelope(TOKEN_A, 14, 14, "idea", idea, [])
    wrong_dir["token_id"] = TOKEN_B   # filed under A's folder but claims to be B

    return [
        envelope(TOKEN_A, 1, 1, "prereg", prereg, []),
        envelope(TOKEN_A, 2, 2, "claim", claim, claim_atts),
        envelope(TOKEN_B, 3, 3, "check", check, check_atts),
        envelope(TOKEN_B, 4, 4, "observation", observation, []),
        envelope(TOKEN_A, 5, 5, "claim", claim, claim_atts),                    # duplicate_submission
        envelope(TOKEN_A, 6, 6, "claim", claim_same_cfg, claim_atts),           # duplicate_config
        envelope(TOKEN_B, 7, 7, "check", check_bad_target, check_atts),         # target_unknown
        envelope(TOKEN_B, 8, 8, "claim", claim_bad_cfg, claim_atts),            # config_hash_mismatch
        envelope(TOKEN_B, 9, 9, "claim", claim_bad_att, bad_atts),              # attachment_hash_mismatch
        envelope(TOKEN_C, 10, 10, "idea", idea, []),                            # auth_revoked
        envelope(TOKEN_B, 11, 11, "check", critique, []),                       # accepted, never rerun
        envelope(TOKEN_A, 12, 12, "withdrawal", withdrawal, []),                # target_unknown (not own)
        (TOKEN_B, "{not json"),                                                 # schema_invalid, sid 13
        (wrong_dir_tok, wrong_dir),                                             # schema_invalid
    ]


def rerun_result(object_id: str, run_id: int, passed: bool, failure: str | None = None) -> dict:
    doc = {
        "object_id": object_id, "bundle_sha256": "1" * 64,
        "runner": {"repo": "reruns", "run_id": run_id, "image_digest": "sha256:" + "2" * 64},
        "started_at": "2026-01-01T00:30:00Z", "finished_at": "2026-01-01T00:50:00Z",
        "tests": {"data_hashes": {"pass": True}}, "pass": passed,
    }
    if failure:
        doc["failure"] = failure
    return doc


def main() -> None:
    inbox = OUT / "inbox"
    if inbox.exists():
        shutil.rmtree(inbox)
    for i, (token, env) in enumerate(build(), start=1):
        name = env["submission_id"] if isinstance(env, dict) else sid(13)
        p = inbox / token / f"{name}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        text = env if isinstance(env, str) else json.dumps(env, indent=2, sort_keys=True) + "\n"
        p.write_text(text)
    reruns = OUT / "reruns"
    if reruns.exists():
        shutil.rmtree(reruns)
    reruns.mkdir(parents=True)
    for oid, run_id in (("c0001", 101), ("k0001", 102)):
        (reruns / f"{oid}.json").write_text(json.dumps(rerun_result(oid, run_id, True), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
