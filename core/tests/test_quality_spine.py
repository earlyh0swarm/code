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
