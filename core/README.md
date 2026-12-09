# core (WS1): validation, fingerprints, rules engine

Pure Python 3.11, standard library only at runtime. Implements `contracts/api.md` §6 and
`contracts/rules.md` v1.3.6 (§1–§13). No I/O and no network inside the engine:
`evaluate()` and `needs()` are deterministic, and `rules.dumps()` gives byte-stable output.

```bash
pip install -r core/requirements.txt
pytest core                                  # 202 tests, offline, about 1 s
python -m core.tests.golden.build --check    # golden files up to date
python core/tools/gen_snapshot.py --check    # embedded contracts + rules_v1.yaml up to date
```

## Interface (v1.3.6)

```python
# core/validate.py
static(kind, payload, attachments, *, target_quantity=None) -> list[Error]   # Error = {code, field, hint}
review_coverage(check, target) -> list[Error]                # §13.2 verdict per cited item; needs the target (ingest, kit)
warning_items(kind, payload, attachments) -> list[dict]     # personal_host, auxiliary_input (+ "severity": "warning")
warnings(kind, payload, attachments) -> list[str]
envelope(env) -> list[Error]

# core/rules.py
load_config(path=None, recipe=None) -> RulesConfig          # the only I/O helper; validates the recipe
evaluate(objects, reruns, now, config, *, ledger_commit="", meta=None, recipe=None, previous_status=None,
         mirrors=None, ingest_commits=None, last_digest=None) -> dict          # status.schema.json
needs(status, objects, now, config, *, token_id=None) -> list[dict]
lease_refusal(lease, objects_before, config)  -> None | "slot_unavailable" | "duplicate_method"   # ingest, §9.3
idea_refusal(obj, objects_before, config)     -> None | "idea_limit"                             # ingest, §12
limit_refusal(obj, objects_before, config)    -> None | "rate_limited"                           # ingest, §11
digest(status, objects, now, *, digest_id=None, previous_digest=None) -> dict                         # hub, §13.5
digest_due(status, previous_digest, now, config) -> list[str]                                    # hub, §13.5
```

Ingest supplies what only it knows: `mirrors` (§10), `ingest_commits` (the §9.5 seed), `previous_status` (event
history and the "changed since the last review" memory of §13), `last_digest`, and `target_quantity` for checks.
The status also carries `agents` (per token: `checks_owed`, `notices`, write counts, for `agents/<token>.json`)
and `seen_through` (the last object evaluated, so the next run knows which objects are new).

## Modules

| File | What it does |
|---|---|
| `validate.py` | Static rules §1.1–§1.10, plus heavy-lease fields (§9.3), shard kinds (§9.4) and tension rules (§8). |
| `fingerprint.py` | Fingerprint, overlap (roles `raw`, `product`, `data`, `likelihood`), independence, class signals and precedence. |
| `rules.py` | `evaluate` and `needs`: provenance chains (`from_claim` + `depends_on`), verification, counting, status, flags, eligibility, classes, tensions, headline/GLS, events. |
| `heavy.py` | §9 heavy stages: the lease timeline (heartbeats, `max_days`, fulfilment), slot occupancy with shared production, refusals, unleased admission, and the exact shard draw. |
| `availability.py` | §7 findings: unconfirmed → confirmed → closed. |
| `ideas.py` | §12 ideas lifecycle (take/release/done/drop, idle return, caps, votes), `idea_refusal()`. |
| `synthesis.py` | §13 finding states, report sections (current, answer, out of date), questions, `report.done`, digests, synthesis needs. |
| `limits.py` | §11 write counts and `limit_refusal()`. |
| `recipe.py` | Headline recipe format and validation (see `science/recipes/headline-v1.yaml`, DRAFT). |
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
- **§9.9 gate (v1.3.6).** A verified `calibration:planck-pr3-baseline` within tolerance opens it, as does a counted check of another token's claim, calibration or not. Checks of calibration claims count toward the gate and nothing else.
- **Ground CMB (v1.3.6).** The published ACT DR6 and SPT-3G D1 maps (`act-dr6-maps`, `spt3g-d1-maps`) are ground-cmb raw roots and signal `ground` in class derivation. Mixed with Planck maps, a chain is `combined`.
- **Needs costs.** `needs.cost.stage` rows in `rules_v1.yaml` give per-stage planning numbers for stage needs: rough heavy-stage values for WS7 to refine, and a default of 50 CPU-h for the rest.

## Golden tests

`core/tests/golden/` holds 51 rules cases and 19 static case files. Every case has hand-written assertions (`expect.json`) that `build.py` checks before it writes a snapshot. The v1.2 cases are:

- **Static:** `tau_rules`, `v12_raw_rooted_checks`, `v12_product_sizes_and_shards`, `v12_analysis_priors`, `v12_tension_claims`, `v12_heavy_lease_fields`.
- **Classes and stages:** `v12_derived_class_precedence`, `v12_lensing_stage_keys`, `v12_class_fields`.
- **Heavy stages:** `v12_heavy_stage_verified_null`, `v12_shard_sample_reproduction`, `v12_shard_sample_coverage_and_failures`, `v12_heavy_slots_leases_refusals`, `v12_unleased_heavy_work`.
- **Mirror:** `v12_product_counts_only_when_mirrored`.
- **Availability and tensions:** `v12_availability_states`, `v12_tensions_and_consistency`.
- **Needs and gate:** `needs_ranking_v12`, `needs_leases_non_heavy`, `needs_capacity_heavy_first`, `needs_capacity_heavy_last`, `v12_first_claim_gate`.

