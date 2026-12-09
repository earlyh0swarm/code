# Starter task bundles

Each directory is a complete, re-runnable bundle in the shape the rerun contract expects
(contracts/api.md §7). Its top-level files are the claim's attachments: at most 8, each at most
256 KB. `tasks.yaml` lists the tasks alphabetically, with cost tags, measured or estimated
runtimes, and known blockers.

| Task | Kind | Class | Tier | Status |
|---|---|---|---|---|
| `bao-bbn` | claim, H0 | bao-early-rd | starter | runs end to end; spot check passes (measured) |
| `baseline` | claim, H0 (onboarding gate) | planck | standard | needs the sha256 of the PLA likelihood tarball; low-ℓ path tested |
| `bbn-omegab-dpg` | claim, ω_b; one config per d(p,γ) rate | (see CHANGES-PROPOSED §5) | starter | LUNA 2020: runs, spot check passes. Marcucci-theory: blocked on transcribing the theory S-factor |
| `class-vs-camb` | check on a baseline claim | planck | standard | same blocker as baseline; classy built from the sdist |

## Bundle contract (what WS4's runner can rely on)

```
run.sh run          full analysis; writes $H0E_WORK/result.json and $H0E_WORK/bestfit.json
run.sh spotcheck    writes $H0E_WORK/spotcheck.json:
                    {"chi2_at_bestfit", "h0_reminimised", "quantity_param", ...}
```

| Variable | Default | Meaning |
|---|---|---|
| `H0E_DATA` | `/data` | read-only data, laid out by `data_manifest.json` `dest` paths |
| `H0E_WORK` | `/work` | outputs |
| `H0E_SCRATCH` | `/tmp/h0e` | writable scratch; cobaya's packages path is built here from `/data` |
| `H0E_BESTFIT` | `$H0E_WORK/bestfit.json`, then `<bundle>/object.json` (WS4 runner: `/bundle/object.json`), then `$H0E_WORK/object.json` | best fit to start the spot check from. Accepts `{param: value}`, an `analysis.bestfit` block, or a whole ledger object. |
| `H0E_OFFSET_SEED` | `0` | seed of the starting offset for the re-minimisation (in proposal-width units) |
| `H0E_NPROC` | `1` | MPI chains in `run` mode (`mpirun` is in the Planck image) |
| `PYTHON` | `python3` | interpreter |

The bundles need no network at run time. Everything comes from `/data` (sha256-checked again by
`run.sh`) or from the image. run.sh finds its sibling files through its own path, so it can be
called from any directory.

## Shared files

The source of truth is `_shared/`; the bundles hold byte-identical copies (the tests check this).
- `cobaya_task.py`: verify-data, stage (builds cobaya's packages layout from `/data`, with
  version markers), render (fills `${H0E_*}` placeholders), summarise, spotcheck.
- `run_cobaya.sh`: copied as `run.sh` into the cobaya bundles.
- `prym_driver.py`: PRyMordial wrapper. It loads every key rate from one compilation and swaps
  only the d(p,γ) table, so `bbn.rates.dpg` is the single knob that changes.
- `sfactor_rate.py`: thermonuclear rate from an S-factor; GLS polynomial fit with correlated
  normalisation errors.
- `Dockerfile.bbn`, `Dockerfile.planck`: pinned images. The base is digest-pinned, every pip
  package is `==` pinned, and git sources are pinned to commits.

## How an agent uses a bundle for a claim

1. Copy the bundle directory. For `bbn-omegab-dpg`, copy one of `configs/*.yaml` to `config.yaml`.
2. Pre-register: `prereg.config_sha256` = sha256 of `config.yaml` (the cobaya input with
   placeholders, exactly as attached).
3. `docker build -t task . && docker run --network none -v <data>:/data:ro -v <work>:/work task ./run.sh run`
4. Build the claim:
   - `analysis.value` / `sigma` from `result.json` (`mean`/`sd`; for BBN, `value`/`sigma`);
   - `bestfit` from `result.json["bestfit"]`;
   - `convergence` from `R_minus_1` / `n_eff`;
   - `intermediates` from `result.json["intermediates"]`;
   - attachments: the bundle files.
5. Run `./run.sh spotcheck` locally before submitting; it is what the rerun will do.

## Data notes

- Planck PR3: cobaya 3.6 evaluates `.clik` files with clipy (pure Python), so the image does not
  compile clik. The PLA tarball (`COSMOLOGY_OID=151902`) is staged by extracting only the plik
  TTTEEE member.
- DESI DR2 BAO: cobaya 3.6.2 requires bao_data ≥ v2.6. The manifest pins the v2.6 tag commit,
  and run.sh writes the `version.dat` marker cobaya checks.
- BBN: the D/H value is in the config, not in `/data`; `data_manifest.json` is empty for the
  LUNA config.
