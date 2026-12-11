"""Unit tests: determinism, purity, fingerprints, names, snapshot sync."""
import ast
import json
import pathlib
import random
from datetime import datetime, timezone

from core import fingerprint as fpm
from core import names, rules
from core.tests.golden.build import run_case
from core.tests.golden.factory import planck

CORE = pathlib.Path(__file__).resolve().parents[1]
GOLDEN = CORE / "tests" / "golden"
CFG = rules.load_config()


def test_evaluate_is_order_independent_and_byte_stable():
    for d in sorted(p for p in GOLDEN.iterdir() if (p / "expected_status.json").exists()):
        objects = [json.loads(x) for x in (d / "objects.jsonl").read_text().splitlines()]
        reruns = json.loads((d / "reruns.json").read_text())
        spec = json.loads((d / "case.json").read_text())
        first = rules.dumps(run_case(objects, reruns, spec, CFG))
        shuffled = objects[:]
        random.Random(7).shuffle(shuffled)
        assert rules.dumps(run_case(shuffled, dict(reversed(list(reruns.items()))), spec, CFG)) == first, d.name


def test_evaluate_does_not_mutate_inputs():
    d = GOLDEN / "replicated_and_class_representative"
    text = (d / "objects.jsonl").read_text()
    objects = [json.loads(x) for x in text.splitlines()]
    run_case(objects, json.loads((d / "reruns.json").read_text()), json.loads((d / "case.json").read_text()), CFG)
    assert "".join(json.dumps(o, sort_keys=True) + "\n" for o in objects) == text


FORBIDDEN = {"os", "io", "socket", "subprocess", "urllib", "http", "requests", "shutil", "tempfile", "pathlib"}


def test_core_modules_do_no_io_at_module_level():
    for path in CORE.glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in tree.body:  # module-level imports only; load_config imports lazily
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                assert not {m.split(".")[0] for m in mods} & FORBIDDEN, (path.name, mods)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in ("open", "eval", "exec"), path.name


def test_fingerprint_ignores_value_order_and_config_bytes():
    a = planck(67.31)
    b = planck(68.0)
    b["knobs"]["cmb"]["spectra"] = ["EE", "TT", "TE"]
    b["knobs"]["theory"]["n_eff"] = 3.0440
    b["inputs"] = list(reversed(b["inputs"]))
    assert fpm.fingerprint(a, b"x") == fpm.fingerprint(b, b"y")
    c = planck(knobs__theory__code="CLASS")
    assert fpm.fingerprint(a, b"") != fpm.fingerprint(c, b"")


def test_overlap_and_independence_are_symmetric():
    a = planck()
    b = planck(knobs__cmb__ell_ranges={"TT": [30, 2000]})
    assert fpm.overlap(a, b) == fpm.overlap(b, a) == "same-data"
    assert fpm.independence(a, b) == fpm.independence(b, a) == "analysis"
    assert fpm.overlap(a, a) == "identical" and fpm.independence(a, a) == "none"


def test_gls_single_class_and_pte():
    out = rules.gls({"planck": {"value": 67.3, "sigma": 0.5}}, {"correlation": {}})
    assert out == {"value": 67.3, "sigma": 0.5, "chi2": 0.0, "pte": 1.0, "included_classes": ["planck"]}
    assert abs(rules._gammq(1.0, 1.0) - 0.36787944) < 1e-7  # chi2 dof 2 at x=2


def test_names_deterministic_and_valid():
    t = "0123456789ABCDEFGHJKMNPQRS"
    assert names.is_token_id(t) and not names.is_token_id("I" * 26)
    assert names.name(t) == names.name(t)
    adj, noun = names.name(t).split("-")
    assert adj in names.ADJECTIVES and noun in names.NOUNS
    assert list(names.ADJECTIVES) == sorted(names.ADJECTIVES) and list(names.NOUNS) == sorted(names.NOUNS)
    assert len(set(names.name(f"{i:026d}") for i in range(500))) > 400


