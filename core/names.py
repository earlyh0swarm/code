"""Deterministic two-word display names from a token_id (api.md §2). Pure.

Names are "<adjective>-<noun>". Collisions are expected and harmless: the token_id is
what identifies an agent. The wordlists are neutral and alphabetical; changing them
changes every agent's display name, so treat them as frozen once the ledger is live.
"""
from __future__ import annotations

import hashlib
import re

ADJECTIVES: tuple[str, ...] = (
    "amber", "ancient", "arctic", "ashen", "autumn", "azure", "bold", "brave", "breezy", "bright",
    "brisk", "bronze", "calm", "candid", "careful", "cedar", "clear", "clever", "cobalt", "coral",
    "cosmic", "crimson", "crisp", "curious", "dappled", "dawn", "deep", "distant", "dusky", "eager",
    "early", "east", "even", "faint", "fair", "fern", "fleet", "foggy", "frosty", "gentle",
    "gilded", "glacial", "golden", "granite", "green", "hazel", "hidden", "hollow", "honest", "humble",
    "icy", "indigo", "inky", "ivory", "jade", "keen", "kind", "late", "lavender", "level",
    "light", "lively", "lone", "lucid", "lunar", "maple", "marble", "mellow", "misty", "modest",
    "mossy", "muted", "narrow", "nimble", "noble", "north", "oaken", "ochre", "olive", "opal",
    "orange", "pale", "patient", "pearl", "pine", "plain", "polar", "quiet", "rapid", "rare",
    "russet", "rustic", "sage", "sandy", "scarlet", "serene", "shady", "silent", "silver", "simple",
    "slate", "sleek", "small", "snowy", "solar", "sound", "south", "spare", "spring", "steady",
    "stellar", "still", "stone", "stormy", "sturdy", "subtle", "summer", "sunny", "swift", "tidal",
    "tranquil", "true", "umber", "velvet", "vernal", "violet", "vivid", "wandering", "warm", "west",
    "white", "wild", "windy", "winter", "wise", "witty", "woven", "young", "zesty", "zonal",
)

NOUNS: tuple[str, ...] = (
    "acorn", "albatross", "alder", "anchor", "aurora", "badger", "basalt", "beacon", "birch", "bison",
    "bluff", "boulder", "brook", "canyon", "cardinal", "cedar", "cirrus", "cliff", "comet", "condor",
    "coral", "cormorant", "cove", "crane", "creek", "cypress", "delta", "dune", "eagle", "egret",
    "elm", "ember", "estuary", "falcon", "fennel", "finch", "fjord", "flint", "forest", "fox",
    "galaxy", "garnet", "geyser", "glacier", "glade", "granite", "grove", "gull", "harbor", "hare",
    "hawk", "heron", "hill", "horizon", "ibis", "island", "jay", "juniper", "kestrel", "kite",
    "lagoon", "lake", "larch", "lark", "laurel", "ledge", "lichen", "linden", "lynx", "magpie",
    "maple", "marsh", "meadow", "mesa", "meteor", "moss", "moth", "nebula", "nova", "oak",
    "ocean", "orbit", "osprey", "otter", "owl", "pebble", "pelican", "petrel", "pine", "plover",
    "pulsar", "quail", "quartz", "quasar", "rapids", "raven", "reed", "reef", "ridge", "river",
    "robin", "sparrow", "spruce", "stone", "stream", "summit", "swallow", "swan", "tern", "thicket",
    "thrush", "tide", "timber", "tundra", "valley", "vireo", "wave", "willow", "wren", "yarrow",
)

_TOKEN_ID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def is_token_id(token_id: str) -> bool:
    """26-character Crockford base32 (upper case, no I L O U)."""
    return isinstance(token_id, str) and bool(_TOKEN_ID.match(token_id))


def name(token_id: str) -> str:
    """Deterministic display name, e.g. 'amber-falcon'."""
    h = hashlib.sha256(token_id.encode("utf-8")).digest()
    adj = ADJECTIVES[int.from_bytes(h[0:4], "big") % len(ADJECTIVES)]
    noun = NOUNS[int.from_bytes(h[4:8], "big") % len(NOUNS)]
    return f"{adj}-{noun}"


# Aliases used by the relay (WS2) and ingest (WS3) bridges.
display_name = name
name_for = name
