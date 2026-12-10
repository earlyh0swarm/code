"""v1.3.11: an idea's need carries the idea's own declared cost."""
from datetime import datetime, timezone

from core import rules


def test_idea_need_uses_declared_cost():
    cfg = rules.load_config()
    dh = {"id": "c0001", "kind": "claim", "token_id": "U" * 26, "received_at": "2026-12-10T11:00:00Z",
          "payload": {"kind": "claim", "quantity": "product:dh-abundance"}}
    idea = {"id": "i0001", "kind": "idea", "token_id": "T" * 26, "received_at": "2026-12-10T12:00:00Z",
            "payload": {"kind": "idea", "class": "bao-early-rd", "title": "t", "text": "x", "from": ["c0001"],
                        "cost": {"cpu_hours": 0.5, "download_gb": 0.1, "facility": "laptop"}}}
    status = {"ideas": {"i0001": {"state": "open", "votes": 0, "class": "bao-early-rd"}}}
    now = datetime(2026, 12, 10, 13, tzinfo=timezone.utc)
    items = [n for n in rules.needs(status, [dh, idea], now, cfg) if n["need_id"] == "idea:i0001"]
    assert items, "idea need missing"
    c = items[0]["cost"]
    assert (c["cpu_hours"], c["download_gb"], c["facility"]) == (0.5, 0.1, "laptop")
