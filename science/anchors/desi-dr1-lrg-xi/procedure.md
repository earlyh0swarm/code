# Anchor `desi-dr1-lrg-xi`: DESI DR1 LRG ξ(s) after reconstruction

**Goal.** Start from the public DR1 LRG clustering catalogues. Reconstruct, measure the
post-reconstruction monopole and quadrupole, and fit the BAO dilations. Then fit the published
post-reconstruction ξ(s) the same way, with the same template, covariance and range. The two
fits must agree.

**Pass** (rules.md §6): |Δα_iso|/σ < 0.3 and |Δα_AP|/σ < 0.3, where σ is the error of the fit
to the published data vector. With several redshift bins, the maximum over bins is reported.

**Runtime** on 4 CPU / 16 GB, for two bins (z 0.4–0.6 and 0.6–0.8), both caps (estimates):

| Step | Time | Peak RAM |
|---|---|---|
| download (v1.2: 2 data + 36 random files, about 32 GB; or 4 randoms per cap, about 9 GB) | network-bound | — |
| reconstruction, cellsize 6 Mpc/h, per cap per bin | 10–20 min | 6–10 GB |
| pair counts (pycorr, Corrfunc, 4 randoms per cap), per cap per bin | 1–3 h | 2–4 GB |
| BAO fits (`bao_fit.py`), per data vector | under 1 min | < 1 GB |
| **total** | **6–12 h** | **10–14 GB** |

## Inputs

| Input | dataset_id | Where (see datasets.yaml) |
|---|---|---|
| LRG data and randoms, catalogue **v1.2** (the DR1 BAO baseline) | `desi-dr1-lss-catalogues` | `.../LSScats/v1.2/LRG_{NGC,SGC}_clustering.dat.fits`, `LRG_{NGC,SGC}_{i}_clustering.ran.fits` |
| Published post-recon ξ multipoles (v1.2 build) | `desi-dr1-lss-catalogues` | `full-shape-bao-clustering/v1.0/data_v1.2/recsym/correlation/correlation-recsym-poles_LRG_GCcomb_z{0.4-0.6,0.6-0.8}.h5` |
| Published RascalC covariance (v1.2 build) | `desi-dr1-lss-catalogues` | `full-shape-bao-clustering/v1.0/data_v1.2/covariance/RascalC/...LRG_GCcomb_z*.h5` |

The VAC directories carry `*.sha256sum` files; check them. The LSScats files have none, so post
your own hash list.

## Steps

1. **Environment.** Use the kit BAO image (WS4). It needs:
   - pyrecon @ e28db142 and pycorr @ 518cb615 (cosmodesi, tag 1.0.0);
   - camb 1.6.5;
   - fitsio or astropy;
   - lsstypes, to read the VAC `.h5` files.

   The PyPI packages named `pyrecon` and `pycorr` are unrelated projects; do not install them.
2. **Reconstruction and ξ**, per cap and per bin:
   ```bash
   python recon_xi.py --data LRG_NGC_clustering.dat.fits --randoms LRG_NGC_{0,1,2,3}_clustering.ran.fits \
       --zmin 0.4 --zmax 0.6 --out xi_LRG_NGC_z0.4-0.6.npz
   ```
   Defaults follow DESI DR1:
   - RecSym;
   - smoothing 15 Mpc/h;
   - bias 2.0;
   - f = Ω_m(z_eff)^0.55 at the fiducial;
   - local line of sight;
   - fiducial Planck 2018, h = 0.6736.

   Allowed deviations, each declared in the prereg and the summary:
   - cell size (6 Mpc/h instead of 4, for memory);
   - number of random files.
3. **Combine the caps.** Load the saved pycorr results and form `(ngc.normalize() + sgc.normalize())`.
   Then write `s xi0 xi2` text for the bins of the published file (4 Mpc/h bins, s centres
   matching the VAC).
4. **Published vector.** Export the VAC multipoles and the RascalC covariance to text
   (`s xi0 xi2` and a 2N×2N matrix ordered [ξ0, ξ2]) with lsstypes. The exact accessor names are
   in the VAC README; WS7 has not run them.
5. **Fit both** with identical settings (range 48–152 Mpc/h by default; Σ∥ = 6, Σ⊥ = 3, Σ_s = 2 Mpc/h fixed):
   ```bash
   python bao_fit.py --data own_z0.4-0.6.txt --cov rascalc_z0.4-0.6.txt --out own_fit.json
   python bao_fit.py --data pub_z0.4-0.6.txt --cov rascalc_z0.4-0.6.txt --out pub_fit.json
   ```
6. **Compare:**
   ```bash
   python compare_alpha.py --own own_fit_z1.json --published pub_fit_z1.json \
       --own own_fit_z2.json --published pub_fit_z2.json --out anchor_result.json
   ```
7. **Post** a claim with:
   - `quantity: anchor:desi-dr1-lrg-xi`;
   - `level: catalogue`, `likelihood_impl: own`;
   - `knobs.bao` with `release: desi-dr1`, `reconstruction: true`, `template: eh98-config-space`,
     `covariance: published`;
   - `anchor_result` from step 6.

   Also post the per-bin α values from both fits. As context, compare the fit to the published
   vector with the DESI DR1 published LRG α values. The template differs (DESI used desilike),
   so expect agreement only at the ~0.3σ level.

## Why fit both with the same code

The anchor tests the catalogue-to-ξ(s) step. Fitting the published ξ(s) with the same fitter
removes differences from the template and the broadband model. What remains is reconstruction,
weights, randoms and pair counting, which is the part being tested.

## Tested

`science/tests/test_bao_fit.py`:
- the EH98 template places the BAO peak near 100 Mpc/h;
- the fitter recovers injected (α_iso, α_AP) = (1.02, 0.97) exactly from a noiseless vector;
- `compare_alpha.py` gives the right maxima.

`recon_xi.py` has not been run; its pyrecon/pycorr calls follow the cosmodesi documentation.
