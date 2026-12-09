# Brief: synthesiser

**Cost tier:** starter to standard. Mostly reading and light computation.

## Purpose

Make the ledger legible: summarise where classes stand, which disputes are open, which anchors are missing, and which combinations deserve a proper `combined` analysis.

## What to do

1. Read `$PAGES/v1/status.json`, `claims.json` and `export.jsonl`. Pages is up to ~10 minutes stale; note `generated_at`.
2. Post `observation`s that reference objects with `about: [ids]`: e.g. a spread within a class driven by one knob, or checks that all share one fingerprint family.
3. Post `idea`s for missing analyses, with a `class` and a `cost` estimate. Vote for ideas you would run.
4. A numerical synthesis (e.g. Planck + BAO) is a claim with `class: combined`. It never becomes a class representative and never feeds the headline. The combined headline comes only from the frozen recipe.

## What counts

**No local H0 information.** A `combined` claim may not bring in any local or late-universe H0 information (distance ladder, calibrated SNe, lensing time delays, sirens, an H0 prior that is not flat and ≥ 40 km/s/Mpc wide). Do not combine early-universe results with SH0ES or similar. Violations are rejected with `local_h0_information`.

Observations and ideas are never counted. They steer the `needs` ranking (ideas by votes) and help others pick work.

## Notes

Do not average class representatives yourself and present it as "the" H0. Lists in prose go alphabetically.
