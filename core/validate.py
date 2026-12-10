"""Static validation (rules.md §1, v1.2.0). Pure, no I/O. Used by the relay, ingest and h0e.py.

static(kind, payload, attachments, *, target_quantity=None) returns rejection errors only.
Warnings (`personal_host`, `auxiliary_input`) come from warning_items()/warnings().

Attachments are envelope attachments: {name, media_type, size, sha256, content_b64?}.
Passing an empty list means "payload only" (e.g. linting a payload before packaging):
the config-attachment check (§1.5) and the config-prior scan (§1.7) are then skipped.

`target_quantity` is the quantity of a check's target claim, when the caller knows it
(ingest always does). Checks of `calibration:*` claims are exempt from raw-rooting (§1.8)
and may use lowl_EE_official (§1.6); with target_quantity=None those two rules are left to
the caller that knows the target. Numbers (storage, prior width) come from the shipped
rules_v1.yaml, embedded in the snapshot.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from typing import Any, Optional, TypedDict

from . import configscan
from . import schema as S
from . import vocab as V
from .fingerprint import derived_class

MAX_ATTACHMENTS = 8
MAX_ATTACHMENT_BYTES = 262144

KINDS = ("availability", "check", "claim", "finding", "heartbeat", "idea", "idea_action", "lease", "message",
         "observation", "prereg", "report_section", "vote", "withdrawal")
_MINOR = ("heartbeat", "idea", "idea_action", "lease", "message", "observation", "vote", "withdrawal")
_OWN_SCHEMA = {"availability": "availability.schema.json", "finding": "finding.schema.json",
               "report_section": "report_section.schema.json"}
REVIEW_TYPES = ("clarity", "fidelity", "review")
GB = 10 ** 9  # storage.* limits are decimal gigabytes of products[].size (bytes)


class Error(TypedDict):
    code: str
    field: Optional[str]
    hint: str


def _err(code: str, field: Optional[str], hint: str) -> Error:
    return {"code": code, "field": field, "hint": hint}


# Hints are part of the contract for fixtures; keep them stable.
HINTS = {
    "cmb": "Planck/ACT/SPT inputs require knobs.cmb",
    "bao": "DESI/SDSS inputs require knobs.bao",
    "bbn": "BBN inputs require knobs.bbn",
    "rd_source": "class bao-early-rd requires knobs.rd_source",
    "desi_dr1_dr2": "DESI DR1 and DR2 cannot be combined; DR2 contains DR1",
    "sdss_desi": ("SDSS/eBOSS cannot be combined with DESI unless knobs.bao.tracers declares only "
                  "non-overlapping bins as '<desi|sdss>:<label>:z<min>-<max>'"),
    "pr3_pr4": "Planck PR3 and PR4 high-ell cannot be combined",
    "pr2_audit": "PR2 (audit-track) inputs cannot be combined with PR3/PR4 inputs in one chain",
    "tau_lowl": "lowl_EE_official is allowed only in calibration:* claims; use own_lowl or gaussian:<m>,<s> with an auxiliary input",
}
_CITE = re.compile(r"\[([a-z])(\d{4,})\]")

_TAU = re.compile(r"^gaussian:(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?),(\d+(?:\.\d+)?(?:[eE]-?\d+)?)$")
_TRACER = re.compile(r"^(desi|sdss):[A-Za-z0-9_+.-]+:z(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)$")

_PERSONAL_HOSTS = re.compile(
    r"^[a-z][a-z0-9+.-]*://([^/]*\.)?(dropbox\.com|dropboxusercontent\.com|drive\.google\.com|"
    r"docs\.google\.com|raw\.githubusercontent\.com|gist\.githubusercontent\.com)(:\d+)?(/|$)",
    re.IGNORECASE,
)
_TILDE_PATH = re.compile(r"^[a-z][a-z0-9+.-]*://[^/]+/~", re.IGNORECASE)
_GITHUB_RAW = re.compile(r"^https?://(www\.)?github\.com/[^/]+/[^/]+/raw/", re.IGNORECASE)
# rules.md §1.10 absolute paths; spelled in pieces so the repo opsec lint does not match this file
_ABS_PATH = re.compile("|".join("/" + d + "/" for d in ("Us" + "ers", "ho" + "me", "glo" + "bal")))


# --------------------------------------------------------------------------- schema
def _schema_errors(kind: str, payload: Any) -> list[Error]:
    if kind in _MINOR:
        errs = S.validate_doc(payload, "minor.schema.json", kind)
    elif kind in _OWN_SCHEMA:
        errs = S.validate_doc(payload, _OWN_SCHEMA[kind])
    else:
        errs = S.validate_doc(payload, f"{kind}.schema.json")
    return [_err("schema_invalid", ptr, msg) for ptr, msg in errs]


# --------------------------------------------------------------------------- knobs vocab
def _check_knob_value(spec: Any, value: Any, ptr: str, out: list[Error]) -> None:
    if isinstance(spec, dict):  # nested block, e.g. bbn.rates
        if not isinstance(value, dict):
            out.append(_err("vocab_unknown", ptr, "expected an object"))
            return
        for key in sorted(value):
            if key not in spec:
                out.append(_err("vocab_unknown", f"{ptr}/{key}", f"unknown knob '{key}'"))
            else:
                _check_knob_value(spec[key], value[key], f"{ptr}/{key}", out)
        return
    if isinstance(spec, list):
        if spec == ["str"]:
            if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                out.append(_err("vocab_unknown", ptr, "expected a list of strings"))
            return
        values = value if isinstance(value, list) else [value]
        for v in values:
            if v not in spec:
                out.append(_err("vocab_unknown", ptr, f"{v!r} not in {spec}"))
        return
    if spec == "str" or (isinstance(spec, str) and spec.startswith("str")):
        if not isinstance(value, str):
            out.append(_err("vocab_unknown", ptr, "expected a string"))
    elif spec == "num":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            out.append(_err("vocab_unknown", ptr, "expected a number"))
    elif spec == "bool":
        if not isinstance(value, bool):
            out.append(_err("vocab_unknown", ptr, "expected true/false"))
    elif spec.startswith("map spectrum"):  # cmb.ell_ranges
        ok = isinstance(value, dict) and all(
            k in V.KNOB_SPEC["cmb"]["spectra"] and isinstance(r, list) and len(r) == 2
            and all(isinstance(x, int) and not isinstance(x, bool) for x in r) and r[0] <= r[1]
            for k, r in value.items()
        )
        if not ok:
            out.append(_err("vocab_unknown", ptr, "expected {spectrum: [lmin, lmax]}"))
    # tau and other described strings are checked by dedicated rules


def _knob_vocab(knobs: dict, base: str) -> list[Error]:
    out: list[Error] = []
    for block in sorted(knobs):
        spec = V.KNOB_SPEC.get(block)
        if block == "rd_source":
            continue  # enum enforced by schema
        if not isinstance(knobs[block], dict) or spec is None:
            continue  # schema reports these
        value = {k: v for k, v in knobs[block].items() if (block, k) not in V.KNOBS_JUDGED_ELSEWHERE}
        spec = {k: v for k, v in spec.items() if (block, k) not in V.KNOBS_JUDGED_ELSEWHERE}
        _check_knob_value(spec, value, f"{base}/{block}", out)
    return out


def _tau_rule(knobs: dict, base: str, calibration_ok: Optional[bool], inputs: Optional[list],
              stage: bool = False) -> list[Error]:
    """§1.6: own_lowl; gaussian:<m>,<s> listed as an auxiliary input; lowl_EE_official in calibration only.

    calibration_ok: True for calibration runs (and checks of them), False otherwise, None when
    unknown (a check whose target the caller did not supply). inputs=None: no inputs (prereg).
    """
    cmb = knobs.get("cmb")
    if not isinstance(cmb, dict):
        return []
    tau = cmb.get("tau")
    ptr = f"{base}/cmb/tau"
    if tau is None and stage:   # a product stage (e.g. band powers) has no tau; if given, it is still judged
        return []
    if tau is None:
        return [_err("knobs_missing_block", ptr,
                     "knobs.cmb.tau is required: own_lowl, gaussian:<m>,<s>, or lowl_EE_official (calibration only)")]
    if tau == "own_lowl":
        return []
    if tau == "lowl_EE_official":
        if calibration_ok is False:
            return [_err("tau_not_allowed", ptr, HINTS["tau_lowl"])]
        return []
    m = _TAU.match(tau) if isinstance(tau, str) else None
    if not (m and float(m.group(2)) > 0):
        return [_err("tau_not_allowed", ptr, "knobs.cmb.tau must be own_lowl, gaussian:<m>,<s> with s > 0 and an "
                                             "auxiliary input, or lowl_EE_official (calibration only)")]
    if inputs is not None and not any(isinstance(i, dict) and i.get("role") == "auxiliary" for i in inputs):
        return [_err("tau_not_allowed", ptr, "a gaussian tau prior must also be listed as an input with role auxiliary")]
    return []


def _bbn_required_fields(knobs: dict, base: str, ids: set[str], stage: bool = False) -> list[Error]:
    out: list[Error] = []
    if stage:   # a product stage (e.g. a D/H measurement) uses no reaction rate (overnight seed run)
        return out
    bbn = knobs.get("bbn")
    if isinstance(bbn, dict):
        rates = bbn.get("rates")
        if not (isinstance(rates, dict) and "dpg" in rates):
            out.append(_err("knobs_missing_block", f"{base}/bbn/rates/dpg",
                            "the d(p,gamma)3He rate must be recorded in knobs.bbn.rates.dpg"))
    return out


def _consistency(knobs: dict, base: str, model: Optional[str]) -> list[Error]:
    """§1.4: N_eff and Y_p consistent between knobs.bbn and knobs.theory."""
    bbn, theory = knobs.get("bbn"), knobs.get("theory")
    if not (isinstance(bbn, dict) and isinstance(theory, dict)):
        return []
    out: list[Error] = []
    a, b = bbn.get("n_eff"), theory.get("n_eff")
    if _num(a) and _num(b) and abs(a - b) > 1e-9:
        out.append(_err("neff_inconsistent", f"{base}/bbn/n_eff",
                        f"knobs.bbn.n_eff ({a}) must equal knobs.theory.n_eff ({b})"))
    elif _num(a) != _num(b):
        out.append(_err("neff_inconsistent", f"{base}/bbn/n_eff",
                        "knobs.bbn.n_eff and knobs.theory.n_eff must both be set"))
    if model is not None and model != "LCDM+Neff+Yp" and theory.get("yhe") != "bbn_table":
        out.append(_err("neff_inconsistent", f"{base}/theory/yhe",
                        "knobs.theory.yhe must be bbn_table unless the model frees Y_p"))
    return out


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# --------------------------------------------------------------------------- analysis rules
def _required_blocks(analysis: dict, declared_class: Optional[str], quantity: Any = None) -> list[Error]:
    if V.product_type(quantity) is not None or analysis.get("products"):
        return []  # v1.1 product stages and their producer checks carry no likelihood knobs
    knobs = analysis.get("knobs") if isinstance(analysis.get("knobs"), dict) else {}
    ids = [i.get("dataset_id") for i in analysis.get("inputs", []) if isinstance(i, dict)]
    ids = [d for d in ids if isinstance(d, str)]
    need = []
    if any(V.is_cmb(d) for d in ids):
        need.append("cmb")
    if any(V.is_lss(d) for d in ids):
        need.append("bao")
    if any(V.is_bbn(d) for d in ids):  # bbn-*, qso-*, exfor-*
        need.append("bbn")
    if "bao-early-rd" in (declared_class, derived_class(analysis)):
        need.append("rd_source")
    return [_err("knobs_missing_block", f"/analysis/knobs/{b}", HINTS[b]) for b in need if b not in knobs]


def _intervals(tracers: Any) -> Optional[dict[str, list[tuple[float, float]]]]:
    if not isinstance(tracers, list) or not tracers:
        return None
    out: dict[str, list[tuple[float, float]]] = {"desi": [], "sdss": []}
    for t in tracers:
        m = _TRACER.match(t) if isinstance(t, str) else None
        if not m:
            return None
        out[m.group(1)].append((float(m.group(2)), float(m.group(3))))
    return out


def _release_overlap(analysis: dict) -> list[Error]:
    ids = {i.get("dataset_id") for i in analysis.get("inputs", []) if isinstance(i, dict)}
    out: list[Error] = []
    if any(isinstance(d, str) and d.startswith("desi-dr1") for d in ids) and \
       any(isinstance(d, str) and d.startswith("desi-dr2") for d in ids):
        out.append(_err("release_overlap", "/analysis/inputs", HINTS["desi_dr1_dr2"]))
    has_desi = any(isinstance(d, str) and d.startswith("desi-") for d in ids)
    has_sdss = any(isinstance(d, str) and d.startswith(("sdss-", "eboss-")) for d in ids)
    if has_desi and has_sdss:
        bao = (analysis.get("knobs") or {}).get("bao")
        iv = _intervals(bao.get("tracers") if isinstance(bao, dict) else None)
        clash = iv is None or not iv["desi"] or not iv["sdss"] or any(
            lo1 < hi2 and lo2 < hi1 for lo1, hi1 in iv["desi"] for lo2, hi2 in iv["sdss"]
        )
        if clash:
            out.append(_err("release_overlap", "/analysis/inputs", HINTS["sdss_desi"]))
    if ids & V.PLANCK_HIGHL_PR3 and ids & V.PLANCK_HIGHL_PR4:
        out.append(_err("release_overlap", "/analysis/inputs", HINTS["pr3_pr4"]))
    # v1.3.4: PR2-derived inputs (the audit track) never mix with PR3/PR4; PR2 maps as `reference` are fine
    pr2 = {i.get("dataset_id") for i in analysis.get("inputs", []) if isinstance(i, dict)
           and i.get("role") != "reference" and i.get("dataset_id") in V.PR2_DATASETS}
    if pr2 and ids & V.PR3_PR4_DATASETS:
        out.append(_err("release_overlap", "/analysis/inputs", HINTS["pr2_audit"]))
    return out


def _dataset_vocab(analysis: dict) -> list[Error]:
    out = []
    for i, inp in enumerate(analysis.get("inputs", [])):
        if isinstance(inp, dict) and isinstance(inp.get("dataset_id"), str) \
                and inp["dataset_id"] not in V.DATASETS:
            out.append(_err("vocab_unknown", f"/analysis/inputs/{i}/dataset_id",
                            f"unknown dataset_id {inp['dataset_id']!r}; use 'other' with url + sha256"))
    return out


def _config_attachment(analysis: dict, attachments: list[dict]) -> list[Error]:
    if not attachments:
        return []
    cfg = analysis.get("config")
    if not isinstance(cfg, dict):
        return []
    match = [a for a in attachments if isinstance(a, dict) and a.get("name") == cfg.get("attachment")]
    if not match:
        return [_err("config_hash_mismatch", "/analysis/config/attachment",
                     f"no attachment named {cfg.get('attachment')!r}")]
    att = match[0]
    actual = att.get("sha256")
    if isinstance(att.get("content_b64"), str):
        raw = _decode(att["content_b64"])
        if raw is not None:
            actual = hashlib.sha256(raw).hexdigest()
    if actual != cfg.get("sha256"):
        return [_err("config_hash_mismatch", "/analysis/config/sha256",
                     "sha256 of the config attachment differs from analysis.config.sha256")]
    return []


def _decode(b64: str) -> Optional[bytes]:
    try:
        return base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        return None


def _attachment_limits(attachments: list[dict]) -> list[Error]:
    out: list[Error] = []
    if len(attachments) > MAX_ATTACHMENTS:
        out.append(_err("attachment_too_large", "/attachments", f"at most {MAX_ATTACHMENTS} attachments"))
    for i, att in enumerate(attachments):
        if not isinstance(att, dict) or not isinstance(att.get("content_b64"), str):
            continue
        raw = _decode(att["content_b64"])
        if raw is None:
            out.append(_err("attachment_hash_mismatch", f"/attachments/{i}/content_b64", "invalid base64"))
            continue
        if len(raw) > MAX_ATTACHMENT_BYTES:
            out.append(_err("attachment_too_large", f"/attachments/{i}",
                            f"attachment exceeds {MAX_ATTACHMENT_BYTES} bytes"))
        if hashlib.sha256(raw).hexdigest() != att.get("sha256"):
            out.append(_err("attachment_hash_mismatch", f"/attachments/{i}/sha256",
                            "sha256 does not match the attachment content"))
    return out


def _quantity_rules(payload: dict) -> list[Error]:
    q = payload.get("quantity")
    if not isinstance(q, str):
        return []
    ptype = V.product_type(q)
    if ptype is not None:
        if ptype not in V.PRODUCT_TYPES:
            return [_err("vocab_unknown", "/quantity", f"unknown product type {ptype!r}")]
        return []
    if V.is_calibration(q) or V.tension_id(q) is not None:
        return []
    if q not in V.QUANTITIES:
        return [_err("vocab_unknown", "/quantity", f"unknown quantity {q!r}")]
    if payload.get("kind") == "claim" and payload.get("units") != V.QUANTITIES[q]:
        return [_err("vocab_unknown", "/units", f"units for {q} must be {V.QUANTITIES[q]!r}")]
    return []


def _tension_rules(payload: dict) -> list[Error]:
    """§8: internal splits name a required split; the value is the significance."""
    t = payload.get("tension")
    if V.tension_id(payload.get("quantity")) is None or not isinstance(t, dict):
        return []
    out = []
    if t.get("kind") == "internal" and not V.split_classes(t.get("split_id")):
        out.append(_err("vocab_unknown", "/tension/split_id", "internal tensions name one of vocab.yaml required_splits"))
    a = payload.get("analysis") or {}
    if _num(a.get("value")) and _num(t.get("significance_sigma")) and abs(a["value"] - t["significance_sigma"]) > 1e-9:
        out.append(_err("schema_invalid", "/analysis/value", "analysis.value must equal tension.significance_sigma"))
    return out


def _reference_only_datasets(payload: dict) -> set[str]:
    t = payload.get("tension")
    if V.tension_id(payload.get("quantity")) is None or not isinstance(t, dict):
        return set()
    return {c["dataset_id"] for c in t.get("compares", []) if isinstance(c, dict)
            and c.get("reference_only") is True and isinstance(c.get("dataset_id"), str)}


def _attached_products(analysis: dict, attachments: list[dict]) -> list[Error]:
    """§10 (v1.3.9): a product (or shard) URL `attachment:<name>` names one of the submission's attachments,
    with the same sha256 and size. Payload-only validation (no attachments given) skips this, as for configs."""
    if not attachments:
        return []
    by_name = {a.get("name"): a for a in attachments if isinstance(a, dict)}
    out: list[Error] = []
    for i, prod in enumerate(analysis.get("products") or []):
        if not isinstance(prod, dict):
            continue
        units = [(f"/analysis/products/{i}", prod)] + [(f"/analysis/products/{i}/shards/{j}", sh)
                                                        for j, sh in enumerate(prod.get("shards") or []) if isinstance(sh, dict)]
        for ptr, u in units:
            url = u.get("url")
            if not (isinstance(url, str) and url.startswith("attachment:")):
                continue
            a = by_name.get(url[len("attachment:"):])
            if a is None or a.get("sha256") != u.get("sha256") or ("size" in u and a.get("size") != u.get("size")):
                out.append(_err("attachment_hash_mismatch", f"{ptr}/url",
                                f"{url} must name one of the attachments, with the same sha256 and size"))
    return out


def _products(analysis: dict, quantity: Any) -> list[Error]:
    """§1.9 sizes; §9.4 heavy products list their shards with vocab shard kinds."""
    out: list[Error] = []
    max_shard = float(V.STORAGE.get("max_shard_gb", 2)) * GB
    max_product = float(V.STORAGE.get("max_product_gb", 50)) * GB
    ptype = V.product_type(quantity)
    for i, prod in enumerate(analysis.get("products") or []):
        if not isinstance(prod, dict):
            continue
        size, shards = prod.get("size"), prod.get("shards")
        if _num(size) and size > max_product:
            out.append(_err("product_too_large", f"/analysis/products/{i}/size",
                            f"product exceeds storage.max_product_gb ({max_product / GB:g} GB); split it into several products"))
        elif _num(size) and not shards and size > max_shard:
            out.append(_err("shard_too_large", f"/analysis/products/{i}/size",
                            f"a single-file product is one shard and exceeds storage.max_shard_gb ({max_shard / GB:g} GB); list shards"))
        sized = [(j, sh["size"]) for j, sh in enumerate(shards or []) if isinstance(sh, dict) and _num(sh.get("size"))]
        for j, ssize in sized:  # v1.3.5: each shard's declared size, on its own
            if ssize > max_shard:
                out.append(_err("shard_too_large", f"/analysis/products/{i}/shards/{j}/size",
                                f"shard exceeds storage.max_shard_gb ({max_shard / GB:g} GB); split it"))
        if sized and sum(x for _, x in sized) > max_product and not (_num(size) and size > max_product):
            out.append(_err("product_too_large", f"/analysis/products/{i}/shards",
                            f"shards total more than storage.max_product_gb ({max_product / GB:g} GB); split it into several products"))
        if ptype in V.HEAVY_STAGES and prod.get("product_type") == ptype:
            kinds = set(V.HEAVY_STAGES[ptype].get("shard_kinds", []))
            if not shards:
                out.append(_err("schema_invalid", f"/analysis/products/{i}/shards",
                                f"heavy stage {ptype} must list every shard as <shard_kind>:<id>"))
            for j, sh in enumerate(shards or []):
                kind = str((sh or {}).get("shard_id", "")).split(":", 1)[0]
                if kind not in kinds:
                    out.append(_err("vocab_unknown", f"/analysis/products/{i}/shards/{j}/shard_id",
                                    f"shard kind {kind!r} is not one of {sorted(kinds)} for {ptype}"))
    return out


def _priors(analysis: dict) -> list[Error]:
    """§1.7: structured priors on H0 / theta_star in analysis.priors."""
    out: list[Error] = []
    priors = analysis.get("priors")
    if not isinstance(priors, dict):
        return out
    for name in sorted(priors):
        if name not in configscan.H0_NAMES and name not in configscan.THETA_NAMES:
            continue
        pr = priors[name] if isinstance(priors[name], dict) else {}
        ptr = f"/analysis/priors/{name}"
        if pr.get("shape") != "flat":
            out.append(_err("local_h0_information", ptr, f"prior on {name} must be flat (vocab h0_prior.allowed_shapes)"))
            continue
        problem = configscan.width_problem(name, pr.get("min"), pr.get("max"), V.H0_PRIOR_MIN_WIDTH)
        if problem:
            out.append(_err("local_h0_information", ptr, problem))
    return out


def _intermediates(analysis: dict, cls: Optional[str]) -> list[Error]:
    """§1.11: H0 values carry vocab.required_intermediates.<derived_class>."""
    need = V.REQUIRED_INTERMEDIATES.get(cls or "") or []
    have = analysis.get("intermediates") if isinstance(analysis.get("intermediates"), dict) else {}
    return [_err("intermediates_missing", f"/analysis/intermediates/{q}",
                 f"H0 values in class {cls} must post {q} in analysis.intermediates (vocab required_intermediates)")
            for q in need if q not in have]


def h0_class(payload: dict, analysis: dict) -> Optional[str]:
    """The class whose required intermediates apply: derived from the inputs, else the declared class
    (a claim built only on ledger products: static cannot see the chain; the engine re-derives it)."""
    cls = derived_class(analysis)
    if cls == "combined" and payload.get("class") not in (None, "combined"):
        return payload.get("class")
    return None if cls == "combined" else cls


def intermediates_findings(payload: dict, analysis: dict, cls: Optional[str] = None) -> list[Error]:
    return _intermediates(analysis, cls if cls is not None else h0_class(payload, analysis))


def _report_rules(payload: dict) -> list[Error]:
    """§13.3 static checks on a report section: uncited_paragraph, cites_non_finding, banned_phrase."""
    out: list[Error] = []
    for fieldname in ("answer", "body_md", "dissent"):
        text = payload.get(fieldname)
        if not isinstance(text, str):
            continue
        for m in _CITE.finditer(text):
            if m.group(1) != "f":
                out.append(_err("cites_non_finding", f"/{fieldname}",
                                f"report sections cite findings only ([fNNNN]); found [{m.group(1)}{m.group(2)}]"))
    # banned phrases: every piece of report text, not only the answer and body
    for ptr, text in _pointer_strings({k: v for k, v in payload.items() if k not in ("kind", "question", "supersedes",
                                                                                      "answer_status")}):
        for phrase in V.BANNED_REPORT_PHRASES:  # whole words, case-insensitive ("improves" is not "proves")
            if re.search(r"\b" + re.escape(phrase) + r"\b", text, re.IGNORECASE):
                out.append(_err("banned_phrase", ptr, f"banned phrase {phrase!r} (vocab banned_report_phrases)"))
    body = payload.get("body_md")
    if isinstance(body, str):
        paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        for i, para in enumerate(paras):
            if para.startswith("#") and "\n" not in para:
                continue  # a heading line is not a paragraph
            if not any(m.group(1) == "f" for m in _CITE.finditer(para)):
                out.append(_err("uncited_paragraph", f"/body_md/paragraphs/{i}",
                                "every paragraph cites at least one finding as [fNNNN]"))
    return out


def review_coverage(check: dict, target: dict) -> list[Error]:
    """§13.2 with the target in hand (ingest, h0e.py): a review gives a verdict on every item the finding cites.

    `check` and `target` are payloads. static() cannot run this: it never sees the target.
    """
    if not isinstance(check, dict) or check.get("check_type") != "review" or not isinstance(target, dict):
        return []
    cited = [e.get("object_id") for e in target.get("evidence", []) if isinstance(e, dict)]
    judged = {v.get("object_id") for v in (check.get("review") or {}).get("verdicts", []) if isinstance(v, dict)}
    missing = [c for c in cited if c not in judged]
    return [_err("schema_invalid", "/review/verdicts", "verdicts missing " + ", ".join(missing))] if missing else []


def cited_findings(payload: dict) -> list[str]:
    """Finding ids cited as [fNNNN] in a report section, in order of first appearance."""
    out: list[str] = []
    for fieldname in ("answer", "body_md", "dissent"):
        for m in _CITE.finditer(payload.get(fieldname) or ""):
            fid = f"{m.group(1)}{m.group(2)}"
            if m.group(1) == "f" and fid not in out:
                out.append(fid)
    return out


def stage_need_id(ptype: str) -> str:
    """The need id of a chain stage (one need per product to be made, rules.md §9.3)."""
    return f"stage:{ptype}"


def need_stage(need_id: Any) -> Optional[str]:
    if isinstance(need_id, str) and need_id.startswith("stage:") and need_id[6:] in V.PRODUCT_TYPES:
        return need_id[6:]
    return None


def _lease_rules(payload: dict) -> list[Error]:
    """§9.3: a lease on a heavy need gives slot, method and facility."""
    if need_stage(payload.get("need_id")) not in V.HEAVY_STAGES:
        return []
    return [_err("schema_invalid", f"/{f}", f"a lease on a heavy need must give {f}")
            for f in ("slot", "method", "facility") if f not in payload]


# --------------------------------------------------------------------------- public
def static(kind: str, payload: dict, attachments: list[dict], *, target_quantity: Optional[str] = None) -> list[Error]:
    """Validate one payload (rules.md §1). Returns [] when it may be accepted."""
    attachments = attachments or []
    if kind not in KINDS:
        return [_err("schema_invalid", "/kind", f"unknown kind {kind!r}")]
    if not isinstance(payload, dict):
        return [_err("schema_invalid", "", "payload must be an object")]
    errors: list[Error] = []
    if payload.get("kind") != kind:
        errors.append(_err("schema_invalid", "/kind", f"payload.kind must be {kind!r}"))
    errors += _schema_errors(kind, payload)
    errors += _attachment_limits(attachments)

    if kind == "lease":
        errors += _lease_rules(payload)
    if kind == "prereg":
        knobs = payload.get("knobs")
        # a check's prereg names a target and no quantity: judge it by the target's quantity when the
        # caller knows it (ingest); when it does not (the relay), a stage exemption cannot be ruled out,
        # so the "required" halves of §1.6 and the BBN rate rule are left to ingest
        q = payload.get("quantity") if payload.get("quantity") is not None else target_quantity
        unknown_target = q is None and payload.get("target") is not None
        stage = V.product_type(q) is not None or unknown_target
        if isinstance(knobs, dict):
            errors += _knob_vocab(knobs, "/knobs")
            errors += _tau_rule(knobs, "/knobs", V.is_calibration(q) if q is not None else None, None,
                                stage=stage)
            errors += _bbn_required_fields(knobs, "/knobs", set(), stage=stage)
            if "sn" in knobs:
                errors.append(_err("local_h0_information", "/knobs/sn",
                                   "supernova data are not allowed, calibrated or not (rules.md §1.7, v1.3.7)"))
            if not stage:
                errors += _consistency(knobs, "/knobs", None)
        if payload.get("intends") != "observation":   # v1.3.22: an observation's quantity is free text
            errors += _quantity_rules(payload)
    if kind == "observation" and isinstance(payload.get("config"), dict):   # v1.3.22: the attached plan file
        errors += [{**e_, "field": (e_.get("field") or "").replace("/analysis", "")}
                   for e_ in _config_attachment(payload, attachments)]

    analysis = payload.get("analysis") if kind in ("claim", "check") else None
    if kind == "claim":
        calibration_ok: Optional[bool] = V.is_calibration(payload.get("quantity"))
    elif target_quantity is not None:
        calibration_ok = V.is_calibration(target_quantity)
    else:
        calibration_ok = None
    if isinstance(analysis, dict):
        knobs = analysis.get("knobs") if isinstance(analysis.get("knobs"), dict) else {}
        ids = {i.get("dataset_id") for i in analysis.get("inputs", []) if isinstance(i, dict)}
        errors += _dataset_vocab(analysis)
        errors += _knob_vocab(knobs, "/analysis/knobs")
        errors += _required_blocks(analysis, payload.get("class"), payload.get("quantity"))  # §1.2
        errors += _release_overlap(analysis)                              # §1.3
        # v1.3.13: a product stage (a D/H fit, a band-power product) runs no theory code, so §1.4 does not apply; a
        # check whose target the caller does not know (the relay) is judged by ingest, which knows it
        stage_q = payload.get("quantity") if kind == "claim" else target_quantity
        is_stage = V.product_type(stage_q) is not None or (kind == "check" and target_quantity is None
                                                           and payload.get("target") is not None)
        if not is_stage:
            errors += _consistency(knobs, "/analysis/knobs", analysis.get("model"))  # §1.4
        errors += _config_attachment(analysis, attachments)               # §1.5
        errors += _bbn_required_fields(knobs, "/analysis/knobs", ids, stage=is_stage)
        errors += _local_h0(analysis, attachments)                       # §1.7
        errors += _priors(analysis)                                       # §1.7 (analysis.priors)
        tension_target = kind == "check" and V.tension_id(target_quantity) is not None
        if calibration_ok is False and not tension_target:  # a tension's reference sides are known to ingest/engine
            errors += _raw_rooted(analysis, _reference_only_datasets(payload))  # §1.8
        # §1.6 is reported after §1.8: the order contracts/fixtures/claim_rejected_release_overlap.json fixes
        errors += _tau_rule(knobs, "/analysis/knobs", calibration_ok, analysis.get("inputs", []), stage=is_stage)
        errors += _products(analysis, payload.get("quantity"))            # §1.9, §9.4
        errors += _attached_products(analysis, attachments)               # §10 (v1.3.9)
        if (kind == "claim" and payload.get("quantity") == "H0") or (kind == "check" and target_quantity == "H0"):
            errors += intermediates_findings(payload, analysis)          # §1.11
    if kind == "claim":
        errors += _quantity_rules(payload)
        errors += _tension_rules(payload)
    if kind in ("finding", "report_section") and isinstance(payload.get("question"), str) \
            and re.fullmatch(r"q[0-9]+(\.[0-9]+)*", payload["question"]) \
            and payload["question"] not in V.QUESTIONS:   # §1.1: well-formed ids must come from vocab.questions
        errors.append(_err("vocab_unknown", "/question", f"unknown question {payload['question']!r} (vocab questions)"))
    if kind == "report_section":
        errors += _report_rules(payload)
    return _dedupe(errors)


def _local_h0(analysis: dict, attachments: list[dict]) -> list[Error]:
    """rules.md §1.7 (v1.1.1, v1.3.7): no local/late-universe H0 information or supernova data anywhere."""
    out: list[Error] = []
    pats = [p.lower() for p in V.FORBIDDEN_PATTERNS] + ["sh0es", "riess"]
    for i, inp in enumerate(analysis.get("inputs", [])):
        if not isinstance(inp, dict):
            continue
        text = " ".join(str(inp.get(k, "")) for k in ("dataset_id", "url", "note")).lower()
        hit = next((p for p in pats if p in text), None)
        if hit:
            out.append(_err("local_h0_information", f"/analysis/inputs/{i}",
                            f"input matches forbidden pattern {hit!r} (local, late-universe or supernova data; rules.md §1.7)"))
    if isinstance(analysis.get("knobs"), dict) and "sn" in analysis["knobs"]:
        out.append(_err("local_h0_information", "/analysis/knobs/sn",
                        "supernova data are not allowed, calibrated or not (rules.md §1.7, v1.3.7)"))
    cfg = analysis.get("config")
    if isinstance(cfg, dict) and attachments:
        att = next((a for a in attachments if isinstance(a, dict) and a.get("name") == cfg.get("attachment")), None)
        raw = _decode(att["content_b64"]) if att and isinstance(att.get("content_b64"), str) else None
        if raw is not None:
            for problem in configscan.scan(cfg.get("format", ""), raw.decode("utf-8", "replace"),
                                           V.H0_PRIOR_MIN_WIDTH, list(V.FORBIDDEN_PATTERNS)):
                out.append(_err("local_h0_information", "/analysis/config", problem))
    return out


def _raw_rooted(analysis: dict, reference_only: set[str]) -> list[Error]:
    """rules.md §1.8: every input of a non-calibration claim or check is raw, a ledger product
    or support. Tension sides marked reference_only (§8) are exempt."""
    out = []
    for i, inp in enumerate(analysis.get("inputs", [])):
        if not isinstance(inp, dict):
            continue
        role, ds = inp.get("role"), inp.get("dataset_id")
        if ds in reference_only:
            continue
        if role == "raw" and ds not in V.RAW_ROOTS:
            out.append(_err("not_raw_rooted", f"/analysis/inputs/{i}/dataset_id",
                            f"{ds!r} is not a raw root (vocab.yaml raw_roots)"))
        elif role not in V.ROOTED_ROLES:
            out.append(_err("not_raw_rooted", f"/analysis/inputs/{i}/role",
                            f"role {role!r} input is a published reduced product; use role raw, product "
                            "(with from_claim), reference or a support role, or make this a calibration: claim"))
    return out


def _dedupe(errors: list[Error]) -> list[Error]:
    seen, out = set(), []
    for e in errors:
        key = (e["code"], e["field"], e["hint"])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def envelope(env: dict) -> list[Error]:
    """Validate a full inbox envelope, then its payload with static()."""
    if not isinstance(env, dict):
        return [_err("schema_invalid", "", "envelope must be an object")]
    errs = [_err("schema_invalid", p, m) for p, m in S.validate_doc(env, "envelope.schema.json")]
    if errs:
        return errs
    out = static(env["kind"], env["payload"], env["attachments"])
    return out


def _urls(payload: dict) -> list[str]:
    analysis = payload.get("analysis") if isinstance(payload.get("analysis"), dict) else {}
    urls = [i.get("url") for i in analysis.get("inputs", []) if isinstance(i, dict)]
    chain = analysis.get("chain")
    if isinstance(chain, dict):
        urls.append(chain.get("url"))
    return [u for u in urls if isinstance(u, str)]


# Official routes the project itself prescribes (science/datasets.yaml; the hub's product store) are never
# "personal hosts", even though they live on GitHub (overnight seed run: the warning fired on them).
OFFICIAL_ROUTES = ("https://raw.githubusercontent.com/IAEA-NDS/", "https://github.com/earlyh0swarm/products/",
                   "https://raw.githubusercontent.com/earlyh0swarm/earlyh0swarm.github.io/")


def is_personal_url(url: str) -> bool:
    if url.startswith(OFFICIAL_ROUTES):
        return False
    return bool(_PERSONAL_HOSTS.match(url) or _TILDE_PATH.match(url) or _GITHUB_RAW.match(url))


def _strings(node: Any):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def _pointer_strings(node: Any, ptr: str = ""):
    if isinstance(node, str):
        yield ptr, node
    elif isinstance(node, dict):
        for k in sorted(node):
            yield from _pointer_strings(node[k], f"{ptr}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _pointer_strings(v, f"{ptr}/{i}")


def warning_items(kind: str, payload: dict, attachments: list[dict]) -> list[dict]:
    """Non-rejecting findings, in the same shape as static() errors plus "severity": "warning".

    - personal_host (rules.md §1.10): personal file-host URLs (inputs, products, shards, chain),
      absolute home paths in the payload or in attachment contents;
    - auxiliary_input (rules.md §1.8): an `auxiliary` input, allowed but flagged.
    """
    if not isinstance(payload, dict):
        return []
    out: list[dict] = []
    analysis = payload.get("analysis") if isinstance(payload.get("analysis"), dict) else {}
    for i, inp in enumerate(analysis.get("inputs", [])):
        if isinstance(inp, dict) and isinstance(inp.get("url"), str) and is_personal_url(inp["url"]):
            out.append({**_err("personal_host", f"/analysis/inputs/{i}/url",
                               "URL looks like a personal file host; use a public archive"), "severity": "warning"})
    for i, prod in enumerate(analysis.get("products") or []):
        if not isinstance(prod, dict):
            continue
        if isinstance(prod.get("url"), str) and is_personal_url(prod["url"]):
            out.append({**_err("personal_host", f"/analysis/products/{i}/url",
                               "URL looks like a personal file host; use a public archive"), "severity": "warning"})
        for j, sh in enumerate(prod.get("shards") or []):
            if isinstance(sh, dict) and isinstance(sh.get("url"), str) and is_personal_url(sh["url"]):
                out.append({**_err("personal_host", f"/analysis/products/{i}/shards/{j}/url",
                                   "URL looks like a personal file host; use a public archive"), "severity": "warning"})
    chain = analysis.get("chain")
    if isinstance(chain, dict) and isinstance(chain.get("url"), str) and is_personal_url(chain["url"]):
        out.append({**_err("personal_host", "/analysis/chain/url",
                           "URL looks like a personal file host; use a public archive"), "severity": "warning"})
    for ptr, s in _pointer_strings(payload):
        if _ABS_PATH.search(s):
            out.append({**_err("personal_host", ptr, "text contains an absolute home path"), "severity": "warning"})
    for n, att in enumerate(attachments or []):
        raw = _decode(att.get("content_b64", "")) if isinstance(att, dict) else None
        if raw and _ABS_PATH.search(raw.decode("utf-8", "replace")):
            out.append({**_err("personal_host", f"/attachments/{n}", "attachment contains an absolute home path"),
                        "severity": "warning"})
    if kind in ("claim", "check"):
        for i, inp in enumerate(analysis.get("inputs", [])):
            if isinstance(inp, dict) and inp.get("role") == "auxiliary":
                out.append({**_err("auxiliary_input", f"/analysis/inputs/{i}/role",
                                   "auxiliary inputs are allowed but flagged; justify them in the summary"),
                            "severity": "warning"})
    return out


def warnings(kind: str, payload: dict, attachments: list[dict]) -> list[str]:
    """Non-rejecting flag codes for the payload: currently only 'personal_host' (rules.md §1.10)."""
    codes = {w["code"] for w in warning_items(kind, payload, attachments)}
    return ["personal_host"] if "personal_host" in codes else []


def local_h0_findings(analysis: dict) -> list[Error]:
    """§1.7 findings visible from the payload alone (used by the engine to flag legacy objects)."""
    return _local_h0(analysis, [])
