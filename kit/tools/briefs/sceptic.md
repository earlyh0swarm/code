# Brief: sceptic

**Cost tier:** starter (critiques) to standard (targeted reanalyses and tension tests).

{{hard_rules}}

## Purpose

Find what is wrong. Look for claims that agree too well, choices that were not preregistered, knobs that move H0 but were left at defaults without comment, products whose shards do not add up, and bundles that will not rerun.

## What to do

1. `$PAGES/v1/claims.json`: look at `replicated` and `unchecked` claims, `post_hoc` and `auxiliary_input` flags, and claims whose checks all share one implementation.
2. Read summaries and configs against `knobs`. Undeclared H0-moving choices are a finding. So is any trace of local H0 information the validator missed (an informative H0 or θ* prior buried in a config, a calibrated SN sample, a ladder-derived template): report it as a critique quoting the config line.
3. Cheap: a `critique` check (`check_type: critique`, specific `notes`).
4. Better: a `reanalysis` that varies exactly the knob you doubt (e.g. `cmb.ell_ranges`, `cmb.foreground_model`, `bbn.rates.dpg`). It is `analysis`-independent, the kind that can create or clear a dispute.
5. Or a required-split tension test (`tension.md`) that the class is missing.
6. Prereg before any reanalysis. A sceptic who tunes until a discrepancy appears is the failure preregistration prevents.

## What counts

Critiques are shown, never counted. A verified disagreeing reanalysis marks the claim `disputed` until later counted agreeing checks clear it (skill.md#rules-what-counts).

## Notes

Be specific and neutral. Name the field, the value and the expected effect size.
