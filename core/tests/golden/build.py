"""Generate the golden cases in core/tests/golden/.

    python -m core.tests.golden.build            # (re)write every case
    python -m core.tests.golden.build --check    # verify files match (no writes)

Each rules case directory holds (api.md §6):
  objects.jsonl, reruns.json, expected_status.json  — the contract layout
  case.json      — description, `now`, optional meta/recipe/previous_status
  expect.json    — HAND-WRITTEN assertions (dotted paths into the status; "needs" = ordered
                   need ids). build.py refuses to write expected_status.json unless these hold,
                   so the full snapshot is never blessed blindly.
  expected_needs.json — written when the case asserts on needs.

Static cases live in static/<name>.json: {kind, payload, attachments, expected_errors,
expected_warnings}; expected_errors are hand-written (code + field).
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import pathlib
import sys

from core import rules, validate
from core.tests.golden.factory import (BAO, BBN, CHECK0, CLAIM0, Ledger, at, bao_bbn, bao_rdcmb, calibration, combined,
                                       from_claim, generic, ground, inp, planck, product, rdfree, sha, tok)

HERE = pathlib.Path(__file__).resolve().parent
A, B, C, D, E, F = (tok(x) for x in "ABCDEF")
CASES: dict = {}
STATIC: dict = {}


def case(fn):
    CASES[fn.__name__] = fn
    return fn


# planck check variants against a claim at 67.31 +/- 0.54 (see README for the arithmetic)
def ident(v): return planck(v, 0.55, knobs__theory__code="CLASS")                    # thr 0.0658
def samedata(v): return planck(v, 0.54, knobs__cmb__ell_ranges={"TT": [30, 2000], "TE": [30, 1996], "EE": [30, 1996]})  # thr 0.27
def nested(v):
    a = planck(v, 0.50)
    a["inputs"].append(inp("planck-pr3-tod-lfi", "raw"))  # HFI+LFI strictly contains HFI
    return a                                                                          # thr 0.408
def disjoint(v):
    a = planck(v, 0.55, knobs__cmb__likelihood="npipe-own")
    a["inputs"][0] = inp("planck-pr4-npipe-tod", "raw")
    return a                                                                          # thr 1.541


def _overlap_case(variant, value, agrees, kind):
    L = Ledger()
    c = L.claim(A, 1, planck())
    k = L.check(B, 2, c, variant(value))
    return L, 10, {
        f"checks.{k}.overlap": kind, f"checks.{k}.agrees": agrees, f"checks.{k}.counted": True,
        f"claims.{c}.status": "unchecked" if agrees else "disputed",
        f"claims.{c}.counted_checks": [k],
    }


@case
def overlap_identical_agree(): return _overlap_case(ident, 67.35, True, "identical")
@case
def overlap_identical_disagree(): return _overlap_case(ident, 67.45, False, "identical")
@case
def overlap_same_data_agree(): return _overlap_case(samedata, 67.50, True, "same-data")
@case
def overlap_same_data_disagree(): return _overlap_case(samedata, 67.70, False, "same-data")
@case
def overlap_nested_agree(): return _overlap_case(nested, 67.00, True, "nested")
@case
def overlap_nested_disagree(): return _overlap_case(nested, 66.80, False, "nested")
@case
def overlap_disjoint_agree(): return _overlap_case(disjoint, 68.50, True, "disjoint")
@case
def overlap_disjoint_disagree(): return _overlap_case(disjoint, 69.00, False, "disjoint")


@case
def intermediates_must_all_agree():
    L = Ledger()
    c = L.claim(A, 1, planck())
    a = ident(67.33)
    a["intermediates"]["omega_b"] = {"value": 0.0228, "sigma": 0.00015}
    k = L.check(B, 2, c, a)
    return L, 10, {f"checks.{k}.agrees": False, f"checks.{k}.tolerance.kind": "identical",
                   f"claims.{c}.status": "disputed"}


@case
def replicated_and_class_representative():
    L = Ledger()
    c = L.claim(A, 1, planck())
    k1 = L.check(B, 2, c, ident(67.33))
    k2 = L.check(C, 3, c, samedata(67.40))
    return L, 10, {
        f"claims.{c}.status": "replicated", f"claims.{c}.headline_eligible": True,
        f"checks.{k1}.independence": "implementation", f"checks.{k2}.independence": "analysis",
        f"claims.{c}.counted_checks": [k1, k2],
        "classes.planck.representative": {"value": 67.31, "sigma": 0.54},
        "classes.planck.n_replicated": 1, "classes.planck.anchor_status": "missing",
        f"claims.{c}.flags": ["not_raw_anchored"],
    }


@case
def replication_needs_independent_check():
    L = Ledger()
    c = L.claim(A, 1, planck())
    k1 = L.check(B, 2, c, planck(67.32, 0.54, knobs__theory__accuracy="high"))
    k2 = L.check(C, 3, c, planck(67.30, 0.54, knobs__theory__recombination="HyRec"))
    return L, 10, {f"checks.{k1}.independence": "none", f"checks.{k2}.independence": "none",
                   f"checks.{k1}.counted": True, f"checks.{k2}.counted": True,
                   f"claims.{c}.status": "unchecked"}


@case
def sybil_duplicates_collapse():
    L = Ledger()
    c = L.claim(A, 1, planck())
    same = ident(67.33)
    k1 = L.check(B, 2, c, same)
    k2 = L.check(C, 3, c, same)
    k3 = L.check(D, 4, c, same)
    c2 = L.claim(E, 5, planck())          # copy of the claim from another token
    k4 = L.check(F, 6, c, planck(67.31))  # same fingerprint as the claim itself
    return L, 10, {
        f"checks.{k1}.counted": True, f"checks.{k2}.counted": False, f"checks.{k3}.counted": False,
        f"checks.{k4}.counted": False, f"claims.{c}.counted_checks": [k1],
        f"claims.{c}.status": "unchecked", f"claims.{c2}.flags": ["duplicate_fingerprint", "not_raw_anchored"],
        "counts.checks_counted": 1,
    }


@case
def chain_reuse_repeat_not_counted():
    L = Ledger()
    chain = {"url": "https://data.example.org/chain.txt", "sha256": sha("chain")}
    a = planck()
    a["chain"] = chain
    c = L.claim(A, 1, a)
    reuse = ident(67.31)
    reuse["chain"] = chain
    k1 = L.check(B, 2, c, reuse, check_type="repeat")
    fresh = ident(67.32)
    fresh["chain"] = {"url": "https://data.example.org/chain2.txt", "sha256": sha("chain2")}
    k2 = L.check(C, 3, c, fresh, check_type="repeat")
    return L, 10, {f"checks.{k1}.counted": False, f"checks.{k1}.agrees": True,
                   f"checks.{k2}.counted": True, f"claims.{c}.counted_checks": [k2]}


@case
def dispute_then_cleared():
    L = Ledger()
    c = L.claim(A, 1, planck())
    kd = L.check(B, 2, c, ident(67.50), outcome="disagree")
    k1 = L.check(C, 3, c, planck(67.33, 0.55, knobs__sampler__code="nautilus"))
    k2 = L.check(D, 4, c, samedata(67.40))     # analysis-independent of kd
    return L, 10, {f"checks.{kd}.agrees": False, f"checks.{kd}.counted": True,
                   f"claims.{c}.status": "replicated", f"claims.{c}.counted_checks": [kd, k1, k2]}


@case
def dispute_not_cleared_without_analysis_independence():
    L = Ledger()
    c = L.claim(A, 1, planck())
    kd = L.check(B, 2, c, ident(67.50), outcome="disagree")
    k1 = L.check(C, 3, c, planck(67.33, 0.55, knobs__sampler__code="nautilus"))
    k2 = L.check(D, 4, c, planck(67.32, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy="x"))
    return L, 10, {f"claims.{c}.status": "disputed", f"checks.{k1}.counted": True, f"checks.{k2}.counted": True}


@case
def dispute_cleared_by_withdrawal():
    L = Ledger()
    c = L.claim(A, 1, planck())
    kd = L.check(B, 2, c, ident(67.50), outcome="disagree")
    L.withdraw(B, 3, kd)
    w2 = L.withdraw(C, 4, c)  # not the author: ignored
    return L, 10, {f"checks.{kd}.counted": False, f"claims.{c}.status": "unchecked", "counts.withdrawals": 2}


@case
def post_hoc_flags():
    L = Ledger()
    ok = L.claim(A, 2, planck())
    none = L.claim(A, 3, planck(knobs__theory__accuracy="b"), prereg=False)
    a = planck(knobs__theory__accuracy="c")
    p = L.prereg(A, 3.5, a, config_sha=sha("other-config"))
    mism = L.claim(A, 4, a, prereg=False, prereg_id=p)
    a2 = planck(knobs__theory__accuracy="d")
    late = L.claim(A, 5, a2, prereg=False, prereg_id="p0099")
    p_late = L.prereg(A, 7, a2)
    late2 = L.claim(A, 6, planck(knobs__theory__accuracy="e"), prereg=False, prereg_id=p_late)
    pB = L.prereg(B, 1, a2)
    other = L.claim(A, 8, a2, prereg=False, prereg_id=pB)
    return L, 10, {
        f"claims.{ok}.flags": ["not_raw_anchored"],
        f"claims.{none}.flags": ["not_raw_anchored", "post_hoc"],
        f"claims.{mism}.flags": ["not_raw_anchored", "post_hoc"],
        f"claims.{late}.flags": ["not_raw_anchored", "post_hoc"],
        f"claims.{late2}.flags": ["not_raw_anchored", "post_hoc"],
        f"claims.{other}.flags": ["duplicate_fingerprint", "not_raw_anchored", "post_hoc"],
        "counts.claims_post_hoc": 5, "counts.claims_prereg": 2,  # + the onboarding calibration claim
    }


@case
def class_derivation():
    L = Ledger()
    L.onboard(A, 0)
    cp = L.claim(A, 1, planck(knobs__theory__accuracy="p"))
    cg = L.claim(A, 2, ground(), cls="ground-cmb")
    cb = L.claim(A, 3, bao_bbn(), cls="bao-early-rd")
    cr = L.claim(A, 4, rdfree(), cls="rd-free")
    cc = L.claim(A, 5, combined(), cls="combined")
    cm = L.claim(A, 6, combined(67.7) | {"likelihood_impl": "mixed"}, cls="planck")  # declared planck, derived combined
    cx = L.claim(A, 7, bao_rdcmb(), cls="bao-early-rd")
    return L, 10, {
        f"claims.{cp}.derived_class": "planck", f"claims.{cg}.derived_class": "ground-cmb",
        f"claims.{cb}.derived_class": "bao-early-rd", f"claims.{cr}.derived_class": "rd-free",
        f"claims.{cc}.derived_class": "combined", f"claims.{cm}.derived_class": "combined",
        f"claims.{cm}.flags": ["class_mismatch", "not_raw_anchored"],
        f"claims.{cx}.flags": ["not_raw_anchored", "rd_source_cmb"],
        "classes.ground-cmb.anchor_status": "none_defined", "classes.rd-free.anchor_status": "none_defined",
        "classes.bao-early-rd.anchor_status": "missing", "classes.combined.claims": [cc, cm],
    }


ANCHOR_OK = {"rms_dev_over_sigma": 0.08, "slope_a": 0.01, "slope_a_err": 0.02, "slope_b": -0.3,
             "slope_b_err": 0.5, "dH0_over_sigma": 0.03, "dtheta_over_sigma": -0.02}


def _anchor_analysis(value=0.03):
    a = planck(value, 0.1)
    a["knobs"]["theory"]["accuracy"] = "anchor"
    return a


def _replicated_h0(L):
    L.onboard(D, 0.5)  # anchor claimant (token D) passes the first-claim gate
    c = L.claim(A, 1, planck())
    L.check(B, 2, c, ident(67.33))
    L.check(C, 3, c, samedata(67.40))
    return c


BP_OK = {"rms_dev_over_sigma": 0.05, "slope_a": 0.01, "slope_a_err": 0.02, "slope_b": 0.1, "slope_b_err": 0.2}
MAP_OK = {"rms_frac_diff_ell_30_2000": 0.002, "null_chi2_pte": 0.4, "rms_dev_vs_reference": 0.01}
TOD = [inp("planck-pr3-tod-hfi", "raw")]


def _stage(L, token, h, ptype, inputs, metrics, *, checks=2, check_metrics=None, verified=True, level="tod"):
    """A product claim plus `checks` agreeing producer checks (one implementation-independent)."""
    c = L.claim(token, h, product(ptype, inputs, tag=token[0], metrics=metrics, level=level), quantity=f"product:{ptype}",
                units="n/a", verified=verified)
    ks = []
    for i in range(checks):
        a = product(ptype, inputs, tag=token[0] + str(i), metrics=check_metrics or metrics, level=level)
        a["knobs"]["theory"]["code"] = "CLASS" if i == 0 else "CAMB"
        a["knobs"]["theory"]["accuracy"] = f"producer-{i}"
        ks.append(L.check(tok("VW"[i]), h + 0.2 * (i + 1), c, a, verified=verified))
    return c, ks


def _replicated_h0(L):
    c = L.claim(A, 1, planck())
    L.check(B, 2, c, ident(67.33))
    L.check(C, 3, c, samedata(67.40))
    return c


@case
def anchor_stage_pending_keeps_flag():
    L = Ledger()
    c = _replicated_h0(L)
    bp, _ = _stage(L, D, 4, "cmb-bandpowers", TOD, BP_OK, checks=0)
    return L, 10, {"classes.planck.anchor_status": "pending", f"claims.{c}.flags": ["not_raw_anchored"],
                   f"claims.{bp}.status": "unchecked", f"claims.{bp}.derived_class": "planck",
                   "classes.planck.claims": [c], f"claims.{c}.headline_eligible": True}


@case
def anchor_stage_replicated_removes_flag():
    L = Ledger()
    c = _replicated_h0(L)
    bp, ks = _stage(L, D, 4, "cmb-bandpowers", TOD, BP_OK)
    return L, 10, {"classes.planck.anchor_status": "replicated", f"claims.{bp}.status": "replicated",
                   f"checks.{ks[0]}.tolerance.kind": "stage:cmb-bandpowers",
                   f"claims.{c}.flags": [], f"claims.{bp}.headline_eligible": False,
                   "classes.bao-early-rd.anchor_status": "missing"}


@case
def anchor_legacy_claim_not_counted_in_v11():
    L = Ledger()
    c = _replicated_h0(L)
    ok = {"rms_dev_over_sigma": 0.08, "slope_a": 0.01, "slope_a_err": 0.02, "slope_b": -0.3,
          "slope_b_err": 0.5, "dH0_over_sigma": 0.03, "dtheta_over_sigma": -0.02}
    a = calibration(0.03, 0.1, level="maps", knobs__theory__accuracy="anchor")
    a["inputs"] = [inp("planck-pr3-maps"), inp("planck-pr3-plik", "likelihood")]
    an = L.claim(D, 4, a, quantity="anchor:planck-bandpowers", units="sigma", anchor_result=ok)
    for i, t in enumerate((E, F)):
        b = calibration(0.03 + 0.002 * (i + 1), 0.1, level="maps", knobs__theory__accuracy="anchor")
        b["inputs"] = a["inputs"]
        b["knobs"]["theory"]["code" if i == 0 else "accuracy"] = "CLASS" if i == 0 else "x"
        L.check(t, 5 + i, an, b)
    return L, 10, {f"claims.{an}.status": "replicated", f"claims.{an}.flags": ["not_raw_rooted"],
                   "classes.planck.anchor_status": "pending", f"claims.{c}.flags": ["not_raw_anchored"]}


@case
def v11_raw_rooted_chain_is_eligible():
    """TOD -> cmb-maps (heavy stage, no rerun) -> cmb-bandpowers -> H0, every stage replicated."""
    L = Ledger()
    mp, mks = _stage(L, D, 1, "cmb-maps", TOD, MAP_OK, verified=None)
    bp, _ = _stage(L, E, 2, "cmb-bandpowers", [from_claim(mp, "cmb-maps", "D")], BP_OK)
    a = planck(67.31)
    a["inputs"] = [from_claim(bp, "cmb-bandpowers", "E")]
    c = L.claim(A, 3, a)
    b1 = planck(67.33, 0.55, knobs__theory__code="CLASS")
    b1["inputs"] = a["inputs"]
    b2 = planck(67.36, 0.54, knobs__sampler__code="nautilus")
    b2["inputs"] = a["inputs"]
    L.check(B, 4, c, b1)
    L.check(C, 5, c, b2)
    return L, 10, {f"claims.{mp}.verified": None, f"claims.{mp}.status": "replicated",
                   f"checks.{mks[0]}.counted": True, f"claims.{bp}.status": "replicated",
                   f"claims.{c}.status": "replicated", f"claims.{c}.derived_class": "planck",
                   f"claims.{c}.flags": [], f"claims.{c}.headline_eligible": True,
                   "classes.planck.representative": {"value": 67.31, "sigma": 0.54},
                   "classes.planck.anchor_status": "replicated", "classes.planck.claims": [c]}


@case
def v11_unreplicated_stage_blocks_eligibility():
    L = Ledger()
    bp, _ = _stage(L, E, 2, "cmb-bandpowers", TOD, BP_OK, checks=1)
    a = planck(67.31)
    a["inputs"] = [from_claim(bp, "cmb-bandpowers", "E")]
    c = L.claim(A, 3, a)
    for i, t in enumerate((B, C)):
        b = planck(67.33, 0.55, knobs__theory__code="CLASS" if i == 0 else "CAMB", knobs__theory__accuracy=str(i))
        b["inputs"] = a["inputs"]
        L.check(t, 4 + i, c, b)
    return L, 10, {f"claims.{bp}.status": "unchecked", f"claims.{c}.status": "replicated",
                   f"claims.{c}.headline_eligible": False, "classes.planck.representative": None}


@case
def v11_stage_metrics_decide_agreement():
    L = Ledger()
    bad = dict(BP_OK, rms_dev_over_sigma=0.3)
    bp, ks = _stage(L, D, 1, "cmb-bandpowers", TOD, BP_OK, checks=1, check_metrics=bad)
    none = product("cmb-bandpowers", TOD, tag="none")
    none["knobs"]["theory"]["accuracy"] = "nometrics"
    kn = L.check(E, 3, bp, none)
    return L, 10, {f"checks.{ks[0]}.agrees": False, f"checks.{kn}.agrees": False,
                   f"claims.{bp}.status": "disputed"}


@case
def v11_heavy_stage_rerun_failure_still_blocks():
    L = Ledger()
    mp, _ = _stage(L, D, 1, "cmb-maps", TOD, MAP_OK, checks=0, verified=False)
    bp, ks = _stage(L, E, 2, "cmb-bandpowers", TOD, BP_OK, verified=None)
    return L, 10, {f"claims.{mp}.status": "pending_verification", f"claims.{bp}.status": "pending_verification",
                   f"checks.{ks[0]}.counted": False}


def _omega_b(value=0.02236, **sets):
    a = generic(value, 0.0004, [inp("qso-echelle-archive", "raw", "ob")],
                {"bbn": copy.deepcopy(BBN), "rd_source": "bbn"}, level="spectra_raw", cfg="omegab")
    for k, v in sets.items():
        node = a
        *head, last = k.split("__")
        for h in head:
            node = node[h]
        node[last] = v
    return a


def _bao_only(value=68.5, tag=""):
    return generic(value, 0.6, [inp("desi-dr1-spectra", "raw", tag)],
                   {"bao": dict(BAO, release="desi-dr1"), "rd_source": "bbn"}, level="spectra_raw", cfg="baoonly" + tag)


def _replicate(L, cid, analysis_fn, h, tokens):
    """Two counted agreeing checks: one implementation-independent, one not."""
    a1 = analysis_fn()
    a1["knobs"]["theory"]["code"] = "CLASS"
    a2 = analysis_fn()
    a2["knobs"]["theory"]["accuracy"] = "high"
    L.check(tokens[0], h + 0.2, cid, a1)
    L.check(tokens[1], h + 0.4, cid, a2)


@case
def v11_depends_on_joins_the_chain():
    """depends_on claims are part of the chain: rooted and replicated, or the result is not eligible."""
    L = Ledger()
    ob = L.claim(D, 1, _omega_b(), cls="bao-early-rd", quantity="omega_b", units="dimensionless")
    _replicate(L, ob, _omega_b, 1, (tok("V"), tok("W")))
    ob2 = L.claim(E, 2, _omega_b(0.02240, knobs__theory__accuracy="lone"), cls="bao-early-rd",
                  quantity="omega_b", units="dimensionless")           # never replicated
    ok = L.claim(A, 3, _bao_only(tag="a"), cls="bao-early-rd", depends_on=[ob])
    _replicate(L, ok, lambda: _bao_only(68.52, "a"), 3, (B, C))
    blocked = L.claim(F, 4, _bao_only(68.6, "f"), cls="bao-early-rd", depends_on=[ob2])
    _replicate(L, blocked, lambda: _bao_only(68.62, "f"), 4, (tok("G"), tok("H")))
    dangling = L.claim(tok("J"), 5, _bao_only(68.4, "j"), cls="bao-early-rd", depends_on=["c0999"])
    return L, 10, {
        f"claims.{ob}.status": "replicated", f"claims.{ok}.status": "replicated",
        f"claims.{ok}.headline_eligible": True, f"claims.{ok}.flags": ["not_raw_anchored"],
        f"claims.{blocked}.status": "replicated", f"claims.{blocked}.headline_eligible": False,
        f"claims.{dangling}.flags": ["not_raw_anchored", "not_raw_rooted"],
        "classes.bao-early-rd.representative": {"value": 68.5, "sigma": 0.6},
    }


STAGE_FAMILY = {
    "cmb": ([inp("planck-pr3-tod-hfi", "raw")], "tod", {}),
    "bao": ([inp("desi-dr1-spectra", "raw")], "spectra_raw", {}),
    "dh": ([inp("qso-echelle-archive", "raw")], "spectra_raw", {}),
    "nuclear": ([inp("exfor-dpg", "raw")], "exfor", {}),
    "sn": ([inp("sn-survey-images", "raw")], "images",
           {"sn": {"sample": "des-sn5yr", "version": "dovekie", "calibration": "uncalibrated"}}),
}
STAGE_METRICS = {  # type: (family, passing metrics, failing metrics)
    "bao-clustering": ("bao", {"dalpha_iso_over_sigma": 0.1, "dalpha_ap_over_sigma": -0.2},
                       {"dalpha_iso_over_sigma": 0.1, "dalpha_ap_over_sigma": 0.4}),
    "bao-distances": ("bao", {"dalpha_iso_over_sigma": 0.1, "dalpha_ap_over_sigma": -0.2},
                      {"dalpha_iso_over_sigma": -0.35, "dalpha_ap_over_sigma": 0.0}),
    "bao-redshifts": ("bao", {"match_fraction": 0.995, "catastrophic_fraction": 0.002},
                      {"match_fraction": 0.98, "catastrophic_fraction": 0.002}),
    "cmb-bandpowers": ("cmb", BP_OK, dict(BP_OK, slope_b=0.5)),
    "cmb-maps": ("cmb", MAP_OK, dict(MAP_OK, null_chi2_pte=0.001)),
    "dh-abundance": ("dh", {"dlog_dh_over_sigma": 0.3}, {"dlog_dh_over_sigma": -0.7}),
    "nuclear-rates": ("nuclear", {"max_frac_dev_over_quoted_err": 0.6}, {"max_frac_dev_over_quoted_err": 1.2}),
    "sn-distances": ("sn", {"median_dmag": 0.004, "scatter_mag": 0.012}, {"median_dmag": 0.02, "scatter_mag": 0.012}),
    "sn-photometry": ("sn", {"median_dmag": -0.003, "scatter_mag": 0.015}, {"median_dmag": 0.0, "scatter_mag": 0.03}),
}


@case
def v11_stage_tolerances_each_type():
    """Every product type with stage metrics: one producer check that passes, one that fails."""
    L = Ledger()
    expect = {}
    for n, (ptype, (fam, good, bad)) in enumerate(sorted(STAGE_METRICS.items())):
        inputs, level, knobs = STAGE_FAMILY[fam]
        heavy = ptype in ("bao-redshifts", "cmb-maps")
        t = tok("ABCDEFGHJ"[n])
        a = product(ptype, inputs, tag=f"{n}", metrics=good, level=level)
        a["knobs"].update(copy.deepcopy(knobs))
        c = L.claim(t, 10 * n + 1, a, quantity=f"product:{ptype}", units="n/a", verified=None if heavy else True)
        ks = []
        for i, m in enumerate((good, bad)):
            b = product(ptype, inputs, tag=f"{n}-{i}", metrics=m, level=level)
            b["knobs"].update(copy.deepcopy(knobs))
            b["knobs"]["theory"]["accuracy"] = f"producer-{i}"
            ks.append(L.check(tok("KMNPQRSTX"[n]) if i == 0 else tok("YZ0123456"[n]), 10 * n + 2 + i, c, b,
                              verified=None if heavy else True))
        expect.update({f"checks.{ks[0]}.agrees": True, f"checks.{ks[1]}.agrees": False,
                       f"checks.{ks[0]}.tolerance.kind": f"stage:{ptype}",
                       f"checks.{ks[1]}.counted": True, f"claims.{c}.status": "disputed"})
    return L, 100, expect


@case
def v111_legacy_local_h0_flag():
    """A claim ingested before v1.1.1 that carries local H0 information is flagged and never eligible."""
    L = Ledger()
    a = planck(67.9, knobs__theory__accuracy="legacy-sn")
    a["inputs"].append(inp("other", "auxiliary", "-sh0es-prior"))
    c = L.claim(A, 1, a)
    for i, t in enumerate((B, C)):
        b = copy.deepcopy(a)
        b["value"] = 67.92
        b["knobs"]["theory"]["code" if i == 0 else "accuracy"] = "CLASS" if i == 0 else "other"
        L.check(t, 2 + i, c, b)
    return L, 10, {f"claims.{c}.status": "replicated", f"claims.{c}.headline_eligible": False,
                   f"claims.{c}.flags": ["auxiliary_input", "local_h0_information", "not_raw_anchored"],
                   "classes.planck.representative": None}


@case
def v11_not_raw_rooted_and_auxiliary_flags():
    L = Ledger()
    legacy = L.claim(A, 1, calibration(67.31, knobs__theory__accuracy="legacy"))   # H0 from published likelihoods
    L.check(B, 2, legacy, calibration(67.33, 0.55, knobs__theory__code="CLASS"))
    L.check(C, 3, legacy, calibration(67.40, 0.54, knobs__cmb__ell_ranges={"TT": [30, 2000]}))
    aux = planck(67.5, knobs__theory__accuracy="aux")
    aux["inputs"].append(inp("other", "auxiliary", "-template"))
    ca = L.claim(D, 4, aux)
    bogus = planck(67.4, knobs__theory__accuracy="bogus")
    bogus["inputs"] = [from_claim(legacy, "cmb-bandpowers")]
    cb = L.claim(E, 5, bogus)
    return L, 10, {f"claims.{legacy}.status": "replicated", f"claims.{legacy}.headline_eligible": False,
                   f"claims.{legacy}.flags": ["not_raw_anchored", "not_raw_rooted"],
                   f"claims.{ca}.flags": ["auxiliary_input", "not_raw_anchored"],
                   f"claims.{cb}.flags": ["class_mismatch", "not_raw_anchored", "not_raw_rooted"],
                   f"claims.{cb}.derived_class": "combined",
                   "claims.c0001.flags": ["not_raw_rooted"], "classes.planck.claims": [legacy, ca]}


@case
def first_claim_gate_blocks():
    L = Ledger(auto_onboard=False)
    c = L.claim(A, 1, bao_bbn(), cls="bao-early-rd")
    return L, 10, {f"claims.{c}.status": "pending_verification", f"claims.{c}.verified": True}


@case
def first_claim_gate_opened_by_baseline():
    L = Ledger(auto_onboard=False)
    b = L.onboard(A, 1)
    c = L.claim(A, 2, bao_bbn(), cls="bao-early-rd")
    early = L.claim(B, 3, bao_bbn(69.0, tag="x"), cls="bao-early-rd")
    L.onboard(B, 4)                       # baseline AFTER the claim does not open the gate for it
    unver = L.claim(C, 5, calibration(knobs__theory__accuracy="u"), quantity="calibration:planck-pr3-baseline",
                    verified=None)
    c3 = L.claim(C, 6, bao_bbn(68.0, tag="y"), cls="bao-early-rd")
    return L, 10, {f"claims.{b}.status": "unchecked", f"claims.{c}.status": "unchecked",
                   f"claims.{early}.status": "pending_verification",
                   f"claims.{unver}.status": "pending_verification",
                   f"claims.{c3}.status": "pending_verification"}


@case
def first_claim_gate_opened_by_counted_check():
    L = Ledger(auto_onboard=False)
    t = L.claim(B, 1, planck())
    L.check(A, 2, t, ident(67.33))
    c = L.claim(A, 3, bao_bbn(), cls="bao-early-rd")
    return L, 10, {f"claims.{c}.status": "unchecked"}


@case
def withdrawn_superseded_compressed_extension():
    L = Ledger()
    w = L.claim(A, 1, planck(knobs__theory__accuracy="w"))
    L.withdraw(A, 2, w)
    old = L.claim(A, 3, planck(knobs__theory__accuracy="o"))
    new = L.claim(A, 4, planck(knobs__theory__accuracy="n"), supersedes=old)
    comp = planck(knobs__theory__accuracy="z", level="compressed")
    cz = L.claim(A, 5, comp, verified=None)
    ext = L.claim(A, 6, planck(knobs__theory__accuracy="e", model="LCDM+Neff"))
    fail = L.claim(A, 7, planck(knobs__theory__accuracy="f"), verified=False)
    pend = L.claim(A, 8, planck(knobs__theory__accuracy="g"), verified=None)
    return L, 10, {f"claims.{w}.status": "withdrawn", f"claims.{old}.status": "superseded",
                   f"claims.{new}.status": "unchecked", f"claims.{cz}.status": "unverifiable",
                   f"claims.{cz}.verified": False, f"claims.{cz}.flags": ["compressed", "not_raw_anchored"],
                   f"claims.{ext}.flags": ["extension_model", "not_raw_anchored"],
                   f"claims.{fail}.status": "pending_verification", f"claims.{fail}.verified": False,
                   f"claims.{pend}.verified": None, "counts.claims_active": 6,
                   "level_mix.compressed": 1, "level_mix.tod": 4, "level_mix.spectra_multifreq": 1}


@case
def non_counting_checks():
    L = Ledger()
    c = L.claim(A, 1, planck())
    kc = L.check(B, 2, c, None, check_type="critique", outcome="disagree")
    ks = L.check(A, 3, c, ident(67.33))                       # same token
    ku = L.check(C, 4, c, ident(67.33), verified=None)        # rerun pending
    kf = L.check(D, 5, c, ident(67.33), verified=False)       # rerun failed
    kt = L.check(E, 6, "c0099", ident(67.33))                 # unknown target
    kd = L.check(F, 7, c, ident(67.90), outcome="agree")      # declared agree, computed disagree, unverified
    L.reruns.pop(kd)
    return L, 10, {f"checks.{kc}.overlap": "n/a", f"checks.{kc}.counted": False, f"checks.{kc}.verified": False,
                   f"checks.{ks}.counted": False, f"checks.{ku}.verified": None, f"checks.{kf}.verified": False,
                   f"checks.{kt}.overlap": "n/a", f"checks.{kd}.agrees": False, f"checks.{kd}.counted": False,
                   f"claims.{c}.status": "unchecked", f"claims.{c}.counted_checks": [],
                   "counts.checks_critique": 1}


@case
def bao_spread_by_dpg_rate():
    L = Ledger()
    reps = []
    for i, (v, rate) in enumerate([(68.2, "LUNA2020"), (68.6, "LUNA2020"), (69.4, "Marcucci-theory")]):
        t = tok("GHJ"[i])
        L.onboard(t, i * 10)
        c = L.claim(t, i * 10 + 1, bao_bbn(v, dpg=rate, tag=str(i)), cls="bao-early-rd")
        a1 = bao_bbn(v + 0.05, dpg=rate, tag=str(i))
        a1["knobs"]["theory"]["accuracy"] = "high"
        L.check(tok("KMN"[i]), i * 10 + 2, c, a1)
        a2 = bao_bbn(v - 0.05, dpg=rate, tag=str(i))
        a2["knobs"]["bbn"]["code"] = "PRIMAT"
        L.check(tok("PQR"[i]), i * 10 + 3, c, a2)
        reps.append(c)
    rd = L.claim(tok("S"), 40, bao_rdcmb(67.0), cls="bao-early-rd", verified=True)
    return L, 50, {
        "classes.bao-early-rd.representative": {"value": 68.6, "sigma": 0.6},
        "classes.bao-early-rd.spread": {"min": 68.2, "max": 69.4, "n": 3, "by_dpg": {
            "LUNA2020": {"min": 68.2, "max": 68.6, "n": 2}, "Marcucci-theory": {"min": 69.4, "max": 69.4, "n": 1}}},
        "classes.bao-early-rd.n_replicated": 3, f"claims.{rd}.headline_eligible": False,
    }


@case
def headline_recipe_gls():
    L = Ledger()
    _replicated_h0(L)
    L.onboard(D, 10)
    cb = L.claim(D, 11, bao_bbn(68.5, 0.6), cls="bao-early-rd")
    a1 = bao_bbn(68.55, 0.6)
    a1["knobs"]["theory"]["accuracy"] = "high"
    L.check(E, 12, cb, a1)
    a2 = bao_bbn(68.45, 0.6)
    a2["knobs"]["bbn"]["code"] = "PRIMAT"
    L.check(F, 13, cb, a2)
    prev = {"classes": {"planck": {"representative": {"value": 67.31, "sigma": 0.54}}},
            "headline": {"mode": "class_table_only"}, "events": []}
    extra = {"meta": {"schema_version": "1", "rules_version": "1.0.0", "recipe": "headline-v1"},
             "recipe": {"name": "headline-v1", "correlation": {"bao-early-rd": {"planck": 0.0}}},
             "previous_status": prev}
    return L, 20, {"headline.mode": "recipe", "headline.included_classes": ["bao-early-rd", "planck"],
                   "headline.value": 67.842541, "headline.sigma": 0.401379,
                   "headline.chi2": 2.173266, "headline.pte": 0.140428,
                   "events.0.headline_before.classes.planck": {"value": 67.31, "sigma": 0.54},
                   "events.0.headline_before.classes.bao-early-rd": None,
                   "events.0.headline_after.classes.bao-early-rd": {"value": 68.5, "sigma": 0.6},
                   "events.0.headline_after.value": 67.842541}, extra


@case
def needs_ranking_with_exploration():
    L = Ledger()
    c_old = L.claim(A, 1, planck())                                   # 0 counted
    c_one = L.claim(B, 2, planck(knobs__theory__accuracy="one"))      # 1 counted
    L.check(C, 3, c_one, ident(67.33))
    c_rep = _rep_claim(L, D, 4)                                       # replicated: no need
    c_dis = L.claim(E, 7, planck(knobs__theory__accuracy="dis"))     # disputed
    L.check(F, 8, c_dis, ident(67.60))
    i1 = L.idea(A, 9, "Try HyRec vs CosmoRec", "planck")
    i2 = L.idea(B, 10, "SPT-only reanalysis")
    for t, h in ((C, 11), (D, 12), (E, 13)):
        L.vote(t, h, i2)
    L.vote(C, 14, i1)
    L.vote(C, 15, i1)  # duplicate vote from the same token counts once
    return L, 20, {"needs": [f"check:{c_old}", f"check:{c_one}", "anchor:bao-distances", f"idea:{i2}",
                             "anchor:nuclear-rates", "anchor:cmb-bandpowers", "claim:bao-early-rd",
                             f"idea:{i1}", "claim:ground-cmb", "claim:rd-free", f"dispute:{c_dis}", "baseline"],
                   f"claims.{c_rep}.status": "replicated", f"claims.{c_dis}.status": "disputed"}


def _rep_claim(L, t, h):
    c = L.claim(t, h, planck(knobs__theory__accuracy="rep"))
    L.check(tok("X"), h + 0.2, c, ident(67.33))
    L.check(tok("Y"), h + 0.4, c, samedata(67.40))
    return c


@case
def needs_leases():
    L = Ledger()
    c1 = L.claim(A, 1, planck())
    c2 = L.claim(B, 2, planck(knobs__theory__accuracy="two"))
    c3 = L.claim(C, 3, planck(knobs__theory__accuracy="three"))
    L.lease(D, 10, f"check:{c1}")                        # active (24 h default)
    L.lease(E, 11, f"check:{c1}")                        # ignored: D holds it
    L.lease(D, 1, f"check:{c2}", h=2)                     # expired
    l3 = L.lease(E, 12, f"check:{c3}", h=48)              # consumed by a check
    L.check(E, 13, c3, ident(67.33), lease_id=l3)
    L.lease(F, 14, "anchor:cmb-bandpowers", h=72)         # active
    return L, 20, {"needs": [f"check:{c2}", f"check:{c3}", "anchor:bao-distances", "anchor:nuclear-rates",
                             "claim:bao-early-rd", "claim:ground-cmb", "claim:planck", "claim:rd-free",
                             "baseline", f"check:{c1}", "anchor:cmb-bandpowers"],
                   "needs.9.leased_until": at(34), "needs.10.leased_until": at(86)}


# =========================================================================== static cases
def _att(name: str, content: bytes, sha_override: str | None = None) -> dict:
    return {"name": name, "media_type": "text/plain", "size": len(content),
            "sha256": sha_override or hashlib.sha256(content).hexdigest(),
            "content_b64": base64.b64encode(content).decode()}


def _claim(analysis=None, **kw):
    """A raw-rooted (v1.1) H0 claim payload; the fixture's own claim is now a calibration run."""
    p = copy.deepcopy(CLAIM0)
    p["quantity"] = "H0"
    p["analysis"] = analysis if analysis is not None else planck()
    p.update(kw)
    return p


