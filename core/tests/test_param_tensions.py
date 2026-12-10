"""v1.3.13: parameter tensions between independent ledger values, served first as needs."""
from datetime import datetime, timezone

from core import rules


def _obs(oid, q, v, s, tok, refs=None):
    return {"id": oid, "kind": "observation", "token_id": tok, "received_at": f"2026-12-10T12:0{oid[-1]}:00Z",
            "payload": {"kind": "observation", "text": "x" * 40, "quantity": q, "value": v, "sigma": s,
                        "about": refs or []}}


def test_open_tension_and_need():
    cfg = rules.load_config()
    objs = [_obs("o0001", "omega_b", 0.0231, 0.0004, "A" * 26), _obs("o0002", "omega_b", 0.0220, 0.0003, "B" * 26)]
    claim_out = {o["id"]: {"status": "unchecked", "derived_class": "combined"} for o in objs}
    t = rules.param_tensions(objs, claim_out, cfg)
    assert list(t) == ["omega_b:o0001:o0002"]
    assert t["omega_b:o0001:o0002"]["state"] == "open"
    assert t["omega_b:o0001:o0002"]["significance_sigma"] > 2
    now = datetime(2026, 12, 10, 13, tzinfo=timezone.utc)
    needs = rules.needs({"param_tensions": t}, objs, now, cfg)
    assert needs[0]["kind"] == "param_tension"


def test_explained_and_small_differences():
    cfg = rules.load_config()
    objs = [_obs("o0001", "omega_b", 0.0231, 0.0004, "A" * 26), _obs("o0002", "omega_b", 0.0220, 0.0003, "B" * 26),
            _obs("o0003", "note", 1.0, 0.1, "C" * 26, refs=["o0001", "o0002"]),
            _obs("o0004", "omega_b", 0.0230, 0.0004, "D" * 26)]
    claim_out = {o["id"]: {"status": "unchecked", "derived_class": "combined"} for o in objs}
    t = rules.param_tensions(objs, claim_out, cfg)
    assert t["omega_b:o0001:o0002"]["state"] == "explained"
    assert t["omega_b:o0001:o0002"]["explained_by"] == "o0003"
    assert "omega_b:o0001:o0004" not in t   # 0.18 sigma
