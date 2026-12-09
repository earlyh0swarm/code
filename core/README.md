# core (WS1): validation, fingerprints, rules engine

Pure Python 3.11, standard library only at runtime. Implements `contracts/api.md` §6 and
`contracts/rules.md` v1.2.0 (§1–§10). No I/O and no network inside the engine:
`evaluate()` and `needs()` are deterministic, and `rules.dumps()` gives byte-stable output.

```bash
pip install -r core/requirements.txt
pytest core                                  # 146 tests, offline, < 1 s
python -m core.tests.golden.build --check    # golden files up to date
python core/tools/gen_snapshot.py --check    # embedded contracts + rules_v1.yaml up to date
```

## Interface (final v1.2 signatures)

```python
# core/validate.py
static(kind, payload, attachments, *, target_quantity=None) -> list[Error]   # Error = {code, field, hint}
warning_items(kind, payload, attachments) -> list[dict]     # personal_host, auxiliary_input (+ "severity": "warning")
warnings(kind, payload, attachments) -> list[str]           # ["personal_host"] or []
envelope(env) -> list[Error]

# core/fingerprint.py
fingerprint(analysis, config_bytes) -> str                  # config_bytes accepted, not hashed
overlap(a, b) -> "identical" | "same-data" | "nested" | "disjoint"
independence(a, b) -> "none" | "implementation" | "analysis"
derived_class(analysis) -> str                              # single-object view; the engine adds chain signals
class_from_signals(signals, rd_source=None) -> str          # §2 precedence

# core/rules.py
load_config(path=None, recipe=None) -> RulesConfig          # the only I/O helper
evaluate(objects, reruns, now, config, *, ledger_commit="", meta=None, recipe=None,
         previous_status=None, mirrors=None, ingest_commits=None) -> dict            # status.schema.json
needs(status, objects, now, config, *, token_id=None) -> list[dict]
lease_refusal(lease, objects_before, config) -> None | "slot_unavailable" | "duplicate_method"
dumps(x) -> str

# core/names.py
name(token_id) / display_name / name_for -> "amber-falcon"
```

Ingest supplies two inputs that only it knows:
- `mirrors = {product_claim_id: {"state": "pending"|"mirrored"|"failed", "locations"?, "error"?}}` (§10). A missing entry means `pending`.
- `ingest_commits = {object_id: <ledger commit hash before that object's ingestion>}` (the §9.5 sample seed). A missing entry means the sample has not been drawn yet.

Ingest calls `lease_refusal()` before accepting a heavy lease. It also passes `target_quantity` to `static()` for checks, which it can do because it knows the target.

## Modules

| File | What it does |
|---|---|
| `validate.py` | Static rules §1.1–§1.10, plus heavy-lease fields (§9.3), shard kinds (§9.4) and tension rules (§8). |
| `fingerprint.py` | Fingerprint, overlap (roles `raw`, `product`, `data`, `likelihood`), independence, class signals and precedence. |
| `rules.py` | `evaluate` and `needs`: provenance chains (`from_claim` + `depends_on`), verification, counting, status, flags, eligibility, classes, tensions, headline/GLS, events. |
| `heavy.py` | §9 heavy stages: the lease timeline (heartbeats, `max_days`, fulfilment), slot occupancy with shared production, refusals, unleased admission, and the exact shard draw. |
| `availability.py` | §7 findings: unconfirmed → confirmed → closed. |
| `agree.py` | Agreement tests: §2 values and intermediates, §5 stage metrics, §8 significances, §9.5 shard samples. |
| `config.py` | `RulesConfig`, `load_config`, time and serialisation helpers. |
| `configscan.py` | §1.7 priors and H0 likelihoods read from cobaya YAML (stdlib subset parser), MontePython or `other` configs. |
| `vocab.py` | Vocabularies, plus core's reading of them: dataset signals, class chains, stage home classes. |
| `schema.py` | A small JSON Schema validator for exactly the keywords the contracts use. |
| `_snapshot.py` | Generated. The contracts' schemas and vocab, plus the shipped `rules_v1.yaml`. Static validation reads its storage and prior numbers from here, because `static()` takes no config. |

