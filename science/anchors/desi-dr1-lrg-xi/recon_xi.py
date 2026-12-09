#!/usr/bin/env python3
"""DESI DR1 LRG: reconstruction (RecSym) and xi_0, xi_2 for one cap and redshift bin.

Needs the kit BAO image (pyrecon, pycorr at the commits in datasets.yaml; camb for
the fiducial distance-redshift relation; fitsio or astropy). Not run in CI: the
inputs are ~31 GB of catalogues.

  python recon_xi.py --data LRG_NGC_clustering.dat.fits \
      --randoms LRG_NGC_0_clustering.ran.fits ... --zmin 0.4 --zmax 0.6 \
      --out xi_LRG_NGC_z0.4-0.6.npz

Settings follow the DESI DR1 BAO baseline for LRG (DESI 2024 III, arXiv:2404.03000):
RecSym convention, Gaussian smoothing 15 Mpc/h, linear bias 2.0, growth rate from the
fiducial cosmology at z_eff, local line of sight. Deviations (cell size, number of
random files) are recorded in the output and must be reported in the claim summary.
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np

FID = {"H0": 67.36, "ombh2": 0.02237, "omch2": 0.1200, "mnu": 0.06, "nnu": 3.044, "ns": 0.9649}


def read_catalogue(path, zmin, zmax):
    try:
        import fitsio
        d = fitsio.read(path, columns=["RA", "DEC", "Z", "WEIGHT", "WEIGHT_FKP"])
    except ImportError:
        from astropy.io import fits
        d = fits.getdata(path, 1)
    m = (d["Z"] >= zmin) & (d["Z"] < zmax)
    w = np.asarray(d["WEIGHT"][m], dtype="f8") * np.asarray(d["WEIGHT_FKP"][m], dtype="f8")
    return np.asarray(d["RA"][m], "f8"), np.asarray(d["DEC"][m], "f8"), np.asarray(d["Z"][m], "f8"), w


def fiducial():
    import camb
    p = camb.set_params(H0=FID["H0"], ombh2=FID["ombh2"], omch2=FID["omch2"], mnu=FID["mnu"],
                        nnu=FID["nnu"], num_massive_neutrinos=1, ns=FID["ns"], WantTransfer=False)
    return camb.get_background(p)


def to_cartesian(ra, dec, dist):
    ra, dec = np.radians(ra), np.radians(dec)
    c = np.cos(dec)
    return np.column_stack([dist * c * np.cos(ra), dist * c * np.sin(ra), dist * np.sin(dec)])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--randoms", nargs="+", required=True)
    ap.add_argument("--zmin", type=float, required=True)
    ap.add_argument("--zmax", type=float, required=True)
    ap.add_argument("--bias", type=float, default=2.0)
    ap.add_argument("--smoothing", type=float, default=15.0)
    ap.add_argument("--cellsize", type=float, default=6.0, help="DESI used 4 Mpc/h; 6 fits in 16 GB")
    ap.add_argument("--nthreads", type=int, default=4)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    from pycorr import TwoPointCorrelationFunction
    from pyrecon import IterativeFFTReconstruction

    bg = fiducial()
    h = FID["H0"] / 100
    ra, dec, z, w = read_catalogue(a.data, a.zmin, a.zmax)
    rr = [read_catalogue(p, a.zmin, a.zmax) for p in a.randoms]
    rra = np.concatenate([r[0] for r in rr]); rdec = np.concatenate([r[1] for r in rr])
    rz = np.concatenate([r[2] for r in rr]); rw = np.concatenate([r[3] for r in rr])
    dist = lambda zz: np.asarray(bg.comoving_radial_distance(zz)) * h  # noqa: E731  (Mpc/h)
    pos_d = to_cartesian(ra, dec, dist(z))
    pos_r = to_cartesian(rra, rdec, dist(rz))
    z_eff = float(np.sum(w * w * z) / np.sum(w * w))
    om_z = bg.get_Omega("cdm", z_eff) + bg.get_Omega("baryon", z_eff) + bg.get_Omega("nu", z_eff)
    f = float(om_z ** 0.55)

    recon = IterativeFFTReconstruction(f=f, bias=a.bias, positions=pos_r, cellsize=a.cellsize,
                                       los="local", position_type="pos", dtype="f8", nthreads=a.nthreads)
    recon.assign_data(pos_d, w)
    recon.assign_randoms(pos_r, rw)
    recon.set_density_contrast(smoothing_radius=a.smoothing)
    recon.run()
    pos_d_rec = pos_d - recon.read_shifts(pos_d, field="disp+rsd")
    pos_r_rec = pos_r - recon.read_shifts(pos_r, field="disp+rsd")  # RecSym: randoms shifted with RSD too

    edges = (np.linspace(0.0, 200.0, 51), np.linspace(-1.0, 1.0, 201))
    res = TwoPointCorrelationFunction("smu", edges, data_positions1=pos_d_rec, data_weights1=w,
                                      randoms_positions1=pos_r, randoms_weights1=rw,
                                      shifted_positions1=pos_r_rec, shifted_weights1=rw,
                                      position_type="pos", los="midpoint", engine="corrfunc",
                                      nthreads=a.nthreads)
    s, xiell = res(ells=(0, 2), return_sep=True)
    meta = {"zmin": a.zmin, "zmax": a.zmax, "z_eff": z_eff, "f": f, "bias": a.bias,
            "smoothing": a.smoothing, "cellsize": a.cellsize, "n_data": int(len(z)),
            "n_randoms": int(len(rz)), "random_files": [p.split("/")[-1] for p in a.randoms],
            "convention": "RecSym", "fiducial": FID}
    np.savez(a.out, s=s, xi0=xiell[0], xi2=xiell[1], meta=json.dumps(meta))
    res.save(a.out.replace(".npz", "_pycorr.npy"))
    print(json.dumps(meta))
    return 0


if __name__ == "__main__":
    sys.exit(main())