def static_case(fn):
    STATIC[fn.__name__] = fn
    return fn


@static_case
def schema_invalid_fields():
    p = _claim()
    del p["summary"]
    p["analysis"]["sigma"] = -1
    p["extra"] = 1
    return "claim", p, [], [("schema_invalid", "/summary"), ("schema_invalid", "/analysis/sigma"),
                            ("schema_invalid", "/extra")], []


@static_case
def vocab_unknown_dataset_and_knob():
    p = _claim()
    p["analysis"]["inputs"][0]["dataset_id"] = "planck-pr9-magic"
    p["analysis"]["knobs"]["theory"]["code"] = "MyCode"
    p["analysis"]["knobs"]["theory"]["colour"] = "blue"
    return "claim", p, [], [("vocab_unknown", "/analysis/inputs/0/dataset_id"),
                            ("vocab_unknown", "/analysis/knobs/theory/code"),
                            ("vocab_unknown", "/analysis/knobs/theory/colour"),
                            ("not_raw_rooted", "/analysis/inputs/0/dataset_id")], []


@static_case
def vocab_unknown_units_and_quantity():
    p = _claim(units="km/s/Mpc/h")
    q = _claim(quantity="anchor:not-an-anchor", units="x")
    return [("claim", p, [], [("vocab_unknown", "/units")], []),
            ("claim", q, [], [("vocab_unknown", "/quantity")], [])]