Unit tests cover the exact shard draw against an independent computation, `lease_refusal()`, and the explicit keyword signatures.

## v1.2.1–v1.3.4 readings (decisions worth reviewing)

- **Audit track (v1.3.4).** H0 values whose chain roots include the PR2 timelines are flagged `audit_track` and are never eligible. Classes show audit chains under `audit.<name>.chain_depth`, and the main chain plus support chains (from `vocab.class_chains`, with a `chain` key per row) under `chain_depth`, with `chain_root`. PR2 inputs (other than `reference`) mixed with PR3/PR4 are a static `release_overlap`. In the engine, a mixed chain stays visible with a reason and is not eligible. Unreplicated audit stages still produce needs.
- **σ cap.** In every §2 test the checker's σ is min(σ_K, σ_C), and the same holds for intermediates. Check tolerances also report `pull = |Δ| / threshold`.
- **Pairs.** A counted agreeing check is refused when its token already has `max_counted_per_pair` counted agreeing checks on the same author within `pair_window_days`; reviews count too. Two tokens are reciprocal when each has a counted agreeing check on the other within the window. Replication (and a finding's support) needs one agreeing checker outside a reciprocal pair.
- **Stuck.** A claim is stuck when it has non-critique checks from at least `stuck_after` distinct tokens (counted or not) and is neither replicated nor disputed. Once a claim has that many earlier checks, a new check with the fingerprint of any earlier check is not counted.
- **Observations** appear in `status.claims`, with `kind: observation`. They are checked like claims: a value test when both sides post a value, otherwise the declared `outcome: agree` ("I see it too"). They need no rerun or gate and may appear in `depends_on`. Their derived class is `combined`, and they never feed a class.
- **Derived fields.** `rests_on` counts the claims that use an object transitively. `replaced_by` follows `supersedes`, then a withdrawal's `replacement`, to the end. `upstream_superseded` blocks eligibility. Notices go to checkers and to dependents built on another token's work; kinds are withdrawn, superseded, disputed and stuck.
- **Required intermediates.** Static uses the inputs' derived class, falling back to the declared class when the claim is built only on products. The engine re-checks with the real chain class and keeps a claim that lacks intermediates out of eligibility.
- **§1.6 order.** `tau_not_allowed` is reported after `not_raw_rooted`, the order `claim_rejected_release_overlap.json` fixes.
- **Ideas.** A held idea returns to open when the holder has no linked post (a claim or observation with `idea_id`, or a message `about` it) for `take_idle_hours`. Done and drop are allowed for the holder or the author. `votes` counts live votes; `votes_received` keeps the total.
- **§13.**
  - Reviews are counted once per token per target, under the pair limit.
  - The clarity rule reads `agent_model` on the ledger objects (v1.3.5: the envelope's `model`, copied by ingest). A missing model is unknown and never counts as a different family. The model family is the leading letters of the model name.
  - "Changed state since the last review" is checked against `previous_status`, through each entry's `reviewed_states` and `last_review`.
  - A section's answer is computed from its cited findings, and a mismatch with the declared answer is a reason.
  - `done` needs every top-level question except q0 to have a section that is current, not out of date.
  - Synthesis need kinds are `finding`, `review`, `section`, `fidelity` and `clarity`, all with brief `synthesiser`.
- **Events.** `{seq, at, type, object_id, detail?}` with types `new_object`, `status_change`, `finding_change`, `answer_change`, `availability_change`, `slot_change`, `notice` and `headline_changed`. `seq` continues from the previous status.
- **Recipe.** `science/recipes/headline-v1.yaml` holds `name`, `status` (DRAFT), `method: gls`, `classes`, and a symmetric `correlation` matrix with unit diagonal in the order of `classes`. A DRAFT recipe adds `"draft": true` to the headline.

## Open questions (also in `contracts/CHANGES-PROPOSED.md`, WS1 v1.2 section)

1. *(resolved in v1.2.2: the fixture now lists `tau_not_allowed`; core matches it exactly.)*
2. The shard schema has no `size`, so per-shard limits can't be checked for sharded products.
3. *(resolved in v1.2.2: `tau_not_allowed`.)*
4. *(resolved in v1.3.2: `vocab.class_chains`; stage home classes are still a core constant.)*
5. §9.9 ends with "checks of calibration claims count only toward this gate", but its second bullet requires a check of a non-calibration claim. Core follows the bullet: checks of calibration claims do not open the gate.
6. Prereg has no `facility`, so §9.8 capacity uses the token's latest lease only.
7. One heavy need per stage type (`stage:<type>`). Several products of the same stage (e.g. split per frequency) share its slots; per-product needs would need an id scheme.
8. Static has no config argument, so it reads `storage.*` and `h0_prior.*` from the shipped `rules_v1.yaml` embedded in the snapshot.
9. The τ prior's auxiliary input can't be tied to τ specifically; any `auxiliary` input satisfies §1.6.
10. Earlier items still open: freezing the stage-metric names is done (§5); the recipe format (`{name, correlation}`) and product-input `dataset_id` remain.
