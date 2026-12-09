#!/usr/bin/env python3
"""Own Redrock redshifts for one DESI DR1 healpix coadd (LRG subset) -> redshift tile.

  python rr_tile.py run     --config config.yaml --data /data --out /work
  python rr_tile.py subunit --config config.yaml --data /data --out /work/<tile>.json

Tile format (WS4 proposal 12): {"targets": [{"id": TARGETID, "z": float|null}]}, sorted by id,
z rounded to 1e-5 (Redrock's z grid is coarser; rounding makes tiles comparable across builds;
the runner falls back to the stage metric if hashes differ). run mode also reports
match_fraction / catastrophic_fraction against the DESI catalogue (informational, role reference).
Targets both sides flag (ZWARN != 0) count as agreeing; a redshift on one side only is catastrophic.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

import numpy as np
import yaml


def select_targets(coadd, mask, n):
    from astropy.io import fits
    with fits.open(coadd, memmap=True) as h:
        fm = h["FIBERMAP"].data
        ids = np.asarray(fm["TARGETID"])
        dt = np.asarray(fm["DESI_TARGET"])
    sel = np.unique(ids[(dt & mask) != 0])
    return sel[:n]


def read_rr(path):
    from astropy.io import fits
    with fits.open(path) as h:
        d = h["REDSHIFTS"].data
        return {int(t): (float(z), int(w)) for t, z, w in zip(d["TARGETID"], d["Z"], d["ZWARN"])}


def run_redrock(coadd, ids, out, mp, scratch):
    tfile = os.path.join(scratch, "targetids.txt")
    np.savetxt(tfile, ids, fmt="%d")
    cmd = ["rrdesi", "-i", coadd, "-o", out, "--mp", str(mp), "--targetids", ",".join(str(i) for i in ids)]
    subprocess.run(cmd, check=True)


def tile(rr, ids):
    t = []
    for i in sorted(int(x) for x in ids):
        z, w = rr.get(i, (None, None))
        t.append({"id": i, "z": None if z is None or w != 0 else round(z, 5)})
    return {"targets": t}


def metrics(mine, ref, dz_match, dz_cat):
    n = len(mine["targets"])
    match = cat = 0
    for t in mine["targets"]:
        r = ref.get(t["id"])
        zr = r[0] if r and r[1] == 0 else None
        if t["z"] is None or zr is None:
            if t["z"] is None and zr is None:
                match += 1          # both sides flag the target (ZWARN != 0): they agree
            else:
                cat += 1            # a redshift on one side only (WS4 proposal 11)
            continue
        d = abs(t["z"] - zr) / (1 + zr)
        match += d < dz_match
        cat += d > dz_cat
    return {"match_fraction": match / n if n else None, "catastrophic_fraction": cat / n if n else None, "n": n}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "subunit"])
    ap.add_argument("--config", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    t0 = time.time()
    cfg = yaml.safe_load(open(a.config))
    coadd = os.path.join(a.data, cfg["coadd"])
    ids = select_targets(coadd, int(cfg["select"]["desi_target_mask"]), int(cfg["select"]["max_targets"]))
    scratch = os.environ.get("H0E_SCRATCH", "/tmp/h0e")
    os.makedirs(scratch, exist_ok=True)
    rrout = os.path.join(scratch, "redrock-own.fits")
    run_redrock(coadd, ids, rrout, int(cfg["redrock"]["mp"]), scratch)
    t = tile(read_rr(rrout), ids)
    if a.mode == "subunit":
        with open(a.out, "w") as fh:
            json.dump(t, fh, separators=(",", ":"))
        return 0
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, f"tile_hpx{cfg['healpix']}.json"), "w") as fh:
        json.dump(t, fh, separators=(",", ":"))
    ref = read_rr(os.path.join(a.data, cfg["reference"]))
    m = metrics(t, ref, float(cfg["match_dz_over_1pz"]), float(cfg["catastrophic_dz_over_1pz"]))
    m["seconds"] = round(time.time() - t0, 1)
    with open(os.path.join(a.out, "result.json"), "w") as fh:
        json.dump(m, fh, indent=1)
    print(json.dumps(m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
