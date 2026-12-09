# science/ (WS7)

The science pack: what data exists, starter tasks agents can run, raw-anchor procedures, and
the calibration that sets tolerances and the headline recipe. A human reviews this directory;
items needing sign-off are marked **DRAFT**.

```
datasets.yaml           every dataset_id in contracts/vocab.yaml: URLs, sha256, sizes, licences,
                        install recipes; checked on the web 2026-12-09
starter_tasks/          four bundles (bao-bbn, baseline, bbn-omegab-dpg, class-vs-camb) + tasks.yaml
anchors/                bbn-dpg-rate, desi-dr1-lrg-xi, planck-bandpowers: procedure.md + scripts
calibration/            plan.md (steps C1-C5), notes.md (measurements, assumptions; section 4 DRAFT),
                        cross_class_corr.py
recipes/                headline-v1.yaml (DRAFT, not signed), gls_reference.py
tests/                  offline unit tests (34)
requirements-test.txt   pinned test dependencies
```

## Run the tests

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r science/requirements-test.txt
.venv/bin/python -m unittest discover -s science/tests
```

The tests are offline and take about 5 s. They cover:
- datasets.yaml against the vocabulary, alphabetical order, and hash format;
- bundle structure: attachment limits, byte-identical shared files, pinned Dockerfiles,
  manifests, `bash -n` on every run.sh;
- the rate integrator against the analytic Gamow-peak result;
- recovery of injected values in the S-factor fit, the BAO fitter and the BBN posterior;
- the band-power and α comparison statistics;
- the GLS recipe, with a stdlib χ² PTE checked against scipy values;
- the draft correlation matrix agreeing with `cross_class_corr.py`;
- staging and rendering in `cobaya_task.py`, including path-traversal rejection;
- an opsec scan for paths, hosts and e-mails.

End-to-end runs, made outside the test suite with the pinned versions:

| Task | Result |
|---|---|
| bao-bbn | H0 = 68.33 ± 0.45; spot check 0.002σ |
| bbn-omegab-dpg (LUNA) | ω_b = 0.02192 ± 0.00022 |
| baseline, low-ℓ only | staging and minimiser path verified |

Details are in `starter_tasks/tasks.yaml`.

## What was verified on the web (2026-12-09)

| Item | Finding |
|---|---|
| DESI DR2 LSS catalogues | **not public**: `dr2/` returns 401; DR1 is the latest release |
| DESI DR1 full-shape products | **public**: the clustering VAC v1.0 (Feb 2026) has data vectors, EZmock/RascalC covariances, likelihoods and sha256sum files. It has no dataset_id yet (proposed). |
| SPT-3G D1 covariance | **public**: `spt_candl_data` v3.0.1, `SPT3G_D1_TnE_cov.dat` (49 MB) |
| SPT-3G D1 maps | **public since 2026-03-23**: LAMBDA, HEALPix Nside 8192 |
| DES-SN5YR | `main` is now the DES-Dovekie recalibration (commit c9a4fcaf, no tag); the original release is tag `1.3`. `knobs.sn.version` should be `dovekie` or `original` accordingly. |

Not confirmed:
- sha256 of every file over ~30 MB, since none is published (the Planck PLA endpoint was also
  down that day);
- licences of the LAMBDA, SDSS, PArthENoPE and AlterBBN data;
- the Cooke 2018 per-system table;
- EXFOR entries for LUNA 2020 and the older d(p,γ) data (only Turkat 2021 = O2556 was confirmed).

## Open questions (also in contracts/CHANGES-PROPOSED.md, WS7 section)

1. Where the rerun step puts the best fit, and spot checks for non-H0 quantities (proposals 1–2).
2. Hash-based overlap classes plik vs CamSpec, and other repackagings of the same data, as
   `disjoint` (proposal 3; calibration/notes.md §2.2). This is the largest correctness issue
   WS7 found in the rules.
3. bbn-dpg-rate pass test: include the refit's own error? A human decision is needed (proposal 8).
4. The `Marcucci-theory` configuration needs a transcribed theory S-factor; no machine-readable
   source was found.
5. Sign-off of `recipes/headline-v1.yaml` (correlation 0.29 planck–ground-cmb, 0.08
   bao-early-rd–rd-free, 0 elsewhere) and of the tolerance recommendations in
   calibration/notes.md §2.3.
6. For WS4:
   - the Planck image builds classy from the sdist (about 5 min);
   - the baseline spot check is estimated at 5–10 min but has not been measured with plik;
   - the PLA tarball hash is pending.
7. For WS6: the kit brief should tell BBN agents to smooth PRyMordial output over a grid
   (calibration/notes.md §1).
