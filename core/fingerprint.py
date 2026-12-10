"""Fingerprints, overlap, independence and derived class (rules.md §2). Pure."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from . import vocab as V

Overlap = Literal["identical", "same-data", "nested", "disjoint"]
Independence = Literal["none", "implementation", "analysis"]

_OVERLAP_ROLES = ("data", "likelihood", "product", "raw")
_MISSING = object()


# --------------------------------------------------------------------------- canonical form
def normalize(value: Any) -> Any:
    """Canonical form used for fingerprints and knob comparison.

    - dict keys sorted (by json.dumps); values normalized recursively
    - strings: surrounding whitespace stripped, inner runs collapsed to one space
    - integral floats become ints (67.0 == 67)
    - lists made only of strings are sorted and de-duplicated (order carries no meaning,
      e.g. cmb.spectra, bao.tracers); other lists keep their order (e.g. [lmin, lmax])
    """
    if isinstance(value, dict):
        return {str(k): normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        items = [normalize(v) for v in value]
        if items and all(isinstance(v, str) for v in items):
            return sorted(set(items))
        return items
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else value
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        normalize(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


# --------------------------------------------------------------------------- helpers
def _inputs(analysis: dict) -> list[dict]:
    inp = analysis.get("inputs") if isinstance(analysis, dict) else None
    return [i for i in inp if isinstance(i, dict)] if isinstance(inp, list) else []


def dataset_ids(analysis: dict) -> set[str]:
    return {i["dataset_id"] for i in _inputs(analysis) if isinstance(i.get("dataset_id"), str)}


def data_set(analysis: dict) -> frozenset[str]:
    """sha256s of inputs with role data, likelihood, raw or product (the overlap set; v1.1 adds raw/product)."""
    return frozenset(
        i["sha256"] for i in _inputs(analysis)
        if i.get("role") in _OVERLAP_ROLES and isinstance(i.get("sha256"), str)
    )


def knob(analysis: dict, path: str) -> Any:
    """Look up a dotted knob path; `likelihood_impl` lives on the analysis itself."""
    if path == "likelihood_impl":
        return analysis.get("likelihood_impl", _MISSING)
    node: Any = analysis.get("knobs", {})
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _same(a: Any, b: Any) -> bool:
    if a is _MISSING or b is _MISSING:
        return a is b
    return canonical_json(a) == canonical_json(b)


def differing_knobs(a: dict, b: dict, paths: tuple[str, ...]) -> list[str]:
    return [p for p in paths if not _same(knob(a, p), knob(b, p))]


# --------------------------------------------------------------------------- public API
def fingerprint(analysis: dict, config_bytes: bytes) -> str:
    """sha256 of canonical {sorted input sha256s, knobs, model, likelihood_impl}.

    Theory and sampler codes are inside `knobs`. `config_bytes` is accepted for
    interface compatibility but deliberately NOT hashed: rules.md §2 excludes it, and
    hashing it would let a whitespace edit mint a new fingerprint.
    """
    del config_bytes
    body = {
        "inputs": sorted({i["sha256"] for i in _inputs(analysis) if isinstance(i.get("sha256"), str)}),
        "knobs": analysis.get("knobs", {}),
        "likelihood_impl": analysis.get("likelihood_impl"),
        "model": analysis.get("model"),
    }
    return hashlib.sha256(canonical_json(body)).hexdigest()


_IDENTICAL_KEYS = ("likelihood_impl", "cmb.likelihood", "bao.template", "bbn.rates")


def overlap(a: dict, b: dict) -> Overlap:
    sa, sb = data_set(a), data_set(b)
    if sa == sb:
        if differing_knobs(a, b, _IDENTICAL_KEYS) or differing_knobs(a, b, V.H0_MOVING_KNOBS):
            return "same-data"
        return "identical"
    if sa < sb or sb < sa:
        return "nested"
    return "disjoint"


def independence(a: dict, b: dict) -> Independence:
    if data_set(a) != data_set(b) or differing_knobs(a, b, V.H0_MOVING_KNOBS):
        return "analysis"
    if differing_knobs(a, b, V.IMPLEMENTATION_KNOBS):
        return "implementation"
    # v1.3.19: "other" means the author's own code. Two own codes are different implementations
    # (a check from the claim's own token never counts, so this cannot pair a producer with itself).
    if any(knob(a, p) == "other" and knob(b, p) == "other" for p in V.IMPLEMENTATION_KNOBS):
        return "implementation"
    return "none"


def class_from_signals(signals: set[str], rd_source: Any = None) -> str:
    """rules.md §2 precedence over the class signals of a chain's likelihood-level inputs.

    Signals: planck, ground (primary CMB), lensing, lss, bbn. TOD or maps that only
    feed a lensing reconstruction never become a primary-CMB signal (the engine stops at the
    lensing product), so they cannot make a lensing claim `planck`.
    """
    primary = signals & {"planck", "ground"}
    if "lensing" in signals and not primary:
        return "cmb-lensing"            # lensing + BBN omega_b + uncalibrated BAO shape
    if "planck" in signals:
        return "combined" if signals - {"planck"} else "planck"
    if "ground" in signals:
        return "combined" if signals - {"ground"} else "ground-cmb"
    if "lss" in signals:
        return "bao-early-rd" if ("bbn" in signals or rd_source is not None) else "rd-free"
    if "bbn" in signals:
        return "bao-early-rd"           # BBN leg (omega_b)
    return "combined"


def input_signals(analysis: dict) -> set[str]:
    """Signals of an analysis's own class-deciding, non-product inputs."""
    out = set()
    for i in _inputs(analysis):
        if i.get("role") in V.CLASS_ROLES and i.get("role") != "product" and isinstance(i.get("dataset_id"), str):
            sig = V.dataset_signal(i["dataset_id"])
            if sig:
                out.add(sig)
    return out


def derived_class(analysis: dict) -> str:
    """Class from the analysis's own inputs. The engine adds the signals of product and
    depends_on claims in the chain (see rules.evaluate); this is the single-object view."""
    return class_from_signals(input_signals(analysis), (analysis.get("knobs") or {}).get("rd_source"))