## How core reads v1.2 (decisions worth reviewing)

- **§1.6 τ.** `own_lowl` is accepted. `gaussian:<m>,<s>` additionally needs at least one `auxiliary` input. `lowl_EE_official` is allowed only in calibration claims, and in checks whose `target_quantity` is a calibration claim. Violations are reported as `not_raw_rooted` at `/analysis/knobs/cmb/tau`; a malformed value is `vocab_unknown`. When a check's target is unknown (`target_quantity=None`), the calibration-only rules are left to ingest.
- **§1.8 raw-rooting** applies to claims and checks, except calibration claims and checks of them. Tension claims exempt inputs whose `dataset_id` is a `reference_only` side; checks of a tension inherit the exemption in the engine, and static skips §1.8 for them.
- **§1.9 sizes** use decimal GB of `products[].size`, which is in bytes. `product_too_large` applies above `storage.max_product_gb`. The schema's shard has no size, so `shard_too_large` can only fire for an unsharded product, which counts as one shard. Heavy products must list shards, with kinds from `vocab.heavy_stages`.
- **§2 class.** Signals come from class-deciding inputs: roles `raw`, `data`, `likelihood` and `product`, and `depends_on` claims. A lensing product contributes `lensing` and is not descended into, so the maps behind a reconstruction never become primary CMB. A primary-CMB product (maps, band powers, likelihood) contributes `planck` or `ground` from its roots. Precedence:
  1. lensing without primary CMB → `cmb-lensing`;
  2. Planck → `planck`, or `combined` if anything else is present (lensing included);
  3. ground → `ground-cmb` or `combined`;
  4. LSS with BBN or `rd_source` → `bao-early-rd`, otherwise `rd-free`;
  5. BBN alone → `bao-early-rd`;
  6. anything else → `combined`.

  A product claim takes its stage's home class (`vocab.STAGE_HOME`).
