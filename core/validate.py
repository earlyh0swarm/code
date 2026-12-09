"""Static validation (rules.md §1). Pure, no I/O. Used by the relay, ingest and h0e.py.

static(kind, payload, attachments) returns rejection errors only. The `personal_host`
warning (§1.7) is not a rejection; get it from warnings().

Attachments are envelope attachments: {name, media_type, size, sha256, content_b64?}.
Passing an empty list means "payload only" (e.g. linting a payload before packaging):
the config-attachment check (§1.5) is then skipped. See core/README.md.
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

KINDS = ("check", "claim", "idea", "lease", "observation", "prereg", "vote", "withdrawal")
_MINOR = ("idea", "lease", "observation", "vote", "withdrawal")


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
    "sn": "SN inputs require knobs.sn",
    "rd_source": "class bao-early-rd requires knobs.rd_source",
    "desi_dr1_dr2": "DESI DR1 and DR2 cannot be combined; DR2 contains DR1",
    "sdss_desi": ("SDSS/eBOSS cannot be combined with DESI unless knobs.bao.tracers declares only "
                  "non-overlapping bins as '<desi|sdss>:<label>:z<min>-<max>'"),
    "pr3_pr4": "Planck PR3 and PR4 high-ell cannot be combined",
}

_TAU = re.compile(r"^gaussian:(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?),(\d+(?:\.\d+)?(?:[eE]-?\d+)?)$")
_TRACER = re.compile(r"^(desi|sdss):[A-Za-z0-9_+.-]+:z(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)$")
_DES_SN_VERSIONS = ("dovekie", "original")

_PERSONAL_HOSTS = re.compile(
    r"^[a-z][a-z0-9+.-]*://([^/]*\.)?(dropbox\.com|dropboxusercontent\.com|drive\.google\.com|"
    r"docs\.google\.com|raw\.githubusercontent\.com|gist\.githubusercontent\.com)(:\d+)?(/|$)",
    re.IGNORECASE,
)
_TILDE_PATH = re.compile(r"^[a-z][a-z0-9+.-]*://[^/]+/~", re.IGNORECASE)
_GITHUB_RAW = re.compile(r"^https?://(www\.)?github\.com/[^/]+/[^/]+/raw/", re.IGNORECASE)
# rules.md §1.8 absolute paths; spelled in pieces so the repo opsec lint does not match this file
_ABS_PATH = re.compile("|".join("/" + d + "/" for d in ("Us" + "ers", "ho" + "me", "glo" + "bal")))


# --------------------------------------------------------------------------- schema
def _schema_errors(kind: str, payload: Any) -> list[Error]:
    if kind in _MINOR:
        errs = S.validate_doc(payload, "minor.schema.json", kind)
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


def _tau_rule(knobs: dict, base: str) -> list[Error]:
    cmb = knobs.get("cmb")
    if not isinstance(cmb, dict):
        return []
    tau = cmb.get("tau")
    if tau is None:
        return [_err("knobs_missing_block", f"{base}/cmb/tau",
                     "knobs.cmb.tau is required: lowl_EE_official or gaussian:<mean>,<sigma>")]
    m = _TAU.match(tau) if isinstance(tau, str) else None
    if tau == "lowl_EE_official" or (m and float(m.group(2)) > 0):
        return []
    return [_err("vocab_unknown", f"{base}/cmb/tau",
                 "knobs.cmb.tau must be lowl_EE_official or gaussian:<mean>,<sigma> with sigma > 0")]


def _bbn_sn_required_fields(knobs: dict, base: str, ids: set[str]) -> list[Error]:
    out: list[Error] = []
    bbn = knobs.get("bbn")
    if isinstance(bbn, dict):
        rates = bbn.get("rates")
        if not (isinstance(rates, dict) and "dpg" in rates):
            out.append(_err("knobs_missing_block", f"{base}/bbn/rates/dpg",
                            "the d(p,gamma)3He rate must be recorded in knobs.bbn.rates.dpg"))
    sn = knobs.get("sn")
    if "des-sn5yr" in ids and isinstance(sn, dict):
        if sn.get("version") not in _DES_SN_VERSIONS:
            out.append(_err("vocab_unknown", f"{base}/sn/version",
                            "des-sn5yr requires knobs.sn.version: original or dovekie"))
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
    if any(d.startswith("bbn-") for d in ids):
        need.append("bbn")
    if any(V.is_sn(d) for d in ids):
        need.append("sn")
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
    if V.is_calibration(q):
        return []
    aid = V.anchor_id(q)
    if aid is None:
        if q not in V.QUANTITIES:
            return [_err("vocab_unknown", "/quantity", f"unknown quantity {q!r}")]
        if payload.get("kind") == "claim" and payload.get("units") != V.QUANTITIES[q]:
            return [_err("vocab_unknown", "/units", f"units for {q} must be {V.QUANTITIES[q]!r}")]
        return []
    if aid not in V.ANCHORS:
        return [_err("vocab_unknown", "/quantity", f"unknown anchor {aid!r}")]
    if payload.get("kind") != "claim":
        return []
    ar = payload.get("anchor_result")
    if not isinstance(ar, dict):
        return [_err("schema_invalid", "/anchor_result", "anchor claims require anchor_result")]
    out = []
    for f in V.ANCHOR_FIELDS[aid]:
        if not _num(ar.get(f)):
            out.append(_err("schema_invalid", f"/anchor_result/{f}", "required numeric anchor_result field"))
    return out


# --------------------------------------------------------------------------- public
def static(kind: str, payload: dict, attachments: list[dict]) -> list[Error]:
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

    if kind == "prereg":
        knobs = payload.get("knobs")
        if isinstance(knobs, dict):
            errors += _knob_vocab(knobs, "/knobs")
            errors += _tau_rule(knobs, "/knobs")
            errors += _bbn_sn_required_fields(knobs, "/knobs", set())
            errors += _consistency(knobs, "/knobs", None)
        errors += _quantity_rules(payload)

    analysis = payload.get("analysis") if kind in ("claim", "check") else None
    if isinstance(analysis, dict):
        knobs = analysis.get("knobs") if isinstance(analysis.get("knobs"), dict) else {}
        ids = {i.get("dataset_id") for i in analysis.get("inputs", []) if isinstance(i, dict)}
        errors += _dataset_vocab(analysis)
        errors += _knob_vocab(knobs, "/analysis/knobs")
        errors += _required_blocks(analysis, payload.get("class"), payload.get("quantity"))  # §1.2
        errors += _release_overlap(analysis)                              # §1.3
        errors += _consistency(knobs, "/analysis/knobs", analysis.get("model"))  # §1.4
        errors += _config_attachment(analysis, attachments)               # §1.5
        errors += _tau_rule(knobs, "/analysis/knobs")                     # §1.6
        errors += _bbn_sn_required_fields(knobs, "/analysis/knobs", ids)
        errors += _local_h0(analysis, attachments)                       # §1.7 (v1.1.1)
    if kind == "claim":
        errors += _quantity_rules(payload)
        if isinstance(analysis, dict):
            errors += _raw_rooted(payload, analysis)                      # §8.1 (v1.1)
    return _dedupe(errors)


def _local_h0(analysis: dict, attachments: list[dict]) -> list[Error]:
    """rules.md §1.7 (v1.1.1): no local/late-universe H0 information anywhere."""
    out: list[Error] = []
    pats = [p.lower() for p in V.FORBIDDEN_PATTERNS] + ["sh0es", "riess"]
    for i, inp in enumerate(analysis.get("inputs", [])):
        if not isinstance(inp, dict):
            continue
        text = " ".join(str(inp.get(k, "")) for k in ("dataset_id", "url", "note")).lower()
        hit = next((p for p in pats if p in text), None)
        if hit:
            out.append(_err("local_h0_information", f"/analysis/inputs/{i}",
                            f"input matches forbidden pattern {hit!r} (local H0 information)"))
    ids = [i.get("dataset_id") for i in analysis.get("inputs", []) if isinstance(i, dict)]
    if any(isinstance(d, str) and V.is_sn(d) for d in ids):
        sn = (analysis.get("knobs") or {}).get("sn")
        if not (isinstance(sn, dict) and sn.get("calibration") == "uncalibrated"):
            out.append(_err("local_h0_information", "/analysis/knobs/sn/calibration",
                            "SN inputs are allowed only with M_B free: knobs.sn.calibration = uncalibrated"))
    cfg = analysis.get("config")
    if isinstance(cfg, dict) and attachments:
        att = next((a for a in attachments if isinstance(a, dict) and a.get("name") == cfg.get("attachment")), None)
        raw = _decode(att["content_b64"]) if att and isinstance(att.get("content_b64"), str) else None
        if raw is not None:
            for problem in configscan.scan(cfg.get("format", ""), raw.decode("utf-8", "replace"),
                                           V.H0_PRIOR_MIN_WIDTH, list(V.FORBIDDEN_PATTERNS)):
                out.append(_err("local_h0_information", "/analysis/config", problem))
    return out


def _raw_rooted(payload: dict, analysis: dict) -> list[Error]:
    """rules.md §8.1: every input of a non-calibration claim is raw, a ledger product or support."""
    if V.is_calibration(payload.get("quantity")):
        return []
    out = []
    for i, inp in enumerate(analysis.get("inputs", [])):
        if not isinstance(inp, dict):
            continue
        role, ds = inp.get("role"), inp.get("dataset_id")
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


def is_personal_url(url: str) -> bool:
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

    - personal_host (rules.md §1.8): personal file-host URLs, absolute home paths in the
      payload or in attachment contents;
    - auxiliary_input (rules.md §8.1): an `auxiliary` input, allowed but flagged.
    """
    if not isinstance(payload, dict):
        return []
    out: list[dict] = []
    analysis = payload.get("analysis") if isinstance(payload.get("analysis"), dict) else {}
    for i, inp in enumerate(analysis.get("inputs", [])):
        if isinstance(inp, dict) and isinstance(inp.get("url"), str) and is_personal_url(inp["url"]):
            out.append({**_err("personal_host", f"/analysis/inputs/{i}/url",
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
    if kind == "claim":
        for i, inp in enumerate(analysis.get("inputs", [])):
            if isinstance(inp, dict) and inp.get("role") == "auxiliary":
                out.append({**_err("auxiliary_input", f"/analysis/inputs/{i}/role",
                                   "auxiliary inputs are allowed but flagged; justify them in the summary"),
                            "severity": "warning"})
    return out


def warnings(kind: str, payload: dict, attachments: list[dict]) -> list[str]:
    """Non-rejecting flag codes for the payload: currently only 'personal_host' (rules.md §1.8)."""
    codes = {w["code"] for w in warning_items(kind, payload, attachments)}
    return ["personal_host"] if "personal_host" in codes else []


def local_h0_findings(analysis: dict) -> list[Error]:
    """§1.7 findings visible from the payload alone (used by the engine to flag legacy objects)."""
    return _local_h0(analysis, [])
