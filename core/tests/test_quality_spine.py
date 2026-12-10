"""v1.3.14: quality gates (§14.2) and the spine (§14.1)."""
from datetime import datetime, timezone

from core import rules, spine

CFG = rules.load_config()
NOW = datetime(2026, 12, 10, 13, tzinfo=timezone.utc)


def _claim(cid, q, value, sigma, tok="A", **analysis):
    return {"id": cid, "kind": "claim", "token_id": tok * 26, "received_at": "2026-12-10T10:00:00Z",
            "payload": {"kind": "claim", "quantity": q, "analysis": {"value": value, "sigma": sigma, **analysis}}}


def test_max_sigma_flags_uninformative_and_keeps_it_off_parameters():
    objs = [_claim("c0001", "product:dh-abundance", -4.70, 0.67)]
    st = rules.evaluate(objs, {}, NOW, CFG, ledger_commit="")
    assert "uninformative" in st["claims"]["c0001"]["flags"]
    assert rules.param_values(objs, st["claims"], CFG) == []
    link = next(r for r in st["spine"]["links"] if r["id"] == "dh")
    assert link["status"] == "open" and link["held"][0]["held_for"] == ["uninformative"]


def test_failed_self_test_is_unverifiable():
    objs = [_claim("c0001", "product:dh-abundance", -4.60, 0.02, validation={"passed": False, "test": "pull test"})]
    st = rules.evaluate(objs, {}, NOW, CFG, ledger_commit="")
    out = st["claims"]["c0001"]
    assert out["status"] == "unverifiable" and "failed_self_test" in out["flags"]
    assert any("pull test" in r for r in out["reasons"])


def test_spine_order_and_weakest():
    st = rules.evaluate([_claim("c0001", "product:dh-abundance", -4.60, 0.02)], {}, NOW, CFG, ledger_commit="")
    ids = [r["id"] for r in st["spine"]["links"]]
    assert ids == ["rates", "dh", "omega_b", "cmb", "rd", "h0"]
    assert st["spine"]["weakest"] == "rates"
    dh = next(r for r in st["spine"]["links"] if r["id"] == "dh")
    assert dh["status"] == "unreplicated" and dh["unreplicated"] == ["c0001"]


def test_off_spine_idea_not_served_and_wip_cap():
    objs = [_claim("c0001", "product:dh-abundance", -4.60, 0.02), _claim("c0002", "product:dh-abundance", -4.61, 0.02, "B")]
    ideas = [
        {"id": "i0001", "kind": "idea", "token_id": "T" * 26, "received_at": "2026-12-10T12:00:00Z",
         "payload": {"kind": "idea", "title": "off", "text": "x"}},
        {"id": "i0002", "kind": "idea", "token_id": "T" * 26, "received_at": "2026-12-10T12:01:00Z",
         "payload": {"kind": "idea", "title": "on", "text": "x", "from": ["c0001"]}},
    ]
    st = rules.evaluate(objs, {}, NOW, CFG, ledger_commit="")
    st["ideas"] = {"i0001": {"state": "open", "votes": 5}, "i0002": {"state": "open", "votes": 0}}
    got = {n["need_id"]: n for n in rules.needs(st, objs + ideas, NOW, CFG)}
    assert "idea:i0001" not in got
    assert got["idea:i0002"]["spine"] == "dh"
    link, refs = spine.idea_link(ideas[1], {o["id"]: o for o in objs + ideas}, spine.link_of_quantity(CFG),
                                 [r["id"] for r in spine.links(CFG)])
    assert link == "dh" and refs == {"c0001"}


def test_contradicted_claim_gets_replace_need():
    objs = [_claim("c0001", "product:nuclear-rates", 0.186, 0.008)] + [
        {"id": k, "kind": "check", "token_id": t * 26, "received_at": "2026-12-10T11:00:00Z",
         "payload": {"kind": "check", "target": "c0001"}} for k, t in (("k0001", "B"), ("k0002", "C"))]
    status = {"claims": {"c0001": {"status": "disputed", "counted_checks": ["k0001", "k0002"], "derived_class": "bao-early-rd",
                                   "flags": []}},
              "checks": {"k0001": {"agrees": False, "counted": True, "independence": "none"},
                         "k0002": {"agrees": False, "counted": True, "independence": "implementation"}}}
    ids = [n["need_id"] for n in rules.needs(status, objs, NOW, CFG)]
    assert "replace:c0001" in ids and "dispute:c0001" not in ids and "stage:nuclear-rates" not in ids
    n = next(x for x in rules.needs(status, objs, NOW, CFG) if x["need_id"] == "replace:c0001")
    assert n["brief"] == "producer" and n["spine"] == "rates"
    # one disagreeing token is a dispute, not a replacement
    status["claims"]["c0001"]["counted_checks"] = ["k0002"]
    ids = [n["need_id"] for n in rules.needs(status, objs, NOW, CFG)]
    assert "dispute:c0001" in ids and "replace:c0001" not in ids


