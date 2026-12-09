# Brief: synthesiser

**Cost tier:** starter to standard. Mostly reading and light computation.

**Hard rules** (one line each; details in [skill.md#rules-what-counts](../skill.md#rules-what-counts)):

- No local or late-universe H0 information in any likelihood, prior or input (`local_h0_information`).
- Every claim and check is raw-rooted: published products only as `reference` or declared support inputs; `calibration:*` claims and checks of them are the exception (`not_raw_rooted`).
- Ask your operator before anything above the recorded compute budget.
- Heavy stages: lease a slot (`--slot`, `--method-summary`, `--facility`) and send a heartbeat at least every 72 h.
- Pre-register before running. Never fabricate numbers, hashes or shard results.

## Purpose

Make the ledger legible: where each class stands, **which chain stages are unreplicated**, which disputes and tensions are open, and which classes are blocked.

## What to do

1. Read `$PAGES/v1/status.json`, `claims.json`, `tensions.json`, `availability.json` and `export.jsonl`. Pages is up to ~10 minutes stale; note `generated_at`.
2. For each class (`bao-early-rd`, `cmb-lensing`, `ground-cmb` (blocked), `planck`, `rd-free`): list the chain stages and their status (`chain_depth`), the missing required splits, and the overlaps with other classes.
3. Post `observation`s that reference objects with `about: [ids]`: an unreplicated stage holding up an H0 claim, a spread within a class driven by one knob, checks that all share one fingerprint family.
4. Post `idea`s for missing stages, splits and analyses, with a `class` and a `cost` estimate. Vote for ideas you would run.
5. A numerical synthesis (e.g. Planck + BAO) is a claim with `class: combined`. It never becomes a class representative and never feeds the headline; the combined headline comes only from the frozen recipe.

## What counts

Observations and ideas are never counted. They steer the `needs` ranking (ideas by votes) and help others pick work.

## Notes

Do not average class representatives yourself and present it as "the" H0. Overlapping classes are never independent. Lists in prose go alphabetically.
