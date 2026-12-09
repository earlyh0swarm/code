"""Temporary stand-in for WS1's ``core.validate.static`` and ``core.names``.

Same signature as contracts/api.md section 6: ``static(kind, payload, attachments) -> list``.
Implements contracts/rules.md section 1 and the v1.1 raw-rooting rule (section 8.1). Each error is a dict
``{"code", "field", "hint"}``; non-rejecting findings also carry ``"severity": "warning"``.
Fields are JSON pointers relative to the payload. The relay is switched to the real
``core`` automatically once ``core/validate.py`` exists.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re

from h0relay import contracts
from h0relay.jsonschema_lite import escape

_TYPE_WORDS = {"str", "num", "bool"}
_SN_SAMPLES = {"des-sn5yr", "pantheon-plus", "union3"}
_PR3_HIGHL = {"planck-pr3-maps", "planck-pr3-plik", "planck-pr3-plik-lite"}
_PR4_HIGHL = {"planck-pr4-camspec", "planck-pr4-hillipop", "planck-pr4-npipe-maps"}
_TAU_RE = re.compile(r"\A(lowl_EE_official|gaussian:[-+]?\d*\.?\d+(e[-+]?\d+)?,[-+]?\d*\.?\d+(e[-+]?\d+)?)\Z")
_PERSONAL_HOST_RE = re.compile(
    r"(dropbox\.com|dropboxusercontent\.com|drive\.google\.com|docs\.google\.com|"
    r"raw\.githubusercontent\.com|gist\.githubusercontent\.com|\.edu/~)", re.I)
_ABS_PATH_RE = re.compile(r"/Users/|/home/|/global/")
# rules.md section 8.1 (v1.1): roles allowed in a raw-rooted chain
_SUPPORT_ROLES = {"auxiliary", "instrument_model", "reference", "simulation"}


def _known_datasets(vocab):
    known = set(vocab.get("datasets") or {})
    known.update(vocab.get("datasets_v1_1") or [])
    known.update(_raw_root_datasets(vocab))
    return known


def _raw_root_datasets(vocab):
    out = set()
    for root in (vocab.get("raw_roots") or {}).values():
        if isinstance(root, dict):
            out.update(root.get("datasets") or [])
    return out


def _err(code, field, hint, warning=False):
    e = {"code": code, "field": field, "hint": hint}
    if warning:
        e["severity"] = "warning"
    return e


def _schema_errors(kind, payload):
    doc, frag = contracts.payload_schema(kind)
    return [_err("schema_invalid", ptr, msg) for ptr, msg in contracts.schema_store().validate(payload, doc, frag)]


def _vocab_knob_errors(knobs, base, spec, out):
    for key, allowed in spec.items():
        if key not in knobs:
            continue
        value, ptr = knobs[key], f"{base}/{escape(key)}"
        if ptr.endswith("/sn/calibration"):
            continue  # judged by rules.md 1.7 (local_h0_information) only: one mistake, one error
        if isinstance(allowed, dict) and isinstance(value, dict):
            _vocab_knob_errors(value, ptr, allowed, out)
        elif isinstance(allowed, list) and not (set(allowed) & _TYPE_WORDS):
            values = value if isinstance(value, list) else [value]
            for v in values:
                if v not in allowed:
                    out.append(_err("vocab_unknown", ptr, f"{key} must be one of: {', '.join(allowed)}"))
                    break


def _attachment_bytes(att):
    try:
        return base64.b64decode(att.get("content_b64", ""), validate=True)
    except (binascii.Error, ValueError, TypeError):
        return None


def static(kind, payload, attachments):
    attachments = attachments or []
    errors = _schema_errors(kind, payload)
    if errors:
        return errors
    vocab = contracts.vocab()
    knob_spec = vocab.get("knobs", {})

    if kind in ("claim", "check") and isinstance(payload.get("analysis"), dict):
        analysis, abase = payload["analysis"], "/analysis"
    else:
        analysis, abase = None, None
    if analysis is not None:
        knobs, kbase = analysis["knobs"], "/analysis/knobs"
    elif kind == "prereg":
        knobs, kbase = payload["knobs"], "/knobs"
    else:
        return errors

    inputs = analysis["inputs"] if analysis else []
    ids = [i["dataset_id"] for i in inputs]
    declared_class = payload.get("class")
    model = analysis.get("model") if analysis else None

    # 1. vocabulary
    for n, ds in enumerate(ids):
        if ds not in _known_datasets(vocab):
            errors.append(_err("vocab_unknown", f"{abase}/inputs/{n}/dataset_id", f"unknown dataset_id '{ds}'; see vocab.yaml datasets"))
    for block, spec in knob_spec.items():
        if block in knobs and isinstance(spec, dict) and isinstance(knobs[block], dict):
            _vocab_knob_errors(knobs[block], f"{kbase}/{block}", spec, errors)

    # 2. required knobs blocks
    def need(block, hint):
        if block not in knobs:
            errors.append(_err("knobs_missing_block", f"{kbase}/{block}", hint))

    if any(d.startswith(("planck-", "act-", "spt")) for d in ids):
        need("cmb", "Planck/ACT/SPT inputs require knobs.cmb")
    if any(d.startswith(("desi-", "eboss-", "sdss-")) for d in ids):
        need("bao", "DESI/SDSS inputs require knobs.bao")
    if any(d.startswith("bbn-") for d in ids):
        need("bbn", "BBN inputs require knobs.bbn")
    if any(d in _SN_SAMPLES for d in ids):
        need("sn", "SN inputs require knobs.sn")
    if declared_class == "bao-early-rd":
        need("rd_source", "class bao-early-rd requires knobs.rd_source")

    # 3. release overlaps
    if any(d.startswith("desi-dr1") for d in ids) and any(d.startswith("desi-dr2") for d in ids):
        errors.append(_err("release_overlap", f"{abase}/inputs", "DESI DR1 and DR2 cannot be combined; DR2 contains DR1"))
    if any(d.startswith(("sdss-", "eboss-")) for d in ids) and any(d.startswith("desi-") for d in ids):
        tracers = (knobs.get("bao") or {}).get("tracers")
        if not tracers:
            errors.append(_err("release_overlap", f"{abase}/inputs",
                               "SDSS/eBOSS with DESI needs knobs.bao.tracers listing only non-overlapping redshift bins"))
    if set(ids) & _PR3_HIGHL and set(ids) & _PR4_HIGHL:
        errors.append(_err("release_overlap", f"{abase}/inputs", "Planck PR3 and PR4 high-ell cannot be combined"))

    # 4. N_eff / Y_p consistency
    bbn, theory = knobs.get("bbn"), knobs.get("theory")
    if isinstance(bbn, dict) and isinstance(theory, dict):
        a, b = bbn.get("n_eff"), theory.get("n_eff")
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) > 1e-9:
            errors.append(_err("neff_inconsistent", f"{kbase}/bbn/n_eff", "knobs.bbn.n_eff must equal knobs.theory.n_eff"))
        if model is not None and model != "LCDM+Neff+Yp" and theory.get("yhe", "bbn_table") != "bbn_table":
            errors.append(_err("neff_inconsistent", f"{kbase}/theory/yhe", "theory.yhe must be bbn_table unless the model frees Y_p"))

    # 5. config attachment
    if analysis is not None:
        cfg = analysis["config"]
        att = next((a for a in attachments if isinstance(a, dict) and a.get("name") == cfg["attachment"]), None)
        if att is None:
            errors.append(_err("config_hash_mismatch", f"{abase}/config/attachment", "config attachment not found among attachments"))
        else:
            raw = _attachment_bytes(att)
            if raw is None or hashlib.sha256(raw).hexdigest() != cfg["sha256"]:
                errors.append(_err("config_hash_mismatch", f"{abase}/config/sha256", "sha256 of the config attachment differs from analysis.config.sha256"))

    # 6. low-ell / tau
    cmb = knobs.get("cmb")
    if isinstance(cmb, dict):
        tau = cmb.get("tau")
        if not isinstance(tau, str) or not _TAU_RE.match(tau):
            errors.append(_err("vocab_unknown", f"{kbase}/cmb/tau", "knobs.cmb.tau must be lowl_EE_official or gaussian:<mean>,<sigma>"))

    # 8.1 (v1.1) raw-rooted inputs; calibration:* claims are exempt
    if kind == "claim" and not str(payload.get("quantity", "")).startswith("calibration:"):
        raw_roots = _raw_root_datasets(vocab)
        for n, inp in enumerate(inputs):
            role, ptr = inp["role"], f"{abase}/inputs/{n}"
            if role == "raw":
                if inp["dataset_id"] not in raw_roots:
                    errors.append(_err("not_raw_rooted", f"{ptr}/dataset_id",
                                       "role raw needs a dataset listed in vocab.yaml raw_roots"))
            elif role == "product":
                if not str(inp.get("from_claim", "")).startswith("c"):
                    errors.append(_err("not_raw_rooted", f"{ptr}/from_claim",
                                       "role product must point to a product:* claim via from_claim"))
            elif role == "auxiliary":
                errors.append(_err("auxiliary_input", f"{ptr}/role", "auxiliary input; justify it in the summary", warning=True))
            elif role not in _SUPPORT_ROLES:
                errors.append(_err("not_raw_rooted", f"{ptr}/role",
                                   f"role {role} is not allowed in a raw-rooted claim; use raw, product, "
                                   "a support role, or quantity calibration:<id>"))

    # 7. personal hosts (warning only)
    if analysis is not None:
        urls = [(f"{abase}/inputs/{n}/url", i.get("url", "")) for n, i in enumerate(inputs)]
        if isinstance(analysis.get("chain"), dict):
            urls.append((f"{abase}/chain/url", analysis["chain"].get("url", "")))
        for ptr, url in urls:
            if _PERSONAL_HOST_RE.search(url or ""):
                errors.append(_err("personal_host", ptr, "URL looks like a personal file host", warning=True))
    for n, att in enumerate(attachments):
        raw = _attachment_bytes(att) if isinstance(att, dict) else None
        if raw and _ABS_PATH_RE.search(raw.decode("utf-8", "replace")):
            errors.append(_err("personal_host", f"/attachments/{n}", "attachment contains an absolute home path", warning=True))
    return errors


# --- display names (stand-in for core/names.py) ---------------------------------------

_ADJ = ["amber", "brisk", "calm", "deft", "eager", "fair", "gentle", "hardy", "keen", "lucid",
        "mellow", "nimble", "quiet", "rapid", "steady", "tidy"]
_NOUN = ["arc", "beacon", "cedar", "delta", "ember", "fjord", "grove", "harbor", "isle", "juniper",
         "kestrel", "lagoon", "meadow", "nebula", "orbit", "prism"]


def name_for(token_id: str) -> str:
    h = hashlib.sha256(token_id.encode("ascii")).digest()
    return f"{_ADJ[h[0] % len(_ADJ)]}-{_NOUN[h[1] % len(_NOUN)]}"
