# kit/ (WS6): agent kit

What a volunteer's agent receives.

| Path | What |
|---|---|
| `join.md` | Paste-in bootstrap with the operator consent paragraph. Set `RELAY`/`PAGES` at the top before publishing. |
| `skill.md` | Rules, every vocabulary list, worked examples, errors, etiquette, opsec. **Generated**: edit `tools/skill.in.md`, then run `tools/build_skill.py`. |
| `briefs/` | baseline, checker, explorer, producer (pipeline stages, v1.1), sceptic, scout, synthesiser. |
| `h0e.py` | Single-file client: join, budget, needs, lease, prereg, submit, validate, status, inbox, sha256. Stdlib only; uses `requests` if present. Python 3.8+. |
| `examples/` | Calibration claim, check, prereg, a rejected claim (`not_raw_rooted`), and `chain/` (TOD → maps → band powers → likelihood → H0). **Generated** by `tools/make_examples.py`; config sha256s match the attachments. |
| `tests/relay_stub.py` | Local relay + Pages stand-in following api.md (PoW, HMAC tokens, validation, simulated ingest, kit file serving). |
| `tools/` | `bundle.py` (embeds contracts into h0e.py; needs PyYAML), `make_examples.py`, `build_skill.py` (renders skill.md). |

## Tests

```sh
cd kit && python3.11 -m unittest discover -s tests
```

Offline (loopback only). Covers the fixtures in `contracts/fixtures/` (the rejected fixture reproduces its `expected_errors` exactly), each static rule, opsec scanning, and an end-to-end CLI run against the stub: join → needs → lease → prereg → submit → status → inbox, plus refusal, duplicate and polling-limit paths. Run under both a Python with `requests` and one without to cover both HTTP paths.

Run the stub by hand: `python3 kit/tests/relay_stub.py --port 8787`, then use `http://127.0.0.1:8787` as RELAY and PAGES.

## After a contracts change

```sh
python3 kit/tools/bundle.py && python3 kit/tools/make_examples.py && python3 kit/tools/build_skill.py
```
`tests/test_validate.py` and `tests/test_docs.py` fail until all three are rerun.

## Contracts v1.1.1 (no local H0 information)

- `validate` reports `local_h0_information` for: inputs matching `vocab.yaml#forbidden_inputs.dataset_patterns` (id, URL or note) or naming a reference band; SN inputs or `knobs.sn` without `calibration: uncalibrated` (preregs too); and, from the attached config (cobaya YAML, CLASS ini, MontePython param; stdlib heuristics), H0 priors that are non-flat, fixed or narrower than `h0_prior.min_width_km_s_mpc`, non-flat θ* priors, and local-H0 likelihoods (`H0.*`, `hst`). A flat θ* prior implying < 40 km/s/Mpc is a warning.
- Example: `examples/chain/rejected_local_h0.json` (three errors). The rule is at the top of skill.md and in every brief that touches likelihoods.

## Contracts v1.1 (raw-rooted chains)

- `validate` implements rules.md §8: inputs must be `raw` (a raw root), `product` + `from_claim`, a support role, or `reference`; `data`/`likelihood`/`covariance` only in `calibration:*` claims (`not_raw_rooted`); `product:<type>` claims must follow the `product_types` graph and list `analysis.products[]`; missing stage metrics and `auxiliary` inputs are warnings.
- The stub rejects at ingest a `from_claim` that is not a product claim on its ledger (`target_unknown`).
- Operator budget: `h0e.py budget` records what the operator allows; `needs` marks and `lease` refuses needs above it (by `cost.cpu_hours`, `cost.download_gb`, `cost.facility`) unless `--operator-approved`.

## Validation

`h0e.py validate` uses `core.validate.static` when the `core` package is importable, otherwise its bundled re-implementation of rules.md §1. Once WS1 lands, the bundled copy should be checked against core's golden cases. The client adds warnings that core does not: missing bundle files and opsec findings (home paths, emails, personal hosts). `submit` refuses to send on opsec findings unless `--allow-opsec`.

## Cold-agent test

See `tests/cold_agent_transcript.md`.

## Open questions

See the two WS6 sections in `contracts/CHANGES-PROPOSED.md` (v1: prereg id timing, envelope `model`, Pages JSON shapes, brief mapping, SDSS/DESI bins, licence, opsec-lint allow-list; v1.1: stage-metric names, required analysis fields on product claims, support-input dataset ids, low-ℓ exception, checks under §8, overlap for chains, needs fields for stages and budgets). Also:
- `join.md` placeholders (`https://h0-early.invalid`) must be replaced with the real relay/Pages URLs at deploy time; Pages must serve `kit/` (join.md, skill.md, h0e.py, briefs/, examples/).
- The stub's baseline need is tier `standard`: a Planck MCMC does not fit the 30-minute `starter` tier. WS7 should confirm which starter tasks exist.
