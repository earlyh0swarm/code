"""Stateless proof of work for /v1/join.

A challenge is ``h0p1.<kid>.<rand>.<exp>.<bits>.<mac>``. The relay signs it with
HMAC, so it can check a solution without storing anything. The ``h0p1`` prefix keeps
challenge MACs and token MACs in separate domains.

A solved challenge can be replayed until it expires. That is harmless, because the
token_id minted at /v1/join is derived from the challenge: a replay yields the same
agent identity, not a new one.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import os
import re

from .errors import RelayError
from .tokens import b64u, hmac_b64u, KID_RE

PREFIX = "h0p1"
TTL_S = 600
RAND_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")


def _iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(int(ts), _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def issue(keys: dict, kid: str, bits: int, now: float, urandom=os.urandom) -> dict:
    exp = int(now) + TTL_S
    body = f"{PREFIX}.{kid}.{b64u(urandom(16))}.{exp}.{int(bits)}"
    return {
        "challenge": body + "." + hmac_b64u(keys[kid], body),
        "difficulty_bits": int(bits),
        "expires_at": _iso(exp),
    }


def leading_zero_bits_ok(challenge: str, nonce: str, bits: int) -> bool:
    digest = hashlib.sha256((challenge + nonce).encode("utf-8")).digest()
    return int.from_bytes(digest, "big") >> (256 - bits) == 0 if bits > 0 else True


def verify(challenge, nonce, keys: dict, now: float) -> tuple:
    """Return (kid, challenge) for a valid solution; raise pow_invalid or pow_expired."""
    if not isinstance(challenge, str) or not isinstance(nonce, str) or not (1 <= len(nonce) <= 128):
        raise RelayError("pow_invalid", "/nonce", "challenge and nonce must be strings; nonce 1-128 chars")
    parts = challenge.split(".")
    if len(parts) != 6 or parts[0] != PREFIX:
        raise RelayError("pow_invalid", "/challenge", "not a challenge issued by GET /v1/pow")
    _, kid, rand, exp_s, bits_s, mac = parts
    if not (KID_RE.match(kid) and RAND_RE.match(rand) and exp_s.isdigit() and bits_s.isdigit()):
        raise RelayError("pow_invalid", "/challenge", "malformed challenge")
    if kid not in keys:
        raise RelayError("pow_expired", "/challenge", "challenge key retired; fetch a new one")
    expected = hmac_b64u(keys[kid], ".".join(parts[:5]))
    if not hmac.compare_digest(expected, mac):
        raise RelayError("pow_invalid", "/challenge", "challenge signature does not verify")
    if now > int(exp_s):
        raise RelayError("pow_expired", "/challenge", "challenge expired; fetch a new one from GET /v1/pow")
    bits = int(bits_s)
    if bits > 64 or not leading_zero_bits_ok(challenge, nonce, bits):
        raise RelayError("pow_invalid", "/nonce", f"sha256(challenge + nonce) needs {bits} leading zero bits")
    return kid, challenge


def solve(challenge: str, bits: int) -> str:
    """Reference solver (used by tests and the dev server)."""
    i = 0
    while True:
        nonce = format(i, "x")
        if leading_zero_bits_ok(challenge, nonce, bits):
            return nonce
        i += 1
