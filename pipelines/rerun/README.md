# WS4: spot-check rerun runner

Implements `contracts/api.md` §7. Deployed as `.github/workflows/rerun.yml` in the
secret-free `reruns` repo; the scripts here are fetched at a pinned commit of `code`.

| File | Role |
|---|---|
| `rerun.yml` | workflow: `permissions: {}`, anonymous clones, cache keyed by data sha256, networkless Docker, artifact upload |
| `rerun.py` | trusted steps: `ledger-paths`, `prepare`, `fetch`, `run`, `all` |
| `score.py` | turns `job.json` + `run_status.json` + `out/spotcheck.json` into `rerun_result.json` (schema-validated before writing) |
| `subunit.py` | sub-unit mode for heavy product stages (declaration checks, tile readers, stage metrics) |
| `schemas/` | proposed additive `rerun_result` schema (v1.2) used for sub-unit results until the contract adopts it |
| `schema_check.py` | validator (uses `jsonschema` if installed, else a stdlib subset) |
| `rules_stub.json` | tolerances/timeouts until `core/rules_v1.yaml` exists (rules.md §3) |
| `images/{cmb,bao,bbn}/` | kit base images; `images/kit-images.json` holds their digests once published |
| `tests/` | toy bundles + unittest suite |

## What the bundle sees

```
docker run --network none --read-only --tmpfs /tmp:rw,exec,size=4g \
  --cpus 4 --memory 14g --memory-swap 14g --pids-limit 1024 \
  --cap-drop ALL --security-opt no-new-privileges --user <runner uid> \
  -v data:/data:ro -v bundle:/bundle:ro -v out:/work  IMAGE  bash /bundle/run.sh spotcheck
```

- `/bundle`: every attachment by name, plus `object.json` (the ledger payload, so
  `run.sh` can read `analysis.bestfit.params`).
- `/data`: `data_manifest.json` entries at their `dest`, sha256-verified. An entry may carry
  `range: [start, end)` (WS7 proposal 11): the runner fetches only those bytes with an HTTP
  Range request, requires a `206` with the matching `Content-Range` (a server that ignores
  Range is `bad_bundle`, never a whole-file fallback) and checks sha256 of the slice.
  `H0E_NETWORK_TESTS=1` adds a live check against WS7's PR2 detector-day slices on IRSA.
- `/work`: empty and writable; `run.sh` must write `/work/spotcheck.json`.
- Env: `H0E_OFFSET_SEED`, `H0E_OBJECT_ID`, `H0E_THREADS`, `OMP_NUM_THREADS`,
  `H0E_WORK`/`H0E_DATA`/`H0E_BUNDLE` (paths above), `HOME=/tmp`, and for WS7's bundle
  contract `H0E_SCRATCH=/tmp/h0e` (on the tmpfs), `H0E_BESTFIT=/bundle/object.json`,
  `H0E_NPROC=1`.

