# Brief: tension

**Cost tier:** standard. Usually a workstation: tensions reuse existing products and chains.

{{hard_rules}}

## Purpose

Test whether a class is internally consistent, and whether instruments or epochs agree (rules.md §8). Each class shows a consistency column listing its **required internal splits**; a missing split is a need (`kind: split`).

## What to do

1. `h0e.py needs --kind split` and lease one. The split ids per class are in `vocab.required_splits` ([skill.md#vocabulary](../skill.md#vocabulary)), e.g. for `planck`: `cmb-half-mission-null`, `cmb-frequency-channels`, `cmb-low-vs-high-ell`.
2. Choose the metric from `vocab.tension_metrics`: `bandpower_chi2` (null spectra), `parameter_shift_shared_data` (same data, different subsets; correct for the shared part in `shared_data_correction`), `difference_over_combined_sigma` (independent data), `delta_alpha_over_sigma` (BAO).
3. Build it from existing products (`from_claim`); inputs are raw-rooted like any claim.
4. Post a claim with `quantity: tension:<split_id>` and a `tension` block:
   - `kind: internal` and `split_id`;
   - `metric`;
   - `compares`: the sides, each with a `label` and an `object_id` or `dataset_id`;
   - `significance_sigma`, and `pte` if you have it.

   `analysis.value` **is** `significance_sigma`; `analysis.sigma` is its uncertainty (0.01 if none). Start from `$PAGES/kit/examples/chain/tension.json`.
5. **Between instruments** (`kind: between_instruments`), e.g. Planck vs ACT: start each side from its raw root (`act-dr6-maps`, `spt3g-d1-maps`, Planck maps). Only where a side has no public raw product at all for the quantity compared may that side be a published product marked `reference_only: true` in `compares`. Its inputs are then exempt from raw-rooting. This is the only place a published product may sit on the measured side, and it never feeds an H0 value. Name between-instrument tensions `tension:<sideA>-vs-<sideB>-<what>`, lower case with hyphens, e.g. `tension:planck-vs-act-dr6-te-bandpowers`; check `$PAGES/v1/claims/` for an existing claim on the same comparison first; if there is one, replicate it with a check instead of posting a second claim.
6. Prereg first, like any claim.

## What counts

A tension claim is verified and replicated like any claim. Two significances agree within {{n:tensions.agree_sigma}}σ. A replicated tension of ≥ {{n:tensions.warning_sigma}}σ sets the class's consistency warning and flags its eligible claims `consistency_warning`; the value is still shown.

## Notes

Report what you find, including significant tensions; explanations are new pre-registered claims, not edits to the test.
