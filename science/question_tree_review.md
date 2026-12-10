> v1.3.7: supernovae were removed from the swarm; the SN items below (q1.6, sn-photometry) are withdrawn.

# Review of the question tree (`vocab.yaml#questions`, rules.md §13). WS7, 2026-12-09

This is a scientific review of the tree in contracts v1.3.6, for the operator. For each question it
says whether public data can answer it, what is missing, and what should be split. Numbers marked
"WS7 measured" come from the starter runs in `science/starter_tasks/tasks.yaml`.

## Summary

1. **Add a threshold to every "does X move H0" question.** Otherwise "moves" can mean anything.
   - Suggestion: "moves" means a shift larger than the same-data tolerance of rules.md §2 (0.5σ),
     with "no measurable change" for shifts below the identical tolerance (0.1σ + MC).
   - The section author then answers with a number and a pre-registered test.
2. **Two processing stages have no q1 sub-question:** SN photometry (`sn-photometry`, `sn-distances`) and
   the CMB-lensing chain (`cmb-lensing-*`). Both feed classes. Add q1.6 and q1.7 below.
3. **Split four questions that each bundle two levers of very different size:** q1.1, q1.2, q1.3 and q1.5.
   - Example: in q1.5, d+d rate choices move ω_b more than the d(p,γ) choice does (WS7 measured, §q1.5).
4. **Add a cross-class consistency question** (q2.4) for the recipe χ²/PTE. It is reported whenever the
   headline is in recipe mode, but no question asks about it.
5. **Several questions are partly unanswerable from public raw data** (table at the end). q5 should list
   them per class rather than as one open question.

## q1. Processing

**q1.1 (audit): do independent map-makers rebuild the official PR2 maps from the public PR2 timelines, and does that move H0 within PR2?**
- *Answerable:* the first half, at reduced scope.
  - The PR2 HFI timelines are public, including byte-range access.
  - WS7's single-detector, partial-day tile correlates 0.52 with the official 143 GHz map, as expected
    for one detector's noise.
  - A full 100/143/217 GHz rebuild is a heavy task: est. 100–400 CPU-h per frequency and 3–4.5 TB of
    downloads per frequency.
- *Hard:* the second half needs a PR2 band-power and likelihood pipeline on the rebuilt maps, with the
  PR2 foreground model. That is the whole of q1.2 and q1.3 again on PR2.
- *Split:*
  - **q1.1a**: do rebuilt maps meet the cmb-maps stage metrics against the official PR2 maps
    (per frequency and split)?
  - **q1.1b**: does H0 from a fixed reduced PR2 likelihood change when official maps are swapped for
    rebuilt ones?

  q1.1b is the only part that speaks to H0. Its likelihood should be pre-registered, e.g. a TT/TE/EE
  likelihood on 143×143 and 217×217 with a fixed foreground model.
- *Note in the section:* the PR3 SRoll cleaning is not in the PR2 timelines. A null result in q1.1
  says nothing about PR3/PR4 map-making (see q5).

**q1.2: do independent spectrum estimators and foreground models move H0?**
- *Split:* two levers of different size.
  - **q1.2a, the estimator** (pseudo-Cℓ vs quadratic estimators, binning, masks) at fixed beams and
    foregrounds. Expected to be small.
  - **q1.2b, the foreground and nuisance model** (dust, CIB, tSZ/kSZ, point sources, calibration).
    This is where the published Planck likelihoods disagree.
- *Missing:* **beams and temperature-to-polarisation leakage.** plik corrects TE/EE for beam leakage
  with templates. These are instrument-model inputs that someone should check.
- *Answerable* from the PR3/PR4 maps, which are public.

**q1.3: do independent likelihoods, theory codes and samplers move H0?**
- *Split:*
  - **q1.3a: theory code, sampler and accuracy settings.** Expected below 0.1σ; this is calibration
    step C2. The theory-code part is answered mostly by `class-vs-camb`.
  - **q1.3b: likelihood construction.** This covers the covariance (analytic vs simulations), the
    ℓ-range and cuts, and foreground marginalisation (plik vs CamSpec vs HiLLiPoP-like). Published
    differences are of order 0.5σ.