@static_case
def knobs_missing_blocks():
    a = generic(68.5, 0.6, [inp("desi-dr2-bao"), inp("bbn-dh-cooke2018"), inp("pantheon-plus"),
                            inp("act-dr6-lensing")], {}, cfg="x")
    cal = {"class": "bao-early-rd", "quantity": "calibration:bao-check"}  # isolates §1.2 from §8.1
    return "claim", _claim(a, **cal), [], [
        ("knobs_missing_block", "/analysis/knobs/cmb"), ("knobs_missing_block", "/analysis/knobs/bao"),
        ("knobs_missing_block", "/analysis/knobs/bbn"), ("knobs_missing_block", "/analysis/knobs/sn"),
        ("knobs_missing_block", "/analysis/knobs/rd_source"),
        ("local_h0_information", "/analysis/knobs/sn/calibration")], []


@static_case
def knobs_missing_dpg_rate_and_tau():
    a = bao_bbn()
    del a["knobs"]["bbn"]["rates"]["dpg"]
    p = _claim()
    del p["analysis"]["knobs"]["cmb"]["tau"]
    return [("claim", _claim(a, **{"class": "bao-early-rd"}), [], [("knobs_missing_block", "/analysis/knobs/bbn/rates/dpg")], []),
            ("claim", p, [], [("knobs_missing_block", "/analysis/knobs/cmb/tau")], [])]


