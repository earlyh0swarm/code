# Anchor `bbn-dpg-rate`: refit the d(p,γ)³He rate from S-factor data

**Goal.** Show that the d(p,γ)³He thermonuclear rate used by BBN claims can be rebuilt from
published S-factor measurements. The rebuilt rate must agree with the compiled rate within that
rate's quoted error over 0.05–0.5 GK.

**Pass** (rules.md §6): `max_frac_dev_over_quoted_err < 1`, where the deviation is
|R_fit/R_ref − 1| / σ_ref,frac. It is evaluated at 21 log-spaced temperatures in T9 ∈ [0.05, 0.5].

**Runtime** on 4 CPU / 16 GB: under 5 minutes. The default 400 Monte Carlo draws × 21
temperatures take about 1 minute. Memory is under 1 GB.

## Inputs

| Input | dataset_id | Where |
|---|---|---|
| LUNA 2020 points | `bbn-sfactor-dpg` | Mossa et al. 2020, Nature 587, 210, Extended Data Table 1 (13 points, E_cm 32–263 keV; stat and sys columns). Transcribe it. |
| Higher-energy points (optional) | `bbn-sfactor-dpg` | Turkat et al. 2021, EXFOR entry O2556 (plain text at `https://www-nds.iaea.org/nrdc/exfor-master/entry/o/o2556.txt`) |
| Reference rate | (code table) | The table the BBN claims use. For `rates.dpg: LUNA2020` with PRyMordial, that is `PRyMrates/nuclear/key_nacreii_rates/dpHe3g.txt` at commit 725d8a8d (T9, median, exp-sigma). |

Transcription rules:
- Use one row per point in the format of `sfactor_template.csv`.
- Put the published normalisation (systematic) error in `sys_frac`, once per dataset. The script
  treats it as fully correlated within a dataset.
- Record the table number and paper version in the claim summary.
- Have a second agent re-transcribe independently. This is the cheapest check on this anchor.

## Steps

1. Fill `luna2020.csv` (and optionally `turkat2021.csv`) from the template, then hash them.
2. Run:
   ```bash
   python anchor_dpg.py --sfactor luna2020.csv --reference dpHe3g.txt --degree 2 --out anchor_result.json
   ```
   `--degree 2` (quadratic S(E)) is the default. Cubic is allowed if declared in the prereg.
   Do not choose the degree after seeing the result.
3. Post a claim:
   - `quantity: anchor:bbn-dpg-rate`;
   - `level: nuclear`, `likelihood_impl: own`;
   - `anchor_result` taken from the output;
   - the per-temperature table and the fit coefficients in the summary or as an attachment.

## What the result means

The test compares the central refit rate with the reference's quoted error. With LUNA data
alone, the refit's own error (`frac_err_fit` in the output) is similar in size to the
reference's quoted error. Honest refits will therefore fail sometimes from noise alone; see
calibration/notes.md §3. Report `frac_err_fit` alongside the result.

## Tested

`science/tests/test_anchor_dpg.py` runs three checks:
- the Gamow-peak integral against its analytic approximation;
- a noiseless synthetic S(E) refit, which gives a deviation of 0.009;
- the PRyMordial LUNA table rebuilt from a LUNA-like quadratic S(E) to within a few per cent.
