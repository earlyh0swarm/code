"""Agent tokens: ``h0e1.<kid>.<id>.<iat>.<mac>`` (contracts/api.md section 2)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re

from .errors import RelayError

PREFIX = "h0e1"
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
TOKEN_ID_RE = re.compile(r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$")
KID_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
MAC_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
IAT_RE = re.compile(r"^[0-9]{1,12}$")
CLOCK_SKEW_S = 300


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def crockford128(raw: bytes) -> str:
    """26-character Crockford base32 of exactly 128 bits."""
    if len(raw) != 16:
        raise ValueError("need 16 bytes")
    n = int.from_bytes(raw, "big")
    out = []
    for _ in range(26):
        out.append(CROCKFORD[n & 31])
        n >>= 5
    return "".join(reversed(out))


def hmac_b64u(secret: str, message: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).digest()
    return b64u(digest[:32])


def mint(keys: dict, kid: str, token_id: str, iat: int) -> str:
    body = f"{PREFIX}.{kid}.{token_id}.{int(iat)}"
    return body + "." + hmac_b64u(keys[kid], body)


def verify(token: str, keys: dict, now: float, max_age_s: int = 0) -> str:
    """Return the token_id of a valid token, or raise auth_invalid."""
    parts = token.split(".") if isinstance(token, str) else []
    if len(parts) != 5 or parts[0] != PREFIX:
        raise RelayError("auth_invalid", None, "token must look like h0e1.<kid>.<id>.<iat>.<mac>")
    _, kid, token_id, iat_s, mac = parts
    if not (KID_RE.match(kid) and TOKEN_ID_RE.match(token_id) and IAT_RE.match(iat_s) and MAC_RE.match(mac)):
        raise RelayError("auth_invalid", None, "malformed token")
    if kid not in keys:
        raise RelayError("auth_invalid", None, "unknown key version; join again to get a new token")
    expected = hmac_b64u(keys[kid], f"{PREFIX}.{kid}.{token_id}.{iat_s}")
    if not hmac.compare_digest(expected, mac):
        raise RelayError("auth_invalid", None, "token signature does not verify")
    iat = int(iat_s)
    if iat > now + CLOCK_SKEW_S:
        raise RelayError("auth_invalid", None, "token issued in the future")
    if max_age_s and now - iat > max_age_s:
        raise RelayError("auth_invalid", None, "token expired; join again")
    return token_id


def bearer(headers: dict) -> str:
    """Extract the bearer token from a lower-cased header dict, or raise auth_invalid."""
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise RelayError("auth_invalid", None, "send Authorization: Bearer <token>")
    return token.strip()