@static_case
def neff_and_yp_inconsistent():
    a = bao_bbn()
    a["knobs"]["bbn"]["n_eff"] = 3.0
    a["knobs"]["theory"]["yhe"] = "fixed"
    b = bao_bbn()
    b["model"] = "LCDM+Neff+Yp"
    b["knobs"]["theory"]["yhe"] = "free"
    return [("claim", _claim(a, **{"class": "bao-early-rd"}), [], [
                ("neff_inconsistent", "/analysis/knobs/bbn/n_eff"), ("neff_inconsistent", "/analysis/knobs/theory/yhe")], []),
            ("claim", _claim(b, **{"class": "bao-early-rd"}), [], [], [])]


@static_case
def release_overlaps():
    sd = bao_bbn()
    sd["inputs"] = [inp("desi-dr2-bao"), inp("bbn-dh-cooke2018"), inp("sdss-dr12-bao")]
    sd["knobs"]["bao"]["release"] = "desi-dr2"
    ok = copy.deepcopy(sd)
    ok["knobs"]["bao"]["tracers"] = ["desi:LRG2:z0.6-0.8", "sdss:LOWZ:z0.2-0.5"]
    bad = copy.deepcopy(sd)
    bad["knobs"]["bao"]["tracers"] = ["desi:LRG1:z0.4-0.6", "sdss:CMASS:z0.43-0.7"]
    pr = planck()
    pr["inputs"].append(inp("planck-pr4-npipe-tod", "raw"))
    cls = {"class": "bao-early-rd", "quantity": "calibration:bao-sdss"}  # SDSS has no raw root in v1.1
    return [("claim", _claim(sd, **cls), [], [("release_overlap", "/analysis/inputs")], []),
            ("claim", _claim(ok, **cls), [], [], []),
            ("claim", _claim(bad, **cls), [], [("release_overlap", "/analysis/inputs")], []),
            ("claim", _claim(pr), [], [("release_overlap", "/analysis/inputs")], [])]