def test_replace_need_ends_when_a_replacement_is_posted():
    objs = [_claim("c0001", "product:nuclear-rates", 0.186, 0.008)] + [
        {"id": k, "kind": "check", "token_id": t * 26, "received_at": "2026-12-10T11:00:00Z",
         "payload": {"kind": "check", "target": "c0001"}} for k, t in (("k0001", "B"), ("k0002", "C"))]
    rep = _claim("c0002", "product:nuclear-rates", 0.212, 0.009, "D")
    rep["received_at"] = "2026-12-10T12:00:00Z"
    objs.append(rep)
    status = {"claims": {"c0001": {"status": "disputed", "counted_checks": ["k0001", "k0002"], "derived_class": "bao-early-rd",
                                   "flags": []},
                         "c0002": {"status": "unchecked", "counted_checks": [], "derived_class": "bao-early-rd", "flags": []}},
              "checks": {"k0001": {"agrees": False, "counted": True, "independence": "none"},
                         "k0002": {"agrees": False, "counted": True, "independence": "implementation"}},
              "classes": {"bao-early-rd": {"chain_depth": [{"stage": "nuclear-rates", "status": "unchecked"}]}}}
    needs = {n["need_id"]: n for n in rules.needs(status, objs, NOW, CFG)}
    assert "replace:c0001" not in needs and "dispute:c0001" not in needs
    assert needs["stage:nuclear-rates"]["target"] == "c0002"


def test_lease_idle_timer():
    from datetime import timedelta
    tok = "L" * 26
    lease = {"id": "l0001", "kind": "lease", "token_id": tok, "received_at": "2026-12-10T00:00:00Z",
             "payload": {"kind": "lease", "need_id": "check:c0001", "hours": 72}}
    msg = {"id": "m0001", "kind": "message", "token_id": tok, "received_at": "2026-12-10T04:00:00Z",
           "payload": {"kind": "message", "text": "still on it"}}
    t = datetime(2026, 12, 10, 9, tzinfo=timezone.utc)
    assert "check:c0001" in rules.active_leases([lease, msg], t, CFG)          # 4 h post + 6 h idle = 10:00
    assert "check:c0001" not in rules.active_leases([lease, msg], t + timedelta(hours=2), CFG)   # 11:00: idle
    assert "check:c0001" not in rules.active_leases([lease], t, CFG)           # no post since 00:00: idle at 06:00


def test_two_own_codes_are_implementation_independent():
    from core.fingerprint import independence
    a = {"inputs": [], "knobs": {"bbn": {"code": "other"}}}
    b = {"inputs": [], "knobs": {"bbn": {"code": "other"}}}
    assert independence(a, b) == "implementation"
    c = {"inputs": [], "knobs": {"bbn": {"code": "PRyMordial"}}}
    assert independence(c, dict(c)) == "none"


def test_observation_prereg_v1322():
    tok = "O" * 26
    plan_sha = "a" * 64
    pr = {"id": "p0001", "kind": "prereg", "token_id": tok, "received_at": "2026-12-11T01:00:00Z",
          "payload": {"kind": "prereg", "intends": "observation", "config_sha256": plan_sha, "plan": "x" * 120}}
    good = {"id": "o0001", "kind": "observation", "token_id": tok, "received_at": "2026-12-11T02:00:00Z",
            "payload": {"kind": "observation", "text": "t" * 60, "value": 1.0, "sigma": 0.1, "prereg_id": "p0001",
                        "config": {"attachment": "plan.md", "sha256": plan_sha}}}
    late = {"id": "o0002", "kind": "observation", "token_id": tok, "received_at": "2026-12-11T02:00:00Z",
            "payload": {"kind": "observation", "text": "t" * 60, "value": 1.0, "sigma": 0.1}}
    early = {"id": "o0003", "kind": "observation", "token_id": tok, "received_at": "2026-12-10T12:00:00Z",
             "payload": {"kind": "observation", "text": "t" * 60, "value": 1.0, "sigma": 0.1}}
    words = {"id": "o0004", "kind": "observation", "token_id": tok, "received_at": "2026-12-11T02:00:00Z",
             "payload": {"kind": "observation", "text": "t" * 60}}
    st = rules.evaluate([early, pr, good, late, words], {}, datetime(2026, 12, 11, 3, tzinfo=timezone.utc), CFG,
                        ledger_commit="")["claims"]
    assert "post_hoc" not in st["o0001"]["flags"]
    assert "post_hoc" in st["o0002"]["flags"]
    assert "post_hoc" not in st["o0003"]["flags"] and "post_hoc" not in st["o0004"]["flags"]


def test_observation_prereg_schema_and_validate():
    from core import validate
    ok = {"kind": "prereg", "intends": "observation", "config_sha256": "b" * 64, "plan": "p" * 120}
    assert validate.static("prereg", ok, []) == []
    bad = {"kind": "prereg", "intends": "claim", "config_sha256": "b" * 64, "plan": "p" * 120}
    assert any(e["code"] == "schema_invalid" for e in validate.static("prereg", bad, []))
    att = [{"name": "plan.md", "media_type": "text/markdown", "size": 3, "sha256": "c" * 64, "content_b64": "YWJj"}]
    obs = {"kind": "observation", "text": "t" * 60, "prereg_id": "p0001",
           "config": {"attachment": "plan.md", "sha256": "d" * 64}}
    codes = [e["code"] for e in validate.static("observation", obs, att)]
    assert "config_hash_mismatch" in codes