- **§3/§4 heavy stages** have `verified = null`, and any CI rerun result is ignored. Checks on them count without verification: `shard_sample` checks through §9.5, `reanalysis`/`repeat` checks through the §5 stage metrics. Producers and co-producers never count as reproductions. A co-producer is a token holding a producer lease on the same need.
- **§9.3 slots.** There is one need per heavy stage, `stage:<type>`. Its producer slot can be shared by leases that name disjoint `shards`. A fulfilled lease holds its slot for good. A lease expires at the first gap longer than `heavy.heartbeat_hours` (heartbeats must come from the lease's token), or `heavy.max_days` after it started. `duplicate_method` compares `method.planned_fingerprint` against active or fulfilled leases. Unleased heavy work (`unleased_heavy`) takes a free slot of its kind for good, or does not count.
- **§9.5 sample.** `seed = sha256(content_sha256|commit|ingested_at)`, `k = ceil(f·N)` over the distinct shard ids, and the sample is the k ids with the smallest `sha256(seed|shard_id)`. It is published in `status.slots.<need>.sample` for the earliest active product, and in `status.claims.<id>.sample` for every heavy product.
- **§6 eligibility** needs every claim in the chain (product and `depends_on`) to be replicated, and the whole chain to be raw-rooted. A product claim can only be `replicated` once mirrored (§10); until then its status is `unchecked`, with the reason given.
- **Class fields.**
  - `state`: `blocked` if there is a confirmed, unclosed `blocks_class` finding; `active` if the class has an active result claim; `empty` otherwise.
  - `chain_depth`: per stage of `vocab.CLASS_CHAINS`, `replicated`, `in_progress` (a product exists, or a lease is active) or `none`.
  - `extensions`: the median of replicated non-ΛCDM H0 claims per model.
  - `consistency`: one test per required split (the latest replicated tension claim, else the latest of any status, else `missing`). `worst_sigma` is taken over replicated tensions touching the class, and `warning` is `worst_sigma ≥ tensions.warning_sigma`.
- **§7.** Same-key posts merge into the first finding. A confirmation must come from a different token than the original poster, and a closure confirmation from a different token than the closer.
- **§9.1 needs.**
  - Order: checks (results and tensions with 0–1 counted checks), then unreplicated stages (upstream first), then classes with no eligible claim, disputes, missing splits, unconfirmed findings, the calibration, with ideas filling every 4th slot.
  - Blocked classes generate no needs.
  - Non-heavy leased items go last.
  - With `token_id`, heavy stage needs go first for tokens whose latest lease declares a facility in `heavy_facilities`, and after the rest for everyone else.
  - Items carry `brief`, `in_progress`, `cost.facility`, and `slots` for heavy needs.
- **§9.9 gate.** A verified `calibration:planck-pr3-baseline` within tolerance opens it, as does a counted check of another token's non-calibration claim. Checks of calibration claims don't open it.

## Golden tests

`core/tests/golden/` holds 51 rules cases and 19 static case files. Every case has hand-written assertions (`expect.json`) that `build.py` checks before it writes a snapshot. The v1.2 cases are:

- **Static:** `tau_rules`, `v12_raw_rooted_checks`, `v12_product_sizes_and_shards`, `v12_analysis_priors`, `v12_tension_claims`, `v12_heavy_lease_fields`.
- **Classes and stages:** `v12_derived_class_precedence`, `v12_lensing_stage_keys`, `v12_class_fields`.
- **Heavy stages:** `v12_heavy_stage_verified_null`, `v12_shard_sample_reproduction`, `v12_shard_sample_coverage_and_failures`, `v12_heavy_slots_leases_refusals`, `v12_unleased_heavy_work`.
- **Mirror:** `v12_product_counts_only_when_mirrored`.
- **Availability and tensions:** `v12_availability_states`, `v12_tensions_and_consistency`.
- **Needs and gate:** `needs_ranking_v12`, `needs_leases_non_heavy`, `needs_capacity_heavy_first`, `needs_capacity_heavy_last`, `v12_first_claim_gate`.

Unit tests cover the exact shard draw against an independent computation, `lease_refusal()`, and the explicit keyword signatures.

## Open questions (also in `contracts/CHANGES-PROPOSED.md`, WS1 v1.2 section)

1. `claim_rejected_release_overlap.json` predates §1.6. Its H0 claim uses `lowl_EE_official`, so it now also yields `not_raw_rooted` at `/analysis/knobs/cmb/tau`. Core's test asserts the fixture's six errors exactly, plus that seventh.
2. The shard schema has no `size`, so per-shard limits can't be checked for sharded products.
3. Error code for §1.6 violations: core uses `not_raw_rooted`. A dedicated `tau_not_allowed` might be clearer.
4. Class chains (which stages make up each class) and stage home classes are core constants. They should live in vocab.
5. §9.9 ends with "checks of calibration claims count only toward this gate", but its second bullet requires a check of a non-calibration claim. Core follows the bullet: checks of calibration claims do not open the gate.
6. Prereg has no `facility`, so §9.8 capacity uses the token's latest lease only.
7. One heavy need per stage type (`stage:<type>`). Several products of the same stage (e.g. split per frequency) share its slots; per-product needs would need an id scheme.
8. Static has no config argument, so it reads `storage.*` and `h0_prior.*` from the shipped `rules_v1.yaml` embedded in the snapshot.
9. The τ prior's auxiliary input can't be tied to τ specifically; any `auxiliary` input satisfies §1.6.
10. Earlier items still open: freezing the stage-metric names is done (§5); the recipe format (`{name, correlation}`) and product-input `dataset_id` remain.
