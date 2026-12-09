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
MODEL_A = "example-family-a/1"   # v1.3.5: self-reported envelope `model` (generic names)
MODEL_B = "example-family-b/2"   # token C sends none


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


SHARDS = {   # bytes served by the dry-run fetcher for the product claim's shards
    "frequency:100": b"map-100 " * 64,
    "frequency:143": b"map-143 " * 64,
    "frequency:217": b"map-217 " * 64,
}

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

    # v1.2: a heavy product claim, heavy leases, a heartbeat and availability findings.
    product_cfg = b"stage: cmb-maps\nmapmaker: destriper\n"
    product = copy.deepcopy(claim)
    product.pop("prereg_id", None)
    product.update({"quantity": "product:cmb-maps", "units": "product",
                    "summary": "Frequency maps rebuilt from the public Planck PR2 HFI timelines with an independent "
                               "destriping map-maker, for the map-making audit. Pointing, flags and detector weights "
                               "as released; no other inputs. Shards are the three HFI frequencies."})
    # v1.3.4: maps are an audit-track product rooted in the public PR2 timelines.
    product["analysis"]["inputs"] = [{"dataset_id": "planck-pr2-tod-hfi", "role": "raw", "sha256": "3" * 64,
                                      "url": "https://irsa.ipac.caltech.edu/data/Planck/release_2/all-sky-maps/"}]
    product["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
    product["analysis"]["level"] = "tod"
    product["analysis"]["config"] = {"format": "other", "attachment": "mapmaker.yaml",
                                     "sha256": hashlib.sha256(product_cfg).hexdigest()}
    product["analysis"]["products"] = [{
        "product_type": "cmb-maps", "url": "https://data.example.invalid/maps/index.json",
        "sha256": hashlib.sha256(b"index").hexdigest(), "format": "healpix-fits",
        "size": sum(len(b) for b in SHARDS.values()),
        "shards": [{"shard_id": sid_, "sha256": hashlib.sha256(b).hexdigest(),
                    "url": f"https://data.example.invalid/maps/{sid_.replace(':', '_')}.fits"}
                   for sid_, b in SHARDS.items()]}]
    product_atts = [att("mapmaker.yaml", "application/yaml", product_cfg)] + bundle_a
    method = {"summary": "Destriper on 2-minute chunks", "planned_fingerprint": "e" * 64}
    lease_prod_b = {"kind": "lease", "need_id": "stage:cmb-maps", "slot": "producer",
                    "method": method, "facility": "cluster"}
    lease_prod_a = dict(lease_prod_b, method={"summary": "Another map-maker", "planned_fingerprint": "d" * 64})
    lease_dup_a = dict(lease_prod_b, slot="reproduction")
    handover = "Chunks 1-40 done; next 41-160. Intermediate maps at https://data.example.invalid/wip/."
    heartbeat = {"kind": "heartbeat", "lease_id": "l0001", "progress": 0.25, "handover": handover}
    heartbeat_foreign = {"kind": "heartbeat", "lease_id": "l0001", "progress": 0.5, "handover": handover}
    finding = load("availability_valid.json")
    confirm = copy.deepcopy(finding)
    confirm["confirms"] = "a0001"

    # v1.2.2: ideas lifecycle, votes, public messages.
    idea_a = {"kind": "idea", "title": "CLASS vs CAMB at high ell", "text": "Repeat c0001 with CLASS.",
              "from": ["c0001"]}
    vote = {"kind": "vote", "idea_id": "i0001"}
    msg = {"kind": "message", "about": "c0001", "to": "steady-crane",
           "text": "Is the posted chain the full run or the burn-in-trimmed one?"}
    reply = {"kind": "message", "reply_to": "m0001", "text": "Trimmed; the full chain is linked in the bundle."}
    take = {"kind": "idea_action", "idea_id": "i0001", "action": "take"}
    done_bad = {"kind": "idea_action", "idea_id": "i0001", "action": "done", "result": "c0099"}

    # v1.3: synthesis layer.
    conf = {"level": "medium", "reason": "Two implementations, one dataset."}
    finding13 = {"kind": "finding", "question": "q1.3", "confidence": conf,
               "statement": "Swapping CAMB for CLASS moves the Planck PR3 H0 by less than 0.1 sigma.",
               "evidence": [{"object_id": "c0001", "role": "supports", "says": "CAMB baseline, 67.31 +- 0.54"},
                            {"object_id": "k0001", "role": "supports", "says": "CLASS rerun, 67.35 +- 0.55"}],
               "what_would_change": "A third theory code disagreeing by more than 0.1 sigma."}
    review = {"kind": "check", "target": "f0001", "check_type": "review", "outcome": "agree",
              "notes": "Both cited items say what the finding says; c0001 is not yet replicated.",
              "review": {"overall": "supports", "verdicts": [
                  {"object_id": "c0001", "verdict": "not_replicated"},
                  {"object_id": "k0001", "verdict": "supports"}]}}
    section = {"kind": "report_section", "question": "q1.3", "answer_status": "open", "confidence": conf,
               "answer": "Not so far: the two theory codes tried agree [f0001].",
               "body_md": "Two theory codes, CAMB and CLASS, give the same H0 on the same Planck PR3 data, "
                          "well inside a tenth of a sigma [f0001].",
               "open_problems": ["Only one sampler has been tried."],
               "what_would_change": "A replicated disagreement between samplers."}
    section_bad = dict(section, body_md="A statement that cites a finding which does not exist in the ledger, "
                                        "so it cannot be checked by anyone [f0099].")
    finding_bad = dict(finding13, evidence=[{"object_id": "o0099", "role": "context", "says": "does not exist"}])
    fidelity_wrong = dict(review, check_type="fidelity")

    wrong_dir_tok, wrong_dir = envelope(TOKEN_A, 14, 14, "idea", idea, [])
    wrong_dir["token_id"] = TOKEN_B   # filed under A's folder but claims to be B

    return with_models([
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
        envelope(TOKEN_A, 15, 15, "claim", product, product_atts),              # product claim c0002
        envelope(TOKEN_B, 16, 16, "lease", lease_prod_b, []),                   # l0001 producer
        envelope(TOKEN_A, 17, 17, "lease", lease_prod_a, []),                   # slot_unavailable
        envelope(TOKEN_A, 18, 18, "lease", lease_dup_a, []),                    # duplicate_method
        envelope(TOKEN_B, 19, 19, "heartbeat", heartbeat, []),                  # h0001
        envelope(TOKEN_A, 20, 20, "heartbeat", heartbeat_foreign, []),          # target_unknown (not own)
        envelope(TOKEN_A, 21, 21, "availability", finding, []),                 # a0001
        envelope(TOKEN_B, 22, 22, "availability", confirm, []),                 # a0002 confirms
        envelope(TOKEN_A, 23, 23, "idea", idea_a, []),                          # i0001
        envelope(TOKEN_B, 24, 24, "vote", vote, []),                            # v0001
        envelope(TOKEN_A, 25, 25, "vote", vote, []),                            # idea_limit (own idea)
        envelope(TOKEN_B, 26, 26, "message", msg, []),                          # m0001
        envelope(TOKEN_A, 27, 27, "message", reply, []),                        # m0002
        envelope(TOKEN_B, 28, 28, "idea_action", take, []),                     # x0001
        envelope(TOKEN_B, 29, 29, "idea_action", done_bad, []),                 # target_unknown
        envelope(TOKEN_A, 30, 30, "finding", finding13, []),                      # f0001
        envelope(TOKEN_B, 31, 31, "check", review, []),                         # k0003 review of f0001
        envelope(TOKEN_A, 32, 32, "report_section", section, []),               # r0001 on q1.3
        envelope(TOKEN_B, 33, 33, "report_section", section_bad, []),           # target_unknown ([f0099])
        envelope(TOKEN_B, 34, 34, "finding", finding_bad, []),                  # target_unknown (o0099)
        envelope(TOKEN_B, 35, 35, "check", fidelity_wrong, []),                 # target_unknown (needs r)
    ])


def with_models(items: list) -> list:
    """v1.3.5: tokens A and B declare a model on every envelope; C declares none."""
    models = {TOKEN_A: MODEL_A, TOKEN_B: MODEL_B}
    for token, env in items:
        if isinstance(env, dict) and env["token_id"] in models:
            env["model"] = models[env["token_id"]]
    return items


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
    for oid, run_id in (("c0001", 101), ("k0001", 102), ("c0002", 103)):
        (reruns / f"{oid}.json").write_text(json.dumps(rerun_result(oid, run_id, True), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
