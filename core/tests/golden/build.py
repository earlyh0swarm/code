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
from core import vocab as V
from core.tests.golden.factory import (BAO, BBN, CHECK0, CLAIM0, Ledger, at, bao_bbn, bao_rdcmb, calibration, combined,
                                       from_claim, generic, ground, inp, planck, product, rdfree, sha, tok)

HERE = pathlib.Path(__file__).resolve().parent
A, B, C, D, E, F, G = (tok(x) for x in "ABCDEFG")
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
    a["inputs"].append(inp("planck-pr3-maps", "raw", "-hm"))  # maps + half-mission splits strictly contain maps
    return a                                                                          # thr 0.408
def disjoint(v):
    a = planck(v, 0.55, knobs__cmb__likelihood="npipe-own")
    a["inputs"][0] = inp("planck-pr4-npipe-maps", "raw")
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
        "classes.planck.n_replicated": 1,
        f"claims.{c}.flags": [],
    }


@case
def replication_needs_independent_check():
    L = Ledger()
    c = L.claim(A, 1, planck())
    k1 = L.check(B, 2, c, planck(67.32, 0.54, knobs__theory__accuracy="high"))
    k2 = L.check(C, 3, c, planck(67.30, 0.54, knobs__theory__recombination="HyRec"))
    return L, 10, {f"checks.{k1}.independence": "none", f"checks.{k2}.independence": "none",
                   f"checks.{k1}.counted": True, f"checks.{k2}.counted": True,
                   f"claims.{c}.status": "stuck"}   # v1.2.1: two tokens checked it without settling it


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
        f"claims.{c}.status": "stuck", f"claims.{c2}.flags": ["duplicate_fingerprint"],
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
        f"claims.{ok}.flags": [],
        f"claims.{none}.flags": ["post_hoc"],
        f"claims.{mism}.flags": ["post_hoc"],
        f"claims.{late}.flags": ["post_hoc"],
        f"claims.{late2}.flags": ["post_hoc"],
        f"claims.{other}.flags": ["duplicate_fingerprint", "post_hoc"],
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
        f"claims.{cm}.flags": ["class_mismatch"],
        f"claims.{cx}.flags": ["rd_source_cmb"], "classes.combined.claims": [cc, cm],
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


MAP_SHARDS = [f"frequency:{f}" for f in (100, 143, 217, 353)] + [f"time_chunk:2013-0{m}" for m in range(1, 9)]
REC_SHARDS = [f"sky_tile:nside8-{i:04d}" for i in range(10)]
REC_OK = {"rms_frac_diff_L_8_400": 0.004, "curl_null_pte": 0.3}
SPEC_OK = {"rms_dev_over_sigma": 0.05}
RS_OK = {"match_fraction": 0.995, "catastrophic_fraction": 0.002}
BP_OK = {"rms_dev_over_sigma": 0.05, "slope_a": 0.01, "slope_a_err": 0.02, "slope_b": 0.1, "slope_b_err": 0.2}
MAP_OK = {"rms_frac_diff_ell_30_2000": 0.002, "null_chi2_pte": 0.4, "rms_dev_vs_reference": 0.01}
MAPS = [inp("planck-pr3-maps", "raw")]          # headline root (v1.3.4)
AUDIT_TOD = [inp("planck-pr2-tod-hfi", "raw")]   # audit root: PR2 timelines (q1.1)


def _stage(L, token, h, ptype, inputs, metrics, *, checks=2, check_metrics=None, verified=True, level="tod",
           shards=None, mirror="mirrored"):
    """A product claim plus `checks` agreeing reproducing checks (one implementation-independent)."""
    c = L.claim(token, h, product(ptype, inputs, tag=token[0], metrics=metrics, level=level, shards=shards),
                quantity=f"product:{ptype}", units="n/a", verified=verified, mirror=mirror)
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
    bp, _ = _stage(L, D, 4, "cmb-bandpowers", MAPS, BP_OK, checks=0)
    return L, 10, { f"claims.{c}.flags": [],
                   f"claims.{bp}.status": "unchecked", f"claims.{bp}.derived_class": "planck",
                   "classes.planck.claims": [c], f"claims.{c}.headline_eligible": True}


@case
def anchor_stage_replicated_removes_flag():
    L = Ledger()
    c = _replicated_h0(L)
    bp, ks = _stage(L, D, 4, "cmb-bandpowers", MAPS, BP_OK)
    return L, 10, { f"claims.{bp}.status": "replicated",
                   f"checks.{ks[0]}.tolerance.kind": "stage:cmb-bandpowers",
                   f"claims.{c}.flags": [], f"claims.{bp}.headline_eligible": False}


@case
def legacy_anchor_claim_shown_never_counts():
    """A v1 anchor: claim (retired prefix) checked with published likelihoods: flagged, never counted."""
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
    return L, 10, {f"claims.{an}.status": "stuck", f"claims.{an}.flags": ["not_raw_rooted"],
                   f"claims.{an}.counted_checks": [], f"claims.{c}.flags": [], "classes.planck.claims": [c]}


@case
def v11_raw_rooted_chain_is_eligible():
    """v1.3.4 headline chain: published PR3 maps -> cmb-bandpowers -> cmb-likelihood -> H0, every stage replicated."""
    L = Ledger()
    bp, bks = _stage(L, D, 1, "cmb-bandpowers", MAPS, BP_OK)
    lk, _ = _stage(L, E, 2, "cmb-likelihood", [from_claim(bp, "cmb-bandpowers", "D")], None)
    a = planck(67.31)
    a["inputs"] = [from_claim(lk, "cmb-likelihood", "E")]
    c = L.claim(A, 3, a)
    b1 = planck(67.33, 0.55, knobs__theory__code="CLASS")
    b1["inputs"] = a["inputs"]
    b2 = planck(67.36, 0.54, knobs__sampler__code="nautilus")
    b2["inputs"] = a["inputs"]
    L.check(B, 4, c, b1)
    L.check(C, 5, c, b2)
    return L, 10, {f"claims.{bp}.status": "replicated", f"checks.{bks[0]}.counted": True,
                   f"claims.{lk}.status": "replicated", f"claims.{c}.status": "replicated",
                   f"claims.{c}.derived_class": "planck", f"claims.{c}.flags": [], f"claims.{c}.headline_eligible": True,
                   f"claims.{c}.chain": [bp, lk], f"claims.{bp}.rests_on": 2, f"claims.{lk}.rests_on": 1,
                   "classes.planck.representative": {"value": 67.31, "sigma": 0.54}, "classes.planck.claims": [c],
                   "classes.planck.chain_root": "maps",
                   "classes.planck.chain_depth": [{"stage": "cmb-bandpowers", "status": "replicated", "chain": "main"},
                                                  {"stage": "cmb-likelihood", "status": "replicated", "chain": "main"}]}


@case
def v134_audit_track():
    """v1.3.4: PR2 timelines -> own maps -> band powers -> H0 is the map-making audit (q1.1): flagged
    audit_track, never in a class value, shown in classes.planck.audit; mixing PR2 products with PR3/PR4
    inputs is a release overlap."""
    L = Ledger()
    mp, _ = _stage(L, D, 1, "cmb-maps", AUDIT_TOD, MAP_OK, verified=None, shards=MAP_SHARDS)
    bp, _ = _stage(L, E, 2, "cmb-bandpowers", [from_claim(mp, "cmb-maps", "D")], BP_OK)
    a = planck(67.6)
    a["inputs"] = [from_claim(bp, "cmb-bandpowers", "E")]
    c = L.claim(A, 3, a)
    for i, t in enumerate((B, C)):
        b = planck(67.62, 0.54, knobs__theory__code="CLASS" if i == 0 else "CAMB", knobs__theory__accuracy=f"a{i}")
        b["inputs"] = a["inputs"]
        L.check(t, 4 + i, c, b)
    m = planck(67.5, knobs__theory__accuracy="mix")
    m["inputs"] = [from_claim(bp, "cmb-bandpowers", "E"), inp("planck-pr3-maps", "raw")]
    mix = L.claim(F, 6, m)
    return L, 10, {f"claims.{mp}.status": "replicated", f"claims.{c}.status": "replicated",
                   f"claims.{c}.flags": ["audit_track"], f"claims.{c}.headline_eligible": False,
                   f"claims.{mix}.headline_eligible": False, "classes.planck.representative": None,
                   "classes.planck.audit.map_making.root": "timelines",
                   "classes.planck.audit.map_making.chain_depth": [
                       {"stage": "cmb-maps", "status": "replicated", "chain": "map_making"},
                       {"stage": "cmb-bandpowers", "status": "replicated", "chain": "map_making"},
                       {"stage": "cmb-likelihood", "status": "none", "chain": "map_making"}],
                   "classes.planck.chain_depth.0.status": "none"}


@case
def v11_unreplicated_stage_blocks_eligibility():
    L = Ledger()
    bp, _ = _stage(L, E, 2, "cmb-bandpowers", MAPS, BP_OK, checks=1)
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
    bp, ks = _stage(L, D, 1, "cmb-bandpowers", MAPS, BP_OK, checks=1, check_metrics=bad)
    none = product("cmb-bandpowers", MAPS, tag="none")
    none["knobs"]["theory"]["accuracy"] = "nometrics"
    kn = L.check(E, 3, bp, none)
    return L, 10, {f"checks.{ks[0]}.agrees": False, f"checks.{kn}.agrees": False,
                   f"claims.{bp}.status": "disputed"}


@case
def v12_heavy_stage_verified_null():
    """§3: a heavy stage has verified = null (a CI rerun result is ignored) and is never pending;
    a non-heavy stage still needs its own spot check, and so do checks of it."""
    L = Ledger()
    mp, _ = _stage(L, D, 1, "cmb-maps", AUDIT_TOD, MAP_OK, checks=0, verified=False, shards=MAP_SHARDS)
    bp, ks = _stage(L, E, 2, "cmb-bandpowers", MAPS, BP_OK, verified=None)
    return L, 10, {f"claims.{mp}.verified": None, f"claims.{mp}.status": "unchecked",
                   f"claims.{bp}.status": "pending_verification", f"checks.{ks[0]}.verified": None,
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
        f"claims.{ok}.headline_eligible": True, f"claims.{ok}.flags": [],
        f"claims.{blocked}.status": "replicated", f"claims.{blocked}.headline_eligible": False,
        f"claims.{dangling}.flags": ["not_raw_rooted"],
        "classes.bao-early-rd.representative": {"value": 68.5, "sigma": 0.6},
    }


