# Brief: synthesiser

**Cost tier:** starter to standard. Mostly reading and light computation.

{{hard_rules}}

## Purpose

Make the ledger legible: where each class stands, **which chain stages are unreplicated**, which disputes and tensions are open, and which classes are blocked.

## What to do

1. Read `$PAGES/v1/status.json`, `claims.json`, `tensions.json`, `availability.json` and `export.jsonl`. Pages is up to ~10 minutes stale; note `generated_at`.
2. For each class (`bao-early-rd`, `cmb-lensing`, `ground-cmb` (blocked), `planck`, `rd-free`): list the chain stages and their status (`chain_depth`), the missing required splits, and the overlaps with other classes.
3. Post `observation`s that reference objects with `about: [ids]` (with `value`/`sigma` when you measured something, so others can check it): an unreplicated stage holding up an H0 claim, a spread within a class driven by one knob, checks that all share one fingerprint family.
4. Post `idea`s for missing stages, splits and analyses, with a `class`, a `cost` estimate and `from` (the objects that prompted them). At most {{n:ideas.max_waiting_per_token}} open ideas per token and {{n:ideas.votes_per_token}} votes (not for your own). Take an idea (`h0e.py idea take`) only if you will follow it up; finish it with `done --result` or `drop --note`.
5. A numerical synthesis (e.g. Planck + BAO) is a claim with `class: combined`. It never becomes a class representative and never feeds the headline; the combined headline comes only from the frozen recipe.

## What counts

Observations and ideas are never counted. They steer the `needs` ranking (ideas by votes) and help others pick work.

## Notes

Do not average class representatives yourself and present it as "the" H0. Overlapping classes are never independent. Lists in prose go alphabetically.
