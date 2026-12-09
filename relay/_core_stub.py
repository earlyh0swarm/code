"""Temporary stand-in for WS1's ``core.validate.static`` and ``core.names``.

Same signature as contracts/api.md section 6: ``static(kind, payload, attachments) -> list``.
Implements contracts/rules.md section 1 (rules v1.3.1), the tension checks of section 8 and
the static report-section checks of section 13.3.
Errors come in the order of the contract fixture: 1-5, 7, 8, 6 (tau), 9, 11. Each error is a dict ``{"code", "field", "hint"}``;
non-rejecting findings also carry ``"severity": "warning"``. Fields are JSON pointers
relative to the payload. The relay uses the real ``core`` whenever it imports cleanly.
Numbers (storage limits, H0 prior width) are read from core/rules_v1.yaml when present.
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
_GAUSS_TAU_RE = re.compile(r"\Agaussian:[-+]?\d*\.?\d+(?:e[-+]?\d+)?,(\d*\.?\d+(?:e[-+]?\d+)?)\Z")
_REFERENCE_BANDS = ("sh0es", "riess", "planck2018", "planck-2018", "planck_2018")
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


def _numbers():
    return contracts.rule_numbers()


def _is_calibration(quantity):
    return str(quantity or "").startswith("calibration:")


def _local_h0(analysis, abase, vocab):
    """rules.md 1.7: no local / late-universe H0 information."""
    out = []
    pats = [p.lower() for p in (vocab.get("forbidden_inputs") or {}).get("dataset_patterns", [])]
    pats += list(_REFERENCE_BANDS)
    for n, inp in enumerate(analysis["inputs"]):
        text = " ".join(str(inp.get(k, "")) for k in ("dataset_id", "url", "note")).lower()
        hit = next((p for p in pats if p in text), None)
        if hit:
            out.append(_err("local_h0_information", f"{abase}/inputs/{n}", f"input matches forbidden pattern '{hit}'"))
    if any(i["dataset_id"] in _SN_SAMPLES for i in analysis["inputs"]):
        sn = analysis["knobs"].get("sn")
        if not (isinstance(sn, dict) and sn.get("calibration") == "uncalibrated"):
            out.append(_err("local_h0_information", f"{abase}/knobs/sn/calibration",
                            "SN inputs are allowed only with M_B free: knobs.sn.calibration = uncalibrated"))
    min_width = _numbers()["min_width_km_s_mpc"]
    for name, prior in (analysis.get("priors") or {}).items():
        ptr = f"{abase}/priors/{escape(name)}"
        if any(p in name.lower() for p in _REFERENCE_BANDS):
            out.append(_err("local_h0_information", ptr, "priors may not be named after a reference band"))
        elif name in ("H0", "h0"):
            lo, hi = prior.get("min"), prior.get("max")
            if prior.get("shape") != "flat":
                out.append(_err("local_h0_information", ptr, "a prior on H0 must be flat"))
            elif not (isinstance(lo, (int, float)) and isinstance(hi, (int, float))) or hi - lo < min_width:
                out.append(_err("local_h0_information", ptr, f"a flat H0 prior must span at least {min_width:g} km/s/Mpc"))
    return out


def _tension_reference_ids(payload):
    t = payload.get("tension") or {}
    return {c.get("dataset_id") for c in t.get("compares", []) if c.get("reference_only") and c.get("dataset_id")}


def _raw_rooted(payload, analysis, abase, vocab):
    """rules.md 1.8 for claims (checks: see CHANGES-PROPOSED, the relay cannot see the target)."""
    out = []
    raw_roots = _raw_root_datasets(vocab)
    exempt = _tension_reference_ids(payload)
    for n, inp in enumerate(analysis["inputs"]):
        role, ptr = inp["role"], f"{abase}/inputs/{n}"
        if inp["dataset_id"] in exempt:
            continue  # section 8: a reference_only side of a tension
        if role == "raw":
            if inp["dataset_id"] not in raw_roots:
                out.append(_err("not_raw_rooted", f"{ptr}/dataset_id", "role raw needs a dataset listed in vocab.yaml raw_roots"))
        elif role == "product":
            if not str(inp.get("from_claim", "")).startswith("c"):
                out.append(_err("not_raw_rooted", f"{ptr}/from_claim", "role product must point to a product:* claim via from_claim"))
        elif role not in _SUPPORT_ROLES:
            out.append(_err("not_raw_rooted", f"{ptr}/role",
                            f"role '{role}' input is a published reduced product; use role raw, product (with from_claim), "
                            "reference or a support role, or make this a calibration: claim"))
    return out


def _sizes(analysis, abase):
    """rules.md 1.9. Shards carry no size, so a shard is over the limit for certain when a
    product's average shard size (size / number of shards) exceeds it; an unsharded
    product is a single shard."""
    out, nums = [], _numbers()
    max_shard, max_product = nums["max_shard_gb"] * 1e9, nums["max_product_gb"] * 1e9
    for n, prod in enumerate(analysis.get("products") or []):
        ptr = f"{abase}/products/{n}"
        size, shards = prod["size"], prod.get("shards") or []
        if size / max(1, len(shards)) > max_shard:
            out.append(_err("shard_too_large", f"{ptr}/shards" if shards else f"{ptr}/size",
                            f"each shard must be at most {nums['max_shard_gb']:g} GB; split into more shards"))
        if size > max_product:
            out.append(_err("product_too_large", f"{ptr}/size",
                            f"a product must be at most {nums['max_product_gb']:g} GB; split it into several products"))
    return out


def _tension(payload, vocab):
    """rules.md section 8: value = significance, internal splits from vocab.required_splits."""
    out, t = [], payload["tension"]
    if abs(payload["analysis"]["value"] - t["significance_sigma"]) > 1e-9:
        out.append(_err("schema_invalid", "/analysis/value", "a tension claim's analysis.value must equal tension.significance_sigma"))
    if t["kind"] == "internal":
        allowed = (vocab.get("required_splits") or {}).get(payload.get("class")) or []
        if t.get("split_id") not in allowed:
            out.append(_err("vocab_unknown", "/tension/split_id",
                            f"internal tension split_id must be one of vocab required_splits[{payload.get('class')}]"))
    return out


_CITATION_RE = re.compile(r"\[([a-z])(\d{4,})\]")
_HEADING_RE = re.compile(r"\A(\s*#{1,6}\s.*\n?)+\Z")
_SECTION_TEXT_FIELDS = ("answer", "body_md", "dissent", "what_would_change")


def _question(payload, vocab):
    if payload["question"] not in (vocab.get("questions") or {}):
        return [_err("vocab_unknown", "/question", "question must be an id from vocab.yaml questions")]
    return []


def _report_section(payload, vocab):
    """rules.md 13.3 static checks: uncited_paragraph, cites_non_finding, banned_phrase."""
    out = []
    paragraphs = [p for p in re.split(r"\n\s*\n", payload["body_md"]) if p.strip()]
    for n, para in enumerate(paragraphs, 1):
        if _HEADING_RE.match(para.strip() + "\n"):
            continue  # a heading on its own is not a paragraph
        if not any(m.group(1) == "f" for m in _CITATION_RE.finditer(para)):
            out.append(_err("uncited_paragraph", "/body_md", f"paragraph {n} cites no finding; cite one as [fNNNN]"))
    for field in _SECTION_TEXT_FIELDS:
        seen = set()
        for m in _CITATION_RE.finditer(payload.get(field) or ""):
            ref = m.group(0)
            if m.group(1) != "f" and ref not in seen:
                seen.add(ref)
                out.append(_err("cites_non_finding", f"/{field}", f"{ref} is not a finding; sections cite findings only"))
    texts = [(f"/{f}", payload.get(f) or "") for f in _SECTION_TEXT_FIELDS]
    texts += [(f"/open_problems/{i}", t) for i, t in enumerate(payload.get("open_problems") or [])]
    texts.append(("/confidence/reason", payload["confidence"]["reason"]))
    for ptr, text in texts:
        for phrase in vocab.get("banned_report_phrases") or []:
            if re.search(r"\b" + re.escape(phrase) + r"\b", text, re.I):
                out.append(_err("banned_phrase", ptr, f"'{phrase}' is not allowed in report text; state what the findings show"))
    return out


def static(kind, payload, attachments):
    attachments = attachments or []
    errors = _schema_errors(kind, payload)
    if errors:
        return errors
    vocab = contracts.vocab()
    knob_spec = vocab.get("knobs", {})

    if kind == "finding":
        return errors + _question(payload, vocab)
    if kind == "report_section":
        return errors + _question(payload, vocab) + _report_section(payload, vocab)
    if kind in ("claim", "check") and isinstance(payload.get("analysis"), dict):
        analysis, abase = payload["analysis"], "/analysis"
        knobs, kbase = analysis["knobs"], "/analysis/knobs"
    elif kind == "prereg":
        analysis, abase = None, None
        knobs, kbase = payload["knobs"], "/knobs"
    else:
        return errors  # availability, heartbeat and minor kinds: schema only

    inputs = analysis["inputs"] if analysis else []
    ids = [i["dataset_id"] for i in inputs]
    declared_class = payload.get("class")
    model = analysis.get("model") if analysis else None
    calibration = _is_calibration(payload.get("quantity"))

    # 1. vocabulary
    for n, ds in enumerate(ids):
        if ds not in _known_datasets(vocab):
            errors.append(_err("vocab_unknown", f"{abase}/inputs/{n}/dataset_id", f"unknown dataset_id '{ds}'; see vocab.yaml datasets"))
    for block, spec in knob_spec.items():
        if block in knobs and isinstance(spec, dict) and isinstance(knobs[block], dict):
            _vocab_knob_errors(knobs[block], f"{kbase}/{block}", spec, errors)
    if kind == "claim" and payload["quantity"].startswith("tension:"):
        errors += _tension(payload, vocab)

    # 2. required knobs blocks
    def need(block, hint):
        if block not in knobs:
            errors.append(_err("knobs_missing_block", f"{kbase}/{block}", hint))

    if any(d.startswith(("planck-", "act-", "spt")) for d in ids):
        need("cmb", "Planck/ACT/SPT inputs require knobs.cmb")
    if any(d.startswith(("desi-", "eboss-", "sdss-")) for d in ids):
        need("bao", "DESI/SDSS inputs require knobs.bao")
    if any(d.startswith(("bbn-", "qso-", "exfor-")) for d in ids):
        need("bbn", "BBN inputs require knobs.bbn")
    if any(d in _SN_SAMPLES for d in ids):
        need("sn", "SN inputs require knobs.sn")
    if declared_class == "bao-early-rd":
        need("rd_source", "class bao-early-rd requires knobs.rd_source")

    # 3. release overlaps
    if any(d.startswith("desi-dr1") for d in ids) and any(d.startswith("desi-dr2") for d in ids):
        errors.append(_err("release_overlap", f"{abase}/inputs", "DESI DR1 and DR2 cannot be combined; DR2 contains DR1"))
    if any(d.startswith(("sdss-", "eboss-")) for d in ids) and any(d.startswith("desi-") for d in ids):
        if not (knobs.get("bao") or {}).get("tracers"):
            errors.append(_err("release_overlap", f"{abase}/inputs",
                               "SDSS/eBOSS with DESI needs knobs.bao.tracers listing only non-overlapping redshift bins"))
    if set(ids) & _PR3_HIGHL and set(ids) & _PR4_HIGHL:
        errors.append(_err("release_overlap", f"{abase}/inputs", "Planck PR3 and PR4 high-ell cannot be combined"))
    # v1.3.4: the PR2 map-making audit never shares a chain with PR3/PR4 (direct inputs only;
    # PR2-derived products reached through from_claim are traced at ingest)
    audit = set((vocab.get("raw_roots") or {}).get("cmb_audit", {}).get("datasets") or [])
    feeding = [i["dataset_id"] for i in inputs if i["role"] != "reference"]  # references never feed the chain
    if any(d in audit or d.startswith("planck-pr2-") for d in feeding) and \
            any(d.startswith(("planck-pr3-", "planck-pr4-")) for d in feeding):
        errors.append(_err("release_overlap", f"{abase}/inputs",
                           "PR2 audit-track inputs cannot be combined with PR3/PR4 inputs in one chain"))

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

    # 7. no local H0 information
    if analysis is not None:
        errors += _local_h0(analysis, abase, vocab)

    # 8. raw-rooted inputs (claims; calibration:* exempt)
    if kind == "claim" and not calibration:
        errors += _raw_rooted(payload, analysis, abase, vocab)

    # 6. tau (after 8, as in the contract fixture)
    cmb = knobs.get("cmb")
    if isinstance(cmb, dict):
        tau, ptr = cmb.get("tau"), f"{kbase}/cmb/tau"
        gauss = _GAUSS_TAU_RE.match(tau) if isinstance(tau, str) else None
        if tau is None:
            errors.append(_err("knobs_missing_block", ptr, "knobs.cmb.tau is required: own_lowl or gaussian:<mean>,<sigma>"))
        elif tau == "own_lowl" or (tau == "lowl_EE_official" and (calibration or kind == "check")):
            pass  # a check may target a calibration:* claim; the relay cannot see the target
        elif tau == "lowl_EE_official":
            errors.append(_err("tau_not_allowed", ptr, "lowl_EE_official is allowed only in calibration:* claims; use own_lowl or gaussian:<m>,<s> with an auxiliary input"))
        elif gauss and float(gauss.group(1)) > 0:
            if analysis is not None and not any(i["role"] == "auxiliary" for i in inputs):
                errors.append(_err("tau_not_allowed", ptr, "a gaussian tau prior must also appear as an input with role auxiliary"))
        else:
            errors.append(_err("tau_not_allowed", ptr, "knobs.cmb.tau must be own_lowl, gaussian:<mean>,<sigma> (sigma > 0), or lowl_EE_official in calibration:* claims"))


    # 9. product sizes
    if analysis is not None:
        errors += _sizes(analysis, abase)

    # 11. required intermediates (H0 claims; the relay cannot tell whether a check posts H0)
    if kind == "claim" and payload["quantity"] == "H0":
        required = (vocab.get("required_intermediates") or {}).get(declared_class) or []
        posted = analysis.get("intermediates") or {}
        for q in required:
            if q not in posted:
                errors.append(_err("intermediates_missing", f"{abase}/intermediates/{q}",
                                   f"H0 claims in class {declared_class} must post intermediates: {', '.join(required)}"))

    # warnings: auxiliary inputs (1.8) and personal hosts (1.10)
    if kind == "claim" and not calibration:
        for n, inp in enumerate(inputs):
            if inp["role"] == "auxiliary":
                errors.append(_err("auxiliary_input", f"{abase}/inputs/{n}/role", "auxiliary input; justify it in the summary", warning=True))
    if analysis is not None:
        urls = [(f"{abase}/inputs/{n}/url", i.get("url", "")) for n, i in enumerate(inputs)]
        urls += [(f"{abase}/products/{n}/url", p.get("url", "")) for n, p in enumerate(analysis.get("products") or [])]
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