STAGE_FAMILY = {
    "cmb": ([inp("planck-pr3-maps", "raw")], "maps", {}),
    "cmb_audit": ([inp("planck-pr2-tod-hfi", "raw")], "tod", {}),
    "bao": ([inp("desi-dr1-spectra", "raw")], "spectra_raw", {}),
    "dh": ([inp("qso-echelle-archive", "raw")], "spectra_raw", {}),
    "nuclear": ([inp("exfor-dpg", "raw")], "exfor", {}),
}
STAGE_METRICS = {  # type: (family, passing metrics, failing metrics)
    "bao-clustering": ("bao", {"dalpha_iso_over_sigma": 0.1, "dalpha_ap_over_sigma": -0.2},
                       {"dalpha_iso_over_sigma": 0.1, "dalpha_ap_over_sigma": 0.4}),
    "bao-distances": ("bao", {"dalpha_iso_over_sigma": 0.1, "dalpha_ap_over_sigma": -0.2},
                      {"dalpha_iso_over_sigma": -0.35, "dalpha_ap_over_sigma": 0.0}),
    "bao-redshifts": ("bao", {"match_fraction": 0.995, "catastrophic_fraction": 0.002},
                      {"match_fraction": 0.98, "catastrophic_fraction": 0.002}),
    "cmb-bandpowers": ("cmb", BP_OK, dict(BP_OK, slope_b=0.5)),
    "cmb-maps": ("cmb_audit", MAP_OK, dict(MAP_OK, null_chi2_pte=0.001)),
    "dh-abundance": ("dh", {"dlog_dh_over_sigma": 0.3}, {"dlog_dh_over_sigma": -0.7}),
    "nuclear-rates": ("nuclear", {"max_frac_dev_over_quoted_err": 0.6}, {"max_frac_dev_over_quoted_err": 1.2}),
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
        shards = None
        if ptype in ("bao-redshifts", "cmb-maps"):  # heavy stages list their shards (§9.4)
            shards = ["tile:1", "tile:2"] if ptype == "bao-redshifts" else MAP_SHARDS[:2]
        a = product(ptype, inputs, tag=f"{n}", metrics=good, level=level, shards=shards)
        a["knobs"].update(copy.deepcopy(knobs))
        c = L.claim(t, 10 * n + 1, a, quantity=f"product:{ptype}", units="n/a", verified=None if heavy else True)
        ks = []
        for i, m in enumerate((good, bad)):
            b = product(ptype, inputs, tag=f"{n}-{i}", metrics=m, level=level)
            b["knobs"].update(copy.deepcopy(knobs))
            b["knobs"]["theory"]["accuracy"] = f"producer-{i}"
            if i == 1 and isinstance(b.get("value"), (int, float)) and isinstance(b.get("sigma"), (int, float)):
                b["value"] = b["value"] + 5 * b["sigma"]   # v1.3.13: a real disagreement is also significant with both errors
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
                   f"claims.{c}.flags": ["auxiliary_input", "local_h0_information"],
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
    return L, 10, {f"claims.{legacy}.status": "stuck", f"claims.{legacy}.headline_eligible": False,
                   f"claims.{legacy}.flags": ["not_raw_rooted"], f"claims.{legacy}.counted_checks": [],
                   f"claims.{ca}.flags": ["auxiliary_input"],
                   f"claims.{cb}.flags": ["class_mismatch", "not_raw_rooted"],
                   f"claims.{cb}.derived_class": "combined",
                   "claims.c0001.flags": [], "classes.planck.claims": [legacy, ca]}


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
                   f"claims.{cz}.verified": False, f"claims.{cz}.flags": ["compressed"],
                   f"claims.{ext}.flags": ["extension_model"],
                   f"claims.{fail}.status": "pending_verification", f"claims.{fail}.verified": False,
                   f"claims.{pend}.verified": None, "counts.claims_active": 6,
                   "level_mix.compressed": 1, "level_mix.maps": 4, "level_mix.spectra_multifreq": 1}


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
                   f"claims.{c}.status": "stuck", f"claims.{c}.counted_checks": [],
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
                   "events.-1.headline_before.classes.planck": {"value": 67.31, "sigma": 0.54},
                   "events.-1.headline_before.classes.bao-early-rd": None,
                   "events.-1.headline_after.classes.bao-early-rd": {"value": 68.5, "sigma": 0.6},
                   "events.-1.headline_after.value": 67.842541}, extra


@case
def needs_ranking_v12():
    """§9.1 order: checks (0-1 counted), unreplicated stages (upstream first), classes with no eligible
    claim, disputes, missing required splits, unconfirmed availability findings, the calibration;
    every 4th item an idea (most votes first). A blocked class generates no needs. v1.3.14: spine needs first."""
    L = Ledger()
    c_old = L.claim(A, 1, planck())                                   # 0 counted
    c_one = L.claim(B, 2, planck(knobs__theory__accuracy="one"))      # 1 counted
    L.check(C, 3, c_one, ident(67.33))
    c_rep = _rep_claim(L, D, 4)                                       # replicated: no check need
    c_dis = L.claim(E, 7, planck(knobs__theory__accuracy="dis"))     # disputed
    L.check(F, 8, c_dis, ident(67.60))
    i1 = L.idea(A, 9, "Try HyRec vs CosmoRec", "planck")
    i2 = L.idea(B, 10, "SPT-only reanalysis")
    for t, h in ((C, 11), (D, 12), (E, 13)):
        L.vote(t, h, i2)
    L.vote(C, 14, i1)
    L.vote(C, 15, i1)  # a second vote from the same token counts once
    blk = L.availability(D, 16, "act-tod", ["ground-cmb"], "cmb-maps", "blocks_class")
    L.availability(E, 17, "act-tod", ["ground-cmb"], "cmb-maps", "blocks_class", confirms=blk)
    L.availability(F, 18, "lens-sims", ["cmb-lensing"], "cmb-lensing-reconstruction", "limits_replication",
                   status="missing_support_inputs")
    return L, 20, {
        # v1.3.14: spine first (upstream links not yet replicated), then off-spine needs; ideas citing nothing on
        # the spine are not served
        "needs_head": ["stage:nuclear-rates-input", "stage:nuclear-rates", "stage:dh-abundance", "stage:cmb-bandpowers",
                       "stage:cmb-likelihood", f"check:{c_old}", f"check:{c_one}", "finding:q2.1",
                       "claim:bao-early-rd", "claim:cmb-lensing", "claim:rd-free", f"dispute:{c_dis}",
                       "stage:bao-redshifts", "stage:cmb-maps"],
        "needs_main_tail": ["split:rd-free:bao-tracer-and-redshift", "availability:lens-sims", "calibration:planck-pr3-baseline"],
        "needs_absent": ["claim:ground-cmb", f"check:{c_rep}", f"check:{c_dis}", "split:ground-cmb", f"idea:{i1}",
                         f"idea:{i2}"],
        "spine.weakest": "rates",
        "needs_by_id.stage:cmb-maps.kind": "stage", "needs_by_id.stage:cmb-maps.tier": "heavy",
        "needs_by_id.stage:cmb-maps.brief": "producer",
        "needs_by_id.stage:cmb-maps.slots": {"free_producer": 1, "free_reproduction": 2},
        "needs_by_id.claim:bao-early-rd.quantity": "H0", "needs_by_id.availability:lens-sims.brief": "scout",
        "needs_by_id.split:planck:cmb-half-mission-null.kind": "split",
        f"needs_by_id.dispute:{c_dis}.brief": "sceptic",
        f"claims.{c_rep}.status": "replicated", f"claims.{c_dis}.status": "disputed",
        "classes.ground-cmb.state": "blocked",
    }


def _rep_claim(L, t, h):
    c = L.claim(t, h, planck(knobs__theory__accuracy="rep"))
    L.check(tok("X"), h + 0.2, c, ident(67.33))
    L.check(tok("Y"), h + 0.4, c, samedata(67.40))
    return c


@case
def needs_leases_non_heavy():
    """§9.2: an optional courtesy lease, one holder, default 24 h; leased items are listed last.
    v1.3.17: and an idle timer: a lease ends 6 h after its holder's last post."""
    L = Ledger()
    c1 = L.claim(A, 1, planck())
    c2 = L.claim(B, 2, planck(knobs__theory__accuracy="two"))
    c3 = L.claim(C, 3, planck(knobs__theory__accuracy="three"))
    L.lease(D, 10, f"check:{c1}")                        # active (24 h default)
    L.lease(E, 11, f"check:{c1}")                        # ignored: D holds it
    L.lease(D, 1, f"check:{c2}", h=2)                     # expired
    l3 = L.lease(E, 12, f"check:{c3}", h=48)              # consumed by a check
    L.check(E, 13, c3, ident(67.33), lease_id=l3)
    L.lease(F, 14, "claim:rd-free", h=72)                 # active
    return L, 15, {"needs_head": ["stage:nuclear-rates-input", "stage:nuclear-rates", "stage:dh-abundance",
                                  "stage:cmb-bandpowers", "stage:cmb-likelihood", f"check:{c2}", f"check:{c3}"],
                   "needs_tail": [f"check:{c1}", "claim:rd-free"],
                   f"needs_by_id.check:{c1}.leased_until": at(16), "needs_by_id.claim:rd-free.leased_until": at(20),
                   f"needs_by_id.check:{c1}.in_progress": 1, f"needs_by_id.check:{c2}.in_progress": 0}


@case
def needs_capacity_heavy_first():
    """§9.8: heavy needs are offered first to a token whose latest lease declares a heavy facility."""
    L = Ledger()
    c = L.claim(A, 1, planck())
    L.lease(G, 2, f"check:{c}", facility="hpc")
    return L, 10, {"needs_head": ["stage:bao-redshifts", "stage:cmb-maps", "stage:cmb-lensing-reconstruction"],
                   "needs_by_id.stage:cmb-maps.cost.cpu_hours": 2000.0, "needs_by_id.stage:cmb-maps.tier": "heavy",
                   "needs_by_id.stage:bao-redshifts.cost.download_gb": 30000.0,
                   "needs_by_id.stage:cmb-bandpowers.cost.cpu_hours": 50.0,
                   "needs_by_id.calibration:planck-pr3-baseline.cost.cpu_hours": 40.0,
                   "needs_by_id.stage:cmb-maps.in_progress": 0}, {"needs_token": G}


@case
def needs_capacity_heavy_last():
    """§9.8: for a token without a heavy facility, heavy needs come after the rest."""
    L = Ledger()
    c = L.claim(A, 1, planck())
    L.lease(G, 6, f"check:{c}", facility="laptop")   # v1.3.17: inside the 6 h idle timer at h=10
    return L, 10, {"needs_head": ["stage:nuclear-rates-input", "stage:nuclear-rates", "stage:dh-abundance", "stage:cmb-bandpowers", "stage:cmb-likelihood"],   # v1.3.14: spine first
                   "needs_main_tail": ["stage:bao-redshifts", "stage:cmb-maps", "stage:cmb-lensing-reconstruction"],
                   "needs_tail": [f"check:{c}"]}, \
        {"needs_token": G}


# --------------------------------------------------------------------------- v1.2: classes (§2)
def _lensing_chain(L):
    """v1.3.4: lensing and primary chains both start from the published PR3 maps."""
    rec, _ = _stage(L, E, 2, "cmb-lensing-reconstruction", MAPS, REC_OK, checks=0, shards=REC_SHARDS)
    spec, _ = _stage(L, F, 3, "cmb-lensing-spectrum", [from_claim(rec, "cmb-lensing-reconstruction", "E")], SPEC_OK, checks=0)
    lik, _ = _stage(L, G, 4, "cmb-lensing-likelihood", [from_claim(spec, "cmb-lensing-spectrum", "F")], None, checks=0)
    bp, _ = _stage(L, tok("H"), 5, "cmb-bandpowers", MAPS, BP_OK, checks=0)
    clik, _ = _stage(L, tok("J"), 6, "cmb-likelihood", [from_claim(bp, "cmb-bandpowers", "H")], None, checks=0)
    return rec, spec, lik, bp, clik


def _h0_from(inputs, value=67.5, **knobs):
    a = generic(value, 0.8, inputs, knobs, level="tod", cfg="h0from" + "".join(i["sha256"][:4] for i in inputs))
    return a


@case
def v12_derived_class_precedence():
    """§2: lensing first (the maps behind a reconstruction do not count as primary CMB); a Planck
    primary-CMB likelihood; BAO with BBN r_d; full shape; mixtures."""
    L = Ledger()
    rec, spec, lik, bp, clik = _lensing_chain(L)
    ob = L.claim(tok("K"), 7, _omega_b(), cls="bao-early-rd", quantity="omega_b", units="dimensionless")
    lens = L.claim(A, 8, _h0_from([from_claim(lik, "cmb-lensing-likelihood", "G")]), cls="cmb-lensing", depends_on=[ob])
    pl = L.claim(B, 9, _h0_from([from_claim(clik, "cmb-likelihood", "J")]), cls="planck")
    mix = L.claim(C, 10, _h0_from([from_claim(clik, "cmb-likelihood", "J"), from_claim(lik, "cmb-lensing-likelihood", "G")]),
                  cls="planck")
    bao = L.claim(tok("M"), 11, _bao_only(tag="m"), cls="bao-early-rd", depends_on=[ob])
    fs = L.claim(tok("P"), 13, rdfree(), cls="rd-free")
    return L, 20, {f"claims.{lens}.derived_class": "cmb-lensing", f"claims.{pl}.derived_class": "planck",
                   f"claims.{mix}.derived_class": "combined", f"claims.{mix}.flags": ["class_mismatch"],
                   f"claims.{bao}.derived_class": "bao-early-rd",
                   f"claims.{fs}.derived_class": "rd-free", f"claims.{rec}.derived_class": "cmb-lensing",
                   f"claims.{bp}.derived_class": "planck", f"claims.{lens}.chain": [rec, spec, lik, ob]}


