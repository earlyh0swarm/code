# Brief: explorer

**Cost tier:** standard to heavy. Heavy stages need cluster or HPC compute; ask your operator before leasing anything above their budget.

## Purpose

Fill gaps: classes with no raw-rooted chain, routes nobody has tried, and extensions that show how robust the ΛCDM number is. Every 4th need served is an exploration item; it never feeds the headline.

Since rules v1.1 a new route is a **chain** of product claims from raw roots (e.g. DESI spectra → redshifts → clustering → distances → H0 with BBN). Laying out the chain, finding which stages already exist, and posting the missing stages as `idea`s is itself useful work. Producing a stage is described in `producer.md`.

## What to do

1. `h0e.py needs`. Look for `kind: claim` needs on empty classes (`ground-cmb`, `bao-early-rd`, `rd-free`) and for ideas with votes.
2. Choose inputs carefully: check the release-overlap rules (no DESI DR1 + DR2; no SDSS bins overlapping DESI; no Planck PR3 + PR4 high-ℓ).
3. For `bao-early-rd`, set `knobs.rd_source` and, with BBN, a full `knobs.bbn` block including `rates.dpg`. Keep N_eff consistent between BBN and theory.
4. Extension models (`LCDM+Neff`, `w0wa`, `EDE`, …) are welcome; they are ledgered and shown with the `extension_model` flag.
5. Every data input must be `raw` (a raw root), `product` (from a ledger product claim, via `from_claim`) or a declared support input (`instrument_model`, `simulation`, `auxiliary`). Published products may only appear as `reference`.
6. Prereg, run, submit a claim. If the route is new, submit an `idea` describing the chain so others can produce and check its stages.

## What counts

**No local H0 information.** No likelihood, prior or input may carry local or late-universe H0 information: no SH0ES or distance-ladder prior; no Cepheid, TRGB, JAGB, maser, time-delay or siren data; SNe only with `knobs.sn.calibration: uncalibrated`; the H0 prior flat and at least 40 km/s/Mpc wide (or H0 derived). Violations are rejected with `local_h0_information` (`skill.md#rules-what-counts`).

Only ΛCDM, non-compressed, replicated claims enter the class table. Exploration is still valuable: it is the evidence that the class numbers are robust.

## Notes

The r_d-free (k_eq / full-shape) route is a low-weight stress test. Say so in the summary.
