"""Toy map-maker: one detector-day of time-ordered data -> binned map tile.

Raw TOD  ($H0E_DATA/tod/<detector>_<day>.json): {"detector", "day",
          "npix_tile", "pix": [int], "tod": [float]}
Instrument model ($H0E_DATA/instrument/gains.json): {detector: gain}

map[p] = mean over samples hitting p of tod / gain; unobserved pixels get
the HEALPix UNSEEN value. Output: float64 .npy at $H0E_WORK/$H0E_SUBUNIT_OUTPUT.
Stdlib only, deterministic (fixed summation order), so a rerun on another
machine reproduces the producer's bytes.
"""
import json
import os
import struct

UNSEEN = -1.6375e30


def make_tile(tod: dict, gain: float) -> list:
    n = tod["npix_tile"]
    acc, hits = [0.0] * n, [0] * n
    for p, d in zip(tod["pix"], tod["tod"]):
        acc[p] += d / gain
        hits[p] += 1
    return [acc[i] / hits[i] if hits[i] else UNSEEN for i in range(n)]


def npy_bytes(values: list) -> bytes:
    header = "{'descr': '<f8', 'fortran_order': False, 'shape': (%d,), }" % len(values)
    pad = 64 - (10 + len(header) + 1) % 64
    header = (header + " " * pad + "\n").encode("latin1")
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + \
        struct.pack(f"<{len(values)}d", *values)


def main() -> None:
    data = os.environ.get("H0E_DATA", "/data")
    det, day = os.environ["H0E_SUBUNIT_ID"].split("/")
    tod = json.load(open(os.path.join(data, "tod", f"{det}_{day}.json")))
    gain = json.load(open(os.path.join(data, "instrument", "gains.json")))[det]
    tile = make_tile(tod, gain)
    out = os.path.join(os.environ.get("H0E_WORK", "/work"), os.environ["H0E_SUBUNIT_OUTPUT"])
    with open(out, "wb") as f:
        f.write(npy_bytes(tile))
    seen = sum(v != UNSEEN for v in tile)
    print(f"subunit {det}/{day}: {len(tod['tod'])} samples -> {seen}/{len(tile)} pixels")


if __name__ == "__main__":
    main()