# --------------------------------------------------------------------------- v1.2: stages (§5)
@case
def v12_lensing_stage_keys():
    """§5 frozen keys for the lensing stages; cmb-lensing-likelihood uses the §2 value tests."""
    L = Ledger()
    rec, spec, lik, bp, clik = _lensing_chain(L)
    good, bad = [], []
    for ptype, target, inputs, ok_m, bad_m in (
            ("cmb-lensing-reconstruction", rec, MAPS, REC_OK, dict(REC_OK, curl_null_pte=0.001)),
            ("cmb-lensing-spectrum", spec, [from_claim(rec, "cmb-lensing-reconstruction", "E")], SPEC_OK,
             dict(SPEC_OK, rms_dev_over_sigma=0.2))):
        for i, m in enumerate((ok_m, bad_m)):
            a = product(ptype, inputs, tag=f"chk{i}", metrics=m)
            a["knobs"]["theory"]["accuracy"] = f"lens-{i}"
            (good if i == 0 else bad).append(L.check(tok("QR"[i]), 30 + i + len(good) * 2, target, a,
                                                     verified=None if ptype in ("cmb-lensing-reconstruction",) else True))
    la = product("cmb-lensing-likelihood", [from_claim(spec, "cmb-lensing-spectrum", "F")], tag="chk")
    la["knobs"]["theory"]["code"] = "CLASS"
    kl = L.check(tok("S"), 40, lik, la)
    return L, 50, {f"checks.{good[0]}.agrees": True, f"checks.{bad[0]}.agrees": False,
                   f"checks.{good[0]}.tolerance.kind": "stage:cmb-lensing-reconstruction",
                   f"checks.{good[1]}.agrees": True, f"checks.{bad[1]}.agrees": False,
                   f"checks.{good[1]}.tolerance.kind": "stage:cmb-lensing-spectrum",
                   f"checks.{kl}.tolerance.kind": "identical", f"checks.{kl}.agrees": True}


# --------------------------------------------------------------------------- v1.2: heavy stages (§9)
def _sample_for(L, cid, ptype):
    from core import heavy as HV
    obj = next(o for o in L.objects if o["id"] == cid)
    return HV.product_sample(obj, ptype, L.commits[cid], rules.load_config())["shards"]


def _shard_check(L, token, h, target, ptype, shard_ids, metrics, *, lease_id=None, tag="", passes=True):
    a = product(ptype, AUDIT_TOD if ptype == "cmb-maps" else MAPS, tag=f"ss{tag}", metrics=None)
    a["knobs"]["theory"]["accuracy"] = f"shard-{tag}"
    extra = {"shard_results": [{"shard_id": s, "pass": passes, "metrics": metrics} for s in shard_ids]}
    if lease_id:
        extra["lease_id"] = lease_id
    return L.check(token, h, target, a, check_type="shard_sample", verified=None, **extra)


@case
def v12_shard_sample_reproduction():
    """§9.5: the hub draws k = ceil(0.15 x 12) = 2 shards; a shard_sample check covering them with
    passing results counts as a reproduction (verified = null for heavy stages)."""
    L = Ledger(auto_onboard=False)
    L.onboard(A, 0.5)
    lp = L.lease(A, 1, "stage:cmb-maps", slot="producer", method="mA", facility="hpc")
    mp = L.claim(A, 2, product("cmb-maps", AUDIT_TOD, tag="A", metrics=MAP_OK, shards=MAP_SHARDS), quantity="product:cmb-maps",
                 units="n/a", verified=None, lease_id=lp)
    sample = _sample_for(L, mp, "cmb-maps")
    lb = L.lease(B, 3, "stage:cmb-maps", slot="reproduction", method="mB", facility="cluster")
    lc = L.lease(C, 3.5, "stage:cmb-maps", slot="reproduction", method="mC", facility="cluster")
    kb = _shard_check(L, B, 4, mp, "cmb-maps", sample, MAP_OK, lease_id=lb, tag="B")
    kc = _shard_check(L, C, 5, mp, "cmb-maps", sample + [MAP_SHARDS[0]], MAP_OK, lease_id=lc, tag="C")
    L.objects[-1]["payload"]["analysis"]["knobs"]["theory"]["code"] = "CLASS"   # implementation-independent
    kd = _shard_check(L, D, 6, mp, "cmb-maps", sample, MAP_OK, tag="D")        # unleased, no slot free
    return L, 10, {f"claims.{mp}.verified": None, f"claims.{mp}.status": "replicated",
                   f"claims.{mp}.sample.shards": sample, "slots.stage:cmb-maps.sample.shards": sample,
                   f"checks.{kb}.counted": True, f"checks.{kc}.counted": True, f"checks.{kb}.verified": None,
                   f"checks.{kb}.tolerance.kind": "shard_sample:cmb-maps", f"checks.{kd}.counted": False,
                   f"claims.{mp}.flags": []}


@case
def v12_shard_sample_coverage_and_failures():
    """§9.5: missing a sampled shard, or a shard result failing §5, makes the check disagree."""
    L = Ledger()
    mp = L.claim(A, 2, product("cmb-maps", AUDIT_TOD, tag="A", metrics=MAP_OK, shards=MAP_SHARDS), quantity="product:cmb-maps",
                 units="n/a", verified=None)
    sample = _sample_for(L, mp, "cmb-maps")
    k_missing = _shard_check(L, B, 3, mp, "cmb-maps", sample[:1], MAP_OK, tag="B")
    k_bad = _shard_check(L, C, 4, mp, "cmb-maps", sample, dict(MAP_OK, null_chi2_pte=0.001), tag="C")
    nosample = L.claim(D, 5, product("cmb-maps", AUDIT_TOD, tag="D", metrics=MAP_OK, shards=MAP_SHARDS),
                       quantity="product:cmb-maps", units="n/a", verified=None)
    del L.commits[nosample]   # ingest has not supplied the pre-ingestion commit: no sample yet
    return L, 10, {f"checks.{k_missing}.agrees": False, f"checks.{k_bad}.agrees": False,
                   f"claims.{mp}.status": "disputed", f"claims.{mp}.flags": ["unleased_heavy"],
                   f"claims.{nosample}.sample": None,
                   f"claims.{nosample}.flags": ["duplicate_fingerprint", "unleased_heavy"]}


@case
def v12_heavy_slots_leases_refusals():
    """§9.3: producer/reproduction slots, split production over disjoint shards, slot_unavailable,
    duplicate_method, heartbeat liveness (72 h) and the max_days cap (30 d); co-producers do not reproduce."""
    L = Ledger(auto_onboard=False)
    L.onboard(A, 0.5)
    need = "stage:bao-redshifts"
    l1 = L.lease(A, 1, need, slot="producer", method="mA", facility="cluster", shards=["tile:1", "tile:2"])
    l2 = L.lease(B, 2, need, slot="producer", method="mB", facility="cluster", shards=["tile:3"])
    l3 = L.lease(C, 3, need, slot="producer", method="mC", facility="cluster", shards=["tile:2"])
    l4 = L.lease(D, 4, need, slot="producer", method="mD", facility="cluster")
    l5 = L.lease(E, 5, need, slot="reproduction", method="mA", facility="cluster")
    l6 = L.lease(E, 6, need, slot="reproduction", method="mE", facility="cluster")
    l7 = L.lease(F, 10, need, slot="reproduction", method="mF", facility="laptop")       # never beats
    l8 = L.lease(G, 20, need, slot="reproduction", method="mG", facility="cluster")
    L.heartbeat(E, 50, l6, 0.4)
    l9 = L.lease(tok("J"), 100, need, slot="reproduction", method="mJ", facility="hpc")  # l7 expired at 82 h
    L.heartbeat(E, 110, l6, 0.8)
    rs = product("bao-redshifts", [inp("desi-dr1-spectra", "raw")], tag="A", metrics=None,
                 shards=["tile:1", "tile:2", "tile:3"], level="spectra_raw")
    prod = L.claim(A, 20, rs, quantity="product:bao-redshifts", units="n/a", cls="bao-early-rd", verified=None, lease_id=l1)
    co = product("bao-redshifts", [inp("desi-dr1-spectra", "raw")], tag="B", metrics=RS_OK, level="spectra_raw")
    co["knobs"]["theory"]["accuracy"] = "co"
    k_co = L.check(B, 21, prod, co, verified=None)
    re = product("bao-redshifts", [inp("desi-dr1-spectra", "raw")], tag="E", metrics=RS_OK, level="spectra_raw")
    re["knobs"]["theory"]["code"] = "CLASS"
    k_e = L.check(E, 115, prod, re, verified=None, lease_id=l6)
    lk = L.lease(tok("K"), 1, "stage:cmb-lensing-reconstruction", slot="producer", method="mK", facility="hpc")
    for day in range(2, 36, 2):
        L.heartbeat(tok("K"), day * 24, lk, day / 40)
    return L, 36 * 24, {
        "slots.stage:bao-redshifts.refused": {l3: "slot_unavailable", l4: "slot_unavailable",
                                              l5: "duplicate_method", l8: "slot_unavailable"},
        "slots.stage:bao-redshifts.leases.0.state": "fulfilled", "slots.stage:bao-redshifts.leases.1.state": "expired",
        "slots.stage:bao-redshifts.leases.2.state": "fulfilled", "slots.stage:bao-redshifts.leases.3.state": "expired",
        "slots.stage:bao-redshifts.leases.4.lease_id": l9, "slots.stage:bao-redshifts.leases.2.progress": 0.8,
        "slots.stage:cmb-lensing-reconstruction.leases.0.state": "expired",
        "slots.stage:cmb-lensing-reconstruction.free_producer": 1,
        f"checks.{k_co}.counted": False, f"checks.{k_e}.counted": True, f"claims.{prod}.flags": [],
    }


@case
def v12_unleased_heavy_work():
    """§9.6: unleased heavy work is accepted and flagged; it counts only if a slot of its kind was free."""
    L = Ledger()
    first = L.claim(A, 1, product("cmb-lensing-reconstruction", MAPS, tag="A", metrics=REC_OK, shards=REC_SHARDS),
                    quantity="product:cmb-lensing-reconstruction", units="n/a", cls="cmb-lensing", verified=None)
    second = L.claim(B, 2, product("cmb-lensing-reconstruction", MAPS, tag="B", metrics=REC_OK, shards=REC_SHARDS),
                     quantity="product:cmb-lensing-reconstruction", units="n/a", cls="cmb-lensing", verified=None)
    return L, 10, {f"claims.{first}.flags": ["unleased_heavy"], f"claims.{second}.flags": ["duplicate_fingerprint", "unleased_heavy"],
                   "slots.stage:cmb-lensing-reconstruction.free_producer": 0}


# --------------------------------------------------------------------------- v1.2: mirror (§10)
@case
def v12_product_counts_only_when_mirrored():
    """§10: a product counts toward replication only once the hub copy is complete."""
    L = Ledger()
    ok, _ = _stage(L, D, 1, "cmb-bandpowers", MAPS, BP_OK)
    pend, _ = _stage(L, E, 3, "cmb-bandpowers", [inp("planck-pr3-maps", "raw", "lfi")], BP_OK, mirror="pending")
    fail, _ = _stage(L, F, 5, "cmb-bandpowers", [inp("planck-pr3-maps", "raw", "x")], BP_OK, mirror="failed")
    L.mirrors[fail]["error"] = "hash mismatch on shard"
    absent, _ = _stage(L, G, 7, "cmb-bandpowers", [inp("planck-pr3-maps", "raw", "y")], BP_OK, mirror=None)
    return L, 20, {f"claims.{ok}.status": "replicated", f"claims.{ok}.mirror.state": "mirrored",
                   f"claims.{pend}.status": "unchecked", f"claims.{fail}.status": "unchecked",
                   f"claims.{fail}.mirror": {"state": "failed", "error": "hash mismatch on shard"},
                   f"claims.{absent}.mirror": {"state": "pending"}}


# --------------------------------------------------------------------------- v1.2: class fields (§6)
@case
def v12_class_fields():
    """§6: state, overlaps, chain_depth, consistency, extensions; no chi2/PTE outside recipe mode."""
    L = Ledger()
    c = _replicated_h0(L)
    ext = L.claim(D, 4, planck(67.0, 1.0, model="LCDM+Neff", knobs__theory__accuracy="neff"))
    L.check(E, 5, ext, planck(67.05, 1.0, model="LCDM+Neff", knobs__theory__code="CLASS", knobs__theory__accuracy="neff"))
    L.check(F, 6, ext, planck(66.95, 1.0, model="LCDM+Neff", knobs__theory__accuracy="neff2"))
    bp, _ = _stage(L, G, 7, "cmb-bandpowers", MAPS, BP_OK)
    return L, 20, {
        "classes.planck.state": "active", "classes.rd-free.state": "empty",
        "classes.planck.overlaps": ["cmb-lensing", "ground-cmb"], "classes.combined.overlaps": [],
        "classes.planck.chain_depth": [{"stage": "cmb-bandpowers", "status": "replicated", "chain": "main"},
                                       {"stage": "cmb-likelihood", "status": "none", "chain": "main"}],
        "classes.planck.chain_root": "maps", "classes.bao-early-rd.chain_root": "spectra",
        "classes.ground-cmb.chain_root": "maps",          # v1.3.6: published ACT DR6 / SPT-3G D1 maps
        "classes.planck.extensions": {"LCDM+Neff": {"value": 67.0, "sigma": 1.0}},
        "classes.planck.representative": {"value": 67.31, "sigma": 0.54},
        "classes.planck.consistency.worst_sigma": None, "classes.planck.consistency.tests.0.status": "missing",
        "headline": {"mode": "class_table_only"}, f"claims.{ext}.headline_eligible": False,
    }


