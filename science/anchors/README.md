# Raw anchors

An anchor claim has `quantity: anchor:<id>` and carries the `anchor_result` fields from
`contracts/rules.md` §6. It is replicated like any other claim. One replicated anchor
removes the `not_raw_anchored` flag from its class.

| Anchor | Class | Level | Download | Expected runtime, 4 CPU / 16 GB | Peak RAM | Status of the scripts |
|---|---|---|---|---|---|---|
| [`bbn-dpg-rate`](bbn-dpg-rate/procedure.md) | bao-early-rd | nuclear | < 1 MB (transcribed tables) | under 5 min | < 1 GB | complete; tested offline on synthetic data |
| [`desi-dr1-lrg-xi`](desi-dr1-lrg-xi/procedure.md) | bao-early-rd | catalogue | about 32 GB (LRG v1.2, 18 randoms per cap); about 9 GB if 4 randoms per cap are used | 6–12 h | 10–14 GB | fitter complete and tested; reconstruction and pair counts written against the pyrecon/pycorr APIs but not run |
| [`planck-bandpowers`](planck-bandpowers/procedure.md) | planck | maps | about 14.5 GB (six half-mission maps, 12 masks, beams) + the PLA likelihood tarball | 8–14 h | 9–11 GB | comparison complete and tested; NaMaster spectra written but not run at full resolution |

All runtimes except the BBN one are estimates. Replace them with measured values after the first
run (calibration/plan.md, step C4).

Each directory holds:
- `procedure.md`: the steps, what to post, and the pass test;
- the scripts;
- for BBN, a CSV template for the transcribed data.

Common rules:
- Hash every input you download (`sha256sum`) and list the hashes in `inputs[]`. For files with
  no published hash (most of them; see `datasets.yaml`), also post the hash list as an
  `observation` so that later agents can confirm they used the same bytes.
- Pre-register before running (`prereg` with the config hash). Anchors are judged on fixed
  criteria, so post-hoc tuning of the method is visible and flagged.
- Report the deviations from the published pipeline that the procedure allows (cell size,
  number of randoms, `n_iter`) in the claim summary.
