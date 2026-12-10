#!/usr/bin/env python3
"""Half-mission cross spectra from Planck PR3 frequency maps with NaMaster (pymaster 2.6).

One call = one frequency pair, all of TT, TE, EE (TE averaged over T1E2 and E1T2 as
plik does). Output rows: spectrum cross ell_eff D_ell, ready for compare_bandpowers.py.

  python spectra_namaster.py --map1 HFI_SkyMap_143_2048_R3.01_halfmission-1.fits \
      --map2 HFI_SkyMap_217_2048_R3.01_halfmission-2.fits \
      --maskT1 COM_Mask_Likelihood-temperature-143-hm1_2048_R3.00.fits \
      --maskT2 COM_Mask_Likelihood-temperature-217-hm2_2048_R3.00.fits \
      --maskP1 COM_Mask_Likelihood-polarization-143-hm1_2048_R3.00.fits \
      --maskP2 COM_Mask_Likelihood-polarization-217-hm2_2048_R3.00.fits \
      --beam  <effective beam window for 143hm1x217hm2 from HFI_RIMO_BEAMS_R3.01, columns T E> \
      --bins  plik_bins_143x217.txt   # columns: spectrum lmin lmax (from the plik data release)
      --cross 143x217 --out own_143x217.txt

Status: written against the pymaster 2.x and healpy APIs; NOT run at full resolution in
WS7 (the inputs are ~14 GB). The first agent to run it must also run the identity test in
procedure.md. Peak memory at nside 2048, lmax 2508: about 9-11 GB with --n-iter 0.
"""
from __future__ import annotations

import argparse
import sys

import numpy as np

K_TO_UK = 1e6


def load_bins(path, spectrum):
    lo, hi = [], []
    with open(path) as fh:
        for ln in fh:
            if ln.strip() and not ln.startswith("#"):
                s, a, b = ln.split()[:3]
                if s == spectrum:
                    lo.append(int(a)); hi.append(int(b))
    return np.array(lo), np.array(hi)


def bin_dl(cl, lo, hi):
    ell = np.arange(len(cl))
    dl = ell * (ell + 1) * cl / (2 * np.pi)
    out, eff = [], []
    for a, b in zip(lo, hi):
        out.append(dl[a:b + 1].mean())
        eff.append(0.5 * (a + b))
    return np.array(eff), np.array(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("map1", "map2", "maskT1", "maskT2", "maskP1", "maskP2", "beam", "bins", "cross", "out"):
        ap.add_argument(f"--{k}", required=True)
    ap.add_argument("--lmax", type=int, default=2508)
    ap.add_argument("--n-iter", type=int, default=0)
    a = ap.parse_args(argv)

    import healpy as hp
    import pymaster as nmt

    nside = 2048
    m1 = [hp.read_map(a.map1, field=i) * K_TO_UK for i in range(3)]
    m2 = [hp.read_map(a.map2, field=i) * K_TO_UK for i in range(3)]
    mT1, mT2 = hp.read_map(a.maskT1), hp.read_map(a.maskT2)
    mP1, mP2 = hp.read_map(a.maskP1), hp.read_map(a.maskP2)
    lmax = a.lmax
    kw = {"n_iter": a.n_iter, "lmax": lmax, "lmax_mask": lmax}
    fT1 = nmt.NmtField(mT1, [m1[0]], **kw)
    fT2 = nmt.NmtField(mT2, [m2[0]], **kw)
    fP1 = nmt.NmtField(mP1, [m1[1], m1[2]], **kw)
    fP2 = nmt.NmtField(mP2, [m2[1], m2[2]], **kw)
    unbinned = nmt.NmtBin.from_lmax_linear(lmax, 1)

    def decoupled(f1, f2):
        w = nmt.NmtWorkspace()
        w.compute_coupling_matrix(f1, f2, unbinned)
        return w.decouple_cell(nmt.compute_coupled_cell(f1, f2))

    pix = hp.pixwin(nside, pol=True, lmax=lmax)
    beam = np.loadtxt(a.beam)  # columns: B_T(ell), B_E(ell) for this hm cross, ell = 0..lmax
    bT, bE = beam[: lmax + 1, 0], beam[: lmax + 1, 1]
    wTT = (bT * pix[0]) ** 2
    wEE = (bE * pix[1]) ** 2
    wTE = bT * bE * pix[0] * pix[1]

    # NmtBin.from_lmax_linear(lmax, 1) starts at ell = 2, so element i of a decoupled spectrum is at
    # ell = ells[i], not ell = i. (Found by an overnight seed agent: placing element i at ell = i shifted
    # every spectrum by 2 multipoles and biased it ~3% low on synthetic maps.)
    ells = np.rint(unbinned.get_effective_ells()).astype(int)

    def pad(c):
        out = np.zeros(lmax + 1)
        out[ells] = c[: len(ells)]
        return out

    cl_tt = pad(decoupled(fT1, fT2)[0]) / wTT
    cl_ee = pad(decoupled(fP1, fP2)[0]) / wEE
    cl_te = 0.5 * (pad(decoupled(fT1, fP2)[0]) + pad(decoupled(fP1, fT2)[0])) / wTE

    with open(a.out, "w") as fh:
        fh.write("# spectrum cross ell_eff D_ell[muK^2]\n")
        for name, cl in (("TT", cl_tt), ("TE", cl_te), ("EE", cl_ee)):
            lo, hi = load_bins(a.bins, name)
            if len(lo) == 0:
                continue
            eff, dl = bin_dl(np.nan_to_num(cl), lo, hi)
            for e, d in zip(eff, dl):
                fh.write(f"{name} {a.cross} {e:.1f} {d:.8e}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