def test_snapshot_matches_contracts():
    from core.tools import gen_snapshot
    assert (CORE / "_snapshot.py").read_text() == gen_snapshot.build()


def test_rules_config_has_every_threshold():
    for path in [("tolerances", "identical_sigma"), ("tolerances", "same_data_sigma"), ("tolerances", "nested_k"),
                 ("tolerances", "disjoint_k"), ("spotcheck", "chi2_abs_tolerance"), ("spotcheck", "h0_sigma_tolerance"),
                 ("spotcheck", "timeout_minutes", "default"), ("stages", "cmb-maps"), ("gate", "baseline_h0"),
                 ("needs", "lease_hours_default"), ("needs", "exploration_every"), ("recipe_path",)]:
        assert CFG.get(*path) is not None, path
    assert CFG.timeout_min("ground-cmb") == 120 and CFG.timeout_min("planck") == 45


def test_naive_now_is_treated_as_utc():
    s1 = rules.evaluate([], {}, datetime(2026, 12, 1), CFG)
    s2 = rules.evaluate([], {}, datetime(2026, 12, 1, tzinfo=timezone.utc), CFG)
    assert s1 == s2 and s1["headline"] == {"mode": "class_table_only"}


def test_configscan_parser_and_fail_open():
    from core import configscan as cs
    assert cs.parse_yaml_subset("a:\n  b: [1, 2]\n  c: {d: x}\nl:\n  - p\n  - q\n") == \
        {"a": {"b": [1, 2], "c": {"d": "x"}}, "l": ["p", "q"]}
    assert cs.parse_yaml_subset("a: 1\n   b: 2\n") is None          # outside the subset
    assert cs.scan("cobaya_updated_yaml", "a: 1\n   b: 2\n", 40, []) == []  # unreadable: fail-open
    assert cs.scan("class_ini", "H0 = 73\n", 40, []) == []            # class_ini sets no priors


def test_warning_items_shape():
    from core import validate
    from core.tests.golden.factory import inp, planck
    a = planck()
    a["inputs"][0]["url"] = "https://drive.google.com/file/x"
    a["inputs"].append(inp("other", "auxiliary", "-t"))
    p = {"kind": "claim", "quantity": "H0", "analysis": a}
    items = validate.warning_items("claim", p, [])
    assert [(w["code"], w["field"], w["severity"]) for w in items] == [
        ("personal_host", "/analysis/inputs/0/url", "warning"), ("auxiliary_input", "/analysis/inputs/2/role", "warning")]
    assert validate.warnings("claim", p, []) == ["personal_host"]


def test_stage_metric_names_match_kit():
    """Every metric core scores (rules_v1.yaml#stages) is one the kit tells producers to post."""
    import importlib.util

    import pytest
    path = CORE.parent / "kit" / "h0e.py"
    if not path.exists():
        pytest.skip("kit not in this checkout")
    spec = importlib.util.spec_from_file_location("h0e_for_core_test", path)
    h0e = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h0e)
    if hasattr(h0e, "STAGE_METRICS"):   # kit up to v1.2: its own list of metric names
        for ptype, crit in CFG.get("stages").items():
            if ptype not in h0e.STAGE_METRICS:
                continue  # a stage the kit has not adopted yet is reported by the kit's own tests
            needed = set(crit) | {r["ratio_with"] for r in crit.values() if "ratio_with" in r}
            assert needed <= set(h0e.STAGE_METRICS[ptype]), ptype
    else:                               # kit from v1.3: bundles rules_v1.yaml itself; it must be current
        assert h0e.bundle()["rules"]["stages"] == CFG.get("stages")