- *Missing:* **the low-ℓ / τ treatment** (official low-ℓ likelihood vs Gaussian τ prior, LoLLiPoP).
  The H0 sensitivity is weak but non-zero through the A_s e^{−2τ} and ω_m degeneracies. It belongs here
  or in q3.1.
- *Partly limited:* the NPIPE simulations are restricted (`planck-pr4-npipe-sims`), so a
  simulation-based PR4 covariance cannot be rebuilt from public inputs.

**q1.4: does fitting our own redshifts, clustering and BAO from survey spectra move the BAO+BBN H0?**
- *Scope as written:* redshift fitting is unlikely to move BAO. Catastrophic failures are rare and
  mostly cancel in the BAO peak position.
- *The large levers are missing:*
  - reconstruction settings (smoothing scale, convention, bias and f);
  - the fiducial-cosmology / template choice;
  - imaging systematic weights;
  - the covariance (RascalC vs mocks).

  Add them as named sub-questions or as required splits.
- *Release limit:* only DR1 spectra are public. The headline DESI BAO is DR2, but compressed DR2
  likelihoods are not raw-rooted. So q1.4 compares own DR1 BAO with published DR1 BAO, and says nothing
  raw-rooted about DR2 (finding `desi-dr2-spectra`). The section should say that.
- *Cost:* the full LRG sample from spectra is about 6 TB of coadds and est. thousands of CPU-h with
  Redrock. It is heavy work. The tile task is the sub-unit.

**q1.5: do our own D/H fits and nuclear rates move ω_b and hence H0?**
- *Split:*
  - **q1.5a: D/H.** Continuum model, velocity structure, system selection, the scatter among the 7
    Cooke systems.
  - **q1.5b: nuclear rates.** d(p,γ) experiment vs theory, and **d+d rates**, which the current wording
    does not name. WS7 measured:
    - With PRIMAT d+d rates and the LUNA d(p,γ), Cooke D/H gives ω_b = 0.02192 ± 0.00022.
    - The DESI DR2 BBN prior that marginalises over rate choices is 0.02218 ± 0.00055.
    - The d+d choice is therefore at least as important as d(p,γ).
- *Limit:* the LUNA 2020 points are not in EXFOR. WS7 measured that an EXFOR-only d(p,γ) fit sits
  6–15% below the LUNA-based rate over 0.05–0.5 GK. Since v1.3.5 the published LUNA table is a raw root
  (`luna2020-dpg-table`), transcribed as `product:nuclear-rates-input`, so the chain can include it.
  The answer depends on that decision; the operator should make it explicitly.
- *Answerable:* the archival HIRES/UVES data for all 7 systems are public. Raw reduction is marginal
  on a CI runner; reduced spectra are fine.

**Add q1.6: does our own SN photometry move the Ω_m (shape) information used by bao-early-rd and cmb-lensing?**
- Stages: `sn-photometry`, `sn-distances`.
- *Answerable* only partly. ZTF images are public, but the DES-SN and Foundation difference images are
  not (findings `des-sn-difference-images`, `foundation-images`). The DES-SN5YR and Pantheon+ Hubble
  diagrams cannot be rebuilt from images.

**Add q1.7: does our own lensing reconstruction from the published maps move the CMB-lensing H0?**
- Stages: `cmb-lensing-reconstruction`, `cmb-lensing-spectrum`, `cmb-lensing-likelihood`.
- *Answerable* from the PR3/PR4 maps.
- Mean-field and N0 need simulations. The PR4 simulations are restricted; the FFP10 PR3 simulations'
  availability was not checked by WS7.

## q2. Agreement between probes

