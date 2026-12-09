# Calibration notes (WS7, 2026-12-09). For human sign-off

This note records what WS7 measured, what it assumed, and what it recommends. Section 4 is a
**DRAFT** and must not be frozen without review. "Measured" means a run in this workstream (a
4-core x86_64 laptop, pinned versions, outside Docker). "Literature" means a value recalled from
published work that a reviewer should re-check against the source. "Assumed" means a modelling
choice.

## 1. Numerical floors (plan step C1). Measured

| Pipeline | Quantity | Spot-check |Δ| / σ | |Δχ²| at best fit | Notes |
|---|---|---|---|---|
| bao-bbn (cobaya + CAMB + PRyMordial D/H) | H0 | 0.012 (spline D/H), 0.002 (cubic-fit D/H, current) (seed 11) | < 1e-4 | BOBYQA, rhoend 1e-3 |
| bbn-omegab-dpg, direct PRyMordial evaluations (first version) | ω_b | 0.04 (seed 7), 0.06 between two grid choices | < 1e-5 | PRyMordial's ODE tolerances are fixed (rtol 1e-6, LSODA/BDF). They leave ~5.6e-4 relative scatter in D/H between neighbouring ω_b. |
| bbn-omegab-dpg, cubic fit to a 15-point grid (current version) | ω_b | < 0.005 (seed 3) | 3e-8 | Averaging over the grid suppresses the scatter; run and spotcheck build the same grid. |
| baseline, low-ℓ likelihoods only (plik path not tested) | H0 | n/a | n/a | 68 evaluations in 47 s; tests staging, CAMB and the minimiser only |

Consequences:
- The spot-check tolerances in rules.md §3 (|Δχ²| ≤ 0.1, |ΔH0| ≤ 0.1σ) have ample margin for
  the pipelines measured. Keep them.
- Any BBN analysis built on point-by-point PRyMordial calls carries a ~0.04σ noise floor in ω_b.
  That is 40% of the `identical` tolerance for `summary_statistic: map` claims (MC term 0).
  Agents should smooth over a grid, as the starter bundles do. The kit brief should say so (for WS6).
- Planck numbers are pending: the PLA download endpoint was failing on 2026-12-09.

## 2. Implementation and same-data scatter (C2, C3)

### 2.1 Expected sizes (literature; to be replaced by C2/C3 measurements)

- **CAMB vs CLASS on Planck PR3 TT,TE,EE+lowE, same likelihoods.** Differences of order 0.05–0.1σ
  in H0, dominated by recombination (CosmoRec/HyRec/Recfast) and lensing accuracy. The
  `identical` tolerance is 0.1σ + MC. For n_eff ≈ 1000–4000 chains, MC ≈ 0.02–0.045σ, giving a
  total of 0.12–0.145σ. This passes with little margin. Plan step C2 decides whether to keep it.
- **plik vs CamSpec, PR3.** Published H0 differences for TT,TE,EE are about half a sigma, driven
  by the polarisation treatment.
- **BBN codes on the same D/H with the same LUNA-based d(p,γ).** D/H differences of a few tenths
  of a per cent give ω_b differences of 0.1–0.4σ.
- **This workstream's BAO+BBN result vs DESI DR2 BAO+BBN.**
  - Ours: H0 = 68.33 ± 0.45, from D/H alone with PRIMAT d+d rates; ω_b = 0.02192 ± 0.00022.
  - DESI DR2 (literature): 68.51 ± 0.58, with a broader BBN ω_b prior (≈0.02218 ± 0.00055) that
    marginalises over rate choices.
  - Check: the response dlnH0/dlnω_b = 0.24 (calibration/cross_class_corr.py; analytically
    0.13/0.54 from the r_d scaling) turns the ω_b difference (−1.2%) into ΔH0 ≈ −0.2 km/s/Mpc.
    That explains the offset. This is a useful end-to-end check of the bundle.

### 2.2 A structural problem: hash-based overlap misclassifies same-data pairs

rules.md §2 computes overlap from the sha256 sets of `data`/`likelihood` inputs. Two analyses of
the same Planck PR3 maps through different likelihood packages (plik vs CamSpec, plik vs
plik_lite, plik through clik vs through clipy with a repackaged file) have **different input
hashes**. They are therefore classed `disjoint` and judged at 2·sqrt(σ_A² + σ_B²) ≈ 2.8σ. A
real 1σ disagreement between two Planck likelihoods would pass unnoticed. The same applies to
cobaya's `bao_data` copy of DESI DR2 vs the DESI-hosted file, and to the DES-Dovekie HD file in
cobaya's `sn_data`, which is reformatted and has a different hash (datasets.yaml).

Recommendation (added to `contracts/CHANGES-PROPOSED.md`): compute overlap on `dataset_id`
first and on hashes second.
- Two inputs with the same `dataset_id`, or with dataset_ids declared as views of the same maps
  (e.g. planck-pr3-plik, planck-pr3-plik-lite, planck-pr3-lowl → `planck-pr3-maps`), count as the
  same data.
- Hashes then decide `identical` vs `same-data`.

This needs a contracts change and WS1 code.

### 2.3 Draft tolerance recommendations for `rules_v1.yaml`

| Overlap | Contract default | Recommendation now | Confirm with |
|---|---|---|---|
| identical | 0.1σ + MC | keep | C2 (decision rule in plan.md) |
| same-data | 0.5σ | keep for BAO and BBN. For Planck high-ℓ likelihood swaps, plan for 0.7σ, pending C3. | C3 |
| nested | 2·sqrt(\|σ_A² − σ_B²\|) | keep | — |
| disjoint | 2·sqrt(σ_A² + σ_B²) | keep, but only after the dataset_id-level overlap fix (§2.2) | — |
| spot check | \|Δχ²\| ≤ 0.1; \|ΔH0\| ≤ 0.1σ | keep | C1 (done for BAO+BBN, BBN) |