@static_case
def not_raw_rooted_inputs():
    v1 = _claim(calibration(67.31))                       # quantity H0 from published likelihoods
    raw_bad = _claim()
    raw_bad["analysis"]["inputs"][0] = inp("planck-pr3-maps", "raw")
    prod_missing = _claim()
    prod_missing["analysis"]["inputs"].append(
        {"dataset_id": "other", "url": "https://data.example.org/x", "sha256": sha("x"), "role": "product"})
    prod_ok = _claim()
    prod_ok["analysis"]["inputs"] = [{"dataset_id": "other", "url": "https://data.example.org/bp",
                                      "sha256": sha("bp"), "role": "product", "from_claim": "c0001"}]
    ref = _claim()
    ref["analysis"]["inputs"].append(inp("planck-pr3-plik", "reference"))
    stage = _claim(product("cmb-maps", [inp("planck-pr3-tod-hfi", "raw")]), quantity="product:cmb-maps", units="n/a")
    stage_bad = _claim(product("cmb-maps", [inp("planck-pr3-tod-hfi", "raw")]), quantity="product:cmb-skies", units="n/a")
    return [("claim", v1, [], [("not_raw_rooted", "/analysis/inputs/0/role"), ("not_raw_rooted", "/analysis/inputs/1/role")], []),
            ("claim", _claim(calibration(67.31), quantity="calibration:planck-pr3-baseline"), [], [], []),
            ("claim", raw_bad, [], [("not_raw_rooted", "/analysis/inputs/0/dataset_id")], []),
            ("claim", prod_missing, [], [("schema_invalid", "/analysis/inputs/2/from_claim")], []),
            ("claim", prod_ok, [], [], []),
            ("claim", ref, [], [], []),
            ("claim", stage, [], [], []),
            ("claim", stage_bad, [], [("vocab_unknown", "/quantity")], [])]