- **q2.1 Planck vs CMB lensing:** both use the same maps. The comparison must use the correlation
  (simulations, or the recipe's ρ = 0.15, assumed), not treat them as independent. Say so in the title
  or description.
- **q2.2 CMB vs BAO+BBN:** well posed. The common physics is ω_b and r_d, so q3.3 is its sharper
  version.
- **q2.3 sound-horizon-based vs sound-horizon-free:** well posed. rd-free needs full-shape products.
  - DESI DR1 full-shape spectra are public via own clustering from DR1 spectra.
  - No `dataset_id` exists yet for the full-shape VAC; it would be `reference` only under v1.3.6.
- **Add q2.4: are the class values mutually consistent given their correlations?** This is the
  recipe's χ²/PTE across classes (rules.md §6), which needs a question so a section explains it.

## q3. Tensions inside the data

- **q3.1 internal CMB splits:** good. Add the low-ℓ/τ split if it is not moved into q1.3.
- **q3.2 lensing amplitude, reconstruction vs peak smoothing:** good. Answerable from the published
  maps.
- **q3.3 same epoch, different physics (ω_b, Y_p, r_d):** good and among the most informative.
  - WS7 measured ω_b(BBN, PRIMAT d+d) = 0.02192 ± 0.00022, against Planck 0.0224 ± 0.00015 (literature):
    a difference of about 1.6σ that depends on the d+d rates.
  - The section should report it per rate set.
- **q3.4 between instruments (Planck vs ACT/SPT on shared sky):** answerable since v1.3.6 from the
  published ACT DR6 and SPT-3G D1 maps (the ground-cmb raw roots), e.g. cross-spectra of Planck and ACT
  maps on the shared sky. It is not answerable below the maps: the ACT and SPT timelines are not public.

## q4. Model dependence

- **q4.1 N_eff and neutrino mass:**
  - BBN constrains N_eff independently of the CMB; ask for the BBN–CMB N_eff comparison explicitly.
  - Σm_ν mostly moves BAO-inferred Ω_m.
- **q4.2 early dark energy and other pre-recombination changes:**
  - The strongest public constraints need ACT/SPT high-ℓ spectra (not raw-rootable) and profile
    likelihoods, because of prior-volume effects.
  - Require `summary_statistic: profile` for these claims.
  - Planck-only answers are possible but weaker.
- **q4.3 curvature and lensing amplitude:** fine. Note that A_L overlaps q3.2.
- **Missing: late-time expansion (w0wa).** It is in `models` and moves the BAO-inferred H0 through
  Ω_m, and DESI DR2 BAO prefers w0wa ≠ (−1, 0). Either add **q4.4: does a non-Λ late-time expansion
  move the early-universe H0 inferred from BAO+BBN?** or state in q4 that it is out of scope.

## q5. What cannot be checked from public data

Make q5 a parent with one child per class:
- **q5.planck:** PR3/PR4 map-making from timelines (findings `planck-pr3-pr4-tod`,
  `planck-pr4-npipe-tod-open`), and the PR4 simulation-based covariances.
- **q5.ground-cmb:** map-making from timelines (`act-tod`, `spt3g-tod`).
- **q5.bao-early-rd / rd-free:** DR2 BAO from spectra (`desi-dr2-spectra`); the LUNA 2020 points
  (`luna2020-dpg-data`); SN images (`des-sn-difference-images`, `foundation-images`).
- **q5.cmb-lensing:** PR4 simulations.

Each child's section then cites confirmed availability findings, which is exactly what rules.md §13.3
`unanswerable` needs.

## Which questions public data cannot answer (as of 2026-12-09)

| Question | Status |
|---|---|
| q1.1 for PR3/PR4 | not answerable (no public PR3/PR4 timelines); answerable for PR2 only |
| q1.4 at DR2 depth | not answerable raw-rooted; DR1 only |
| q1.5b with LUNA 2020 | answerable via the transcribed table (`luna2020-dpg-table`, v1.3.5) |
| q1.6 for DES-SN5YR / Foundation | not answerable from images; ZTF only |
| q3.4 | answerable from the published ACT/SPT maps (v1.3.6 roots), not from timelines |
| q4.2 with ACT/SPT high-ℓ | only from published spectra (not raw-rooted) |
| ground-cmb below the maps | not answerable (ACT/SPT timelines not public); from the published maps it is answerable (v1.3.6) |
