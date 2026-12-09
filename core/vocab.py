"""Vocabulary (contracts/vocab.yaml, via the generated snapshot) and core's reading of it.

The categories below are core's reading of rules.md §1-§2 (v1.2.0); see core/README.md.
"""
from __future__ import annotations

import json

from ._snapshot import CONTRACTS, RULES_DEFAULT

VOCAB: dict = CONTRACTS["vocab"]

DATASETS: frozenset[str] = frozenset(VOCAB["datasets"]) | frozenset(VOCAB.get("datasets_v1_1", []))
CLASSES: tuple[str, ...] = tuple(sorted(VOCAB["classes"]))
RESULT_CLASSES: tuple[str, ...] = tuple(c for c in CLASSES if c != "combined")
QUANTITIES: dict[str, str] = VOCAB["quantities"]
HEADLINE_MODELS: frozenset[str] = frozenset(VOCAB["headline_models"])
H0_MOVING_KNOBS: tuple[str, ...] = tuple(VOCAB["h0_moving_knobs"])
IMPLEMENTATION_KNOBS: tuple[str, ...] = tuple(VOCAB["implementation_knobs"])
KNOB_SPEC: dict = json.loads(json.dumps(VOCAB["knobs"]))
# Knobs whose value rules.md judges with a dedicated rule instead of vocab_unknown,
# so one mistake gives one error: sn.calibration (§1.7), cmb.tau (§1.6).
KNOBS_JUDGED_ELSEWHERE = {("sn", "calibration"), ("cmb", "tau")}
SN_SAMPLES: frozenset[str] = frozenset(KNOB_SPEC["sn"]["sample"])
FORBIDDEN_PATTERNS: tuple[str, ...] = tuple((VOCAB.get("forbidden_inputs") or {}).get("dataset_patterns", []))

# v1.2 vocabularies
RAW_ROOTS: frozenset[str] = frozenset(d for r in VOCAB.get("raw_roots", {}).values() for d in r.get("datasets", []))
ROOTED_ROLES = frozenset({"auxiliary", "instrument_model", "product", "raw", "reference", "simulation"})
CLASS_ROLES = frozenset({"data", "likelihood", "product", "raw"})   # roles whose inputs decide the class (§2)
PRODUCT_TYPES: dict[str, dict] = VOCAB.get("product_types", {})
HEAVY_STAGES: dict[str, dict] = VOCAB.get("heavy_stages", {})
HEAVY_FACILITIES: frozenset[str] = frozenset(VOCAB.get("heavy_facilities", []))
CLASS_OVERLAPS: dict[str, list] = VOCAB.get("class_overlaps", {})
REQUIRED_SPLITS: dict[str, list] = VOCAB.get("required_splits", {})

# Which stages make up each class's chain (rules.md §6 chain_depth; not in vocab yet: see README).
CLASS_CHAINS: dict[str, tuple[str, ...]] = {
    "bao-early-rd": ("bao-redshifts", "bao-clustering", "bao-distances", "dh-abundance", "nuclear-rates"),
    "cmb-lensing": ("cmb-maps", "cmb-lensing-reconstruction", "cmb-lensing-spectrum", "cmb-lensing-likelihood"),
    "ground-cmb": ("cmb-maps", "cmb-bandpowers", "cmb-likelihood"),
    "planck": ("cmb-maps", "cmb-bandpowers", "cmb-likelihood"),
    "rd-free": ("bao-redshifts", "bao-clustering"),
}
# The class a product claim of each stage belongs to (one need per product: rules.md §9.3).
STAGE_HOME: dict[str, str] = {
    "bao-clustering": "bao-early-rd", "bao-distances": "bao-early-rd", "bao-redshifts": "bao-early-rd",
    "cmb-bandpowers": "planck", "cmb-likelihood": "planck", "cmb-maps": "planck",
    "cmb-lensing-likelihood": "cmb-lensing", "cmb-lensing-reconstruction": "cmb-lensing",
    "cmb-lensing-spectrum": "cmb-lensing", "dh-abundance": "bao-early-rd", "nuclear-rates": "bao-early-rd",
    "sn-distances": "bao-early-rd", "sn-photometry": "bao-early-rd",
}
PRIMARY_CMB_STAGES = frozenset({"cmb-bandpowers", "cmb-likelihood", "cmb-maps"})

