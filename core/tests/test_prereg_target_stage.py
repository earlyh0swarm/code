"""v1.3.11: a check's prereg (target, no quantity) for a product stage needs no tau or dpg rate."""
from core import validate

KNOBS = {"cmb": {"spectra": ["TT"], "likelihood": "own"}}


def _prereg(**kw):
    p = {"kind": "prereg", "intends": "check", "config_sha256": "0" * 64, "plan": "x" * 40, "knobs": KNOBS}
    p.update(kw)
    return p


def _codes(errs):
    return [e["code"] for e in errs]


def test_relay_unknown_target_does_not_require_tau():
    errs = validate.static("prereg", _prereg(target="c0009"), [])
    assert "knobs_missing_block" not in _codes(errs)


def test_ingest_product_target_does_not_require_tau():
    errs = validate.static("prereg", _prereg(target="c0009"), [], target_quantity="product:cmb-bandpowers")
    assert "knobs_missing_block" not in _codes(errs)


def test_ingest_h0_target_still_requires_tau():
    errs = validate.static("prereg", _prereg(target="c0001"), [], target_quantity="H0")
    assert "knobs_missing_block" in _codes(errs)


def test_dh_product_needs_no_theory_consistency():
    knobs = {"bbn": {"dh_systems": ["X"], "n_eff": 3.044}, "theory": {"code": "other", "yhe": "fixed"}}
    errs = validate._consistency(knobs, "/k", "other")
    assert errs   # the rule itself still fires where it applies
    p = _prereg(target=None, quantity="product:dh-abundance")
    p["intends"] = "claim"
    p["knobs"] = knobs
    assert "neff_inconsistent" not in _codes(validate.static("prereg", p, []))