def test_shard_draw_is_exact():
    """§9.5: seed = sha256(content|commit|ingested_at); k = ceil(f*N); smallest sha256(seed|shard_id)."""
    import hashlib
    import math

    from core import heavy
    seed = heavy.sample_seed("a" * 64, "b" * 40, "2026-12-01T00:06:00Z")
    assert seed == hashlib.sha256(("a" * 64 + "|" + "b" * 40 + "|2026-12-01T00:06:00Z").encode()).hexdigest()
    shards = [f"frequency:{f}" for f in (30, 44, 70, 100, 143, 217, 353, 545, 857)] + ["time_chunk:x"]
    got = heavy.draw_sample(seed, shards, 0.15)
    want = sorted(shards, key=lambda s: hashlib.sha256((seed + "|" + s).encode()).hexdigest())[:math.ceil(0.15 * 10)]
    assert got == want and len(got) == 2
    assert heavy.draw_sample(seed, shards, 0.10) == want[:1]          # ceil(1.0) = 1, not 2
    assert heavy.draw_sample(seed, list(reversed(shards)), 0.15) == got  # order of listing is irrelevant


def test_lease_refusal_at_ingest():
    """rules.lease_refusal(): the ingest-time decision, from the objects ingested before the lease."""
    d = GOLDEN / "v12_heavy_slots_leases_refusals"
    objects = [json.loads(x) for x in (d / "objects.jsonl").read_text().splitlines()]
    objects.sort(key=rules.order_key)
    refused = json.loads((d / "expected_status.json").read_text())["slots"]["stage:bao-redshifts"]["refused"]
    for i, o in enumerate(objects):
        if o["kind"] == "lease" and o["payload"]["need_id"] == "stage:bao-redshifts":
            assert rules.lease_refusal(o, objects[:i], CFG) == refused.get(o["id"]), o["id"]
    assert rules.lease_refusal({"id": "l9999", "kind": "lease", "payload": {"kind": "lease", "need_id": "check:c0001"}},
                               objects, CFG) is None   # non-heavy needs are never refused


def test_evaluate_signature_is_keyword_explicit():
    import inspect
    sig = inspect.signature(rules.evaluate)
    assert list(sig.parameters)[:4] == ["objects", "reruns", "now", "config"]
    assert all(sig.parameters[k].kind is inspect.Parameter.KEYWORD_ONLY
               for k in ("ledger_commit", "meta", "recipe", "previous_status", "mirrors", "ingest_commits"))
    assert inspect.signature(rules.needs).parameters["token_id"].kind is inspect.Parameter.KEYWORD_ONLY


def test_idea_refusal_and_limit_refusal_at_ingest():
    from core import ideas, limits
    from core.tests.golden.factory import Ledger, tok
    L = Ledger(auto_onboard=False)
    i1 = L.idea(tok("A"), 1, "x")
    own = {"id": "v9001", "kind": "vote", "token_id": tok("A"), "received_at": "2026-12-01T02:00:00Z",
           "payload": {"kind": "vote", "idea_id": i1}}
    assert ideas.idea_refusal(own, L.objects, CFG) == "idea_limit"           # own idea
    other = dict(own, token_id=tok("B"))
    assert ideas.idea_refusal(other, L.objects, CFG) is None
    base = "2026-12-01T00:00:%02dZ"
    objs = [{"id": f"m{n:04d}", "kind": "message", "token_id": tok("C"), "received_at": base % n,
             "payload": {"kind": "message", "text": "hi"}} for n in range(30)]
    nxt = {"id": "m0099", "kind": "message", "token_id": tok("C"), "received_at": base % 31, "payload": {}}
    assert limits.limit_refusal(nxt, objs, CFG) == "rate_limited"             # 31 writes in a minute
    assert limits.limit_refusal(dict(nxt, token_id=tok("D")), objs, CFG) is None


def test_recipe_normalize_validates():
    import pytest

    from core import recipe
    ok = recipe.normalize({"method": "gls", "classes": ["planck", "rd-free"], "correlation": [[1, 0.2], [0.2, 1]]})
    assert ok["correlation"] == {"planck": {"rd-free": 0.2}, "rd-free": {"planck": 0.2}}
    for bad in ({"method": "median"}, {"classes": ["planck", "combined"]},
                {"classes": ["planck", "rd-free"], "correlation": [[1, 0.2], [0.3, 1]]},
                {"classes": ["planck", "rd-free"], "correlation": [[1, 1.0], [1.0, 1]]}):
        with pytest.raises(recipe.RecipeError):
            recipe.normalize(bad)
    stub = rules.load_config(recipe=str(CORE.parent / "science" / "recipes" / "headline-v1.yaml"))
    assert stub.get("recipe")["status"] == "DRAFT"