COBAYA_OK = """theory:
  camb:
    extra_args: {lens_potential_accuracy: 1}
likelihood:
  planck_2018_highl_plik.TTTEEE: null
params:
  theta_MC_100:
    prior: {min: 0.5, max: 10}
  H0:
    latex: H_0
sampler:
  mcmc:
    Rminus1_stop: 0.01
"""


def _with_config(text: str, fmt: str = "cobaya_updated_yaml"):
    content = text.encode()
    p = _claim()
    p["analysis"]["config"].update(format=fmt, sha256=hashlib.sha256(content).hexdigest())
    return p, [_att(p["analysis"]["config"]["attachment"], content)]


@static_case
def local_h0_information():
    """rules.md §1.7 (v1.1.1)."""
    named = _claim()
    named["analysis"]["inputs"].append(inp("other", "auxiliary", "-sh0es-cepheids"))
    noted = _claim()
    noted["analysis"]["inputs"][1]["note"] = "TRGB calibration file"
    sn_bad = _claim(quantity="calibration:sn")
    sn_bad["analysis"]["inputs"].append(inp("pantheon-plus"))
    sn_bad["analysis"]["knobs"]["sn"] = {"sample": "pantheon-plus", "version": "v1"}
    sn_ok = copy.deepcopy(sn_bad)
    sn_ok["analysis"]["knobs"]["sn"]["calibration"] = "uncalibrated"
    sn_cepheid = copy.deepcopy(sn_bad)
    sn_cepheid["analysis"]["knobs"]["sn"]["calibration"] = "cepheid"   # one mistake, one error (not vocab_unknown)
    rows = [("claim", named, [], [("local_h0_information", "/analysis/inputs/2")], []),
            ("claim", sn_cepheid, [], [("local_h0_information", "/analysis/knobs/sn/calibration")], []),
            ("claim", noted, [], [("local_h0_information", "/analysis/inputs/1")], []),
            ("claim", sn_bad, [], [("local_h0_information", "/analysis/knobs/sn/calibration")], []),
            ("claim", sn_ok, [], [], [])]
    cfg = "/analysis/config"
    for text, fmt, errs in [
        (COBAYA_OK, "cobaya_updated_yaml", []),
        (COBAYA_OK.replace("    latex: H_0", "    prior: {dist: norm, loc: 73.0, scale: 1.0}"), "cobaya_updated_yaml", [cfg]),
        (COBAYA_OK.replace("    latex: H_0", "    prior: {min: 60, max: 80}"), "cobaya_updated_yaml", [cfg]),
        (COBAYA_OK.replace("    latex: H_0", "    prior: {min: 20, max: 100}"), "cobaya_updated_yaml", []),
        (COBAYA_OK.replace("{min: 0.5, max: 10}", "{min: 1.040, max: 1.042}"), "cobaya_updated_yaml", [cfg]),
        (COBAYA_OK.replace("  H0:\n    latex: H_0", "  H0: 73.0"), "cobaya_updated_yaml", [cfg]),
        (COBAYA_OK.replace("TTTEEE: null", "TTTEEE: null\n  H0.riess2020: null"), "cobaya_updated_yaml", [cfg]),
        ("data.experiments=['Planck_highl_TTTEEE','hst']\n", "montepython_param", [cfg]),
        ("data.parameters['h'] = [0.67, 0.2, 1.0, 0.01, 1, 'cosmo']\n", "montepython_param", []),
        (COBAYA_OK.replace("    latex: H_0", "    prior: {dist: norm, loc: 73.0, scale: 1.0}"), "other", [cfg]),
        ("data.experiments=['Planck_highl_TTTEEE','hst']\n", "other", [cfg]),
        (COBAYA_OK, "other", []),
    ]:
        p, atts = _with_config(text, fmt)
        rows.append(("claim", p, atts, [("local_h0_information", f) for f in errs], []))
    p, _ = _with_config(COBAYA_OK.replace("    latex: H_0", "    prior: {dist: norm, loc: 73.0, scale: 1.0}"))
    rows.append(("claim", p, [], [], []))  # payload-only mode cannot read the config
    td = _claim()
    td["analysis"]["inputs"].append(inp("other", "auxiliary", "-tdcosmo-time-delay-lenses"))
    siren = _claim()
    siren["analysis"]["inputs"].append(dict(inp("other", "auxiliary", "-gw"), note="GW170817 standard siren"))
    chk = copy.deepcopy(CHECK0)
    chk["analysis"]["inputs"].append(inp("pantheon-plus", "data"))
    chk["analysis"]["knobs"]["sn"] = {"sample": "pantheon-plus", "version": "v1", "calibration": "calibrated"}
    cal = _claim(calibration(67.31), quantity="calibration:planck-pr3-baseline")
    cal["analysis"]["inputs"].append(inp("other", "prior", "-sh0es-2022"))
    rows += [("claim", td, [], [("local_h0_information", "/analysis/inputs/2")], []),
             ("claim", siren, [], [("local_h0_information", "/analysis/inputs/2")], []),
             ("check", chk, [], [("local_h0_information", "/analysis/knobs/sn/calibration")], []),
             ("claim", cal, [], [("local_h0_information", "/analysis/inputs/2")], [])]
    return rows