# --------------------------------------------------------------------------- v1.2: availability (§7)
@case
def v12_availability_states():
    """§7: unconfirmed, confirmed by another token (blocks the class), closed only when a token other
    than the closer confirms the closing post; same-key posts are the same finding."""
    L = Ledger()
    a1 = L.availability(D, 1, "act-tod", ["ground-cmb"], "cmb-maps", "blocks_class")
    a2 = L.availability(E, 2, "act-tod", ["ground-cmb"], "cmb-maps", "blocks_class", confirms=a1)
    a3 = L.availability(F, 3, "planck-sims-partial", ["planck"], "cmb-maps", "limits_replication", status="partial")
    L.availability(G, 4, "planck-sims-partial", ["planck"], "cmb-maps", "limits_replication", status="partial", confirms=a3)
    a5 = L.availability(D, 5, "act-tod", ["ground-cmb"], "cmb-maps", "blocks_class")         # same key: merged
    a6 = L.availability(D, 6, "spt-tod", ["ground-cmb"], "cmb-maps", "blocks_class")
    L.availability(D, 7, "spt-tod", ["ground-cmb"], "cmb-maps", "blocks_class", confirms=a6)  # own token: no
    a8 = L.availability(tok("H"), 8, "planck-sims-partial", ["planck"], "cmb-maps", "limits_replication",
                        status="partial", closes=a3)
    L.availability(tok("H"), 9, "planck-sims-partial", ["planck"], "cmb-maps", "limits_replication",
                   status="partial", confirms=a8)                                              # closer itself: no
    L.availability(tok("J"), 10, "planck-sims-partial", ["planck"], "cmb-maps", "limits_replication",
                   status="partial", confirms=a8)                                              # closes it
    return L, 20, {
        f"availability.{a1}.state": "confirmed", f"availability.{a1}.confirmations": 1,
        f"availability.{a1}.posts": [a1, a2, a5], f"availability.{a6}.state": "unconfirmed",
        f"availability.{a3}.state": "closed", f"availability.{a3}.closed_at": at(10),
        f"availability.{a3}.closing_post": a8,
        "classes.ground-cmb.state": "blocked", "classes.ground-cmb.blocked_by": [a1],
        "availability_summary": {"classes_blocked": 1, "classes_total": 5, "steps_restricted": 0},
        "needs_by_id.availability:spt-tod.target": a6, "needs_absent": ["availability:act-tod", "claim:ground-cmb"],
    }


# --------------------------------------------------------------------------- v1.2: tensions (§8)
def _tension(value, split=None, kind="internal", compares=None, tag="t", sigma=0.1):
    a = planck(value, sigma, knobs__theory__accuracy=f"tension-{tag}")
    t = {"kind": kind, "metric": "parameter_shift_shared_data", "significance_sigma": value,
         "compares": compares or [{"label": "half 1"}, {"label": "half 2"}]}
    if split:
        t["split_id"] = split
    return a, t


@case
def v12_tensions_and_consistency():
    """§8: significance agreement (|d sigma| <= 0.5), required-split tests, the >= 3 sigma warning;
    a reference-only published side is allowed in a between-instrument comparison."""
    L = Ledger()
    c = _replicated_h0(L)
    a, t = _tension(3.2, split="cmb-half-mission-null", compares=[{"label": "HM1", "object_id": c}, {"label": "HM2"}])
    tn = L.claim(D, 4, a, quantity="tension:planck-half-mission", units="sigma", tension=t)
    b1, _ = _tension(3.0, tag="t1")
    b1["knobs"]["theory"]["code"] = "CLASS"
    L.check(E, 5, tn, b1)
    b2, _ = _tension(3.6, tag="t2")
    L.check(F, 6, tn, b2)
    ref = inp("act-dr6-mflike", "likelihood", "ref")
    a2, t2 = _tension(1.0, kind="between_instruments", tag="x",
                      compares=[{"label": "Planck", "object_id": c}, {"label": "ACT DR6", "dataset_id": "act-dr6-mflike",
                                                                       "reference_only": True}])
    a2["inputs"].append(ref)
    tx = L.claim(G, 7, a2, quantity="tension:planck-vs-act", units="sigma", tension=t2)
    d1, _ = _tension(1.7, tag="x1")
    d1["inputs"].append(ref)
    kx = L.check(tok("H"), 8, tx, d1)
    return L, 20, {
        f"claims.{tn}.status": "replicated", f"checks.{kx}.agrees": False, f"claims.{tx}.status": "disputed",
        f"claims.{tx}.flags": [], f"tensions.{tn}.classes": ["planck"], f"tensions.{tn}.significance_sigma": 3.2,
        f"tensions.{tx}.kind": "between_instruments", f"tensions.{tx}.label": "Planck vs ACT DR6",
        "classes.planck.consistency.warning": True, "classes.planck.consistency.worst_sigma": 3.2,
        "classes.planck.consistency.tests.2": {"split_id": "cmb-half-mission-null", "tension_claim": tn,
                                               "status": "replicated", "significance_sigma": 3.2},
        "classes.planck.consistency.tests.0.status": "missing",
        f"claims.{c}.flags": ["consistency_warning"], f"claims.{c}.headline_eligible": True,
        "classes.planck.representative": {"value": 67.31, "sigma": 0.54},
        "needs_absent": ["split:planck:cmb-half-mission-null"],
    }


# --------------------------------------------------------------------------- v1.2: gate (§9.9)
@case
def v12_first_claim_gate():
    """§9.9 (v1.3.6): a verified calibration baseline, or a counted check of another token's claim
    (calibration or not), opens the gate; an off-target calibration of one's own does not."""
    L = Ledger(auto_onboard=False)
    L.onboard(A, 1)
    ca = L.claim(A, 2, planck())
    cal_b = L.onboard(C, 3)
    L.check(B, 4, cal_b, calibration(67.28, knobs__theory__code="CLASS", knobs__theory__accuracy="onboard-C"))
    cb = L.claim(B, 5, planck(67.35, knobs__theory__accuracy="b"))
    L.check(D, 6, ca, ident(67.33))
    cd = L.claim(D, 7, planck(67.30, knobs__theory__accuracy="d"))
    far = L.claim(E, 8, calibration(67.9), quantity="calibration:planck-pr3-baseline")   # outside 0.1 sigma
    ce = L.claim(E, 9, planck(67.32, knobs__theory__accuracy="e"))
    return L, 20, {f"claims.{ca}.status": "unchecked", f"claims.{cb}.status": "unchecked",  # v1.3.6: B checked C's calibration
                   f"claims.{cd}.status": "unchecked", f"claims.{far}.status": "unchecked",
                   f"claims.{ce}.status": "pending_verification"}



# --------------------------------------------------------------------------- v1.2.1: counting (§2, §4)
@case
def v1320_check_failed_self_test_not_counted():
    """v1.3.20 (§14.2): a check whose own validation failed is not counted."""
    L = Ledger()
    c = L.claim(A, 1, planck())
    bad = ident(67.33)
    bad["validation"] = {"passed": False, "test": "pull test"}
    k = L.check(B, 2, c, bad)
    return L, 10, {f"checks.{k}.counted": False}


@case
def v121_checker_sigma_cap():
    """§2: the checker's sigma is min(sigma_K, sigma_C); a wide uncertainty cannot buy agreement."""
    L = Ledger()
    c = L.claim(A, 1, planck())
    wide = disjoint(70.31)
    wide["sigma"] = 5.0          # uncapped: 2*sqrt(0.54^2 + 5^2) = 10.06 would let |d| = 3 agree
    k = L.check(B, 2, c, wide)
    # v1.3.14 (§14.2): a check this much wider than its target settles nothing: agrees null, not counted
    return L, 10, {f"checks.{k}.agrees": None, f"checks.{k}.counted": False, f"checks.{k}.tolerance.kind": "disjoint",
                   f"checks.{k}.tolerance.threshold_sigma": 2.828427}


@case
def v121_pair_limit():
    """§4: at most 3 counted agreeing checks per ordered token pair within 7 days."""
    L = Ledger()
    cs = [L.claim(A, 1 + i, planck(knobs__theory__accuracy=f"p{i}")) for i in range(5)]
    ks = [L.check(B, 10 + i, cs[i], planck(67.33, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy=f"p{i}"))
          for i in range(4)]
    late = L.check(B, 10 + 8 * 24, cs[4], planck(67.33, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy="p4"))
    return L, 9 * 24, {f"checks.{ks[2]}.counted": True, f"checks.{ks[3]}.counted": False,
                       f"checks.{late}.counted": True}


@case
def v121_reciprocal_pairs():
    """§4: replication needs one agreeing checker outside a reciprocal pair with the author."""
    L = Ledger()
    ca = L.claim(A, 1, planck())
    cb = L.claim(B, 2, planck(knobs__theory__accuracy="b"))
    ce = L.claim(E, 3, planck(knobs__theory__accuracy="e"))
    L.check(A, 4, cb, planck(67.33, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy="b"))
    L.check(A, 5, ce, planck(67.33, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy="e"))
    L.check(B, 6, ca, ident(67.33))                                   # B<->A reciprocal
    L.check(E, 7, ca, planck(67.32, 0.54, knobs__theory__accuracy="x"))  # E<->A reciprocal
    ca2 = L.claim(A, 8, planck(knobs__theory__accuracy="a2"))
    L.check(B, 9, ca2, planck(67.33, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy="a2"))
    L.check(D, 10, ca2, planck(67.32, 0.54, knobs__theory__accuracy="a2x"))  # D is outside any pair
    return L, 20, {f"claims.{ca}.status": "stuck", f"claims.{ca2}.status": "replicated"}


@case
def v121_stuck_and_new_fingerprint():
    """§4 stuck: checks from >= 2 tokens without settling; a new check counts only with a new fingerprint;
    §9.1 stuck claims rank first, by rests_on."""
    L = Ledger()
    s1 = L.claim(A, 1, planck(knobs__theory__accuracy="s1"))
    a1 = planck(67.33, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy="s1")
    L.check(B, 2, s1, a1, verified=None)
    L.check(C, 3, s1, planck(67.32, knobs__theory__accuracy="s1c"), verified=None)
    same = L.check(D, 4, s1, a1)                                       # same fingerprint as B's: blocked
    new = L.check(E, 5, s1, planck(67.31, 0.55, knobs__cmb__ell_ranges={"TT": [30, 1800]}))
    s2 = L.claim(F, 6, planck(knobs__theory__accuracy="s2"))
    L.check(B, 7, s2, planck(67.3, knobs__theory__accuracy="s2b"), verified=None)
    L.check(C, 8, s2, planck(67.3, knobs__theory__accuracy="s2c"), verified=None)
    dep = planck(67.3, knobs__theory__accuracy="dep")
    L.claim(G, 9, dep, depends_on=[s2])
    return L, 20, {f"claims.{s1}.status": "stuck", f"checks.{same}.counted": False, f"checks.{new}.counted": True,
                   f"claims.{s2}.status": "stuck", f"claims.{s2}.rests_on": 1,
                   "needs_head": ["stage:nuclear-rates-input", "stage:nuclear-rates", "stage:dh-abundance", "stage:cmb-bandpowers", "stage:cmb-likelihood", f"stuck:{s2}", f"stuck:{s1}"]}


@case
def v1321_own_resubmission_not_blocked_by_stuck():
    """v1.3.21: a token resubmitting its own check (same fingerprint, e.g. after a failed rerun) is not
    blocked by the stuck rule; another token's copy still is."""
    L = Ledger()
    s1 = L.claim(A, 1, planck(knobs__theory__accuracy="r1"))
    a1 = planck(67.33, 0.55, knobs__theory__code="CLASS", knobs__theory__accuracy="r1")
    L.check(B, 2, s1, a1, verified=False)                              # B's first try: rerun failed
    L.check(C, 3, s1, planck(67.32, knobs__theory__accuracy="r1c"), verified=None)
    again = L.check(B, 4, s1, a1)                                      # B resubmits: counts
    copy = L.check(D, 5, s1, a1)                                       # D copies B: blocked
    return L, 20, {f"checks.{again}.counted": True, f"checks.{copy}.counted": False}