def test_digest_content_and_triggers():
    d = GOLDEN / "v13_report_done"
    objects = [json.loads(x) for x in (d / "objects.jsonl").read_text().splitlines()]
    status = json.loads((d / "expected_status.json").read_text())
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    first = rules.digest(status, objects, now, digest_id="d0001")
    assert first["closing"] is True and first["done"] is True and first["sections"]["q1"]["answer_status"] == "supported"
    assert rules.digest(status, objects, now)["id"] is None          # ingest assigns the id afterwards
    assert len(first["changelog"]["findings_changed"]) == len(status["findings"])
    assert rules.digest_due(status, None, now, CFG) == ["first digest"]
    again = rules.digest(status, objects, now, digest_id="d0002", previous_digest=first)
    assert again["changelog"] == {"findings_changed": [], "sections_replaced": []} and again["closing"] is False
    assert rules.digest_due(status, dict(first, classes_reproduced=list(status["classes"])), now, CFG) == []
    assert first["classes_reproduced"] == []          # no class has its whole main chain replicated here
    chain_case = json.loads((GOLDEN / "v11_raw_rooted_chain_is_eligible" / "expected_status.json").read_text())
    assert rules.digest(chain_case, [], now)["classes_reproduced"] == ["planck"]
    assert rules.digest_due(chain_case, rules.digest(chain_case, [], now), now, CFG) == []


def test_review_coverage_helper():
    from core import validate
    finding = {"evidence": [{"object_id": "c0001"}, {"object_id": "a0001"}]}
    review = {"check_type": "review", "review": {"verdicts": [{"object_id": "c0001", "verdict": "supports"}]}}
    errs = validate.review_coverage(review, finding)
    assert [(e["code"], e["field"]) for e in errs] == [("schema_invalid", "/review/verdicts")]
    assert "missing a0001" in errs[0]["hint"]
    review["review"]["verdicts"].append({"object_id": "a0001", "verdict": "partial"})
    assert validate.review_coverage(review, finding) == []


def test_v1323_slope_err_floor():
    """v1.3.23: cmb-bandpowers slopes use max(err, 0.05); identical and sub-0.1-sigma products pass."""
    from core.agree import criteria_pass
    from core.config import load_config
    crit = load_config().get("stages", "cmb-bandpowers")
    base = {"rms_dev_over_sigma": 0.0, "slope_a": 0.0, "slope_a_err": 0.0, "slope_b": 0.0, "slope_b_err": 0.0}
    assert criteria_pass(crit, base)                                                   # identical product
    assert criteria_pass(crit, {**base, "slope_a": 0.05, "slope_a_err": 1e-6})         # smooth 0.05 sigma offset
    assert not criteria_pass(crit, {**base, "slope_a": 0.2, "slope_a_err": 1e-6})      # smooth 0.2 sigma offset
    assert not criteria_pass(crit, {**base, "slope_b": 0.2, "slope_b_err": 1e-6})      # smooth 0.2 sigma tilt
    assert criteria_pass(crit, {**base, "slope_a": 0.3, "slope_a_err": 0.2})           # noisy: posted err applies
    assert not criteria_pass(crit, {**base, "slope_a": 0.5, "slope_a_err": 0.2})
    assert not criteria_pass(crit, {**base, "slope_a_err": -1.0})                      # negative err fails
    k0013 = {"rms_dev_over_sigma": 0.06169, "slope_a": -0.008712, "slope_a_err": 0.002515,
             "slope_b": 0.016877, "slope_b_err": 0.004545}
    assert criteria_pass(crit, k0013)
    assert not criteria_pass({k: {kk: vv for kk, vv in r.items() if kk != "err_floor"} for k, r in crit.items()}, k0013)