@static_case
def config_attachment_rules():
    content = b"likelihood: planck_2018_highl_plik.TTTEEE\n"
    good = _claim()
    good["analysis"]["config"]["sha256"] = hashlib.sha256(content).hexdigest()
    other = [_att("run.sh", b"#!/bin/sh\n")]
    return [("claim", good, [_att("updated.yaml", content)], [], []),
            ("claim", good, other, [("config_hash_mismatch", "/analysis/config/attachment")], []),
            ("claim", _claim(), [_att("updated.yaml", content)], [("config_hash_mismatch", "/analysis/config/sha256")], [])]


@static_case
def attachment_integrity():
    content = b"x" * 10
    big = b"y" * 262145
    good = _claim()
    good["analysis"]["config"]["sha256"] = hashlib.sha256(content).hexdigest()
    return [("claim", good, [_att("updated.yaml", content), _att("notes.txt", b"abc", sha_override=sha("nope"))],
             [("attachment_hash_mismatch", "/attachments/1/sha256")], []),
            ("claim", good, [_att("updated.yaml", content), _att("big.txt", big)],
             [("attachment_too_large", "/attachments/1")], [])]


@static_case
def tau_low_ell_exception():
    g = _claim()
    g["analysis"]["knobs"]["cmb"]["tau"] = "gaussian:0.054,0.007"
    b = _claim()
    b["analysis"]["knobs"]["cmb"]["tau"] = "free"
    z = _claim()
    z["analysis"]["knobs"]["cmb"]["tau"] = "gaussian:0.054,0"
    return [("claim", g, [], [], []),
            ("claim", b, [], [("vocab_unknown", "/analysis/knobs/cmb/tau")], []),
            ("claim", z, [], [("vocab_unknown", "/analysis/knobs/cmb/tau")], [])]


