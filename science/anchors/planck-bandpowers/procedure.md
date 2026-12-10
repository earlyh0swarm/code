# Anchor `planck-bandpowers`: Planck PR3 band powers from maps

**Goal.** Compute the half-mission cross spectra from the PR3 frequency maps, using the
published plik masks, beams and binning. Compare them with the plik data vector. Then put the
recomputed spectra into the same likelihood and check that H0 and θ* do not move.

**Pass** (rules.md §6):
- rms |Δ|/σ_pub < 0.15;
- slope fit Δ/σ = a + b(ℓ−1000)/1000 with |a|/err < 2 and |b|/err < 2;
- |ΔH0| < 0.1σ and |Δθ*| < 0.1σ.

**Runtime** on 4 CPU / 16 GB (estimates):

| Step | Time | Peak RAM |
|---|---|---|
| download: 6 half-mission maps (100/143/217 GHz × hm1, hm2; about 12.1 GB), 12 likelihood masks (about 2.4 GB), `HFI_RIMO_BEAMS_R3.01.tar.gz` (87 MB), PLA likelihood tarball | network-bound | — |
| NaMaster, per frequency pair (TT, TE, EE; mode-coupling at nside 2048, lmax 2508, `n_iter 0`) | 40–80 min | 9–11 GB |
| 6 pairs (100×100, 143×143, 143×217, 217×217 for TT; plus 100×143 and 100×217 for TE/EE) | 5–8 h | as above |
| identity swap test + 2 parameter re-minimisations (cobaya, nuisances fixed) | 20–40 min | 3 GB |
| **total** | **8–14 h** | **9–11 GB** |

Run the frequency pairs one at a time: two nside-2048 IQU maps plus the four coupling
workspaces fill most of 16 GB.

## Inputs

| Input | dataset_id | Where |
|---|---|---|
| HFI half-mission maps, R3.01 | `planck-pr3-maps` | IRSA `release_3/all-sky-maps/maps/HFI_SkyMap_{100,143,217}_2048_R3.01_halfmission-{1,2}.fits` |
| plik likelihood masks | `planck-pr3-maps` | IRSA `release_3/ancillary-data/masks/COM_Mask_Likelihood-{temperature,polarization}-{freq}-hm{1,2}_2048_R3.00.fits` |
| Effective beam window functions | `planck-pr3-maps` | IRSA `release_3/ancillary-data/HFI_RIMO_BEAMS_R3.01.tar.gz` (per half-mission cross, T and E) |
| plik data vector, binning, covariance | `planck-pr3-plik` | PLA `COM_Likelihood_Data-baseline_R3.00.tar.gz`, member `baseline/plc_3.0/hi_l/plik/plik_rd12_HM_v22b_TTTEEE.clik` |

## Steps

1. **Extract the published vector.** The `.clik` member is a directory tree. Its plik component
   stores the binned data vector, the bin edges per spectrum and cross, and the covariance as
   arrays. Locate them with clipy, which reads the same tree; check the paths against the clipy
   source at v0.16. Write:
   - `plik_published.txt`: `spectrum cross ell_eff D_ell sigma`, with σ from the covariance diagonal;
   - `plik_bins_<cross>.txt`: `spectrum lmin lmax`.

   *Not yet done by WS7. The array names inside the `.clik` tree are unconfirmed.*
2. **Spectra.** For each frequency pair in plik's ℓ ranges (TT: 100×100 to ℓ 1197,
   143×143 and 143×217 to 1996, 217×217 to 2508; TE/EE: all six pairs to 1996), run
   `spectra_namaster.py` with the hm1 map of frequency 1 and the hm2 map of frequency 2.
   - plik averages the hm1×hm2 and hm2×hm1 crosses for unequal frequencies. Run both and average.
   - Beam: the effective window for that half-mission cross, `BeamWf_HFI_R3.01/Wl_R3.01_plikmask_<f1>hm1x<f2>hm2.fits`
     in `HFI_RIMO_BEAMS_R3.01.tar.gz` (see `starter_tasks/planck-maps-bandpowers/extract_beam.py`).
   - Pixel window: healpy `pixwin(2048, pol=True)`.
3. **Compare:**
   ```bash
   python compare_bandpowers.py --own own_all.txt --published plik_published.txt \
       --swap-baseline swap_published.json --swap-own swap_own.json --out anchor_result.json
   ```
4. **Swap test.**
   - Copy the `.clik` tree. Replace its data vector with your binned spectra (same ordering);
     leave the covariance unchanged.
   - **Identity check first:** write the published vector back through your writer. The χ² at the
     baseline best fit must be unchanged to 1e-6.
   - Then re-minimise the cosmology parameters with nuisances fixed at the baseline best fit,
     once with the original tree and once with the swapped tree. Use
     `starter_tasks/_shared/cobaya_task.py spotcheck`, pointing `clik_file` at each tree.
   - Record H0 and θ* (`thetastar`) from each run in `swap_published.json` and `swap_own.json`,
     with σ_H0 and σ_θ* from the baseline posterior.
5. **Post** a claim with:
   - `quantity: product:cmb-bandpowers`, class `planck`, `level: maps`, `likelihood_impl: own` (the stage claim; see the starter README);
   - the anchor_result;
   - the per-pair diagnostics as an attachment.

## Known traps

- Maps are in K_CMB; the script converts to µK.
- plik's 100 GHz TT ends at ℓ = 1197. Bins beyond a cross's published range are not compared.
- NaMaster `n_iter 0` biases the highest multipoles by a small fraction of σ. If the slope test
  fails at high ℓ, rerun the worst pair with `--n-iter 3` before concluding.
- PLAN.md also allows PR4 A/B maps. No PR4 files are literally named A/B; they are detector-set
  splits (see datasets.yaml). A PR4 version needs the PR4 likelihood masks and a PR4 likelihood
  (CamSpec or HiLLiPoP), which this procedure does not cover.

## Tested

`science/tests/test_compare_bandpowers.py` checks the statistics:
- identical inputs give zeros;
- a constant offset is caught by `slope_a`;
- a tilt is caught by `slope_b`.

`spectra_namaster.py` has not been run at full resolution.