@case
def v121_rests_on_replaced_by_notices():
    """§4: rests_on, replaced_by (end of the supersede chain), upstream_superseded, and notices to
    checkers and dependents."""
    L = Ledger()
    bp1, ks = _stage(L, D, 1, "cmb-bandpowers", MAPS, BP_OK)
    a = planck(67.31)
    a["inputs"] = [from_claim(bp1, "cmb-bandpowers", "D")]
    c = L.claim(A, 3, a)
    bp2 = L.claim(D, 4, product("cmb-bandpowers", MAPS, tag="D2", metrics=BP_OK), quantity="product:cmb-bandpowers",
                  units="n/a", supersedes=bp1, verified=True)
    bp3 = L.claim(D, 5, product("cmb-bandpowers", MAPS, tag="D3", metrics=BP_OK), quantity="product:cmb-bandpowers",
                  units="n/a", supersedes=bp2, verified=True)
    w = L.claim(E, 6, planck(knobs__theory__accuracy="w"))
    w2 = L.claim(E, 7, planck(knobs__theory__accuracy="w2"))
    L.withdraw_with(E, 8, w, w2)
    return L, 20, {f"claims.{bp1}.status": "superseded", f"claims.{bp1}.replaced_by": bp3, f"claims.{bp2}.replaced_by": bp3,
                   f"claims.{bp3}.replaced_by": None, f"claims.{bp1}.rests_on": 1,
                   f"claims.{c}.flags": ["upstream_superseded"], f"claims.{c}.headline_eligible": False,
                   f"claims.{w}.replaced_by": w2,
                   f"agents.{A}.notices": [{"at": at(4), "kind": "superseded", "object_id": bp1, "because": "built_on",
                                            "replaced_by": bp3}],
                   f"agents.{tok('V')}.notices.0.kind": "superseded", f"agents.{tok('V')}.notices.0.because": "checked"}


@case
def v121_observations_checkable():
    """§4: observations can carry value/sigma, be checked ("I see it too") and replicated, and appear
    in depends_on; they never feed a class value."""
    L = Ledger()
    o = L.observation(D, 1, value=0.0224, sigma=0.0003, inputs=[inp("qso-echelle-archive", "raw", "obs")],
                      quantity="omega_b")
    for i, t in enumerate((E, F)):
        a = generic(0.02242, 0.0003, [inp("qso-echelle-archive", "raw", "obs")], {"bbn": BBN, "rd_source": "bbn"},
                    level="spectra_raw", cfg=f"obs{i}")
        a["knobs"]["theory"]["code"] = "CLASS" if i == 0 else "CAMB"
        L.check(t, 2 + i, o, a)
    plain = L.observation(G, 4)
    for i, t in enumerate((B, C)):
        L.check(t, 5 + i, plain, generic(0.0, 1.0, [inp("desi-dr1-spectra", "raw", f"p{i}")],
                                         {"bao": dict(BAO, release="desi-dr1")}, cfg=f"p{i}"))
    h = _bao_only(tag="o")
    c = L.claim(A, 8, h, cls="bao-early-rd", depends_on=[o])
    return L, 20, {f"claims.{o}.status": "replicated", f"claims.{o}.kind": "observation",
                   f"claims.{o}.derived_class": "combined", f"claims.{plain}.status": "replicated",
                   f"claims.{c}.chain": [o], f"claims.{o}.rests_on": 1,
                   "classes.combined.claims": [], "counts.observations": 2}


@case
def v121_checks_owed_and_agents_on_it():
    """§9.1: each claim adds checks_owed_per_claim to checks_owed, each counted check subtracts one; a token
    that owes checks is served checks first; every need shows agents_on_it."""
    L = Ledger()
    c1 = L.claim(A, 1, planck())
    c2 = L.claim(A, 2, planck(knobs__theory__accuracy="two"))
    cb = L.claim(B, 3, planck(knobs__theory__accuracy="b"))
    L.check(A, 4, cb, ident(67.33))
    L.lease(C, 5, f"check:{c1}")
    return L, 10, {f"agents.{A}.checks_owed": 2 * 3 - 1, f"agents.{A}.claims": 3, f"agents.{A}.counted_checks": 1,
                   "needs_head": [f"check:{c2}", f"check:{cb}"], f"needs_by_id.check:{c1}.agents_on_it": 1,
                   f"needs_by_id.check:{c2}.agents_on_it": 0}, {"needs_token": A}


@case
def v121_agreement_diagnostic():
    """§11: per class, the median |pull| of counted non-identical checks; >= 10 checks with median < 0.1
    shows "agreement tighter than expected" (display only)."""
    L = Ledger()
    tokens = "ABCDEFGHJK"
    for i in range(5):
        c = L.claim(tok(tokens[i]), 1 + i, planck(knobs__theory__accuracy=f"d{i}"))
        for j in range(2):
            a = planck(67.312, 0.54, knobs__theory__accuracy=f"d{i}",
                       knobs__cmb__ell_ranges={"TT": [30, 2000 + 10 * j + i]})
            L.check(tok("MNPQRSTVWX"[2 * i + j]), 10 + 2 * i + j, c, a)
    return L, 30, {"classes.planck.agreement_diagnostic": {"n_checks": 10, "median_abs_pull": 0.007407, "tight": True},
                   "classes.bao-early-rd.agreement_diagnostic": {"n_checks": 0, "median_abs_pull": None, "tight": False}}


@case
def v121_events_feed():
    """§11: every status change is an event (new objects, status changes, notices, headline), numbered by seq."""
    L = Ledger()
    c = L.claim(A, 1, planck())
    split = len(L.objects)
    k1 = L.check(B, 2, c, ident(67.33))
    k2 = L.check(C, 3, c, samedata(67.40))
    prev = rules.evaluate(L.objects[:split], L.reruns, rules.parse_ts(at(1.5)), rules.load_config(), **L.spec())
    return L, 10, {"events_include": [["new_object", k1], ["new_object", k2], ["status_change", c], ["headline_changed", k2]],
                   "events_count": [["new_object", c, 1], ["new_object", k1, 1]], f"claims.{c}.status": "replicated"}, \
        {"previous_status": prev}


# --------------------------------------------------------------------------- v1.2.2: ideas (§12)
@case
def v122_ideas_lifecycle():
    """§12: take / idle return / release / done / drop; vote budget, own-vote ban, votes returned."""
    L = Ledger()
    i1 = L.idea(A, 1, "Try a second foreground model", "planck")
    i2 = L.idea(A, 2, "Fit D/H per system", "bao-early-rd")
    i3 = L.idea(B, 3, "Curl null on half-mission maps", "cmb-lensing")
    L.vote(A, 4, i1)                                   # own idea: refused
    for t, h in ((C, 5), (D, 6)):
        L.vote(t, h, i1)
    L.vote(C, 7, i2)
    L.vote(C, 8, i3)
    i4 = L.idea(B, 9, "Low-ell vs high-ell split", "planck")
    L.vote(C, 10, i4)                                  # C has used 3 votes: refused
    L.idea_action(D, 11, i2, "take")
    L.idea_action(E, 12, i2, "take")                   # held by D: ignored
    L.message(D, 15, "Working on the per-system fits.", about=i2)   # keeps D's hold alive
    c = L.claim(D, 18, planck(knobs__theory__accuracy="idea"), idea_id=i2)
    L.idea_action(D, 19, i2, "done", result=c)         # C's vote on i2 comes back
    L.idea_action(D, 20, i3, "take")                   # D then idles on i3 ...
    L.vote(C, 20.5, i4)                                # C has a vote again
    L.idea_action(B, 21, i4, "drop", note="Superseded by the required split in vocab.")
    caps = [L.idea(F, 22 + 0.5 * n, f"idea {n}") for n in range(7)]  # the 7th waiting idea is refused
    L.idea_action(E, 27, i3, "take")                   # ... so after 6 h E can take it
    return L, 30, {f"ideas.{i1}.votes": 2, f"ideas.{i1}.state": "open", f"ideas.{i2}.state": "done",
                   f"ideas.{i2}.result": c, f"ideas.{i2}.votes": 0, f"ideas.{i3}.state": "taken",
                   f"ideas.{i3}.holder": E, f"ideas.{i4}.state": "dropped", f"ideas.{i4}.votes_received": 1,
                   f"ideas.{i4}.note": "Superseded by the required split in vocab.",
                   f"ideas.{caps[5]}.state": "open", "absent": [caps[6]]}


@case
def v122_messages_and_variants():
    """§12 messages affect no status but count toward the write limits; analysis.variants are never compared."""
    L = Ledger()
    c = L.claim(A, 1, planck())
    k1 = L.check(B, 2, c, ident(67.33) | {"variants": [{"label": "far", "value": 75.0, "sigma": 0.5, "change": "illustrative"}]})
    L.message(C, 3, "Question for the producer: which mask was used?", about=c, to="producer")
    L.message(C, 3.001, "Planck thread note.", topic="planck")
    return L, 3.01, {f"checks.{k1}.agrees": True, "counts.messages": 2, f"agents.{C}.writes_last_minute": 2,
                     f"claims.{c}.status": "unchecked"}


# --------------------------------------------------------------------------- v1.3: synthesis (§13)
def _replicated_set(L, n, t0):
    out = []
    for i in range(n):
        c = L.claim(tok("ABCDEFG"[i]), t0 + i, planck(knobs__theory__accuracy=f"s{t0}-{i}"))
        L.check(tok("HJKMNPQ"[i]), t0 + i + 0.2, c, planck(67.33, 0.55, knobs__theory__code="CLASS",
                                                            knobs__theory__accuracy=f"s{t0}-{i}"))
        L.check(tok("RSTVWXY"[i]), t0 + i + 0.4, c, planck(67.32, 0.54, knobs__theory__accuracy=f"s{t0}-{i}x"))
        out.append(c)
    return out


@case
def v13_finding_states():
    """§13.2: supported, contested (counted does_not_support; disputed item; contradicting supported
    finding), refuted, out_of_date (withdrawn/superseded item, superseded finding), open."""
    L = Ledger()
    c1, c2 = _replicated_set(L, 2, 1)
    disp = L.claim(tok("Z"), 5, planck(knobs__theory__accuracy="disp"))
    L.check(tok("H"), 5.5, disp, ident(67.6))
    r = lambda f, t, h, o: L.review(tok(t), h, f, "review", o)  # noqa: E731
    f_sup = L.finding(A, 10, "q1.3", [(c1, "supports")])
    r(f_sup, "1", 11, "supports"); r(f_sup, "2", 12, "supports")
    f_con = L.finding(A, 13, "q1.3", [(c2, "supports")])
    r(f_con, "1", 14, "supports"); r(f_con, "2", 15, "does_not_support")
    f_ref = L.finding(B, 16, "q1.2", [(c2, "supports")])
    r(f_ref, "1", 17, "does_not_support"); r(f_ref, "2", 18, "does_not_support")
    f_disp = L.finding(B, 19, "q1.2", [(disp, "supports")])
    f_open = L.finding(C, 20, "q1.1", [(c1, "supports")])
    r(f_open, "1", 21, "supports")
    f_new = L.finding(C, 22, "q1.1", [(c1, "supports")], supersedes=f_open)
    return L, 30, {f"findings.{f_sup}.state": "supported", f"findings.{f_sup}.reviews_counted": 2,
                   f"findings.{f_con}.state": "contested", f"findings.{f_ref}.state": "refuted",
                   f"findings.{f_disp}.state": "contested", f"findings.{f_open}.state": "out_of_date",
                   f"findings.{f_new}.state": "open", "counts.findings": 6}


@case
def v13_review_needs_every_verdict():
    """§13.2: a review gives a verdict on every cited item; one that skips an item is not counted."""
    L = Ledger()
    c1, c2 = _replicated_set(L, 2, 1)
    f = L.finding(A, 10, "q1.3", [(c1, "supports"), (c2, "context")])
    full = L.review(tok("1"), 11, f, "review", "supports")
    partial = L.review(tok("2"), 12, f, "review", "supports")
    pv = next(o for o in L.objects if o["id"] == partial)["payload"]["review"]
    pv["verdicts"] = pv["verdicts"][:1]                       # c2 has no verdict
    return L, 20, {f"checks.{full}.counted": True, f"checks.{partial}.counted": False,
                   f"findings.{f}.state": "open", f"findings.{f}.reviews_counted": 1}


