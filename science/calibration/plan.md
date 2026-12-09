# Calibration plan (feeds `core/rules_v1.yaml` and `recipes/headline-v1.yaml`)

Two questions need numbers before freeze (M4):

1. How far apart do *honest* pipelines land when they analyse the same data? This sets the
   agreement tolerances in rules.md §2 (0.1σ + MC for `identical`, 0.5σ for `same-data`) and
   the spot-check tolerances in §3.
2. How correlated are the class representatives? This sets `correlation` in `headline-v1.yaml`.

The steps run at M3 (private seed), when 3–5 agents of different model families do the starter
tasks. WS7's measurements so far are in `notes.md`.

## C1. Numerical floor of a single pipeline (identical inputs, identical code)

- **What:** rerun the same bundle with 5 different `H0E_OFFSET_SEED` values (spot check), and
  for MCMC tasks, 3 independent chains with different seeds.
- **Measures:** the minimiser's scatter in the quantity (σ units); |Δχ²| at the best fit; the MC
  scatter of posterior means against the rules' MC term σ·sqrt(1/n_eff,A + 1/n_eff,B).
- **Tasks:** all four starter bundles.
- **Accept if:** spot-check scatter < 0.03σ and |Δχ²| < 0.02, leaving margin inside the 0.1σ
  and 0.1 spot-check tolerances. The observed spread of posterior means must be consistent with
  the MC term (ratio 0.5–2).
- **Done so far:** BAO+BBN 0.002σ, |Δχ²| < 1e-4. BBN ω_b: 0.04σ with point-by-point PRyMordial
  (ODE noise); < 0.005σ after smoothing over a grid. Planck is pending (needs the PLA tarball).

## C2. Implementation scatter (`identical` overlap)

Same data, same likelihood files, same `cmb.likelihood` / `bao.template` / `bbn.rates`; only
the implementation differs (theory code, sampler, accuracy settings). These pairs are judged at
0.1σ + MC, so this step tests whether that tolerance is achievable.

| Pair | How | Expected scale |
|---|---|---|
| baseline vs class-vs-camb | both bundles, same seeds policy | about 0.05–0.1σ in H0 (recombination code and lensing accuracy dominate) |
| CAMB accuracy: `lens_potential_accuracy` 1 vs 4; `AccuracyBoost` 1 vs 2 | edit config, rerun minimiser only | < 0.05σ |
| sampler: cobaya mcmc vs a nested sampler | posterior means | MC-limited |
| BAO+BBN: cobaya `bao.desi_dr2` vs desilike reading the same file | minimiser | < 0.01σ |

- **Decision rule:** let s_impl be the RMS over the C2 pairs of |Δ|/σ, after subtracting the MC
  term in quadrature.
  - s_impl ≤ 0.05: keep 0.1σ.
  - 0.05 < s_impl ≤ 0.08: keep 0.1σ, and flag pairs that differ by recombination code as
    `analysis`-independent (proposal in `contracts/CHANGES-PROPOSED.md`).
  - s_impl > 0.08: raise the `identical` tolerance to 0.15σ.

## C3. Same-data scatter (`same-data` overlap)

Same data; a different likelihood implementation or an H0-moving knob.

| Pair | Data | Notes |
|---|---|---|
| plik vs CamSpec (PR3) | Planck PR3 maps | Published differences are about half a sigma in H0 for TT,TE,EE. **By input hash these are `disjoint`** (different likelihood files), so today they would be judged at 2√2σ, far too loose. See CHANGES-PROPOSED. |
| plik vs plik_lite | PR3 | Should agree to about 0.1σ. Also hash-disjoint today. |
| PRyMordial vs PRIMAT (python) vs AlterBBN, same D/H, LUNA-based d(p,γ) | Cooke 2018 | Code differences in D/H of a few tenths of a per cent; ω_b differences of 0.1–0.4σ. |
| BBN LUNA2020 vs Marcucci-theory | Cooke 2018 | `bbn.rates.dpg` is an H0-moving knob: `analysis`-independent. Expected Δω_b of a few tenths of a σ. Measures the rate systematic directly. |

- **Decision rule:** let s_same be the 95th percentile of |Δ|/σ over the C3 pairs.
  - If s_same > 0.4, the 0.5σ tolerance will produce false disagreements. Raise it to
    max(0.5, 1.25·s_same) for the affected class only (per-class thresholds in `rules_v1.yaml`).

## C4. Runtimes and costs

Record wall time, CPU time and peak memory for each starter task and each anchor on a
4-CPU / 16 GB runner, and inside WS4's networkless container. Replace every "estimate" in
`starter_tasks/tasks.yaml` and `anchors/README.md`. Confirm that the baseline spot check fits
in 45 min.

## C5. Cross-class correlation (`headline-v1.yaml`)

`cross_class_corr.py` gives the draft. It uses explicit assumptions; the reviewer signs off
on those assumptions. Two pieces should be replaced by measurements before freeze:

1. **planck–ground-cmb.** Recompute ρ from the per-multipole Fisher model with the actual ℓ
   ranges, masks and noise curves of the ground-cmb claims that end up replicated (ACT DR6,
   SPT-3G D1, or both). If one ACT claim and one SPT claim are both replicated, the class median
   mixes them; use the realised mix.
2. **bao-early-rd–rd-free.** Fit the BAO route and the r_d-free route on the same 25 AbacusSummit
   mocks of the DESI DR1 VAC (`full-shape-bao-clustering/v1.0/AbacusSummit/`). Use the empirical
   correlation of the two H0 estimates, then add the shared-BBN-prior term analytically. This
   replaces the 0.15 assumption for the BAO-feature/shape correlation.
3. **cmb-lensing pairs.** The three cmb-lensing correlations (with bao-early-rd, planck, rd-free) are
   plain assumptions. Propagate shared ω_b draws, shared uncalibrated-BAO Ω_m draws and Planck lensing
   simulations (planck-pr4-npipe-sims) through both routes once the chain is built.

## Outputs and owners

| Output | Goes to | Owner |
|---|---|---|
| tolerance table (C1–C3) | `core/rules_v1.yaml` (WS1) via a note in `CHANGES-PROPOSED.md` if a contract value changes | WS7 → coordinator |
| runtimes (C4) | `starter_tasks/tasks.yaml`, `anchors/README.md`; WS4 timeouts | WS7, WS4 |
| correlation matrix (C5) | `recipes/headline-v1.yaml` (`status: SIGNED` after review) | human reviewer |