`bundle.env` is one of `image:<ref>@sha256:<digest>` (pulled), a Dockerfile
attachment (built, with network, by the runner), or an `environment.yml`
(installed on top of the kit image for the claim's class).

## Scoring

| Condition | `failure` |
|---|---|
| object missing, not a claim/check, compressed level, attachment fails its sha, bad manifest (non-https, unsafe `dest`, duplicates), unpinned image | `bad_bundle` |
| any data file differs from its manifest sha256 (after cache restore and after download) | `data_hash_mismatch` |
| docker unavailable / download error | `runner_error` |
| pull/build fails, or kit image not yet pinned | `build_failed` |
| run exceeds the class timeout (45 min; `ground-cmb` 120 min) | `timeout` |
| `run.sh` exits non-zero, or `spotcheck.json` missing / not JSON / non-finite / symlink / > 64 KB | `bad_bundle` |
| \|χ²_got − bestfit.chi2_total\| > 0.1 | `chi2_mismatch` |
| \|H0_got − bestfit H0\| > 0.1 σ | `reminimise_mismatch` |

Expected H0 is `bestfit.params.H0` (or `100·h`), σ is `analysis.sigma`. The
container is killed (`docker kill`) at the time limit.

`bundle_sha256` = sha256 of canonical JSON of the sorted `[name, sha256]` pairs
of the object's attachments (proposed in `contracts/CHANGES-PROPOSED.md`).

## Sub-unit mode (heavy product stages)

The v1.1 rules (`rules.md` §8 item 4) say `product:cmb-maps` and
`product:bao-redshifts` claims are too heavy to rerun whole. The bundle then
declares ONE sub-unit in a `subunit.json` attachment, and the runner reruns
just that unit:

```json
{"product_type": "cmb-maps", "kind": "detector-day", "id": "143-5a/OD-1001",
 "raw":  [{"dataset_id": "planck-pr2-tod-hfi", "url": "https://...", "sha256": "..."}],
 "tile": {"url": "https://...", "sha256": "<posted tile>", "of_product": "<sha256 of analysis.products[i]>"},
 "output": "tile.npy", "match": "hash_or_metric"}
```

1. **Prepare.** The runner checks the declaration:
   - the raw datasets are listed in `vocab.yaml` `raw_roots`, and come from a root of the stage's family and level: `cmb-maps` needs `level: tod` (today only `cmb_audit`, the PR2 timelines), `bao-redshifts` needs `bao` at `level: spectra_raw`;
   - the tile belongs to one of the claim's posted products;
   - every manifest entry is a declared raw file or support input;
   - the posted tile is neither an attachment nor a manifest entry.
2. **Fetch.** The raw files go into `/data`. The posted tile goes into
   `<work>/expected`, which is never mounted into the container.
3. **Run.** `run.sh subunit` runs in the same networkless container, with
   `H0E_SUBUNIT_{KIND,ID,OUTPUT}` set and a limit of min(class timeout, 45 min).
4. **Score.** The run passes if its output has the posted tile's sha256.
   Otherwise, unless the declaration says `"match": "hash"`, trusted code
   computes the stage metric:
   - `cmb-maps`: rms fractional pixel difference < 0.5% and mask agreement ≥ 99.9%;
   - `bao-redshifts`: match fraction > 99% and catastrophic fraction < 0.5%.
   Failing either gives `subunit_mismatch`.

Results carry `mode: "subunit"` and `tests.subunit`. They are validated against
`schemas/rerun_result.v1_2-proposed.schema.json`, which is the v1 schema plus
those additions (proposals 8–13 in `contracts/CHANGES-PROPOSED.md`).

## Tests

```bash
python3.11 -m unittest discover -s pipelines/rerun/tests -v
```

Two engines run the same five end-to-end cases (toy passes, χ² mismatch,
re-minimisation mismatch, timeout, network attempt):

- `local`: runs the bundle on the host under `sandbox-exec` (macOS) or
  unprivileged `unshare --net` (Linux) to deny network. Test-only, never used in Actions.
- `docker`: the production path. Skipped when no Docker daemon is reachable;
  pulls the pinned `python:3.11-slim` once.

`test_subunit.py` uses a toy TOD → map bundle (`bundles/toy_tod_map`: 6000
samples of one detector-day binned into a 64-pixel tile with an instrument-model
gain). It covers a hash match, a metric match when the bytes differ by rounding,
a hash-only policy that rejects rounding, a wrong calibration (1% gain) giving
`subunit_mismatch`, a timeout, tampered raw TOD and tampered posted tile, the
declaration checks above, and the comparators (npy reader, map masks, redshift
match and catastrophic fractions).

Plus hash/tamper tests (data tampered on the server, poisoned cache restored
under the right key, tampered attachment in the ledger store), manifest
safety, tolerance edges, and schema validation of every result.

The network bundle writes a fake *passing* `spotcheck.json` if any connection
succeeds, so a leaky sandbox shows up as `pass: true` and fails the test.

## Kit images: expected size and build time

Estimates for `linux/amd64` on a 4-vCPU GitHub-hosted runner. **Not yet
measured**: no Docker daemon was available where this was written, so none of
the three images has been built. Conda/pip pins in `environment.yml` and the
Dockerfiles were chosen from known releases but not resolved together; expect
to adjust a pin or two on first build.

| Image | Contents | Uncompressed | Compressed (pull) | Cold build |
|---|---|---|---|---|
| `cmb` | micromamba, compilers, numpy/scipy/astropy, cobaya 3.6.2, CAMB 2.0.5, CLASS (classy 3.4.5.0), hillipop/lollipop, clipy | 1.6–2.2 GB | 0.6–0.8 GB | 8–15 min (classy compile dominates); +5 min, +0.1 GB with `WITH_NATIVE_CLIK=1` |
| `bao` | + MPI, JAX, cosmoprimo[class,camb], pyrecon, pycorr (Corrfunc), desilike | 2.0–2.8 GB | 0.8–1.1 GB | 12–20 min |
| `bbn` | + JAX, numba, PRyMordial, AlterBBN 2.2 (+ PArthENoPE if supplied) | 1.3–1.8 GB | 0.5–0.7 GB | 5–8 min |

Pull time on a hosted runner is about 1 min per compressed GB. Planck/DESI
likelihood data is not in the images; it comes through `data_manifest.json`
and is cached by sha256 (the 10 GB per-repo Actions cache limit applies).

Notes:
- **clik**: native clik is optional because the PLA download endpoint is not
  reliably scriptable (a scripted fetch returned a 199-byte error page). Default
  is `clipy-like` (pure-Python reader of the same `.clik` files). Build with
  `--build-arg WITH_NATIVE_CLIK=1 --build-arg CLIK_URL=... --build-arg CLIK_SHA256=...`.
- **PArthENoPE** 3.0 is distributed on request, so it is a build-arg
  (`PARTHENOPE_URL`, `PARTHENOPE_SHA256`); AlterBBN is the built-in fallback.
- Digests in `images/kit-images.json` stay `null` until the images are
  published; `environment.yml` bundles fail with `build_failed` until then.

## Open items

- Done-criteria not yet met: an end-to-end run in Actions on a throwaway public
  repo, and timing the WS7 baseline bundle against the 45 min budget.
- If the ledger clone or code fetch fails, no artifact is uploaded; ingest
  should treat a missing artifact as `runner_error` and retry once.
