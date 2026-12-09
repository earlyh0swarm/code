"""RS256 JWTs for GitHub App authentication, standard library only.

Parses an RSA private key in PEM (PKCS#1 "RSA PRIVATE KEY" or PKCS#8 "PRIVATE KEY")
and signs with RSASSA-PKCS1-v1_5 / SHA-256.
"""

from __future__ import annotations

import base64
import hashlib
import json

_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _tlv(der: bytes, i: int):
    tag = der[i]
    length = der[i + 1]
    i += 2
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(der[i:i + n], "big")
        i += n
    return tag, der[i:i + length], i + length


def _sequence(der: bytes) -> list:
    tag, body, _ = _tlv(der, 0)
    if tag != 0x30:
        raise ValueError("expected DER SEQUENCE")
    items, i = [], 0
    while i < len(body):
        t, v, i = _tlv(body, i)
        items.append((t, v))
    return items


def load_private_key(pem: str) -> tuple:
    """Return (n, d) from a PEM RSA private key."""
    pem = pem.replace("\\n", "\n").strip()
    lines = [l for l in pem.splitlines() if l and not l.startswith("-----")]
    der = base64.b64decode("".join(lines))
    items = _sequence(der)
    if "BEGIN PRIVATE KEY" in pem:  # PKCS#8 wraps PKCS#1 in an OCTET STRING
        der = items[2][1]
        items = _sequence(der)
    ints = [int.from_bytes(v, "big") for t, v in items if t == 0x02]
    return ints[1], ints[3]  # version, n, e, d, ...


def sign_rs256(message: bytes, n: int, d: int) -> bytes:
    k = (n.bit_length() + 7) // 8
    t = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")


def app_jwt(app_id: str, pem: str, now: int) -> str:
    n, d = load_private_key(pem)
    header = _b64u(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = _b64u(json.dumps({"iat": now - 60, "exp": now + 540, "iss": str(app_id)}, separators=(",", ":")).encode())
    signing_input = f"{header}.{claims}".encode("ascii")
    return f"{header}.{claims}.{_b64u(sign_rs256(signing_input, n, d))}"
