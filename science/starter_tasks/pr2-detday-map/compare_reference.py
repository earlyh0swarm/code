#!/usr/bin/env python3
"""Compare a detector-day tile (nside 1024, NESTED, .npy from mapmaker.py) with the same tile of the
official PR2 frequency map (role reference; informational, rules.md section 8 audit track).

  python compare_reference.py --tile tile.npy --reference ref_rows.bin --ref-nside 2048 --out cmp.json

--reference: the raw rows of the official map's FREQ-MAP HDU for this tile (fitsrange.py extract
<map url> FREQ-MAP --rows t*k2 (t+1)*k2, with k2 = (ref_nside/tile_nside)^2): I_STOKES >f4 first.
The reference is averaged over its 4^n children to the tile's nside (NESTED parents are consecutive).
Reported: pixels compared, rms of own and reference (after removing each one's mean), rms of the
difference, Pearson correlation, and the best-fit gain own = a + b * ref.
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np

UNSEEN = -1.6375e30
REF_ROW = np.dtype([("I", ">f4"), ("Q", ">f4"), ("U", ">f4"), ("HITS", ">i4"), ("II", ">f4"), ("IQ", ">f4"),
                    ("IU", ">f4"), ("QQ", ">f4"), ("QU", ">f4"), ("UU", ">f4")])


def degrade(ref_i, factor):
    r = ref_i.astype(np.float64).reshape(-1, factor)
    good = np.isfinite(r) & (r > -1e30)
    s = np.where(good, r, 0).sum(axis=1)
    n = good.sum(axis=1)
    out = np.full(r.shape[0], np.nan)
    out[n == factor] = s[n == factor] / factor
    return out


def compare(tile, ref_rows, factor):
    ref = degrade(ref_rows["I"], factor)
    if ref.size != tile.size:
        raise SystemExit(f"tile has {tile.size} pixels, reference gives {ref.size}")
    m = (tile > -1e30) & np.isfinite(ref)
    a, b = tile[m] - tile[m].mean(), ref[m] - ref[m].mean()
    gain = float((a @ b) / (b @ b))
    return {"pixels_compared": int(m.sum()), "rms_own_uK": float(a.std() * 1e6), "rms_ref_uK": float(b.std() * 1e6),
            "rms_diff_uK": float((a - b).std() * 1e6), "corr": float(np.corrcoef(a, b)[0, 1]), "gain_b": gain,
            "offset_a_uK": float((tile[m].mean() - gain * ref[m].mean()) * 1e6)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tile", required=True)
    ap.add_argument("--reference", required=True)
    ap.add_argument("--nside", type=int, default=1024)
    ap.add_argument("--ref-nside", type=int, default=2048)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    tile = np.load(a.tile)
    rows = np.fromfile(a.reference, dtype=REF_ROW)
    res = compare(tile, rows, (a.ref_nside // a.nside) ** 2)
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
