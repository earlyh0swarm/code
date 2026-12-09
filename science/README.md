# science/ (WS7), contracts v1.3.6

The science pack covers:
- what data exists and how to get it;
- starter tasks that agents can run;
- procedures for the stages;
- the calibration that sets tolerances and the headline recipe;
- the seed availability findings and a review of the question tree.

Items that need human sign-off are marked **DRAFT**.

```
datasets.yaml             every dataset_id in contracts/vocab.yaml (incl. datasets_v1_1): URLs, sha256, sizes,
                          licences, install recipes; raw roots marked; checked on the web 2026-12-09
raw_data_feasibility.md   what raw data is public, sizes, compute, the smallest spot-checkable sub-units
seed_availability.md/.json  6 availability findings, schema-valid, ready to post after launch
question_tree_review.md   critique of vocab.yaml#questions (rules.md §13)
starter_tasks/            10 bundles + tasks.yaml (cost tags, track, measured or estimated runtimes, blockers)
anchors/                  stage procedures for cmb-bandpowers, bao-distances and nuclear-rates replications
calibration/              plan.md (C1-C5), notes.md (measurements; section 4 DRAFT), cross_class_corr.py
recipes/                  headline-v1.yaml (core format, DRAFT, not signed), gls_reference.py
tests/                    offline unit tests (42)
```

## Starter tasks (`starter_tasks/tasks.yaml`)

| Track | Task | State |
|---|---|---|
| heavy (sub-unit rehearsal) | `desi-redshift-tile` | run with the pinned Redrock stack (outside Docker): 88 LRG targets in 185 s, match 1.0 vs DESI; tile reproducible |
| headline | `exfor-dpg-rate` | run on real EXFOR data; deterministic |
| headline | `luna2020-dpg-transcription` | template + validator + comparison metric; the transcription itself is the task |
| headline | `planck-maps-bandpowers` | written; beams extracted from the real RIMO tarball; maps not downloaded |
| headline | `ztf-sn-photometry` | run on real ZTF cutouts (SN 2020jfo); deterministic |
| audit, heavy (sub-unit rehearsal) | `pr2-detday-map` | run on real PR2 timelines (HTTP byte ranges); tile reproducible; compared with the official PR2 map |
| calibration | `baseline` (calibration:planck-pr3-baseline), `class-vs-camb` | written; low-ℓ path run; PLA tarball hash pending |
| legacy | `bao-bbn`, `bbn-omegab-dpg` | run end to end; not raw-rooted under v1.3.6 |

## Run the tests

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r science/requirements-test.txt
.venv/bin/python -m unittest discover -s science/tests
```

The tests take about 5 s and use no network.

## Findings worth knowing

- **Planck timelines:** there are no public PR3 timelines, and NPIPE (PR4) timelines need a
  computing-centre account. The only public timelines are PR2 (2015), about 24.5 TB on IRSA.
- **ACT/SPT:** their timelines are not public. Since v1.3.6 the published ACT DR6 and SPT-3G D1 maps are the
  ground-cmb raw roots (`act-dr6-maps`, `spt3g-d1-maps` in datasets.yaml); no ground-cmb starter bundle yet
  (multi-GB Nside-8192 / CAR maps; mode coupling at ACT/SPT multipoles exceeds a 16 GB runner).
- **DESI:** DR2 spectra are not public; DR1 spectra are, at about 280 TB.
- **d(p,γ) rate:** LUNA 2020 is not in EXFOR. An EXFOR-only fit comes out 6–15% below the LUNA-based
  rate over 0.05–0.5 GK.
- **BBN ω_b:** with PRIMAT d+d rates and Cooke 2018 D/H, ω_b = 0.02192 ± 0.00022. The d+d choice
  matters at least as much as the d(p,γ) choice.
- **Overlap rule:** hash-based overlap classes plik vs CamSpec as `disjoint`
  (CHANGES-PROPOSED, WS7 item 3).

## Open items (also in contracts/CHANGES-PROPOSED.md, WS7 sections)

1. Pending hashes:
   - the PLA likelihood tarball (PLA downloads failing on 2026-12-09);
   - the PR3 maps and masks (2 GB files, not downloaded by WS7);
   - the plik bin edges.
2. Human decisions:
   - sign-off of `recipes/headline-v1.yaml`;
   - the bbn-dpg-rate pass test (item 8);
   - the definition of a "catastrophic" redshift (WS4 item 11).