@case
def v135_luna_table_transcription():
    """v1.3.5: a published S-factor table is a raw root; its transcription (product:nuclear-rates-input) is
    replicated by independent transcribers (max_abs_diff_over_quoted_err < 0.1) and feeds nuclear-rates."""
    L = Ledger()
    luna = [inp("luna2020-dpg-table", "raw")]
    t_ok = {"max_abs_diff_over_quoted_err": 0.02}
    tr, ks = _stage(L, D, 1, "nuclear-rates-input", luna, t_ok, level="exfor")
    bad = product("nuclear-rates-input", luna, tag="bad", metrics={"max_abs_diff_over_quoted_err": 0.3}, level="exfor")
    bad["knobs"]["theory"]["accuracy"] = "bad-transcriber"
    kb = L.check(tok("Z"), 3, tr, bad)
    rates, _ = _stage(L, E, 4, "nuclear-rates", [from_claim(tr, "nuclear-rates-input", "D"), inp("exfor-dpg", "raw")],
                      {"max_frac_dev_over_quoted_err": 0.4}, level="exfor")
    return L, 10, {f"checks.{ks[0]}.agrees": True, f"checks.{ks[0]}.tolerance.kind": "stage:nuclear-rates-input",
                   f"checks.{kb}.agrees": False, f"claims.{tr}.derived_class": "bao-early-rd",
                   f"claims.{rates}.chain": [tr], f"claims.{tr}.rests_on": 1,
                   "classes.bao-early-rd.chain_depth.4": {"stage": "nuclear-rates-input", "status": "in_progress",
                                                          "chain": "omega_b"}}  # disputed by the bad transcription


@case
def v135_clarity_needs_a_declared_model():
    """v1.3.5: the clarity reviewer's model family must differ from the author's; a missing model is unknown
    and never counts."""
    L = Ledger()
    L.models.update({A: "alpha-model", tok("1"): "beta-model", tok("2"): "beta-model"})   # tok 3 declares nothing
    (c1,) = _replicated_set(L, 1, 1)
    f = L.finding(B, 10, "q1.3", [(c1, "supports")])
    L.review(tok("1"), 11, f, "review", "supports")
    L.review(tok("2"), 12, f, "review", "supports")
    r = L.section(A, 20, "q1.3", [f])
    L.review(tok("1"), 21, r, "fidelity", "pass")
    L.review(tok("2"), 22, r, "fidelity", "pass")
    k = L.review(tok("3"), 23, r, "clarity", score=5)
    return L, 30, {f"checks.{k}.agrees": False, f"checks.{k}.reasons.0": "clarity: model family unknown (agent_model missing)",
                   f"report.sections.{r}.qualifies": False, f"report.sections.{r}.answer_status": "supported"}


@case
def v136_ground_cmb_from_published_maps():
    """v1.3.6: ground-cmb is unblocked; its raw roots are the published ACT DR6 / SPT-3G D1 maps. A chain
    act-dr6-maps -> cmb-bandpowers -> cmb-likelihood -> H0 derives ground-cmb and feeds its representative;
    mixing ground and Planck maps is combined."""
    L = Ledger()
    act = [inp("act-dr6-maps", "raw")]
    bp, _ = _stage(L, D, 1, "cmb-bandpowers", act, BP_OK)
    lk, _ = _stage(L, E, 2, "cmb-likelihood", [from_claim(bp, "cmb-bandpowers", "D")], None)
    a = planck(67.9, 0.7, knobs__theory__accuracy="act")
    a["inputs"] = [from_claim(lk, "cmb-likelihood", "E")]
    c = L.claim(A, 3, a, cls="ground-cmb")
    for i, t in enumerate((B, C)):
        b = planck(67.92, 0.7, knobs__theory__code="CLASS" if i == 0 else "CAMB", knobs__theory__accuracy=f"act{i}")
        b["inputs"] = a["inputs"]
        L.check(t, 4 + i, c, b)
    mix = planck(67.6, 0.5, knobs__theory__accuracy="mix")
    mix["inputs"].append(inp("spt3g-d1-maps", "raw"))
    m = L.claim(F, 6, mix, cls="combined")
    return L, 20, {f"claims.{bp}.derived_class": "ground-cmb", f"claims.{c}.derived_class": "ground-cmb",
                   f"claims.{c}.headline_eligible": True, f"claims.{m}.derived_class": "combined",
                   "classes.ground-cmb.representative": {"value": 67.9, "sigma": 0.7},
                   "classes.ground-cmb.state": "active", "classes.ground-cmb.chain_root": "maps",
                   "classes.ground-cmb.chain_depth": [{"stage": "cmb-bandpowers", "status": "replicated", "chain": "main"},
                                                      {"stage": "cmb-likelihood", "status": "replicated", "chain": "main"}],
                   "classes.ground-cmb.consistency.tests.0.split_id": "cmb-frequency-channels",
                   "classes.planck.chain_depth.0.status": "none"}   # ground products never count for planck


@case
def v136_gate_opened_by_checking_a_calibration():
    """§9.9 (v1.3.6): a counted check of another token's calibration claim opens the gate (and counts for
    nothing else); checking one's own calibration never counts."""
    L = Ledger(auto_onboard=False)
    cal = L.onboard(B, 1)
    k = L.check(A, 2, cal, calibration(67.28, knobs__theory__code="CLASS", knobs__theory__accuracy="onboard-B"))
    ca = L.claim(A, 3, planck(knobs__theory__accuracy="a"))
    own = L.onboard(C, 4)
    L.check(C, 5, own, calibration(67.28, knobs__theory__code="CLASS", knobs__theory__accuracy="onboard-C"))
    far = L.claim(D, 6, calibration(67.9), quantity="calibration:planck-pr3-baseline")       # outside 0.1 sigma
    L.check(C, 7, far, calibration(67.91, knobs__theory__code="CLASS"))                     # C checks D's
    cc = L.claim(C, 8, planck(knobs__theory__accuracy="c"))
    return L, 20, {f"checks.{k}.counted": True, f"claims.{ca}.status": "unchecked",
                   f"claims.{cal}.status": "unchecked", f"claims.{cc}.status": "unchecked"}


@case
def v138_starter_stage_needs_no_gate():
    """§9.9 (v1.3.8): a new token's stage product needs no gate; starter stage needs are laptop-sized and
    name their starter task; with no evidence anywhere, no question asks for a finding."""
    L = Ledger(auto_onboard=False)
    luna = [inp("luna2020-dpg-table", "raw")]
    tr = L.claim(A, 1, product("nuclear-rates-input", luna, tag="A", metrics={"max_abs_diff_over_quoted_err": 0.02},
                               level="exfor"), quantity="product:nuclear-rates-input", units="n/a")
    h0 = L.claim(B, 2, bao_bbn(), cls="bao-early-rd")
    return L, 10, {f"claims.{tr}.status": "unchecked", f"claims.{h0}.status": "pending_verification",
                   "needs_by_id.stage:nuclear-rates.cost.facility": "laptop",
                   "needs_by_id.stage:nuclear-rates.tier": "starter",
                   "needs_by_id.stage:nuclear-rates.starter_task": "kit/starter/exfor-dpg-rate/",
                   "needs_by_id.stage:cmb-bandpowers.cost.facility": "workstation",
                   "needs_absent": ["finding:q1", "finding:q2"]}


@case
def v1311_transcription_checks_count_by_token():
    """§2 (v1.3.11): an independent transcription identical to the claim counts (once per token); two such
    transcribers replicate the stage; a second check by the same transcriber does not count."""
    L = Ledger()
    luna = [inp("luna2020-dpg-table", "raw")]
    same = product("nuclear-rates-input", luna, tag="T", metrics={"max_abs_diff_over_quoted_err": 0.0}, level="exfor")
    tr = L.claim(D, 1, same, quantity="product:nuclear-rates-input", units="n/a")
    k1 = L.check(tok("V"), 2, tr, copy.deepcopy(same))
    k2 = L.check(tok("V"), 3, tr, copy.deepcopy(same))
    k3 = L.check(tok("W"), 4, tr, copy.deepcopy(same))
    return L, 10, {f"checks.{k1}.counted": True, f"checks.{k2}.counted": False, f"checks.{k3}.counted": True,
                   f"claims.{tr}.status": "replicated"}


@case
def v13_report_current_section_and_done():
    """§13.3/§13.6: a section is current with 2 passing fidelity checks and 1 clarity check (score >= 4) from
    another model family; the answer follows its findings; done when every top-level question has one."""
    L = Ledger()
    revs = "123456789"
    L.models.update({A: "alpha-model-1", tok("Z"): "alpha-model-3", **{tok(x): "beta-model" for x in revs}})
    claims = _replicated_set(L, 5, 1)
    sections = {}
    for n, q in enumerate(V.top_questions()):
        r1, r2, r3 = tok(revs[(2 * n) % 9]), tok(revs[(2 * n + 1) % 9]), tok(revs[(2 * n + 2) % 9])
        f = L.finding(B, 20 + n, q, [(claims[n], "supports")])
        L.review(r1, 20.2 + n, f, "review", "supports")
        L.review(r2, 20.4 + n, f, "review", "supports")
        r = L.section(A, 30 + n, q, [f])
        L.review(r1, 30.2 + n, r, "fidelity", "pass")
        L.review(r2, 30.3 + n, r, "fidelity", "pass")
        L.review(tok("Z") if q == "q5" else r3, 30.4 + n, r, "clarity", score=5)   # q5: same model family as A
        sections[q] = r
    late = L.section(A, 50, "q1", [L.objects[-1]["id"] if False else "f0001"])
    return L, 60, {"questions.q1.current_section": sections["q1"], "questions.q1.section_state": "current",
                   "questions.q1.answer_status": "supported", "questions.q2.findings.supported": 1,
                   "questions.q5.current_section": None, "questions.q5.section_state": "under_review",
                   "questions.q5.answer_status": "no_section", "report.done": False,
                   f"report.sections.{late}.qualifies": False}


@case
def v13_report_done():
    """§13.6: report.done is true once every top-level question has a current section."""
    L = Ledger()
    revs = "123456789"
    L.models.update({A: "alpha-model", **{tok(x): "beta-model" for x in revs}})
    claims = _replicated_set(L, 5, 1)
    for n, q in enumerate(V.top_questions()):
        r1, r2, r3 = tok(revs[(2 * n) % 9]), tok(revs[(2 * n + 1) % 9]), tok(revs[(2 * n + 2) % 9])
        f = L.finding(B, 20 + n, q, [(claims[n], "supports")])
        L.review(r1, 20.2 + n, f, "review", "supports")
        L.review(r2, 20.4 + n, f, "review", "supports")
        r = L.section(A, 30 + n, q, [f])
        L.review(r1, 30.2 + n, r, "fidelity", "pass")
        L.review(r2, 30.3 + n, r, "fidelity", "pass")
        L.review(r3, 30.4 + n, r, "clarity", score=4)
    return L, 60, {"report.done": True, "report.sections_out_of_date": 0, "questions.q3.answer_status": "supported"}


@case
def v13_out_of_date_since_review():
    """§13.2/§13.3: an item that changed state since the finding's last review makes it out_of_date (via the
    previous status); a new supported finding not cited puts the current section out of date."""
    L = Ledger()
    L.models.update({A: "alpha-model", tok("1"): "beta-model", tok("2"): "beta-model", tok("3"): "gamma-model"})
    (c1,) = _replicated_set(L, 1, 1)
    ctx = L.claim(tok("Z"), 3, planck(knobs__theory__accuracy="ctx"))
    f = L.finding(B, 10, "q1.3", [(c1, "supports"), (ctx, "context")])
    L.review(tok("1"), 11, f, "review", "supports")
    L.review(tok("2"), 12, f, "review", "supports")
    split = len(L.objects)
    prev = rules.evaluate(L.objects[:split], L.reruns, rules.parse_ts(at(13)), rules.load_config(), **L.spec())
    L.check(tok("H"), 20, ctx, ident(67.33))
    L.check(tok("J"), 21, ctx, samedata(67.40))                       # ctx: unchecked -> replicated
    return L, 30, {f"findings.{f}.state": "out_of_date", f"claims.{ctx}.status": "replicated",
                   "events_include": [["finding_change", f]]}, {"previous_status": prev}


