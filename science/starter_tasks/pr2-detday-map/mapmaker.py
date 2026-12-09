#!/usr/bin/env python3
"""Planck PR2 HFI time-ordered data -> single-detector, single-OD HEALPix map (numpy only).

  python mapmaker.py run     --config config.yaml --data /data --out /work
  python mapmaker.py subunit --config config.yaml --data /data --out /work/<tile file>

Inputs (all under --data, laid out by data_manifest.json):
  sci_signal  rows of one detector HDU of HFI_TOI_<f>-SCI_R2.02_ODxxxx.fits: SIGNAL >f4 [Kcmb], FLAG u1
  sci_obt     rows of the OBT HDU of the same file: OBT >f8, global FLAG u1
  ptg         rows of the same detector HDU of HFI_TOI_<f>-PTG_R2.01_ODxxxx.fits: PHI, THETA, PSI >f8 [rad]
  globpars    HFI_ROI_GlobalParams_R2.02_full.fits (whole file): per-ring BEGIDX
Each is either a raw byte extract of the HDU rows (the data_manifest `range` form) or the whole
FITS file (then the HDU is located from its header).

Processing, in this order (all choices are config keys):
  1. drop samples with local FLAG & flag_mask_local (default bit 1 TotalFlag) or global
     FLAG & flag_mask_global (default bit 1 UnstablePointing);
  2. split into pointing rings with GlobalParams BEGIDX (ring r covers [BEGIDX[r], BEGIDX[r+1]));
  3. subtract one baseline per ring: `ring_mean` (mean of kept samples; removes the ring-average sky,
     adequate for a sub-unit, not for science maps) or `file:<path>` (npy array [ring, offset] from a
     producer's destriper, the form a cmb-maps product posts);
  4. bin to a HEALPix NESTED map of nside `nside` (temperature only; a single polarised detector's
     binned map includes its polarisation response, which is fine for reproduction);
  5. the sub-unit tile is the block of NESTED pixels inside tile `tile_id` at nside `tile_nside`:
     written as little-endian float64 .npy with UNSEEN (-1.6375e30) where there are no hits.
Deterministic: same inputs and numpy version give byte-identical tiles.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time

import numpy as np

UNSEEN = -1.6375e30
BLOCK = 2880


# ------------------------------------------------------------------ HEALPix (NESTED), numpy port

def _spread_bits(v):
    v = v.astype(np.int64)
    out = np.zeros_like(v)
    for b in range(30):
        out |= ((v >> b) & 1) << (2 * b)
    return out


def ang2pix_nest(nside: int, theta, phi):
    """HEALPix ang2pix in NESTED ordering (same algorithm as healpix_base ang2pix_nest_z_phi)."""
    order = int(math.log2(nside))
    if 1 << order != nside:
        raise ValueError("nside must be a power of 2")
    theta = np.asarray(theta, dtype=np.float64)
    phi = np.asarray(phi, dtype=np.float64)
    z = np.cos(theta)
    za = np.abs(z)
    tt = np.mod(phi, 2 * np.pi) * (2 / np.pi)
    tt = np.where(tt >= 4.0, tt - 4.0, tt)
    face = np.empty(z.shape, dtype=np.int64)
    ix = np.empty(z.shape, dtype=np.int64)
    iy = np.empty(z.shape, dtype=np.int64)

    eq = za <= 2.0 / 3.0
    if eq.any():
        t1 = nside * (0.5 + tt[eq])
        t2 = nside * (z[eq] * 0.75)
        jp = (t1 - t2).astype(np.int64)
        jm = (t1 + t2).astype(np.int64)
        ifp = jp >> order
        ifm = jm >> order
        face[eq] = np.where(ifp == ifm, ifp | 4, np.where(ifp < ifm, ifp, ifm + 8))
        ix[eq] = jm & (nside - 1)
        iy[eq] = nside - (jp & (nside - 1)) - 1
    po = ~eq
    if po.any():
        ntt = np.minimum(3, tt[po].astype(np.int64))
        tp = tt[po] - ntt
        tmp = nside * np.sqrt(3 * (1 - za[po]))
        jp = np.minimum((tp * tmp).astype(np.int64), nside - 1)
        jm = np.minimum(((1.0 - tp) * tmp).astype(np.int64), nside - 1)
        north = z[po] >= 0
        face[po] = np.where(north, ntt, ntt + 8)
        ix[po] = np.where(north, nside - jm - 1, jp)
        iy[po] = np.where(north, nside - jp - 1, jm)
    return face * nside * nside + (_spread_bits(ix) | (_spread_bits(iy) << 1))


# ------------------------------------------------------------------ input decoding

def _hdu_rows(path, extname, dtype):
    """Rows of one BINTABLE HDU from a whole FITS file (local), located by EXTNAME."""
    size = os.path.getsize(path)
    off = 0
    with open(path, "rb") as fh:
        while off < size:
            cards, pos = {}, off
            while True:
                fh.seek(pos)
                blk = fh.read(BLOCK).decode("ascii", "replace")
                pos += BLOCK
                end = False
                for i in range(0, BLOCK, 80):
                    c = blk[i:i + 80]
                    if c[:8].strip() == "END":
                        end = True
                        break
                    if c[8:10] == "= ":
                        v = c[10:].strip()
                        v = v[1:v.index("'", 1)].strip() if v.startswith("'") else v.split("/")[0].strip()
                        cards[c[:8].strip()] = v
                if end:
                    break
            nbytes = int(cards.get("NAXIS1", 0)) * int(cards.get("NAXIS2", 0)) if int(cards.get("NAXIS", 0)) else 0
            if cards.get("EXTNAME", "").lower() == extname.lower():
                fh.seek(pos)
                return np.frombuffer(fh.read(nbytes), dtype=dtype)
            off = pos + (nbytes + BLOCK - 1) // BLOCK * BLOCK
    raise SystemExit(f"{path}: no HDU {extname}")


def load_rows(path, extname, dtype):
    dt = np.dtype(dtype)
    if path.endswith(".fits"):
        return _hdu_rows(path, extname, dt)
    raw = np.fromfile(path, dtype=np.uint8)
    if raw.size % dt.itemsize:
        raise SystemExit(f"{path}: size {raw.size} is not a multiple of the row size {dt.itemsize}")
    return raw.view(dt)


SCI_DT = [("SIGNAL", ">f4"), ("FLAG", "u1")]
OBT_DT = [("OBT", ">f8"), ("FLAG", "u1")]
PTG_DT = [("PHI", ">f8"), ("THETA", ">f8"), ("PSI", ">f8")]
GLOB_DT = [("BEGIDX", ">i8"), ("ESAPTGID", ">i8"), ("BEGTIME", ">f8")]


def load_inputs(cfg, data):
    f = cfg["files"]
    det = cfg["detector"]
    sci = load_rows(os.path.join(data, f["sci_signal"]), det, SCI_DT)
    obt = load_rows(os.path.join(data, f["sci_obt"]), "OBT", OBT_DT)
    ptg = load_rows(os.path.join(data, f["ptg"]), det, PTG_DT)
    glob = load_rows(os.path.join(data, f["globpars"]), "GLOBPARS", GLOB_DT)
    n = len(sci)
    if not (len(obt) == len(ptg) == n):
        raise SystemExit(f"row counts differ: sci {n}, obt {len(obt)}, ptg {len(ptg)}")
    return sci, obt, ptg, glob


# ------------------------------------------------------------------ map making

def make_map(cfg, sci, obt, ptg, glob):
    first = int(cfg["first_sample_index"])           # BEGIDX of the OD + first row extracted
    n = len(sci)
    idx = first + np.arange(n, dtype=np.int64)
    keep = ((sci["FLAG"] & int(cfg.get("flag_mask_local", 1))) == 0) & \
           ((obt["FLAG"] & int(cfg.get("flag_mask_global", 1))) == 0)
    sig = sci["SIGNAL"].astype(np.float64)
    keep &= np.isfinite(sig)

    beg = glob["BEGIDX"].astype(np.int64)
    # HFI ring (pointing-period) number = GlobalParams row + 240 (checked against the SCI header
    # BEGRING keyword: OD 500 starts in row 12523, BEGRING = 12763)
    ring = np.searchsorted(beg, idx, side="right") - 1 + int(cfg.get("ring_number_offset", 240))
    if "begring" in cfg and int(ring[0]) != int(cfg["begring"]) and int(cfg["first_sample_index"]) == int(cfg.get("od_begidx", -1)):
        raise SystemExit(f"ring numbering mismatch: first ring {int(ring[0])}, header BEGRING {cfg['begring']}")
    base = cfg.get("baselines", "ring_mean")
    if base == "ring_mean":
        rk = ring[keep]
        uniq, inv = np.unique(rk, return_inverse=True)
        sums = np.bincount(inv, weights=sig[keep])
        cnts = np.bincount(inv)
        offsets = dict(zip(uniq.tolist(), (sums / cnts).tolist()))
    elif base.startswith("file:"):
        arr = np.load(base[5:])
        offsets = {int(r): float(o) for r, o in arr}
    else:
        raise SystemExit(f"unknown baselines {base}")
    off = np.array([offsets.get(int(r), np.nan) for r in range(ring.min(), ring.max() + 1)])
    sig = sig - off[ring - ring.min()]
    keep &= np.isfinite(sig)

    nside = int(cfg["nside"])
    pix = ang2pix_nest(nside, ptg["THETA"][keep], ptg["PHI"][keep])
    npix = 12 * nside * nside
    hits = np.bincount(pix, minlength=npix)
    total = np.bincount(pix, weights=sig[keep], minlength=npix)
    m = np.full(npix, UNSEEN)
    seen = hits > 0
    m[seen] = total[seen] / hits[seen]
    stats = {"samples": int(n), "kept": int(keep.sum()), "rings": sorted({int(r) for r in np.unique(ring)}),
             "pixels_seen": int(seen.sum()), "baselines": base,
             "offsets_Kcmb": {str(k): v for k, v in sorted(offsets.items())}}
    return m, hits, stats


def tile_of(m, nside, tile_nside, tile_id):
    k = (nside // tile_nside) ** 2
    if not 0 <= tile_id < 12 * tile_nside * tile_nside:
        raise SystemExit("tile_id out of range")
    return np.ascontiguousarray(m[tile_id * k:(tile_id + 1) * k], dtype="<f8")


def busiest_tile(hits, nside, tile_nside):
    k = (nside // tile_nside) ** 2
    return int(np.argmax(hits.reshape(-1, k).sum(axis=1)))


def load_cfg(path):
    import yaml
    with open(path) as fh:
        return yaml.safe_load(fh)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "subunit"])
    ap.add_argument("--config", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    t0 = time.time()
    cfg = load_cfg(a.config)
    sci, obt, ptg, glob = load_inputs(cfg, a.data)
    m, hits, stats = make_map(cfg, sci, obt, ptg, glob)
    nside, tn = int(cfg["nside"]), int(cfg["tile_nside"])
    tid = cfg.get("tile_id", "busiest")
    tid = busiest_tile(hits, nside, tn) if tid == "busiest" else int(tid)
    tile = tile_of(m, nside, tn, tid)
    if a.mode == "subunit":
        np.save(a.out, tile)
        print(json.dumps({"tile_id": tid, "sha256": hashlib.sha256(open(a.out, "rb").read()).hexdigest(),
                          "seconds": round(time.time() - t0, 1)}))
        return 0
    os.makedirs(a.out, exist_ok=True)
    np.save(os.path.join(a.out, "map_nest.npy"), m.astype("<f8"))
    np.save(os.path.join(a.out, "hits_nest.npy"), hits.astype("<i8"))
    tile_path = os.path.join(a.out, f"tile_n{tn}_{tid}.npy")
    np.save(tile_path, tile)
    stats.update({"tile_id": tid, "tile_nside": tn, "nside": nside,
                  "tile_sha256": hashlib.sha256(open(tile_path, "rb").read()).hexdigest(),
                  "seconds": round(time.time() - t0, 1)})
    with open(os.path.join(a.out, "result.json"), "w") as fh:
        json.dump(stats, fh, indent=1)
    print(json.dumps({k: stats[k] for k in ("samples", "kept", "pixels_seen", "tile_id", "tile_sha256", "seconds")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
