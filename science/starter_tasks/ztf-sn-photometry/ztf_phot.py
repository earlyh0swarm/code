#!/usr/bin/env python3
"""Forced PSF photometry of one supernova on ZTF difference-image cutouts (product:sn-photometry).

  python ztf_phot.py run       --epochs epochs.json --data /data --out /work
  python ztf_phot.py spotcheck --epochs epochs.json --data /data --out /work/spotcheck.json

Per epoch: the SN position (RA/Dec from epochs.json) is placed on the cutout with its WCS (astropy,
TPV); the difference-image PSF (25x25, from IPAC) is normalised to unit sum and shifted to the
sub-pixel position (scipy.ndimage.shift, order 3); the flux is the weighted least-squares amplitude
in a 2*hw+1 box with a constant noise level from the median absolute deviation of the cutout outside
that box. Fluxes are scaled to zero point 25 with the image MAGZP: f25 = f * 10^(-0.4 (MAGZP - 25)).
Output lightcurve.csv (mjd, filter, flux_zp25, err_zp25, mag, snr) and its sha256; deterministic.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

import numpy as np

HW = 7  # half-width of the fit box in pixels


def load_epoch(data, e):
    from astropy.io import fits
    from astropy.wcs import WCS
    with fits.open(os.path.join(data, e["diff"])) as h:
        hdu = next(x for x in h if x.data is not None)
        img = hdu.data.astype(np.float64)
        hdr = hdu.header
    with fits.open(os.path.join(data, e["psf"])) as h:
        psf = next(x for x in h if x.data is not None).data.astype(np.float64)
    return img, hdr, psf, WCS(hdr)


def fit_flux(img, psf, x, y):
    from scipy.ndimage import shift
    ix, iy = int(round(x)), int(round(y))
    dx, dy = x - ix, y - iy
    p = shift(psf / psf.sum(), (dy, dx), order=3, mode="constant")
    c = psf.shape[0] // 2
    pb = p[c - HW:c + HW + 1, c - HW:c + HW + 1]
    y0, y1, x0, x1 = iy - HW, iy + HW + 1, ix - HW, ix + HW + 1
    if y0 < 0 or x0 < 0 or y1 > img.shape[0] or x1 > img.shape[1]:
        return np.nan, np.nan
    box = img[y0:y1, x0:x1]
    mask = np.ones(img.shape, bool)
    mask[y0:y1, x0:x1] = False
    bg = img[mask & np.isfinite(img)]
    sig = 1.4826 * np.median(np.abs(bg - np.median(bg)))
    good = np.isfinite(box)
    f = float((pb[good] * box[good]).sum() / (pb[good] ** 2).sum())
    ef = float(sig / np.sqrt((pb[good] ** 2).sum()))
    return f, ef


def lightcurve(ep, data):
    rows = []
    for e in ep["epochs"]:
        img, hdr, psf, w = load_epoch(data, e)
        x, y = w.all_world2pix([[ep["ra"], ep["dec"]]], 0)[0]
        f, ef = fit_flux(img, psf, float(x), float(y))
        scale = 10 ** (-0.4 * (float(hdr["MAGZP"]) - 25.0))
        f25, e25 = f * scale, ef * scale
        mag = 25 - 2.5 * np.log10(f25) if f25 > 0 else np.nan
        rows.append((float(hdr["OBSMJD"]), e["filter"], f25, e25, mag, f25 / e25 if e25 > 0 else np.nan))
    return rows


def write_csv(path, rows):
    with open(path, "w") as fh:
        fh.write("mjd,filter,flux_zp25,err_zp25,mag,snr\n")
        for r in rows:
            fh.write(f"{r[0]:.6f},{r[1]},{r[2]:.6e},{r[3]:.6e},{r[4]:.4f},{r[5]:.2f}\n")
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "spotcheck"])
    ap.add_argument("--epochs", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.epochs) as fh:
        ep = json.load(fh)
    rows = lightcurve(ep, a.data)
    if a.mode == "spotcheck":
        sha = write_csv(a.out + ".lightcurve.csv", rows)
        out = {"product_sha256": sha, "epochs": len(rows)}
        with open(a.out, "w") as fh:
            json.dump(out, fh)
        print(json.dumps(out))
        return 0
    os.makedirs(a.out, exist_ok=True)
    sha = write_csv(os.path.join(a.out, "lightcurve.csv"), rows)
    peak = min((r for r in rows if np.isfinite(r[4])), key=lambda r: r[4], default=None)
    res = {"product": {"type": "sn-photometry", "file": "lightcurve.csv", "sha256": sha}, "epochs": len(rows),
           "peak": {"mjd": peak[0], "filter": peak[1], "mag": peak[4]} if peak else None}
    with open(os.path.join(a.out, "result.json"), "w") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