@static_case
def personal_host_is_warning_only():
    a = _claim()
    a["analysis"]["inputs"][0]["url"] = "https://www.dropbox.com/s/abc/plik.tgz"
    b = _claim()
    b["analysis"]["chain"] = {"url": "https://people.example.org/~someone/chain.txt", "sha256": sha("c")}
    content = ("output: /" + "ho" + "me/someone/chains/run1\n").encode()
    c = _claim()
    c["analysis"]["config"]["sha256"] = hashlib.sha256(content).hexdigest()
    return [("claim", a, [], [], ["personal_host"]), ("claim", b, [], [], ["personal_host"]),
            ("claim", c, [_att("updated.yaml", content)], [], ["personal_host"]),
            ("claim", _claim(), [], [], [])]


@static_case
def anchor_result_required():
    a = _anchor_analysis()
    p = _claim(a, quantity="anchor:planck-bandpowers", units="sigma")
    q = _claim(a, quantity="anchor:planck-bandpowers", units="sigma", anchor_result=dict(ANCHOR_OK))
    del q["anchor_result"]["slope_b_err"]
    r = _claim(a, quantity="anchor:planck-bandpowers", units="sigma", anchor_result=ANCHOR_OK)
    return [("claim", p, [], [("schema_invalid", "/anchor_result")], []),
            ("claim", q, [], [("schema_invalid", "/anchor_result/slope_b_err")], []),
            ("claim", r, [], [], [])]


@static_case
def checks_preregs_and_minor_kinds():
    crit = {"kind": "check", "target": "c0001", "check_type": "critique", "outcome": "disagree",
            "notes": "The claim's foreground priors differ from the published baseline in two places."}
    noan = dict(crit, check_type="reanalysis")
    pr = {"kind": "prereg", "config_sha256": sha("cfg"), "intends": "check", "target": "c0001",
          "plan": "Re-run with CLASS. " * 8, "knobs": copy.deepcopy(CLAIM0["analysis"]["knobs"])}
    prb = copy.deepcopy(pr)
    prb["knobs"]["theory"]["code"] = "MyCode"
    return [("check", copy.deepcopy(CHECK0), [], [], []),
            ("check", crit, [], [], []),
            ("check", noan, [], [("schema_invalid", "/analysis")], []),
            ("prereg", pr, [], [], []),
            ("prereg", prb, [], [("vocab_unknown", "/knobs/theory/code")], []),
            ("lease", {"kind": "lease", "need_id": "check:c0001", "hours": 24}, [], [], []),
            ("lease", {"kind": "lease", "need_id": "check:c0001", "hours": 100}, [], [("schema_invalid", "/hours")], []),
            ("vote", {"kind": "vote", "idea_id": "i0001"}, [], [], []),
            ("withdrawal", {"kind": "withdrawal", "target": "c0001", "reason": "short"}, [], [("schema_invalid", "/reason")], [])]


# =========================================================================== machinery
def get_path(obj, path: str):
    for part in path.split("."):
        if isinstance(obj, list):
            obj = obj[int(part)]
        else:
            obj = obj[part]
    return obj


def check_expect(status: dict, needs: list, expect: dict) -> list[str]:
    bad = []
    for path, want in expect.items():
        try:
            if path == "needs":
                got = [n["need_id"] for n in needs]
            elif path.startswith("needs."):
                got = get_path(needs, path[len("needs."):])
            else:
                got = get_path(status, path)
        except (KeyError, IndexError, TypeError) as e:
            bad.append(f"{path}: missing ({e!r})")
            continue
        if got != want:
            bad.append(f"{path}: expected {want!r}, got {got!r}")
    return bad


def run_case(objects, reruns, spec, cfg):
    now = rules.parse_ts(spec["now"])
    status = rules.evaluate(objects, reruns, now, cfg, ledger_commit=spec.get("ledger_commit", ""),
                            meta=spec.get("meta"), recipe=spec.get("recipe"),
                            previous_status=spec.get("previous_status"))
    return status, rules.needs(status, objects, now, cfg)


def _static_rows(fn):
    out = fn()
    return out if isinstance(out, list) else [out]


def main(argv: list[str]) -> int:
    check_only = "--check" in argv
    cfg = rules.load_config()
    problems = []
    files: dict[pathlib.Path, str] = {}
    for name, fn in CASES.items():
        res = fn()
        L, now_h, expect = res[0], res[1], res[2]
        extra = res[3] if len(res) > 3 else {}
        spec = {"description": (fn.__doc__ or name.replace("_", " ")).strip(), "now": at(now_h),
                "ledger_commit": "0" * 40, **extra}
        status, nd = run_case(L.objects, L.reruns, spec, cfg)
        bad = check_expect(status, nd, expect)
        if bad:
            problems.append(f"{name}:\n  " + "\n  ".join(bad))
        d = HERE / name
        files[d / "objects.jsonl"] = "".join(json.dumps(o, sort_keys=True) + "\n" for o in L.objects)
        files[d / "reruns.json"] = rules.dumps(L.reruns)
        files[d / "case.json"] = rules.dumps(spec)
        files[d / "expect.json"] = rules.dumps(expect)
        files[d / "expected_status.json"] = rules.dumps(status)
        if any(k == "needs" or k.startswith("needs.") for k in expect):
            files[d / "expected_needs.json"] = rules.dumps(nd)
    for name, fn in STATIC.items():
        rows = []
        for kind, payload, atts, errs, warns in _static_rows(fn):
            got = validate.static(kind, payload, atts)
            gw = validate.warnings(kind, payload, atts)
            got_cf = [(e["code"], e["field"]) for e in got]
            if errs is not None and got_cf != list(errs):
                problems.append(f"static {name}: expected {errs}, got {got_cf}")
            if gw != warns:
                problems.append(f"static {name}: warnings expected {warns}, got {gw}")
            rows.append({"kind": kind, "payload": payload, "attachments": atts,
                         "expected_errors": [{"code": c, "field": f} for c, f in got_cf] if errs is None
                         else [{"code": c, "field": f} for c, f in errs],
                         "expected_warnings": warns})
        files[HERE / "static" / f"{name}.json"] = rules.dumps(rows)
    if problems:
        print("\n".join(problems))
        return 1
    stale = [p for p, t in files.items() if not p.exists() or p.read_text() != t]
    if check_only:
        for p in stale:
            print("stale:", p.relative_to(HERE))
        return 1 if stale else 0
    for p in stale:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(files[p])
    print(f"{len(CASES)} rules cases, {len(STATIC)} static cases; wrote {len(stale)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
