#!/usr/bin/env python3
"""PRODUCER tool (runs outside the rerun container, needs network): list ZTF science epochs covering
a position from IRSA IBE, download 64x64 difference-image cutouts and the matching difference-image
PSFs, and write data_manifest.json + epochs.json. IBE cutouts are byte-stable (checked 2026-12-09),
so the manifest hashes are reproducible.

  python fetch_ztf.py --ra 185.46033 --dec 4.48169 --jd 2458975 2459030 --out data/ --manifest data_manifest.json
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
import time
import urllib.request

IBE = "https://irsa.ipac.caltech.edu/ibe"


def get(url, tries=5):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "h0e-science/1"}), timeout=120) as r:
                return r.read()
        except OSError:
            if k == tries - 1:
                raise
            time.sleep(2 ** k)


def epochs(ra, dec, jd0, jd1):
    q = (f"{IBE}/search/ztf/products/sci?POS={ra},{dec}&ct=csv"
         f"&WHERE=obsjd%20BETWEEN%20{jd0}%20AND%20{jd1}%20AND%20infobits%3C33554432")
    rows = list(csv.DictReader(io.StringIO(get(q).decode())))
    out = []
    for r in rows:
        ffd = r["filefracday"]
        stem = (f"{IBE}/data/ztf/products/sci/{ffd[:4]}/{ffd[4:8]}/{ffd[8:]}/"
                f"ztf_{ffd}_{int(r['field']):06d}_{r['filtercode']}_c{int(r['ccdid']):02d}_o_q{r['qid']}")
        out.append({"obsjd": float(r["obsjd"]), "filter": r["filtercode"], "field": int(r["field"]),
                    "ccdid": int(r["ccdid"]), "qid": int(r["qid"]), "stem": stem})
    return sorted(out, key=lambda e: (e["obsjd"], e["filter"]))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ra", type=float, required=True)
    ap.add_argument("--dec", type=float, required=True)
    ap.add_argument("--jd", type=float, nargs=2, required=True)
    ap.add_argument("--size", type=int, default=64)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args(argv)
    os.makedirs(os.path.join(a.out, "ztf"), exist_ok=True)
    man, eps = [], []
    for i, e in enumerate(epochs(a.ra, a.dec, *a.jd)):
        name = os.path.basename(e["stem"])
        files = {"diff": (f"{e['stem']}_scimrefdiffimg.fits.fz?center={a.ra},{a.dec}&size={a.size}pix&gzip=false",
                          f"ztf/{name}_diff_cut.fits"),
                 "psf": (f"{e['stem']}_diffimgpsf.fits", f"ztf/{name}_diffimgpsf.fits")}
        ok = True
        for kind, (url, dest) in files.items():
            try:
                data = get(url)
            except OSError as exc:
                print(f"skip {name}: {exc}", file=sys.stderr)
                ok = False
                break
            with open(os.path.join(a.out, dest), "wb") as fh:
                fh.write(data)
            man.append({"url": url, "sha256": hashlib.sha256(data).hexdigest(), "dest": dest})
        if ok:
            eps.append({**e, "diff": files["diff"][1], "psf": files["psf"][1]})
    with open(a.manifest, "w") as fh:
        json.dump(man, fh, indent=1)
    with open(os.path.join(os.path.dirname(os.path.abspath(a.manifest)), "epochs.json"), "w") as fh:
        json.dump({"ra": a.ra, "dec": a.dec, "epochs": eps}, fh, indent=1)
    print(json.dumps({"epochs": len(eps), "files": len(man)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