# Planck high-ell primary CMB, by release (rules.md §1.3, §2); TOD count as high-ell sources
PLANCK_HIGHL_PR3 = frozenset({"planck-pr3-maps", "planck-pr3-plik", "planck-pr3-plik-lite",
                              "planck-pr3-tod-hfi", "planck-pr3-tod-lfi"})
PLANCK_HIGHL_PR4 = frozenset({"planck-pr4-camspec", "planck-pr4-hillipop", "planck-pr4-npipe-maps",
                              "planck-pr4-npipe-tod"})
PLANCK_HIGHL = PLANCK_HIGHL_PR3 | PLANCK_HIGHL_PR4
GROUND_PRIMARY = frozenset({"act-dr6-mflike", "spt3g-d1"})
LENSING_DATASETS = frozenset({"act-dr6-lensing", "planck-pr4-lensing"})

# Numbers static validation needs (it has no config argument): the shipped rules_v1.yaml.
STORAGE: dict = RULES_DEFAULT.get("storage", {})
H0_PRIOR_MIN_WIDTH: float = float((RULES_DEFAULT.get("h0_prior") or {}).get("min_width_km_s_mpc", 40))


def is_lss(ds: str) -> bool:
    return ds.startswith(("desi-", "eboss-", "sdss-"))


def is_bbn(ds: str) -> bool:
    return ds.startswith(("bbn-", "exfor-", "qso-"))


def is_cmb(ds: str) -> bool:
    return ds.startswith(("planck-", "act-", "spt"))


def is_sn(ds: str) -> bool:
    return ds in SN_SAMPLES or ds == "sn-survey-images"


def dataset_signal(ds: str) -> str | None:
    """The class signal of a class-deciding input (rules.md §2), or None (τ/low-ell, support data)."""
    if ds in PLANCK_HIGHL:
        return "planck"
    if ds in GROUND_PRIMARY:
        return "ground"
    if ds in LENSING_DATASETS:
        return "lensing"
    if is_lss(ds):
        return "lss"
    if is_bbn(ds):
        return "bbn"
    if is_sn(ds):
        return "sn"
    return None


def stage_signal(ptype: str) -> str | None:
    if ptype.startswith("cmb-lensing-"):
        return "lensing"
    if ptype in PRIMARY_CMB_STAGES:
        return "primary"  # planck or ground, decided by the product's raw roots
    if ptype.startswith("bao-"):
        return "lss"
    if ptype in ("dh-abundance", "nuclear-rates"):
        return "bbn"
    if ptype.startswith("sn-"):
        return "sn"
    return None


def _prefixed(quantity: str | None, prefix: str) -> str | None:
    if isinstance(quantity, str) and quantity.startswith(prefix):
        return quantity[len(prefix):]
    return None


def product_type(quantity: str | None) -> str | None:
    """`product:<type>` -> type (rules.md §5)."""
    return _prefixed(quantity, "product:")


def tension_id(quantity: str | None) -> str | None:
    """`tension:<id>` -> id (rules.md §8)."""
    return _prefixed(quantity, "tension:")


def is_calibration(quantity: str | None) -> bool:
    """`calibration:<id>` claims are exempt from raw-rooting (rules.md §1.8)."""
    return _prefixed(quantity, "calibration:") is not None


def is_result(quantity: str | None) -> bool:
    """H0 or an intermediate: the claims that make up class rows."""
    return isinstance(quantity, str) and quantity in QUANTITIES


def split_classes(split_id: str | None) -> list[str]:
    return sorted(c for c, splits in REQUIRED_SPLITS.items() if split_id in (splits or []))
