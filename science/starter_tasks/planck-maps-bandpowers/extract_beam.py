#!/usr/bin/env python3
"""Beam window for one half-mission cross from HFI_RIMO_BEAMS_R3.01.tar.gz (instrument_model input).

Reads BeamWf_HFI_R3.01/Wl_R3.01_plikmask_<cross>.fits (QuickPol matrix computed with the plik mask)
and writes two columns, B_T(ell) = sqrt(TT_2_TT) and B_E(ell) = sqrt(EE_2_EE), ell = 0..lmax, in the
form spectra_namaster.py reads. Leakage terms (e.g. TT_2_EE) are not applied; TE uses B_T * B_E
instead of TE_2_TE (both choices are declared in the claim summary). Whether these windows include
the HEALPix pixel window must be confirmed against the RIMO notes before production use.

  python extract_beam.py --tarball HFI_RIMO_BEAMS_R3.01.tar.gz --cross 143hm1x143hm2 --out beam.txt
"""
from __future__ import annotations

import argparse
import io
import subprocess
import sys

import numpy as np


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tarball", required=True)
    ap.add_argument("--cross", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    from astropy.io import fits
    member = f"BeamWf_HFI_R3.01/Wl_R3.01_plikmask_{a.cross}.fits"
    # Python's tarfile rejects this archive's header checksums; system tar reads it.
    data = subprocess.run(["tar", "-xzOf", a.tarball, member], check=True, capture_output=True).stdout
    with fits.open(io.BytesIO(data)) as h:
        wtt = np.asarray(h["TT"].data["TT_2_TT"][0], dtype=np.float64)
        wee = np.asarray(h["EE"].data["EE_2_EE"][0], dtype=np.float64)
    n = min(len(wtt), len(wee))
    bt = np.sqrt(np.clip(wtt[:n], 0, None))
    be = np.sqrt(np.clip(wee[:n], 0, None))
    np.savetxt(a.out, np.column_stack([bt, be]), header=f"B_T B_E from {member}; ell = 0..{n - 1}")
    print(f"{member}: {n} multipoles, B_T(1000) = {bt[1000]:.4f}, B_E(1000) = {be[1000]:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