## 3. Anchors: things a reviewer should know

- **bbn-dpg-rate.** The pass test compares the refit's *central* rate with the reference's quoted
  error. With LUNA data alone, the refit's own uncertainty is similar to the reference's quoted
  error, so an honest refit fails some fraction of the time from noise alone. The synthetic test
  shows how strongly the extrapolation to E → 0 depends on the point-to-point scatter. Options,
  for a human decision:
  - (a) keep the test and expect some honest failures;
  - (b) change it to |Δ| < sqrt(σ_ref² + σ_fit²), which needs a contracts change;
  - (c) require Turkat 2021 (EXFOR O2556) alongside LUNA, which lowers σ_fit.

  WS7 suggests (b).
- **PRyMordial's two d(p,γ) tables are nearly the same.** `key_nacreii_rates/dpHe3g.txt` (cites
  LUNA 2020) and `key_primat_rates/dpHe3g.txt` (PRIMAT 2018 compilation) agree to better than
  0.2% over T9 = 0.1–1. Swapping one for the other does not test the LUNA-vs-theory question that
  `bbn.rates.dpg` exists for. A genuine `Marcucci-theory` claim needs the theory S-factor
  transcribed (`starter_tasks/bbn-omegab-dpg/dpg_theory.csv`). No machine-readable version was
  found.
- **desi-dr1-lrg-xi.** The anchor fits the agent's ξ(s) and the published ξ(s) with the same
  fitter, so template differences cancel. The published fits used a different template
  (desilike), so the α values will not match the DESI papers exactly. That is not what the anchor
  tests.
- **planck-bandpowers.** The spectra script has not been run at full resolution. The first run
  should also time it (plan C4).

## 4. Cross-class correlation for `headline-v1.yaml`. **DRAFT**

Produced by `calibration/cross_class_corr.py` (200,000 mock draws, seed 7). Classes in
alphabetical order, including `cmb-lensing` (added in contracts v1.2):

|  | bao-early-rd | cmb-lensing | ground-cmb | planck | rd-free |
|---|---|---|---|---|---|
| **bao-early-rd** | 1 | 0.35 | 0 | 0 | 0.08 |
| **cmb-lensing** | 0.35 | 1 | 0 | 0.15 | 0.05 |
| **ground-cmb** | 0 | 0 | 1 | 0.29 | 0 |
| **planck** | 0 | 0.15 | 0.29 | 1 | 0 |
| **rd-free** | 0.08 | 0.05 | 0 | 0 | 1 |

**cmb-lensing rows are assumed, not modelled.** The class combines lensing reconstructed from the
Planck maps with BBN ω_b and an Ω_m taken from the shapes of uncalibrated BAO/SN. It therefore
shares the BBN prior and the BAO Ω_m information with bao-early-rd (0.35, range 0.2–0.5), and the
maps with planck (0.15, range 0.05–0.3). Plan step C5.3 should replace these with a mock
propagation once the cmb-lensing chain exists.

**planck–ground-cmb = 0.29.** Components:
- shared-sky cosmic variance: 0.38 for ACT DR6 alone, 0.12 for SPT-3G D1 alone;
- assumed class mix 60% ACT / 40% SPT, giving 0.27;
- a shared Planck low-ℓ τ term of 0.015.

Assumptions:
- per-multipole Fisher model with a single TT-like channel;
- f_sky: Planck 0.60, ACT 0.45, SPT 0.036;
- ACT–Planck overlap 0.40;
- noise and beams as listed in the script.

Sensitivity:
- ACT only: 0.40; SPT only: 0.13;
- ACT overlap 0.25 → 0.21; ACT overlap 0.45 → 0.32.

**bao-early-rd–rd-free = 0.08.** Components:
- a shared BBN ω_b prior. The H0 response is 0.24 in the BAO route; 0.10 in the r_d-free route
  is *assumed*, with 80% of r_d-free claims assumed to use the prior;
- shared DESI galaxy noise: 50% catalogue overlap × an *assumed* 0.15 same-data correlation
  between BAO-feature and shape estimators.

Sensitivity: 0.00 if the shape and BAO estimators are uncorrelated on the same data; 0.21 if
that correlation is 0.4. The r_d-free ω_b response has little effect (0.07–0.10).

**All other pairs = 0.** They share no data; shared priors such as n_s and τ give at most a few
hundredths. Shared *modelling* assumptions are not statistical correlations; the χ²/PTE report
across classes is the place where they show up.

Before sign-off, the reviewer should:
1. Agree that a correlation between class *representatives* (medians over claims) can be
   approximated by the correlation between typical claims in each class.
2. Replace the ground-cmb mix with the realised mix of replicated claims at freeze.
3. Decide whether to run plan step C5.2 (Abacus mocks) before freeze. It is the largest
   uncertainty, but it only moves the headline by a few hundredths of σ, because ρ is small and
   the rd-free σ is large.
4. Replace `status: DRAFT` with `status: SIGNED` and fill `signoff` in `recipes/headline-v1.yaml`.

`recipes/gls_reference.py` is a dependency-free reference implementation of the combination for
WS1's golden tests. Example with illustrative inputs (planck 67.27 ± 0.60, bao-early-rd
68.32 ± 0.44, ground-cmb 68.2 ± 0.5): 68.08 ± 0.31, χ² = 2.56 for 2 dof, PTE 0.28.