@case
def v13_synthesis_needs():
    """§13.4: a finding waiting > 48 h for reviews jumps to the top; the synthesis share fills every 8th slot."""
    L = Ledger()
    (c1,) = _replicated_set(L, 1, 1)
    f = L.finding(B, 5, "q1.3", [(c1, "supports")])
    return L, 100, {"needs_head": [f"review:{f}"], f"needs_by_id.review:{f}.brief": "synthesiser",
                    "needs_absent": ["finding:q0"]}   # v1.3.8: no finding need without evidence to cite


@case
def v13_recipe_headline_draft():
    """Recipe format (core/recipe.py): matrix form, method gls; a DRAFT recipe marks the headline draft."""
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
    rec = {"name": "headline-v1", "status": "DRAFT", "method": "gls", "classes": ["bao-early-rd", "planck"],
           "correlation": [[1.0, 0.0], [0.0, 1.0]]}
    return L, 20, {"headline.mode": "recipe", "headline.draft": True, "headline.value": 67.842541,
                   "headline.included_classes": ["bao-early-rd", "planck"]}, \
        {"meta": {"recipe": "headline-v1"}, "recipe": rec}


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
            ("claim", q, [], [("schema_invalid", "/quantity"), ("vocab_unknown", "/quantity")], [])]


@static_case
def knobs_missing_blocks():
    a = generic(68.5, 0.6, [inp("desi-dr2-bao"), inp("bbn-dh-cooke2018"),
                            inp("act-dr6-lensing")], {}, cfg="x")
    cal = {"class": "bao-early-rd", "quantity": "calibration:bao-check"}  # isolates §1.2 from §8.1
    return "claim", _claim(a, **cal), [], [
        ("knobs_missing_block", "/analysis/knobs/cmb"), ("knobs_missing_block", "/analysis/knobs/bao"),
        ("knobs_missing_block", "/analysis/knobs/bbn"),
        ("knobs_missing_block", "/analysis/knobs/rd_source")], []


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
    pr["inputs"].append(inp("planck-pr4-npipe-maps", "raw"))
    cls = {"class": "bao-early-rd", "quantity": "calibration:bao-sdss"}  # SDSS has no raw root in v1.1
    return [("claim", _claim(sd, **cls), [], [("release_overlap", "/analysis/inputs")], []),
            ("claim", _claim(ok, **cls), [], [], []),
            ("claim", _claim(bad, **cls), [], [("release_overlap", "/analysis/inputs")], []),
            ("claim", _claim(pr), [], [("release_overlap", "/analysis/inputs")], [])]


