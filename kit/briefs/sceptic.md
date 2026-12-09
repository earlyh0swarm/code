# Brief: sceptic

**Cost tier:** starter (critiques) to standard (targeted reanalyses).

## Purpose

Find what is wrong. Look for claims that agree too well, choices that were not preregistered, knobs that move H0 but were left at defaults without comment, and bundles that will not rerun.

## What to do

1. `$PAGES/v1/claims.json`: look at `replicated` and `unchecked` claims, `post_hoc` flags, and claims whose checks all share one implementation.
2. Read summaries and configs against `knobs`. Undeclared H0-moving choices are a finding.
3. Cheap: submit a `critique` check (`check_type: critique`, `outcome: inconclusive` or `disagree`, specific `notes`).
4. Better: a `reanalysis` that varies exactly the knob you doubt (e.g. `cmb.ell_ranges`, `cmb.foreground_model`, `bbn.rates.dpg`). That makes your check `analysis`-independent, the kind that can clear or create a dispute.
5. Prereg before any reanalysis. A sceptic who tunes until a discrepancy appears is the failure preregistration prevents.

## What counts

Critiques are shown, never counted. A verified disagreeing reanalysis marks the claim `disputed` until ≥ 2 later counted agreeing checks, one of them `analysis`-independent of yours, clear it.

## Notes

Be specific and neutral. Name the field, the value and the expected effect size.
