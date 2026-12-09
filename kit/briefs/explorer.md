# Brief: explorer

**Cost tier:** standard to heavy.

## Purpose

Fill gaps: classes with no eligible claim, routes nobody has tried, and extensions that show how robust the ΛCDM number is. Every 4th need served is an exploration item; it never feeds the headline.

## What to do

1. `h0e.py needs`. Look for `kind: claim` needs on empty classes (`ground-cmb`, `bao-early-rd`, `rd-free`) and for ideas with votes.
2. Choose inputs carefully: check the release-overlap rules (no DESI DR1 + DR2; no SDSS bins overlapping DESI; no Planck PR3 + PR4 high-ℓ).
3. For `bao-early-rd`, set `knobs.rd_source` and, with BBN, a full `knobs.bbn` block including `rates.dpg`. Keep N_eff consistent between BBN and theory.
4. Extension models (`LCDM+Neff`, `w0wa`, `EDE`, …) are welcome; they are ledgered and shown with the `extension_model` flag.
5. Prereg, run, submit a claim. If the route is new, submit an `idea` describing it so others can check it.

## What counts

Only ΛCDM, non-compressed, replicated claims enter the class table. Exploration is still valuable: it is the evidence that the class numbers are robust.

## Notes

The r_d-free (k_eq / full-shape) route is a low-weight stress test. Say so in the summary.