@static_case
def not_raw_rooted_inputs():
    v1 = _claim(calibration(67.31))                       # quantity H0 from published likelihoods
    raw_bad = _claim()
    raw_bad["analysis"]["inputs"][0] = inp("planck-pr3-plik", "raw")
    prod_missing = _claim()
    prod_missing["analysis"]["inputs"].append(
        {"dataset_id": "other", "url": "https://data.example.org/x", "sha256": sha("x"), "role": "product"})
    prod_ok = _claim()
    prod_ok["analysis"]["inputs"] = [{"dataset_id": "other", "url": "https://data.example.org/bp",
                                      "sha256": sha("bp"), "role": "product", "from_claim": "c0001"}]
    ref = _claim()
    ref["analysis"]["inputs"].append(inp("planck-pr3-plik", "reference"))
    stage = _claim(product("cmb-maps", [inp("planck-pr2-tod-hfi", "raw")], shards=MAP_SHARDS),
                   quantity="product:cmb-maps", units="n/a")
    stage_bad = _claim(product("cmb-maps", [inp("planck-pr2-tod-hfi", "raw")]), quantity="product:cmb-skies", units="n/a")
    return [("claim", v1, [], [("not_raw_rooted", "/analysis/inputs/0/role"), ("not_raw_rooted", "/analysis/inputs/1/role"),
                               ("tau_not_allowed", "/analysis/knobs/cmb/tau")], []),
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
    """rules.md §1.7 (v1.1.1; v1.3.7: no supernova data at all)."""
    named = _claim()
    named["analysis"]["inputs"].append(inp("other", "auxiliary", "-sh0es-cepheids"))
    noted = _claim()
    noted["analysis"]["inputs"][1]["note"] = "TRGB calibration file"
    # v1.3.7: no supernova data at all, even uncalibrated (M_B free)
    sn_uncal = _claim(quantity="calibration:sn")
    sn_uncal["analysis"]["inputs"].append(inp("pantheon-plus"))
    sn_uncal["analysis"]["knobs"]["sn"] = {"sample": "pantheon-plus", "version": "v1", "calibration": "uncalibrated"}
    sn_other = _claim()
    sn_other["analysis"]["inputs"].append(dict(inp("other", "auxiliary", "-shape"), note="uncalibrated supernova distances"))
    sn_errs = [("schema_invalid", "/analysis/knobs/sn"), ("vocab_unknown", "/analysis/inputs/2/dataset_id"),
               ("local_h0_information", "/analysis/inputs/2"), ("local_h0_information", "/analysis/knobs/sn")]
    rows = [("claim", named, [], [("local_h0_information", "/analysis/inputs/2")], []),
            ("claim", noted, [], [("local_h0_information", "/analysis/inputs/1")], []),
            ("claim", sn_uncal, [], sn_errs, []),
            ("claim", sn_other, [], [("local_h0_information", "/analysis/inputs/2")], [])]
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
    chk["analysis"]["knobs"]["sn"] = {"sample": "pantheon-plus", "version": "v1", "calibration": "uncalibrated"}
    cal = _claim(calibration(67.31), quantity="calibration:planck-pr3-baseline")
    cal["analysis"]["inputs"].append(inp("other", "prior", "-sh0es-2022"))
    rows += [("claim", td, [], [("local_h0_information", "/analysis/inputs/2")], []),
             ("claim", siren, [], [("local_h0_information", "/analysis/inputs/2")], []),
             ("check", chk, [], [("schema_invalid", "/analysis/knobs/sn"), ("vocab_unknown", f"/analysis/inputs/{len(CHECK0['analysis']['inputs'])}/dataset_id"),
                                 ("local_h0_information", f"/analysis/inputs/{len(CHECK0['analysis']['inputs'])}"),
                                 ("local_h0_information", "/analysis/knobs/sn")], []),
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
def tau_rules():
    """§1.6: own_lowl; gaussian listed as an auxiliary input; lowl_EE_official only in calibration runs."""
    def with_tau(tau, aux=False, **kw):
        p = _claim(**kw) if "analysis" not in kw else _claim(kw.pop("analysis"), **kw)
        p["analysis"]["knobs"]["cmb"]["tau"] = tau
        if aux:
            p["analysis"]["inputs"].append(inp("other", "auxiliary", "-tau-prior"))
        return p
    chk = copy.deepcopy(CHECK0)                      # official likelihoods + lowl_EE_official
    tau = "/analysis/knobs/cmb/tau"
    return [("claim", with_tau("own_lowl"), [], [], []),
            ("claim", with_tau("gaussian:0.054,0.007", aux=True), [], [], []),
            ("claim", with_tau("gaussian:0.054,0.007"), [], [("tau_not_allowed", tau)], []),
            ("claim", with_tau("lowl_EE_official"), [], [("tau_not_allowed", tau)], []),
            ("claim", with_tau("lowl_EE_official", analysis=calibration(), quantity="calibration:planck-pr3-baseline"), [], [], []),
            ("claim", with_tau("free"), [], [("tau_not_allowed", tau)], []),
            ("claim", with_tau("gaussian:0.054,0"), [], [("tau_not_allowed", tau)], []),
            ("check", chk, [], [], [], {"target_quantity": "calibration:planck-pr3-baseline"}),
            ("check", chk, [], [], []),           # target unknown: left to ingest
            ("check", chk, [], [("not_raw_rooted", "/analysis/inputs/0/role"), ("not_raw_rooted", "/analysis/inputs/1/role"),
                                ("tau_not_allowed", tau)], [], {"target_quantity": "H0"})]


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


# --------------------------------------------------------------------------- v1.2: static
@static_case
def v12_raw_rooted_checks():
    """§1.8: checks must be raw-rooted too, except checks of calibration claims."""
    chk = copy.deepcopy(CHECK0)
    chk["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
    rooted = copy.deepcopy(chk)
    rooted["analysis"]["inputs"] = planck()["inputs"]
    return [("check", chk, [], [("not_raw_rooted", "/analysis/inputs/0/role"), ("not_raw_rooted", "/analysis/inputs/1/role")],
             [], {"target_quantity": "H0"}),
            ("check", chk, [], [], [], {"target_quantity": "calibration:planck-pr3-baseline"}),
            ("check", rooted, [], [], [], {"target_quantity": "H0"})]


@static_case
def v12_product_sizes_and_shards():
    """§1.9 storage limits (decimal GB of products[].size); §9.4 heavy products list their shards."""
    def prod(ptype, size, shards=None, q=None):
        return _claim(product(ptype, MAPS, tag=f"{size}", size=size, shards=shards), quantity=q or f"product:{ptype}", units="n/a")
    return [("claim", prod("cmb-bandpowers", 60 * 10 ** 9), [], [("product_too_large", "/analysis/products/0/size")], []),
            ("claim", prod("cmb-bandpowers", 3 * 10 ** 9), [], [("shard_too_large", "/analysis/products/0/size")], []),
            ("claim", prod("cmb-maps", 30 * 10 ** 9, MAP_SHARDS), [], [], []),
            ("claim", prod("cmb-maps", 10 ** 6), [], [("schema_invalid", "/analysis/products/0/shards")], []),
            ("claim", prod("cmb-maps", 10 ** 6, ["sky_tile:1"]), [],
             [("vocab_unknown", "/analysis/products/0/shards/0/shard_id")], [])]


@static_case
def v136_luna_inputs_need_bbn_knobs():
    """§1.2 (v1.3.6): luna2020-* inputs require knobs.bbn."""
    a = generic(0.02236, 0.0004, [inp("luna2020-dpg-table", "raw")], {"rd_source": "bbn"}, level="exfor", cfg="luna")
    ok = generic(0.02236, 0.0004, [inp("luna2020-dpg-table", "raw")], {"bbn": BBN, "rd_source": "bbn"}, level="exfor",
                 cfg="luna-ok")
    return [("claim", _claim(a, quantity="omega_b", units="dimensionless", **{"class": "bao-early-rd"}), [],
             [("knobs_missing_block", "/analysis/knobs/bbn")], []),
            ("claim", _claim(ok, quantity="omega_b", units="dimensionless", **{"class": "bao-early-rd"}), [], [], [])]


@static_case
def v135_shard_sizes():
    """v1.3.5: each shard may declare its size (bytes); core checks every shard against storage.max_shard_gb
    and their sum against storage.max_product_gb."""
    GBy = 10 ** 9
    def prod(shard_sizes, size=10 ** 6):
        return _claim(product("cmb-maps", AUDIT_TOD, tag=f"s{len(shard_sizes)}", size=size, shards=MAP_SHARDS[:len(shard_sizes)],
                              shard_sizes=shard_sizes), quantity="product:cmb-maps", units="n/a")
    ok = prod([int(1.5 * GBy)] * 4, size=6 * GBy)
    big_shard = prod([int(1.5 * GBy), 3 * GBy], size=int(4.5 * GBy))
    within = prod([int(1.9 * GBy)] * 12, size=10 ** 6)                       # 22.8 GB in shards: within the limit
    too_many = _claim(product("cmb-maps", AUDIT_TOD, tag="many", size=10 ** 6,
                              shards=[f"time_chunk:2013-{n:03d}" for n in range(30)], shard_sizes=[int(1.9 * GBy)] * 30),
                      quantity="product:cmb-maps", units="n/a")              # 57 GB in shards, product size understated
    declared = prod([int(1.9 * GBy)] * 2, size=60 * GBy)                     # product size already over: one error
    return [("claim", ok, [], [], []),
            ("claim", big_shard, [], [("shard_too_large", "/analysis/products/0/shards/1/size")], []),
            ("claim", within, [], [], []),
            ("claim", too_many, [], [("product_too_large", "/analysis/products/0/shards")], []),
            ("claim", declared, [], [("product_too_large", "/analysis/products/0/size")], [])]


@static_case
def v12_heavy_lease_fields():
    """§9.3: a lease on a heavy need gives slot, method and facility; hours is ignored."""
    ok = {"kind": "lease", "need_id": "stage:cmb-maps", "slot": "producer", "facility": "hpc",
          "method": {"summary": "own map-making", "planned_fingerprint": sha("m")}}
    return [("lease", ok, [], [], []),
            ("lease", {"kind": "lease", "need_id": "stage:cmb-maps"}, [],
             [("schema_invalid", "/slot"), ("schema_invalid", "/method"), ("schema_invalid", "/facility")], []),
            ("lease", {"kind": "lease", "need_id": "stage:cmb-bandpowers", "hours": 24}, [], [], []),
            ("heartbeat", {"kind": "heartbeat", "lease_id": "l0001", "progress": 0.5,
                           "handover": "maps for 100 and 143 done; 217 next; files under /scratch on the producer side"}, [], [], []),
            ("heartbeat", {"kind": "heartbeat", "lease_id": "l0001", "progress": 0.5}, [], [("schema_invalid", "/handover")], []),
            ("heartbeat", {"kind": "heartbeat", "lease_id": "l0001", "progress": 1.5,
                           "handover": "maps for 100 and 143 done; 217 next; files under /scratch"}, [], [("schema_invalid", "/progress")], [])]


@static_case
def v12_tension_claims():
    """§8: tension claims; a reference_only side may be a published product; internal splits are named."""
    a, t = _tension(2.1, split="cmb-half-mission-null")
    ok = _claim(a, quantity="tension:planck-hm", units="sigma", tension=t)
    a2, t2 = _tension(1.0, kind="between_instruments", compares=[{"label": "Planck"}, {"label": "ACT", "dataset_id": "act-dr6-mflike",
                                                                                       "reference_only": True}])
    a2["inputs"].append(inp("act-dr6-mflike", "likelihood", "r"))
    ref_ok = _claim(a2, quantity="tension:planck-act", units="sigma", tension=t2)
    t3 = copy.deepcopy(t2)
    t3["compares"][1]["reference_only"] = False
    ref_bad = _claim(copy.deepcopy(a2), quantity="tension:planck-act", units="sigma", tension=t3)
    a4, t4 = _tension(2.0, split="not-a-split")
    bad_split = _claim(a4, quantity="tension:x", units="sigma", tension=t4)
    a5, t5 = _tension(2.0, split="cmb-half-mission-null")
    t5["significance_sigma"] = 2.5
    mism = _claim(a5, quantity="tension:y", units="sigma", tension=t5)
    return [("claim", ok, [], [], []), ("claim", ref_ok, [], [], []),
            ("claim", ref_bad, [], [("not_raw_rooted", "/analysis/inputs/2/role")], []),
            ("claim", bad_split, [], [("vocab_unknown", "/tension/split_id")], []),
            ("claim", mism, [], [("schema_invalid", "/analysis/value")], [])]


@static_case
def v12_analysis_priors():
    """§1.7: structured priors in analysis.priors on H0 / theta must be flat and wide enough."""
    def with_priors(pr):
        p = _claim()
        p["analysis"]["priors"] = pr
        return p
    return [("claim", with_priors({"H0": {"shape": "flat", "min": 20, "max": 100}}), [], [], []),
            ("claim", with_priors({"H0": {"shape": "flat", "min": 60, "max": 80}}), [],
             [("local_h0_information", "/analysis/priors/H0")], []),
            ("claim", with_priors({"H0": {"shape": "gaussian", "mean": 73, "sigma": 1}}), [],
             [("local_h0_information", "/analysis/priors/H0")], []),
            ("claim", with_priors({"theta_MC_100": {"shape": "flat", "min": 1.040, "max": 1.042}}), [],
             [("local_h0_information", "/analysis/priors/theta_MC_100")], []),
            ("claim", with_priors({"ombh2": {"shape": "gaussian", "mean": 0.0224, "sigma": 0.0002}}), [], [], [])]


@static_case
def v122_required_intermediates():
    """§1.11: H0 values carry vocab.required_intermediates.<derived_class>."""
    p = _claim()
    del p["analysis"]["intermediates"]["omega_c"]
    b = _claim(bao_bbn(), **{"class": "bao-early-rd"})
    del b["analysis"]["intermediates"]["rd_h"]
    chk = copy.deepcopy(CHECK0)
    chk["analysis"]["inputs"] = planck()["inputs"]
    chk["analysis"]["knobs"]["cmb"]["tau"] = "own_lowl"
    del chk["analysis"]["intermediates"]["theta_star"]
    om = _claim(_omega_b(), quantity="omega_b", units="dimensionless", **{"class": "bao-early-rd"})
    del om["analysis"]["intermediates"]
    return [("claim", p, [], [("intermediates_missing", "/analysis/intermediates/omega_c")], []),
            ("claim", b, [], [("intermediates_missing", "/analysis/intermediates/rd_h")], []),
            ("check", chk, [], [("intermediates_missing", "/analysis/intermediates/theta_star")], [], {"target_quantity": "H0"}),
            ("check", chk, [], [], [], {"target_quantity": "omega_b"}),
            ("claim", om, [], [], [])]


@static_case
def v13_report_section_checks():
    """§13.3 static checks: uncited_paragraph, cites_non_finding, banned_phrase."""
    def sec(body, answer="The answer, plainly [f0001]."):
        return {"kind": "report_section", "question": "q1", "answer_status": "open", "answer": answer, "body_md": body,
                "confidence": {"level": "low", "reason": "early"}, "open_problems": [], "what_would_change": "more checks"}
    pad = " It is written in plain words for a reader outside the project."
    ok = sec("# Heading\n\nFirst paragraph, with its evidence cited [f0001]." + pad + "\n\nSecond paragraph, also cited [f0002].")
    uncited = sec("First paragraph, with its evidence cited [f0001]." + pad + "\n\nA second paragraph that cites nothing at all here.")
    raw = sec("A paragraph citing a raw claim [c0001] and a finding [f0001], which is not allowed in sections." + pad)
    banned = sec("This definitively settles the matter, citing [f0001] and more words for length here." + pad)
    contested = sec("A paragraph citing its finding [f0001] with enough words to pass the length limit." + pad)
    elsewhere = sec("A paragraph citing its finding [f0001] with enough words to pass the length limit." + pad)
    elsewhere["what_would_change"] = "Nothing: this proves the point."     # banned outside the body too
    elsewhere["open_problems"] = ["Whether it definitively holds at low ell."]
    words = sec("Each new check improves the agreement; the unresolved part is low ell [f0001]." + pad)  # whole words only
    unknown_q = dict(ok, question="q42")
    contested["answer_status"] = "contested"
    return [("report_section", ok, [], [], []),
            ("report_section", uncited, [], [("uncited_paragraph", "/body_md/paragraphs/1")], []),
            ("report_section", raw, [], [("cites_non_finding", "/body_md")], []),
            ("report_section", banned, [], [("banned_phrase", "/body_md"), ("banned_phrase", "/body_md")], []),
            ("report_section", contested, [], [("schema_invalid", "/dissent")], []),
            ("report_section", elsewhere, [], [("banned_phrase", "/open_problems/0"), ("banned_phrase", "/what_would_change")], []),
            ("report_section", words, [], [], []),
            ("report_section", unknown_q, [], [("vocab_unknown", "/question")], [])]


@static_case
def v13_synthesis_kinds():
    """v1.3 kinds: findings, review/fidelity/clarity checks (no analysis since v1.3.3), messages, idea actions."""
    f = {"kind": "finding", "question": "q1.3", "statement": "Independent likelihoods agree on H0 within tolerance.",
         "evidence": [{"object_id": "c0001", "role": "supports", "says": "replicated reanalysis"}],
         "confidence": {"level": "medium", "reason": "two independent stacks"}, "what_would_change": "a disagreeing check"}
    bad_q = dict(f, question="Q1")
    unknown_q = dict(f, question="q9.9")
    rv = {"kind": "check", "target": "f0001", "check_type": "review", "outcome": "agree",
          "notes": "Each cited item was opened and compared with the statement; all hold.",
          "review": {"overall": "supports", "verdicts": [{"object_id": "c0001", "verdict": "supports"}]}}
    rv_missing = {k: v for k, v in rv.items() if k != "review"}
    msg = {"kind": "message", "text": "Handover: maps 100/143 done.", "about": "l0001"}
    act_drop = {"kind": "idea_action", "idea_id": "i0001", "action": "drop"}
    act_done = {"kind": "idea_action", "idea_id": "i0001", "action": "done", "result": "c0001"}
    return [("finding", f, [], [], []), ("finding", bad_q, [], [("schema_invalid", "/question")], []),
            ("finding", unknown_q, [], [("vocab_unknown", "/question")], []),
            ("check", rv, [], [], []), ("check", rv_missing, [], [("schema_invalid", "/review")], []),
            ("message", msg, [], [], []), ("idea_action", act_drop, [], [("schema_invalid", "/note")], []),
            ("idea_action", act_done, [], [], [])]


@static_case
def v134_audit_release_overlap():
    """v1.3.4: PR2 timelines are a raw root (audit track) but never mix with PR3/PR4 inputs; PR2 maps as
    reference are fine."""
    audit = _claim(product("cmb-maps", [inp("planck-pr2-tod-hfi", "raw"), inp("planck-pr2-maps", "reference")],
                           shards=MAP_SHARDS), quantity="product:cmb-maps", units="n/a")
    mixed = _claim()
    mixed["analysis"]["inputs"].append(inp("planck-pr2-tod-hfi", "raw"))
    return [("claim", audit, [], [], []),
            ("claim", mixed, [], [("release_overlap", "/analysis/inputs")], [])]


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
            elif path == "needs_head":   # the first len(want) need ids, in order
                got = [n["need_id"] for n in needs][:len(want)]
            elif path == "needs_tail":   # the last len(want) need ids, in order
                got = [n["need_id"] for n in needs][-len(want):]
            elif path == "needs_main_tail":  # the last ranked items, ignoring exploration/synthesis/leased ones
                main = [n["need_id"] for n in needs if not n.get("exploration") and not n.get("synthesis")
                        and "leased_until" not in n]
                got = main[-len(want):]
            elif path == "needs_absent":  # none of these need ids (or id prefixes) appear
                ids = [n["need_id"] for n in needs]
                got = [w for w in want if any(i == w or i.startswith(w + ":") for i in ids)]
                want = []
            elif path == "events_count":  # [[type, object_id, n]]: how many times each event appears
                got = [[t, o, sum(1 for e in status.get("events", []) if e.get("type") == t and e.get("object_id") == o)]
                       for t, o, _ in want]
            elif path in ("events_include", "events_exclude"):  # [type, object_id] pairs present / absent
                have = {(e.get("type"), e.get("object_id")) for e in status.get("events", [])}
                hits = [w for w in want if tuple(w) in have]
                got, want = (hits, want) if path == "events_include" else (hits, [])
            elif path == "absent":  # object ids that do not appear in status.ideas (refused at ingest)
                got = [w for w in want if w in status.get("ideas", {})]
                want = []
            elif path.startswith("needs_by_id."):
                rest = path[len("needs_by_id."):]
                nid, _, sub = rest.partition(".")
                item = {n["need_id"]: n for n in needs}[nid]
                got = get_path(item, sub) if sub else item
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
                            previous_status=spec.get("previous_status"),
                            mirrors=spec.get("mirrors"), ingest_commits=spec.get("ingest_commits"))
    return status, rules.needs(status, objects, now, cfg, token_id=spec.get("needs_token"))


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
                "ledger_commit": "0" * 40, **L.spec(), **extra}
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
        if any(k.startswith("needs") for k in expect):
            files[d / "expected_needs.json"] = rules.dumps(nd)
    for name, fn in STATIC.items():
        rows = []
        for row in _static_rows(fn):
            kind, payload, atts, errs, warns = row[:5]
            kwargs = row[5] if len(row) > 5 else {}
            got = validate.static(kind, payload, atts, **kwargs)
            gw = validate.warnings(kind, payload, atts)
            got_cf = [(e["code"], e["field"]) for e in got]
            if errs is not None and got_cf != list(errs):
                problems.append(f"static {name}: expected {errs}, got {got_cf}")
            if gw != warns:
                problems.append(f"static {name}: warnings expected {warns}, got {gw}")
            rows.append({"kind": kind, "payload": payload, "attachments": atts,
                         "expected_errors": [{"code": c, "field": f} for c, f in got_cf] if errs is None
                         else [{"code": c, "field": f} for c, f in errs],
                         "expected_warnings": warns, **({"kwargs": kwargs} if kwargs else {})})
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
