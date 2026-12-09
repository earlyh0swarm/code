"""Vocabulary (contracts/vocab.yaml, via the generated snapshot) and dataset categories.

The categories below are core's reading of rules.md §1-§2; see core/README.md.
"""
from __future__ import annotations

import json

from ._snapshot import CONTRACTS

VOCAB: dict = CONTRACTS["vocab"]

DATASETS: frozenset[str] = frozenset(VOCAB["datasets"]) | frozenset(VOCAB.get("datasets_v1_1", []))
CLASSES: tuple[str, ...] = tuple(sorted(VOCAB["classes"]))
ANCHORS: dict[str, dict] = VOCAB["anchors"]
QUANTITIES: dict[str, str] = VOCAB["quantities"]
HEADLINE_MODELS: frozenset[str] = frozenset(VOCAB["headline_models"])
H0_MOVING_KNOBS: tuple[str, ...] = tuple(VOCAB["h0_moving_knobs"])
IMPLEMENTATION_KNOBS: tuple[str, ...] = tuple(VOCAB["implementation_knobs"])
KNOB_SPEC: dict = json.loads(json.dumps(VOCAB["knobs"]))
# Knobs whose value rules.md judges with a dedicated error code instead of vocab_unknown,
# so one mistake gives one error: knobs.sn.calibration belongs to §1.7 (local_h0_information).
KNOBS_JUDGED_ELSEWHERE = {("sn", "calibration")}
FORBIDDEN_PATTERNS: tuple[str, ...] = tuple((VOCAB.get("forbidden_inputs") or {}).get("dataset_patterns", []))
H0_PRIOR_MIN_WIDTH: float = float((VOCAB.get("h0_prior") or {}).get("min_width_km_s_mpc", 40))
SN_SAMPLES: frozenset[str] = frozenset(KNOB_SPEC["sn"]["sample"])

# v1.1 (rules.md §8): raw roots, roles allowed in a raw-rooted chain, product stages
RAW_ROOTS: frozenset[str] = frozenset(d for r in VOCAB.get("raw_roots", {}).values() for d in r.get("datasets", []))
ROOTED_ROLES = frozenset({"auxiliary", "instrument_model", "product", "raw", "reference", "simulation"})
PRODUCT_TYPES: dict[str, dict] = VOCAB.get("product_types", {})

# Planck high-ell primary CMB, by release (rules.md §1.3, §2); TOD count as high-ell sources
PLANCK_HIGHL_PR3 = frozenset({"planck-pr3-maps", "planck-pr3-plik", "planck-pr3-plik-lite",
                              "planck-pr3-tod-hfi", "planck-pr3-tod-lfi"})
PLANCK_HIGHL_PR4 = frozenset({"planck-pr4-camspec", "planck-pr4-hillipop", "planck-pr4-npipe-maps",
                              "planck-pr4-npipe-tod"})
PLANCK_HIGHL = PLANCK_HIGHL_PR3 | PLANCK_HIGHL_PR4
# Ground-based primary CMB
GROUND_PRIMARY = frozenset({"act-dr6-mflike", "spt3g-d1"})
# Low-ell / tau / lensing: allowed alongside any CMB class without making it `combined`
CMB_AUX = frozenset({"act-dr6-lensing", "planck-pr3-lowl", "planck-pr4-lensing", "planck-pr4-lollipop"})


def is_lss(ds: str) -> bool:
    return ds.startswith(("desi-", "eboss-", "sdss-"))


def is_bbn(ds: str) -> bool:
    return ds.startswith(("bbn-", "exfor-")) or ds == "qso-echelle-archive"


def is_cmb(ds: str) -> bool:
    return ds.startswith(("planck-", "act-", "spt"))


def is_sn(ds: str) -> bool:
    return ds in SN_SAMPLES or ds == "sn-survey-images"


def _prefixed(quantity: str | None, prefix: str) -> str | None:
    if isinstance(quantity, str) and quantity.startswith(prefix):
        return quantity[len(prefix):]
    return None


def anchor_id(quantity: str | None) -> str | None:
    return _prefixed(quantity, "anchor:")


def product_type(quantity: str | None) -> str | None:
    """`product:<type>` -> type (rules.md §8.3)."""
    return _prefixed(quantity, "product:")


def is_calibration(quantity: str | None) -> bool:
    """`calibration:<id>` claims are exempt from the raw rule (rules.md §8.2)."""
    return _prefixed(quantity, "calibration:") is not None


# rules.md §6: required anchor_result fields
ANCHOR_FIELDS: dict[str, tuple[str, ...]] = {
    "bbn-dpg-rate": ("max_frac_dev_over_quoted_err",),
    "desi-dr1-lrg-xi": ("dalpha_ap_over_sigma", "dalpha_iso_over_sigma"),
    "planck-bandpowers": ("dH0_over_sigma", "dtheta_over_sigma", "rms_dev_over_sigma",
                          "slope_a", "slope_a_err", "slope_b", "slope_b_err"),
}
