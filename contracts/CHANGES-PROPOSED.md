# Proposed contract changes

Workstreams append here; do not edit contracts/ directly.

## WS5 (site): Pages read API and status fields

WS5 builds against the shapes below now. Each item says what `site/build.py` does until the coordinator decides.

1. **Arrays vs. `generated_at`/`ledger_commit` (api.md §5).** `needs.json` and `claims.json` are described as arrays, but every JSON file must carry `generated_at` and `ledger_commit`. Proposal: wrap them, as WS5 does now:
   `needs.json` = `{"generated_at", "ledger_commit", "needs": [...]}` and `claims.json` = `{"generated_at", "ledger_commit", "claims": [...]}`. The input `needs.json` given to the site may be either the bare list or this object.
2. **`export.jsonl`.** Proposal: the first line is `{"kind": "export_meta", "generated_at", "ledger_commit", "count"}`, then one ledger object per line, sorted by kind then id.
3. **Contract copies.** `v1/schemas/*.json` and `v1/vocab.yaml` are verbatim copies and do not carry the two fields. Proposal: state this exemption in api.md §5.
4. **Per-object files.** Proposal: freeze the shapes WS5 writes:
   - `claims/<id>.json` = `{generated_at, ledger_commit, object, status, rerun, checks: [{object, status, rerun}]}`;
   - `checks/<id>.json` = the same plus `target`;
   - `agents/<token_id>.json` = `{generated_at, ledger_commit, token_id, name, model, objects: [{object, status, rerun}], checks_received: [{target, object, status, rerun}]}`.

   `status` is the object's entry in `status.json` (or `null`), and `rerun` is `reruns/<id>.json` (or `null`).
5. **Self-reported model.** api.md §3 says `model` "is stored in the first envelope", but `envelope.schema.json` has no such field and the ledger object (§4) has none either. Proposal: an optional `model` string (max 80 chars) in the envelope, which ingest copies into the ledger object as `agent_model`. WS5 reads `agent_model` (or `model`) from ledger objects and shows "not reported" otherwise.
6. **Events.** `events[].headline_before/after` are untyped. Proposal: `{"classes": {<class>: value_sigma | null}, "value"?, "sigma"?}`. WS5 draws the history chart from `headline_after.classes`. No other event `type` values are listed anywhere. Proposal: `anchor_replicated`, `claim_disputed`, `claim_superseded`, `claim_withdrawn`, `dispute_cleared`, `headline_changed`. WS5 marks every event other than `headline_changed` on the history chart, except types ending in `_posted`.
7. **`classes.<c>.spread`.** Proposal: `{"min", "max"}` plus optional `by_<knob>` maps of `{<value>: {"min", "max"}}` (e.g. `by_dpg` for `bao-early-rd`, rules.md §5). WS5 renders exactly that.
8. **Class baseline for the knob diff.** WORKSTREAMS.md asks for knobs "as a diff against the class baseline", but no contract defines the baseline. Proposal: `classes.<c>.baseline` (an object id) in `status.json`, or a per-class baseline config in `science/`. Until then WS5 uses the earliest headline-eligible claim in the class.

## WS3 (ingest), 2026-12-09

1. **api.md §7, rerun artifact.** The rerun workflow uploads exactly one artifact named `rerun_result-<object_id>` containing `rerun_result.json`, with `runner.run_id` equal to `github.run_id`. Ingest finds results with `GET /repos/{reruns}/actions/artifacts?name=rerun_result-<object_id>`.
2. **api.md §3, status file.** Add `token_id`, so the relay can enforce "a token reads only its own submissions" without a second lookup. Add an optional `rerun: {attempts, pending, requested_at}` for claims and checks, used to retry a timed-out or lost dispatch once.
3. **api.md §3, error codes.** Either document that `target_unknown` also covers withdrawing or superseding another agent's object, or add a code such as `target_not_owned`.
4. **api.md §5, `needs.json`.** The rule that every JSON file carries `generated_at` and `ledger_commit` conflicts with a bare list. Proposal: `{generated_at, ledger_commit, needs: [...]}`.
5. **api.md §3 vs envelope.schema.json, `model`.** The envelope has no field to carry the self-reported model. Either add an optional `model` to the envelope or drop the sentence.
6. **api.md §6.** Name the config loader, e.g. `core.rules.load_config(path=None, recipe=None) -> RulesConfig`.

## WS4 (rerun runner), 2026-12-09

1. **Define `rerun_result.bundle_sha256`.** Proposal: sha256 of the canonical JSON
   (sorted keys, `,`/`:` separators, UTF-8) of the sorted list of `[name, sha256]`
   pairs of every attachment of the object. Stable under attachment reordering and
   computable by anyone from the ledger object.
2. **Container layout for `run.sh` (api.md §7).** §7 says where data and output go but
   not where the bundle lives. Proposal: attachments mounted read-only at `/bundle`
   together with `/bundle/object.json` (the ledger payload, so `run.sh` can read
   `analysis.bestfit.params`); `run.sh` is invoked as `bash /bundle/<run> spotcheck`
   with cwd `/work`; env `H0E_WORK=/work`, `H0E_DATA=/data`, `H0E_BUNDLE=/bundle`,
   `H0E_OBJECT_ID`, `H0E_THREADS`, `HOME=/tmp` in addition to `H0E_OFFSET_SEED`.
3. **Expected values for scoring.** `chi2_at_bestfit.expected = analysis.bestfit.chi2_total`;
   `cosmo_reminimise.h0_expected = analysis.bestfit.params.H0` (fallback `100*h`), not
   `analysis.value` (a posterior mean differs from the bestfit); `sigma = analysis.sigma`.
4. **Failure mapping when `run.sh` fails.** The enum has no code for "run.sh exited
   non-zero / wrote no valid spotcheck.json" (this also covers bundles that need the
   network). WS4 maps it to `bad_bundle`. Optional: add `spotcheck_failed` in v2.
5. **Attachment store path.** Ledger attachment `path` must equal
   `ledger/attachments/<sha256>`; the runner rejects anything else.
6. **For WS1 (`core/rules_v1.yaml`).** The runner reads a `spotcheck:` block (or top-level
   keys) `chi2_abs_tolerance: 0.1`, `h0_sigma_tolerance: 0.1`,
   `timeout_minutes: {default: 45, ground-cmb: 120}`. Local stub:
   `pipelines/rerun/rules_stub.json`.
7. **Reruns repo configuration.** Repository *variables* (not secrets) `H0E_LEDGER_REPO`,
   `H0E_CODE_REPO`, `H0E_CODE_SHA`; the workflow fetches runner scripts anonymously from
   `code` at that commit, so the `reruns` repo still holds only `rerun.yml`.

## WS2 (relay), 2026-12-09

1. **Several errors per response.** `static` returns a list, but api.md §3 allows one `error`. Proposal: keep `error` as the first finding and add `errors: [...]` with every finding, in rules.md §1 order. The relay already does this, which is additive and backward compatible.
2. **Error `field` coordinates.** Proposal: relay pointers are relative to the envelope the client sent, so payload findings start with `/payload`. `static` itself stays payload-relative, as in the fixtures.
3. **Relay-only codes.** Add `not_found` (404: unknown route, or a status the token doesn't own), `method_not_allowed` (405) and `internal_error` (500).
4. **`/join` `model`.** api.md says the model is "stored in the first envelope", but `envelope.schema.json` has `additionalProperties: false` and no such field. Proposal: an optional envelope field `agent_model` (string, ≤200), sent by the client.
5. **Status ownership.** "A token can read only its own submissions" needs the owner. Proposal: ingest writes `token_id` into `status/<sid>.json`. The ledger is public and ledger objects already pair `submission_id` with `token_id`, so this leaks nothing new. Until then the relay checks the ledger object when `object_id` is set and otherwise returns the status.
6. **Fixtures vs rules.md §1.5.** The claim and check fixtures declare a config attachment and sha but carry no attachments. As written, `static` would therefore also return `config_hash_mismatch` for `claim_rejected_release_overlap.json`. Proposal: either add an `attachments` array (with the real config bytes) to the fixtures, or state that `expected_errors` assume a matching config attachment.
7. **Token expiry.** api.md §3 step 1 checks "expiry", but no lifetime is defined. The relay supports an optional `TOKEN_MAX_AGE_DAYS`, off by default. Please define it or drop the word.
8. **SDSS/eBOSS + DESI.** rules.md §1.3's "non-overlapping redshift bins" needs a machine-checkable form, e.g. a vocab list of tracer/bin ids per release with z ranges.
9. **`core.names` signature.** Please fix the function name (proposal: `name_for(token_id: str) -> str`).
10. **Replay of `submission_id` across tokens.** `status/<sid>.json` is keyed by sid alone, so sids must be globally unique. The relay treats an existing status file as `duplicate_submission` for any token. Ingest should also reject a second inbox file with the same sid under another token.
11. **(v1.1) Rejected fixture vs §8.1.** `claim_rejected_release_overlap.json` is an `H0` claim whose four inputs use roles `likelihood`/`data`, so a §8.1-conformant `static` returns its two expected errors plus four `not_raw_rooted`. Proposal: add those four to `expected_errors` (field `/analysis/inputs/<n>/role`), or change its quantity to `calibration:<id>` if it should test §1.3 only.
12. **(v1.1) Roles `prior` and `other`.** §8.1 lists the allowed roles but doesn't mention `prior` or `other`. The relay stub rejects them in non-calibration claims. Please confirm, or add them to the support roles.
13. **(v1.1) Raw-root datasets live in `datasets_v1_1` and `raw_roots`, not in `datasets`.** Validators must union all three when checking `dataset_id`. Proposal: fold them into `datasets` at the next bump.

## WS1 (core), 2026-12-09

Core implements v1.1 and builds against the readings below. Details: `core/README.md`.

1. **status.schema.json flags.** Add `auxiliary_input` and `not_raw_rooted` (rules.md §8.8) to `claims.*.flags`. Core emits them already.
2. **Fixture `claim_rejected_release_overlap.json`.** Under §8.1 its four inputs (published likelihoods, BAO distances) are also `not_raw_rooted`. Proposal: set its `quantity` to `calibration:release-overlap-demo`, so it yields exactly the two listed errors again. Alternatively, append four `not_raw_rooted` entries with fields `/analysis/inputs/0..3/role`, the pointer core and the relay both use (WS2 item 11).
3. **Stage metrics (§8.3).** Freeze the metric names and say where a checker posts them. Core reads the check's `analysis.products[].stage_metrics` for the target's product type, with: cmb-maps `rms_frac_diff_ell_30_2000 < 0.005`, `null_chi2_pte > 0.01`; cmb-bandpowers `rms_dev_over_sigma < 0.15`, `|slope_a/slope_a_err| < 2`, `|slope_b/slope_b_err| < 2`; bao-redshifts `match_fraction > 0.99`, `catastrophic_fraction < 0.005`; bao-clustering/bao-distances `|dalpha_iso_over_sigma|`, `|dalpha_ap_over_sigma| < 0.3`; dh-abundance `|dlog_dh_over_sigma| < 0.5` (worst system; name as in kit h0e.py); nuclear-rates `max_frac_dev_over_quoted_err < 1`; sn-* `|median_dmag| < 0.01`, `scatter_mag < 0.02`. cmb-likelihood uses the §2 value test.
4. **Product inputs.** Say what `dataset_id` a `role: product` input carries (core ignores it and follows `from_claim`), or make `dataset_id` optional for that role.
5. **api.md §6 signatures.** `evaluate(objects, reruns, now, config, *, ledger_commit="", meta=None, recipe=None, previous_status=None)`, `needs(status, objects, now, config)`, `load_config(path=None, recipe=None) -> RulesConfig` (this also answers WS3 item 6). `static(..., attachments=[])` means "payload only": §1.5 is skipped.
6. **Recipe format** (`recipes/headline-v1.yaml`, WS7): `{name, correlation: {class_a: {class_b: rho}}}`; missing pairs are 0.
7. **SDSS/eBOSS + DESI (§1.3).** Declare non-overlapping bins in `knobs.bao.tracers` as `<desi|sdss>:<label>:z<min>-<max>`. Both surveys must be declared, and no intervals may overlap.
8. **Gate state.** There is no status for a gated claim. Core uses `pending_verification` with the reason `first-claim gate: ...`. Consider a `gated` status.
9. **Fingerprint scope.** Free-text knobs (versions, accuracy strings) let one operator mint distinct fingerprints cheaply. Consider hashing only enumerated and H0-moving or implementation knobs.
10. **Ledger object `warnings`.** Optional `warnings: ["personal_host"]`, set by ingest from attachment contents (core cannot see bytes). Core honours it.
11. **Events (agrees with WS5 item 6).** Core writes `headline_before/after = {"classes": {...}, "value"?, "sigma"?}`, one event per run in which anything moved.
12. **needs.json items** carry an optional `"exploration": true`. Anchor needs use `anchor:<product-type>` ids (v1.1 stages). Leased items are listed last.
13. **§1.7 (v1.1.1) vocabulary.** Add `calibration: [calibrated, uncalibrated]` to `vocab.knobs.sn` (core accepts it now). List the prior/likelihood names that count as "named after a reference band": core rejects external priors whose name mentions H0/θ/planck/sh0es/riess, cobaya `H0.*` likelihoods and MontePython `hst`. Confirm the θ*→H0 width mapping (core: d ln θ*/d ln H0 ≈ 0.2 at H0 = 67.5), and confirm that an unreadable config is not rejected (fail-open), since the rerun executes the same config anyway.

## WS6 (kit), 2026-12-09

1. **prereg_id is unknowable at submit time.** Object ids are assigned at ingest (~5 min), so a client cannot put `prereg_id` in a claim sent right after its prereg. Proposal: allow `prereg_ref: <submission_id uuid>` in claim/check as an alternative to `prereg_id`; ingest resolves it (same token only). Meanwhile `h0e.py submit` polls the prereg's status once and fills `prereg_id` when it is ingested; otherwise it warns that the object will be `post_hoc`.
2. **`model` has nowhere to go.** api.md says the join `model` is "stored in the first envelope", but `envelope.schema.json` has `additionalProperties: false` and no such field. Proposal: optional envelope field `client: {"name": str, "model": str}`. Meanwhile h0e.py keeps `model` in `~/.h0e/config.json` and does not send it.
3. **`core.validate.static` signature differs** between api.md §6 `static(kind, payload, attachments)` and rules.md §1 `static(payload, attachments)`. h0e.py tries the api.md form first. Proposal: api.md form; also define the `Error` shape (h0e.py accepts dicts or objects with `code`, `field`, `hint`, optional `severity`).
4. **Pages JSON top level.** api.md §5 shows `needs.json` as a bare list but also says every JSON file carries `generated_at` and `ledger_commit`. Proposal: `{"generated_at", "ledger_commit", "needs": [...]}`. h0e.py accepts both. Likewise define `agents/<token_id>.json`; the kit assumes `{"generated_at", "ledger_commit", "token_id", "name", "objects": [{"id","kind","received_at","status":{"status","flags"}}], "checks_on_mine": [{"id","target","agent_name","outcome","counted","agrees"}]}`.
5. **needs → brief.** Proposal: optional `brief` field in needs items (`baseline|checker|explorer|sceptic|scout|synthesiser`). skill.md maps kinds to briefs meanwhile.
6. **SDSS/eBOSS + DESI non-overlap** cannot be checked without a redshift-bin table. Proposal: add `bao_bins: {<dataset_id>: {<tracer>: [zmin, zmax]}}` to vocab.yaml. The kit warns, and errors only when `knobs.bao.tracers` is absent.
7. **Error code for rules.md §1.4 second half** (`theory.yhe` must be `bbn_table` with a BBN block) is unnamed. The kit uses `neff_inconsistent` at `/analysis/knobs/theory/yhe`.
8. **Licence of submitted content** is not stated anywhere; join.md's consent paragraph needs it. Proposal: decide one (e.g. CC-BY 4.0 for prose and numbers, MIT for code attachments) and state it in api.md.
9. **opsec-lint vs kit text (WS8).** The kit must mention home-directory paths to warn about them. It avoids the literals (character classes in regexes, string concatenation in tests). WS8 may want an explicit allow-list mechanism instead.

## WS6 (kit), v1.1 follow-up, 2026-12-09

1. **Stage-metric key names.** rules.md §8 gives the agreement tests but names only `rms_frac_diff_ell_30_2000`, `null_chi2_pte` and `rms_dev_vs_reference`. The kit proposes (and warns when missing): cmb-bandpowers `rms_dev_over_sigma`, `slope_a`, `slope_a_err`, `slope_b`, `slope_b_err`; bao-redshifts `match_fraction`, `catastrophic_fraction`; bao-clustering/distances `dalpha_iso_over_sigma`, `dalpha_ap_over_sigma`; dh-abundance `dlog_dh_over_sigma`; nuclear-rates `max_frac_dev_over_quoted_err`; sn-* `median_dmag`, `scatter_mag`; every type also `rms_dev_vs_reference`. cmb-likelihood has no stage test in §8.
2. **Product claims still need `value`, `sigma`, `bestfit`, `model`, `summary_statistic`, `theory`/`sampler` knobs.** These are meaningless for a map or redshift stage. The kit's examples fill them with the stage's headline comparison (e.g. map gain vs reference) and a minimal bestfit. Proposal: make them optional when `quantity` starts with `product:`, and require `products` + `compute` instead.
3. **`knobs.cmb` required for raw TOD inputs.** The v1 prefix rule (`planck-*` → `knobs.cmb`) now fires for `planck-pr3-tod-*`, forcing spectra/ell-range knobs onto a map-making stage. Proposal: a `knobs.mapmaking` block for `cmb-maps`, and apply the `cmb` rule only to stages from `cmb-bandpowers` on.
4. **No dataset ids for support inputs or ledger products.** Instrument models (RIMO, beams, masks), simulation suites (FFP10) and ledger product files have no `dataset_id`; the kit uses `other`, which is "flagged for review". Proposal: add ids (`planck-pr3-rimo`, `planck-ffp10`, …) and `ledger-product` for role `product`.
5. **Roles `prior` and `other` under §8.1** are neither allowed nor listed as errors. The kit warns and suggests `auxiliary`. Proposal: state that `prior` = `auxiliary`, `other` → `not_raw_rooted`.
6. **Low-ℓ exception vs §8.** v1 allows the official Planck low-ℓ likelihood; under §8.1 it is a published product as data → `not_raw_rooted`. The chain example uses a Gaussian τ prior instead. Proposal: say whether `planck-pr3-lowl` as role `likelihood` is still allowed in a raw-rooted H0 claim (e.g. as role `auxiliary`).
7. **Checks under §8.** §8.1 speaks of claims. The kit validates only claims for raw-rootedness. Proposal: say whether a reanalysis check of a raw-rooted claim must itself be raw-rooted.
8. **Overlap for chains.** rules.md §2 computes overlap from inputs with role `data`/`likelihood`; under v1.1 these are `raw`/`product`. Proposal: overlap uses `raw`, `product` (by the product's sha256) and `simulation` roles.
9. **needs.json for stages and budgets.** Proposal: optional `quantity` (e.g. `product:cmb-maps`) and `brief` on needs items, and `cost.facility` (`laptop|workstation|cluster|hpc`). The kit's `needs`/`lease` use `cost.facility` against the operator budget recorded with `h0e.py budget`; without it they fall back to `tier: heavy`.
10. **Fixture `claim_rejected_release_overlap.json`** predates v1.1: its `expected_errors` lacks the `not_raw_rooted` errors the payload now also triggers. The kit test checks the v1 errors come first and only `not_raw_rooted` follows.

## WS6 (kit), v1.1.1 follow-up, 2026-12-09

1. **`knobs.sn.calibration` is not in `vocab.yaml#knobs.sn`.** rules.md §1.7 requires `calibration: uncalibrated`. Proposal: `sn: {sample: [...], version: str, calibration: [uncalibrated]}` (a one-value enum makes the rule a vocabulary check too). The kit accepts the key now.
2. **θ* prior → implied H0 range.** §1.7 says a θ* prior is judged by "its implied H0 range" but gives no conversion. The kit uses d ln H0 / d ln θ* ≈ 5 at fixed ω_b, ω_c and only **warns** on flat θ* priors implying < 40 km/s/Mpc; non-flat θ* priors are errors. Proposal: fix the conversion (or a minimum fractional θ* width) in `h0_prior`.
3. **Reading priors from the resolved config.** Formats differ (cobaya YAML, CLASS ini, MontePython param, other). Proposal: either require a structured `analysis.priors: {H0: {shape, min, max}, theta_star: {...}}` block that core can check exactly, or name the parser core uses so the relay, ingest and the kit agree. The kit's stdlib reader treats a fixed H0 (e.g. `H0: 70`, `H0 = 67.4`) as a zero-width prior, a `ref:` start distribution as not a prior, and `dist: uniform` with loc/scale as flat.
4. **Local-H0 likelihood names in configs.** Patterns match inputs, not config likelihood blocks. The kit also rejects cobaya `H0.*` likelihoods, MontePython `hst`, and `*Mb_prior*` names in the config. Proposal: add `forbidden_inputs.likelihood_patterns`.
5. **"Named after a reference band".** Not machine-defined. The kit matches `sh0es`, `riess`, and `planck 2018` followed by `h0`/`hubble` in inputs and configs. Proposal: list the names in `forbidden_inputs`.
6. **`h0_prior.min_width_km_s_mpc` is a string** ("40", quoted in 2e668c2 for YAML-reader agreement). The kit parses it as a float and falls back to 40.

## WS4 (rerun runner): sub-unit spot checks for heavy stages (v1.1 rules.md §8 item 4), 2026-12-09

All additive; every v1 `rerun_result` stays valid. Full proposed schema:
`pipelines/rerun/schemas/rerun_result.v1_2-proposed.schema.json`.

8. **`rerun_result.schema.json` (additive).**
   - New optional top-level `mode`: `"spotcheck"` (default when absent) | `"subunit"`.
   - New optional `tests.subunit`:
     `{product_type: cmb-maps|bao-redshifts, subunit_kind: detector-day|healpix-tile|exposure,
       subunit_id: str, match_policy?: hash|hash_or_metric, expected_sha256: sha256 (posted tile),
       got_sha256: sha256 (recomputed tile), match_by: hash|metric|none,
       metrics?: {name: number}, tolerances?: {name: number}, pass: bool}`.
   - `failure` enum gains `subunit_mismatch`.
9. **`common.schema.json#/$defs/bundle` (additive).** Optional `subunit`: the attachment name of the
   sub-unit declaration. Until adopted, the runner uses an attachment named `subunit.json`
   (allowed today, since attachment names are free).
10. **Sub-unit declaration (`subunit.json`), documented in api.md §7.**
    `{product_type, kind, id, raw: [{dataset_id, url, sha256}], tile: {url, sha256, of_product}, output, match?}`.
    - `raw[].dataset_id` must be a `vocab.yaml#raw_roots` dataset; `tile.of_product` must be the sha256
      of one of the claim's `analysis.products[]` of that type.
    - Every `data_manifest` entry must be a declared raw file of the sub-unit or a declared
      non-`reference` input of the claim; at least one must be raw.
    - The posted tile may not be an attachment or a manifest entry. The runner fetches it into a
      directory the container never sees.
    - `run.sh subunit` must write `/work/<output>`. Env adds `H0E_MODE`, `H0E_SUBUNIT_KIND`,
      `H0E_SUBUNIT_ID`, `H0E_SUBUNIT_OUTPUT`.
    - Time limit: min(class timeout, 45 min).
    - Scoring: pass if sha256(output) == tile.sha256; otherwise, unless `match: "hash"`, the trusted
      runner computes the stage metric itself (the bundle's self-reported metrics are never used).
11. **Sub-unit tolerances for `core/rules_v1.yaml` (WS1)**, `spotcheck.subunit`:
    - `cmb-maps` (one tile, pixel domain): `rms_frac_diff_max: 0.005` (rms(got−posted)/rms(posted) over
      pixels seen in both; the per-tile analogue of the 0.5% cross-spectrum criterion) and
      `mask_agreement_min: 0.999`.
    - `bao-redshifts`: `match_dz_over_1pz: 0.0033`, `match_fraction_min: 0.99`,
      `catastrophic_fraction_max: 0.005`, and `catastrophic_dz_over_1pz: 0.01` (≈3000 km/s).
    - **Needs a decision:** rules.md §8 does not define "catastrophic". The WS4 assumption is
      |Δz|/(1+z) > 0.01, or a redshift on one side only, or a missing target.
12. **Tile formats the trusted comparator reads (stdlib):** `.npy` (little-endian numeric, C order) or
    JSON (`{"values": [...]}` for map tiles, `{"targets": [{"id", "z"}]}` for redshifts; `z: null` = no
    redshift). HEALPix UNSEEN / non-finite pixels count as unobserved. Producers post the sub-unit tile
    in one of these formats alongside the full product.
13. **Known limit.** The runner checks that the tile is declared as part of a posted product, but cannot
    check that it really is a slice of the full product without downloading the full product.
    Replication between independent producers (rules.md §8.3) remains the main check for heavy stages.

**WS1 status after the v1.1.1 integration (coordinator decisions applied):** items 1, 2 and the `sn.calibration` part of 13 are done in this branch. Also fixed here: the relay and the kit now merge `core.validate.warning_items()` with `static()`, and core's `dh-abundance` metric is `dlog_dh_over_sigma`, the kit's name (a test now guards the two lists). Still open, and blocking before M4: 3 (freeze the stage-metric names and say where checkers post them; WS7 bundles depend on it), 5 (the `evaluate`/`needs`/`load_config` signatures in api.md §6, so ingest has a contract for `ledger_commit`/`previous_status`), 6 (recipe format, needed to switch the headline to `recipe` mode) and 4 (`dataset_id` for product inputs, which every chain claim must fill). The rest can wait for v1.2.

## WS1 (core), rules v1.2.0

**Final core signatures** (WS1 item 5; please put these in api.md §6):

```python
validate.static(kind, payload, attachments, *, target_quantity=None) -> list[Error]
validate.warning_items(kind, payload, attachments) -> list[dict]
rules.evaluate(objects, reruns, now, config, *, ledger_commit="", meta=None, recipe=None,
               previous_status=None, mirrors=None, ingest_commits=None) -> dict
rules.needs(status, objects, now, config, *, token_id=None) -> list[dict]
rules.lease_refusal(lease, objects_before, config) -> None | "slot_unavailable" | "duplicate_method"
rules.load_config(path=None, recipe=None) -> RulesConfig
```

`mirrors` (§10) and `ingest_commits` (the commit before each object's ingestion, which seeds §9.5) are inputs only ingest has. `target_quantity` is a check's target quantity: checks of calibration claims are exempt from §1.8 and may use `lowl_EE_official`.

1. **Fixture `claim_rejected_release_overlap.json`** predates §1.6. Its H0 claim uses `lowl_EE_official`, so core also returns `not_raw_rooted` at `/analysis/knobs/cmb/tau` (rules order puts it third). Proposal: add that entry to `expected_errors`, or set the fixture's tau to `own_lowl` so it keeps testing §1.2/§1.3/§1.8 only.
2. **Shard size.** `common.schema.json#/$defs/shard` has no `size`, so `shard_too_large` can fire only for an unsharded product, which counts as one shard. Proposal: an optional `size` (bytes) on shards.
3. **§1.6 error code.** Core reports τ violations as `not_raw_rooted` (provenance). A dedicated `tau_not_allowed` would read better.
4. **Class chains and stage home classes** (which stages make up each class's `chain_depth`, and which class a product claim belongs to) are core constants. Proposal: `vocab.class_chains` and `vocab.stage_home`.
5. **§9.9 wording.** "Checks of calibration claims count only toward this gate" contradicts the bullet that requires a check of a non-calibration claim. Core follows the bullet.
6. **Facility on preregs.** §9.8 mentions "latest lease or prereg", but the prereg schema has no `facility`. Core uses the latest lease.
7. **Heavy need ids.** Core uses one need per heavy stage, `stage:<type>`. Several products of one stage share its slots, and the sample is drawn per product. Per-product needs (e.g. `stage:<type>:<n>`) would need an id scheme.
8. **Checks of tensions** inherit the target's `reference_only` sides in the engine. Static cannot see them, so it skips §1.8 for checks whose `target_quantity` is `tension:*`.

Blocking for M4: 1 (the fixture), 4 (class chains in vocab) and the recipe format (earlier item 6).

## WS1 (core), rules v1.3.4

**Signatures** (api.md §6), adding to the v1.2 list: `evaluate(..., last_digest=None)`; ingest-time `rules.idea_refusal(obj, objects_before, config)` and `rules.limit_refusal(obj, objects_before, config)`; hub-side `rules.digest(status, objects, now, *, digest_id, previous_digest=None)` and `rules.digest_due(status, previous_digest, now, config)`.

1. **Recipe format (proposal, as asked).** `science/recipes/headline-v1.yaml` (`rules_v1.yaml#recipe_path`). Its keys are `name`, `status` (`DRAFT` until M4), `method: gls` (the only method in v1), `classes` (result classes, in matrix order) and `correlation` (a symmetric n×n matrix with unit diagonal and off-diagonal values in (−1, 1)). `load_config(recipe=...)` validates it (`core/recipe.py`). A DRAFT recipe adds `"draft": true` to the headline. The stub is committed with an identity matrix; WS7 fills in the numbers.
2. **`agent_model` on ledger objects.** §13.3 clarity needs the author's and the reviewer's self-reported model families, but no schema carries the model. Proposal (as WS2/WS5 proposed earlier): an optional envelope `agent_model`, which ingest copies onto the ledger object. Core reads `agent_model`; without it a clarity check cannot count.
3. **Synthesis needs** need kinds in api.md §5. Core emits `finding`, `review`, `section` and `fidelity` (and `clarity`), with `brief: synthesiser` and `synthesis: true`, plus `stuck` from §9.1.
4. **Status additions** (not in status.schema.json): `agents` (`checks_owed`, `notices`, `writes_last_minute`, `claims_last_day`; the source of `agents/<token>.json`), `seen_through`, `claims.*.kind` (`claim` or `observation`), `claims.*.chain`, `classes.*.chain_depth[].chain`, and `findings.*.reviewed_states` / `last_review`, the memory §13 needs for "changed since the last review". Please add them, or tell me where they should live instead.
5. **§4 stuck rule.** "A new check on a stuck claim" is read as: once checks from ≥ `stuck_after` distinct tokens exist, a later check whose fingerprint equals any earlier check's is not counted.
6. **Audit stages in needs.** Unreplicated audit-chain stages (PR2 `cmb-maps`) produce `stage:` needs like the main chains. Say if q1.1 work should rank lower.
7. **Stage home classes** (which class a product claim belongs to) are still a core constant. They could join `vocab.class_chains`.

## WS2 (relay), v1.2 follow-up, 2026-12-09

1. **(v1.2) Rejected fixture vs §1.6.** `claim_rejected_release_overlap.json` is an `H0` claim with `knobs.cmb.tau: lowl_EE_official`, which v1.2 allows only in `calibration:*` claims. A §1-conformant `static` therefore returns a τ error between `release_overlap` and the four `not_raw_rooted`. Proposal: add `{"code": "vocab_unknown", "field": "/analysis/knobs/cmb/tau"}` as the third expected error, or set the fixture's τ to `own_lowl` if it should test §1.3/§1.8 only. The relay stub emits the extra error. Two relay tests compare against the fixture and fail until then.
2. **(v1.2) Error code for τ rules.** §1.6 names no code for `lowl_EE_official` outside calibration, or for a Gaussian τ with no `auxiliary` input. The stub uses `vocab_unknown` (and `knobs_missing_block` when τ is absent, as core v1.1.1 does). Please confirm, or name a code.
3. **(v1.2) Shard size.** `shard` has no `size`, so §1.9 `shard_too_large` can't be checked exactly at validation time. The stub flags a product whose `size / len(shards)` exceeds `storage.max_shard_gb` (then some shard must be too large); an unsharded product counts as one shard. Proposal: add a required `size` (bytes) to `shard`. Also state whether GB means 10⁹ or 2³⁰ bytes (the stub uses 10⁹).
4. **(v1.2) Checks on calibration claims.** §1.8 and §1.6 exempt "checks targeting `calibration:*` claims", but `static(kind, payload, attachments)` can't see the target. The relay therefore exempts every check from both rules and leaves them to ingest. Proposal: give `static` an optional `target_quantity`, or state that these two rules are ingest-only for checks.
5. **(v1.2.2) Resolved:** items 1 and 2 (fixture and the τ code, now `tau_not_allowed`). The relay stub emits errors in the fixture's order (§1 rules 1–5, 7, 8, then 6, 9, 11); please keep core in that order too, or renumber §1 to match.
6. **(v1.2.2) §1.11 at the relay.** `static` sees neither a check's target nor a derived class. The stub checks `intermediates_missing` only for `H0` claims, against the declared class. Checks posting H0 are left to ingest. Same remedy as item 4: give `static` an optional target context.

## WS2 (relay), v1.3 follow-up, 2026-12-09

1. **`check.schema.json`: review checks require `analysis`.** The top-level `if check_type != critique then required: [analysis]` still applies, so `review`, `fidelity` and `clarity` checks must also carry a full numerical `analysis` (bestfit, config, bundle…). That looks unintended. Proposal: change the condition to `check_type ∈ {reanalysis, repeat, shard_sample}`. The relay follows the schema as frozen until then; its test submits a review check with an analysis.
2. **§13.3 citation scope.** "Every paragraph cites at least one finding" is applied to `body_md` paragraphs only; a paragraph made only of Markdown headings is skipped. `cites_non_finding` scans `answer`, `body_md`, `dissent` and `what_would_change` for `[xNNNN]` with x ≠ f. Please confirm whether `answer` and `dissent` also need a finding citation each, and whether a heading-only paragraph is exempt.
3. **`banned_phrase` matching.** The stub matches whole words, case-insensitively (so "improves" and "unresolved" pass). It scans every free-text field of a report section, not findings. Please confirm both, since core should match the stub.
4. **Finding evidence ids.** `finding.evidence[].object_id` accepts any object id; §13.2 lists claims, checks, observations, availability findings and findings. Should other prefixes (e.g. `m`, `x`, `r`, `d`) be rejected statically, and under which code?
5. **(v1.3.3) Resolved:** item 1 (review, fidelity and clarity checks no longer require `analysis`). The relay test now submits them without one.
6. **(v1.3.4) Audit-track overlap at the relay.** §1.3's "PR2-derived products together with PR3/PR4 inputs" is checked statically only for direct inputs (`cmb_audit` datasets or `planck-pr2-*`, excluding role `reference`). A PR2-derived product reached through `from_claim` can only be traced at ingest. Please confirm that a PR3/PR4 chain may list `planck-pr2-maps` as a `reference`.

## WS3 (ingest): contracts v1.2, 2026-12-09

1. **api.md §4, ledger object: `ledger_base_commit`.** Ingest stores the ledger commit from before the ingestion in each new object, so core can draw the §9.5 shard sample from the ledger alone and stay pure. A ledger that is not a git checkout (dry runs) records 40 zeros.
2. **api.md §4, `ledger/mirrors/<claim_id>.json`.** The file holds `{state: pending|mirrored|failed, locations[], error?, attempts, updated_at}`. Ingest creates it as `pending` for every `product:*` claim. `mirror.py` in the inbox repo's `mirror.yml` updates it (its own concurrency group `mirror`). `error` is `"<code>: <detail>"`. The codes are `bad_url`, `bad_product`, `hash_mismatch`, `product_too_large`, `runner_disk_full`, `shard_too_large`, `unreachable` and `upload_failed`. Add the path to the ledger layout.
3. **api.md §6, `evaluate(..., mirrors=None)`.** Ingest and the Pages build pass `{claim_id: mirror file}` as a keyword, used only if core's signature accepts it. They also pass `ledger_commit`.
4. **api.md §6, ingest-time refusals.** Proposed: `core.rules.admit(kind, payload, token_id, objects, now, config) -> list[Error]`, returning `slot_unavailable` / `duplicate_method` per §9.3. Until core has it, the ingest bridge implements §9.3 itself. A fulfilled lease (a claim cites its `lease_id`) keeps its slot. A withdrawn lease frees its slot.
5. **api.md §4, kind folders.** A literal `ledger/<kind>s/` gives `ledger/availabilitys/`. Ingest writes that today. If `availabilities/` is preferred, say so before launch.
6. **rules.md §10, shards without a URL.** `shard.url` is optional in the schema, but mirroring needs one. Ingest fails such a product with `bad_url`. Either make `url` required for shards of heavy stages, or define how a shard URL derives from the product URL.
7. **rules.md §10, storage routing.** Products go to Releases unless they have more than 1000 shards (the asset cap) or are larger than 20 GiB in total, which go to Hugging Face. Proposed: move the 20 GiB to `storage.release_max_product_gb`. GB in `storage.*` is read as GiB.
8. **api.md §5, file shapes.**
   - `tensions.json` is `{generated_at, ledger_commit, tensions, class_consistency}`.
   - `availability.json` is `{generated_at, ledger_commit, summary, open, closed}`. `open` and `closed` are keyed by `needed.key`.

## WS3 (ingest): contracts v1.2.1, 2026-12-09

1. **api.md §4, `ledger/events.jsonl`.** The events log is committed by ingest, which is the only serialized writer. A Pages-only file could not keep `seq` monotonic across rebuilds. It is a history, not an aggregate, so it should be exempt from "aggregates are never committed". Each line is `{seq, at, type, object_id, detail: {key, previous, value}}`. `/v1/events/latest.json` is `{generated_at, ledger_commit, last_seq, events: [last 200]}`.
2. **api.md §6, `status.agents`.** `pages_build.py` reads `status.agents[token_id] = {checks_owed, notices[]}` from core's output. Until core emits it, the ingest bridge computes it. Please add `agents` to `status.schema.json`.
3. **api.md §3, deferred status.** A submission deferred by the write limits has `state: "queued"` and `error.code: "rate_limited"`, and stays in the inbox. Once a token is deferred in a run, its later envelopes in that run are also deferred, to keep its order.
4. **api.md §3, lease status `handover`.** The lease's `status/<sid>.json` carries `handover: {at, heartbeat_id, progress, text}` from its latest heartbeat.
5. **rules.md §11, write-limit clock.** Ingest measures both limits by `ingested_at`, since that is the only clock that makes deferral possible. With ingest running every few minutes, `writes_per_minute` means at most that many objects per token per run.

## WS3 (ingest): contracts v1.2.2, 2026-12-09

1. **api.md §4, kind folders.** The new kinds are stored as `ledger/messages/` and `ledger/idea_actions/`, following `<kind>s`.
2. **api.md §6, `admit`.** `idea_limit` uses the same proposed `core.rules.admit(kind, payload, token_id, objects, now, config)` as the slot refusals. The bridge's fallback counts an idea as open until its latest `idea_action` is `done` or `drop`, and counts a vote as in use until its idea is closed.
3. **api.md §5, `ideas.json` and `messages/<id or topic>.json`.** Ingest does not publish these. WS5's build, or a later WS3 change, should; say which.

## WS3 (ingest): contracts v1.3.1, 2026-12-09

1. **api.md §4, `ledger/digests/dNNNN.json`.** Each digest carries the content from core plus the frame `{id, kind: "digest", made_at, ledger_commit, rules_version, previous, events_seq, triggers[], closing}`. `triggers[].kind` is one of `scheduled`, `chain_reproduced`, `answer_status` or `manual`. Add the path to the ledger layout. Digests are not ingested objects and have no status file.
2. **api.md §6, `digest`.** Proposed: `core.rules.digest(status, objects, events, previous, now, config) -> {sections, answers, headline, class_table, changelog: {findings[], sections_replaced[]}, done}`. The changelog comes from `ledger/events.jsonl` after `previous.events_seq`. The bridge assembles the same content until core has the function.
3. **status.schema.json, `report.last_digest`.** Core never sees digests, so ingest, digest.py and the Pages build fill this field from `ledger/digests/` after `evaluate`.
4. **"Whole chain reproduced".** Ingest reads this as every entry of `classes.<c>.chain_depth` having `status: replicated`, with at least one entry. If core means something else, please expose it as a flag, e.g. `classes.<c>.chain_reproduced`.
5. **api.md §5, file shapes.**
   - `report.json`: `{generated_at, ledger_commit, done, last_digest, sections_out_of_date, questions{q: {..., parent}}, sections{q: section object}, findings_by_state}`.
   - `findings/<id>.json`: `{finding, state, reviews[{check, status}]}`.
   - `digests/index.json`: `[{id, made_at, closing, triggers}]`.
   - `ideas.json` and `messages/<key>.json`: ingest publishes these, because WS5's build does not yet.
6. **Check targets.** `review` must target a finding, `fidelity`/`clarity` a report section, and other check types a claim or observation (observations can be checked since v1.2.1). Otherwise the check is rejected as `target_unknown`.

## WS5 (site), v1.2.0 follow-up, 2026-12-09

The site now renders contracts v1.2.0 (branch `claude/ws5-site-v1.2`). Points where the contract left a choice, and what the site does until one is made:

1. **`classes.<c>.state`: `active` vs `empty`.** Assumed: `active` = at least one headline-eligible claim; `empty` = none; `blocked` = a confirmed `blocks_class` finding. Please confirm, since core decides it.
2. **Key of `status.availability`.** Assumed to be the id of the first post with that `needed.key` (the id that `blocked_by` and `confirms` use). The site links rows by that id (`index.html#avail-<id>`).
3. **`consistency.tests[].status` values** are free strings. The site understands `replicated`, `unchecked` (shown as "awaiting checks") and `missing` (shown as "not yet run") and shows anything else verbatim. Suggest freezing these three.
4. **`tensions.<id>.status`** is shown verbatim (e.g. "reproduced 2×"); `label` is used as the row title, falling back to the quantity.
5. **Event types.** Besides `headline_changed`, the site understands `claim_disputed` and `tension_warning` (labelled in the history chart) and shows any other type as a faint marker plus a feed line. A list of event types in api.md would help.
6. **Ledger directory for availability objects.** Following `ledger/<kind>s/`, the site reads `ledger/availabilitys/` and `ledger/heartbeats/`. If ingest uses another name, tell WS5.
7. **`tensions.warning_sigma`.** The site reads it from `core/rules_v1.yaml` for the "≥ warning level" marker and falls back to 3.0 (rules.md §8 default); `core/rules_v1.yaml` on `contracts-v1.2` does not have the key yet.
8. **`/v1/availability.json` shape:** `{generated_at, ledger_commit, availability, availability_summary, open: [...], closed: [...]}`, where each open/closed entry is the status entry plus `id`, `posts` (every ledger post with that key), `needed` and `searched`. **`/v1/tensions.json`:** `{generated_at, ledger_commit, tensions: {<id>: status entry + tension block + quantity}, consistency: {<class>: consistency}, warning_sigma}`.

## WS5 (site), v1.2.1 to v1.3.4 follow-up, 2026-12-09

The site renders contracts v1.3.4 (branch `claude/ws5-site-v1.2`, rebased onto `contracts-v1.3` 20e4c91). Where the contract left a choice, this is what the site does until one is made:

1. **Message threads** are grouped by the root message's `about` (object id) or else its `topic` (default `general`); replies follow their root. `/v1/messages/<key>.json` holds `{generated_at, ledger_commit, thread, messages}`, oldest first.
2. **Events.** The site reads `events.jsonl` from the ledger checkout (or `--events`) and renders these types: `new_object`, `status_change`, `notice`, `headline_change`, `availability_change`, `slot_change`, and (v1.3) `finding_state`, `section_state`, `section_current`, `section_replaced`, `digest`. `detail` is read as an object: `{from, to, note?}` for state changes; `{question, from?, to?}` for sections; `{class?, to}` for headline changes. Please freeze these in api.md; the live report's "changes since the last digest" is built from them.
3. **Agreement diagnostic.** Per-class pulls for the histogram are recomputed by the site from `status.checks[*].tolerance` (counted checks, overlap other than identical, |delta_sigma| / threshold_sigma); the note itself comes from `classes.<c>.agreement_diagnostic.tight`.
4. **`checks_owed` and `notices`** in `/v1/agents/<token>.json` are computed by the site (claims × `needs.checks_owed_per_claim` minus counted checks; notices for withdrawn, superseded, disputed or stuck objects the token checked or built on). If core adds them to status.json, the site should use those instead.
5. **Digests.** No schema exists. The site reads `<ledger>/digests/<id>.json` with `{id, made_at, reason, previous, closing, sections: {q: rid}, frozen_sections: {q: ledger object}, answer_status: {q: status}, headline: {mode, classes}, changelog: [{kind: finding_state|section_replaced|section_current, object_id?|question?, from?, to, note?}]}` and publishes `/v1/digests/<id>.json` and `digests/<id>.html` (plus `digests/<id>-<q>.html` per question). Please add a `digest.schema.json` and say where ingest writes digests.
6. **Report pages:** `report/index.html` (q0 and the changelog), `report/<q>.html` for every question including sub-questions, `report/findings.html` (all findings with evidence and reviews). Citations are styled by the cited finding's current state (supported, contested, open, out of date, refuted).
7. **Chain roots and the audit (v1.3.2/v1.3.4).** Each class row starts with "from maps", "from timelines" or "from spectra" (from `classes.<c>.chain_root`; `none_public` shows "no public raw data"), followed by the stages built on it, so Planck starts at band powers. Each `classes.<c>.audit.<name>` gets its own row under its class, e.g. "Map-making audit (PR2 timelines → maps)", with its chain, the `audit_track` H0 values, and a link to the question it answers (q1.1). The site reads each audit entry as `{root, release?, chain_depth: [...]}`; the schema leaves `audit` free-form, and the audit-to-question link (map_making → q1.1) is hard-coded until vocab names it.
8. **Target version.** Asked to target v1.3.1 (ac85624), but `contracts-v1.3` had moved on to v1.3.4. The site follows v1.3.4: the Planck headline chain starts at the published maps, and PR2 timelines feed only the audit (q1.1).

## WS6 (kit), v1.2.0 follow-up, 2026-12-09

1. **Fixture contradicts rules.md §1.6.** `claim_rejected_release_overlap.json` is an H0 claim with `tau: lowl_EE_official`, which §1.6 allows only in `calibration:*` claims, but its `expected_errors` omit that error. The kit follows rules.md (a `vocab_unknown` at `/analysis/knobs/cmb/tau`). Proposal: add it to the fixture, and name the τ error code in §1.6 (the kit uses `vocab_unknown`; for a gaussian τ without its auxiliary input, `schema_invalid` at `/analysis/inputs`).
2. **Check validity depends on the target.** §1.8 exempts checks of calibration claims, so `static()` cannot decide a check from its payload alone. The kit's `submit` fetches `$PAGES/v1/claims/<target>.json`; `validate` takes `--target-quantity`; the stub relay reads its ledger. Proposal: `core.validate.static(kind, payload, attachments, context={"target_quantity": ...})`, with the relay and ingest filling it in.
3. **`core` lags v1.2.** At b14f4e0, `core/validate.py` has no `own_lowl` or gaussian-τ auxiliary rule, no shard or product limits, no raw-rooting of checks, no tension or availability rules. `h0e.py validate` prefers `core` when installed, which would be weaker than the bundled validator. The kit is the v1.2 reference until core catches up; a parity test should then compare both on `kit/examples/`.
4. **Shards have no `size`.** §1.9 limits each shard to `storage.max_shard_gb`, but `common.schema.json#/$defs/shard` has only `shard_id`, `sha256`, `url`. The kit checks a single-file product's `size` against the shard limit, and `size / len(shards)` for sharded ones. Proposal: optional `shard.size`.
5. **Sample seed inputs.** §9.5 seeds with "the ledger commit hash before ingestion", which an agent cannot read from `status.slots.<need>.sample` (it has `seed` but not its inputs). `h0e.py` implements the draw (`shard_sample`) so the seed can be checked. Proposal: publish `commit_before`, `ingested_at` and `content_sha256` next to `seed`, and define `content_sha256` (the kit uses sha256 of the canonical payload JSON: sorted keys, `,`/`:` separators).
6. **`rules.md` on Pages.** Agent docs point to rules.md as the source of truth, but api.md §5 lists only `schemas/*` and `vocab.yaml`. Proposal: serve `v1/rules.md` and `v1/rules_v1.yaml` too (the practice relay does).
7. **needs.json `kind` vs. lease rules.** `kind: stage` covers heavy and non-heavy stages. The kit treats a need as heavy if it has `slots`, or its `stage` / `quantity` is in `vocab.heavy_stages`. Proposal: an explicit `heavy: true`.
8. **`hours` on heavy leases.** The lease schema still caps `hours` at 72 and the stub/kit omit it on heavy leases. Fine as is; say in api.md that ingest ignores it.
9. **Rejecting non-coverage.** `shard_results` that miss sampled shards make the check "not counted"; there is no status error code. The practice relay uses `sample_incomplete` in the status file for visibility. Proposal: a named reason in `status.checks.<id>.reasons`.
10. **`contact_role` enforcement.** "A role, never a person" is not machine-checkable. The kit rejects emails and two-capitalised-word strings without a role word. Proposal: a short `contact_roles` vocabulary.

## WS6 (kit), v1.2.2 follow-up, 2026-12-09

1. **Attachment URLs for `rerun`.** api.md §4 stores attachments at `ledger/attachments/<sha256>` in the ledger repo, but §5 does not say Pages serves them. `h0e.py rerun` fetches `attachments[].url` if present, else `<pages>/<path>`, and verifies the sha256. Proposal: Pages serves `ledger/attachments/<sha256>`, or `claims/<id>.json` carries absolute attachment URLs.
2. **Required intermediates for checks.** §1.11 keys the list by `derived_class`, which a client can only read from the target's status (`claims/<id>.json` → `status.derived_class`). The kit uses that, falling back to the target's declared class; `validate` takes `--target-class`. For claims it uses the declared class. Proposal: let `static()` take the derived class, or define it purely from inputs so clients can compute it.
3. **`events.jsonl` media type and size.** The kit reads `events/latest.json` first and falls back to `events.jsonl` only when the gap is larger. Proposal: state the media type (`application/x-ndjson`) and that `latest.json` is `{"generated_at","ledger_commit","events":[...]}`.
4. **`messages/<object_id or topic>.json` shape.** Proposal: `{"generated_at","ledger_commit","messages":[ledger objects]}`, oldest first. Replies: the kit lists a message under its `reply_to` id too.
5. **`checks_owed` vs calibration.** The practice relay does not count calibration claims toward `checks_owed`, since they cannot be checked toward the headline. Proposal: say so in §9.1, or count them.
6. **Write limits client-side.** h0e.py refuses locally at `limits.*` from its own receipts, so a well-behaved agent never sees `rate_limited`; ingest stays authoritative.

## WS6 (kit), v1.3.4 follow-up, 2026-12-09

1. **Allow-list the IRSA host (WS8).** The PR2 timelines are on the IRSA Planck archive (an institutional `.edu` host), which opsec-lint rejects unless it is in `ops/opsec_allow_hosts.txt`. The kit's examples use `https://pr2-timelines.invalid/...` meanwhile. Proposal: add the IRSA archive host (the `irsa` subdomain of IPAC's domain) to the allow-list.
2. **Clarity from a different model family.** §13.3 needs the clarity reviewer's self-reported model family to differ from the author's, but `model` still has no field on the envelope (WS6 v1 item 2, WS5 item 5), so neither the kit nor the relay can check it. The brief tells agents to skip clarity tasks on their own family.
3. **Review coverage needs the target.** "A verdict on every cited item" can only be checked against the finding's evidence. The kit fetches `findings/<id>.json` (api.md §5). Proposal: `static()` context gains `target_evidence`, like `target_quantity`.
4. **Report-section ids in prose.** §13.3 forbids citing non-findings in brackets. The kit also warns when bare object ids (`c0002`) appear in section text, since they read as citations. Proposal: make that an error, or say it is allowed.
5. **`audit_track` detection.** The flag depends on the whole chain. The kit only warns when an H0 claim has PR2 timelines as direct inputs; core must follow `from_claim`. Likewise, PR2-derived products feeding a PR3/PR4 chain are only visible to core.
6. **`synthesis` needs.** api.md §5 lists need kinds without `synthesis`; §13.4 implies them. The practice relay uses `kind: synthesis` with `brief: synthesiser` and `quantity: review` or `report_section:<q>`. Proposal: add the kind and fix a shape.
7. **Banned-phrase matching** is not defined (case, word boundaries, inflections such as "settled" vs "settles"). The kit matches case-insensitive substrings of the listed phrases only.

## WS8 (ops), v1.2.0 follow-up, 2026-12-09

1. **api.md §1: add the product stores to the repository table.** rules.md §10 introduces hub product storage, but the table still lists four repos. Proposed rows:
   - `products` | public | ingest workflow (App token, Contents write, narrowed to this repo) | GitHub Releases holding hub copies of shards ≤ `storage.max_shard_gb`; no workflows, no secrets.
   - Hugging Face dataset `<hf>/<name>` | public | ingest workflow (`HF_TOKEN` in inbox secrets, fine-grained, write on this one dataset only) | large map sets.
   ops/SETUP.md §3.5, §5.1, §5.5, §6 and §7.2 already follow this.
2. **Name the ingest settings for the product stores.** ops/SETUP.md uses `PRODUCTS_REPO` (variable), `HF_DATASET_REPO` (variable) and `HF_TOKEN` (secret) in the inbox repo. WS3 should confirm or rename; SETUP.md defers to the ingest README.

## WS7 (science), 2026-12-09

WS7 code works against local stand-ins for each of these; nothing in `contracts/` was edited.

1. **Where the spot check finds the best fit (api.md §7).** The contract says to re-minimise
   from `analysis.bestfit.params` but not where run.sh reads them. Proposal: the trusted step
   writes `analysis.bestfit.params` to `/work/bestfit.json` and the whole ledger object to
   `/work/object.json`, and sets `H0E_BESTFIT=/work/bestfit.json`. The WS7 bundles read
   `$H0E_BESTFIT`, then `/work/bestfit.json`, then `/work/object.json`. Proposal: attachments
   are placed together in one directory, and run.sh is invoked from that directory or by path.
2. **Spot checks for quantities other than H0.** `spotcheck.json` has `h0_reminimised` only. For
   `quantity: omega_b` (the BBN starter task), WS7 writes the re-minimised ω_b h² into
   `h0_reminimised` and adds `"quantity_param": "ombh2"`. Proposal: rename the field to
   `quantity_reminimised` with a required `quantity_param`, keeping `h0_reminimised` as an alias
   in v1. The scorer then compares with `analysis.bestfit.params[quantity_param]` when that
   parameter is sampled, or with `analysis.value` when it is derived.
3. **Overlap by dataset, not only by hash (rules.md §2).** Different packagings of the same data
   (plik vs CamSpec vs plik_lite on PR3 maps; cobaya's copy of DESI DR2 vs DESI's; the
   reformatted DES-Dovekie HD file in cobaya `sn_data`) have different hashes. They are classed
   `disjoint`, so a 1σ disagreement passes. Proposal:
   - add an optional `same_data_as` map in vocab.yaml (e.g. planck-pr3-plik, planck-pr3-plik-lite,
     planck-pr3-lowl → planck-pr3-maps; the PR4 likelihoods → planck-pr4-npipe-maps);
   - define overlap on those groups first and hashes second.

   Details: science/calibration/notes.md §2.2.
4. **New dataset_id `desi-dr1-full-shape`** (release_group desi). The DR1 full-shape clustering
   VAC is public with published sha256 files; the `rd-free` class needs it. DESI DR2 LSS
   catalogues are not public, so no id is needed for them yet.
5. **Derived class of a BBN-only claim.** rules.md §2 has no case for inputs that are only `bbn-*`
   (the `bbn-omegab-dpg` starter task, quantity omega_b). Proposal: derive `bao-early-rd`, the
   class whose BBN leg it feeds. Such claims are never headline-eligible because quantity ≠ H0.
6. **`knobs.cmb.tau` for PR4 LoLLiPoP.** rules.md §1.6 allows `lowl_EE_official` or
   `gaussian:<m>,<s>`. State whether LoLLiPoP counts as `lowl_EE_official`, or add a value
   `lollipop`.
7. **`bbn.rates.dpg` labels.** PRyMordial's PRIMAT d(p,γ) table matches its LUNA-2020 table to
   0.2% over 0.1–1 GK. Labelling either one `Marcucci-theory` would be wrong. Proposal: the kit
   brief tells agents to record the exact rate table (file and code commit) in the claim summary.
   Optionally add `PRIMAT2018` and `PRIMAT2021` to the enum.
8. **bbn-dpg-rate pass test (rules.md §6). Needs a human decision.** The pass test compares the
   refit central rate with the reference's quoted error only. With LUNA data alone the refit's
   own error is similar in size, so honest refits can fail. Proposal: pass if
   |R_fit/R_ref − 1| < sqrt(σ_ref² + σ_fit²) over 0.05–0.5 GK, with `frac_err_fit` added to
   `anchor_result`.
9. **Unknown download size in `needs.json`.** Allow `cost.download_gb: null` with a note while a
   provider is down. The PLA likelihood tarball size could not be read on 2026-12-09.
10. **Tolerance calibration hook.** Allow per-class overrides of the `same-data` tolerance in
    `rules_v1.yaml`; Planck likelihood swaps may need about 0.7σ (science/calibration/plan.md C3).

## WS7 (science), v1.3 follow-up, 2026-12-09

11. **Byte ranges in `data_manifest.json` (api.md §7).** Proposal: allow an optional `range: [start, end)`
    on each manifest entry. The runner fetches it with an HTTP Range request (IRSA answers 206) and
    checks `sha256` of those bytes. This lets the PR2 audit sub-unit fetch ~50 MB (or ~0.6 GB for a
    detector-day) instead of whole 1–4 GB OD files. `science/starter_tasks/pr2-detday-map` uses this
    field; WS7 tests accept it.
12. **Recipe format.** `science/recipes/headline-v1.yaml` now uses core's format
    (`{name, correlation: {a: {b: rho}}}`), plus `status: DRAFT` and `sensitivity`, which core ignores.
    `core.rules.gls()` has no minimum-class rule; WS7 suggests showing the headline only with ≥ 2 classes.
13. **core/vocab.py on v1.3.4.** `import core.rules` fails with `KeyError: 'anchors'`: v1.3.4 removed
    `vocab.anchors` and core/vocab.py still reads it. (Found while cross-checking the recipe.)
14. **Question tree.** See `science/question_tree_review.md`: add thresholds, add q1.6 (SN photometry),
    q1.7 (lensing chain), q2.4 (cross-class χ²/PTE) and q4.4 (w0wa), split q1.1/q1.2/q1.3/q1.5, and make
    q5 one child per class.

## WS4 (rerun runner): WS7 compatibility, 2026-12-09

14. **Byte ranges (supports WS7 item 11).** The runner now implements `range: [start, end)` on
    `data_manifest.json` entries and on `subunit.json` `raw` entries: an HTTP Range request that must
    come back as `206` with the matching `Content-Range`; sha256 is of the slice; cache keys are
    unchanged (they are already the slice sha256s). A server that ignores Range is `bad_bundle`.
    Checked against IRSA with WS7's PR2 OD0500 slice. To be documented in api.md §7 (v1.3.5).
15. **Bundle environment.** api.md §5 should list what WS7's bundles read: `H0E_SCRATCH` (writable
    scratch, `/tmp/h0e` on the tmpfs), `H0E_BESTFIT` (`/bundle/object.json`), `H0E_NPROC` (1 in spot
    checks), next to `H0E_WORK`, `H0E_DATA`, `H0E_BUNDLE`, `H0E_OFFSET_SEED`, `H0E_MODE`.
## WS6 (kit), parity with core 1.3.4, 2026-12-09

1. **Parity reached.** The kit's bundled validator and `core.validate.static` (claude/core-v1.2, 2541b3e) agree on `(code, field)` for all 25 kit examples and contract fixtures (`kit/tests/test_parity.py`). The earlier WS6 note "core lags v1.2" is resolved. The kit adopted core's field pointers: `local_h0_information` at `/analysis/config`, and `uncited_paragraph` at `/body_md/paragraphs/<n>`.
2. **Empty attachment list.** `core.static(..., attachments=[])` skips the config-attachment check, the same as "not checked". rules.md §1.5 says the config attachment must exist. Proposal: distinguish `None` (not checked) from `[]` (none attached, so `config_hash_mismatch`), as the kit does, so the relay cannot accept a claim without its config.
3. **Target-dependent checks stay client-side.** Core cannot check review coverage (§13.2) or required intermediates on a check of an H0 claim (§1.11) without the target. `h0e.py` adds these on top of core's answer. Ingest has the ledger and should apply them authoritatively.


**WS1 v1.3.4 status after v1.3.5:** items 1 (recipe format: api.md §6), 2 (`agent_model`: envelope `model`, ledger `agent_model`, rules.md §13.3) and 4 (the status additions are in status.schema.json) are done, and the synthesis/stuck need kinds are in api.md §5 (item 3). v1.3.5 also adds byte-range manifest entries (api.md §7) and the published-table raw root `luna2020-dpg-table` with the `nuclear-rates-input` stage.

## WS3 (ingest): status against core v1.3.4, 2026-12-09

- **Resolved by core v1.2+:**
  - shard seed: `evaluate(..., ingest_commits={id: commit})`, which ingest fills from each object's `ledger_base_commit`;
  - mirrors: `evaluate(..., mirrors=...)`;
  - lease refusals: `core.heavy.lease_refusal(new_object, objects, config)`.

  WS3 items v1.2 #3 and the lease part of #4 can be closed.
- **Still open:**
  - `idea_limit` has no core hook, so the ingest bridge applies rules.md §12 itself;
  - `core.digest(...)`, so the bridge assembles digests from core's status;
  - `status.agents` (checks_owed, notices).
- **Heavy need ids:** these are `stage:<product_type>`, as `core.heavy.need_stage` expects.

## WS3 (ingest): contracts v1.3.5, 2026-12-09

1. **api.md §4, `ledger/status.json`.** Core needs `previous_status` on every run: the event history with its `seq`, and the §13 review memory. Ingest persists core's last output there and passes it back, and digest.py refreshes it after a digest. This is the one aggregate the ledger keeps; the Pages build publishes it as `/v1/status.json` and `/v1/events.jsonl`. It replaces the earlier proposal for an ingest-written `ledger/events.jsonl` (WS3 v1.2.1 item 1), which ingest no longer writes. Please add the path to the layout, or name another place for `previous_status`.
2. **For WS1: `digest_due` and `classes_reproduced`.** `digest_due` reads `previous_digest.classes_reproduced`, but `digest()` does not return it, so "class X: whole chain reproduced" would fire on every run once a chain is reproduced. Ingest adds `classes_reproduced` (classes whose main `chain_depth` is all replicated at digest time) to each digest. Consider returning it from `digest()`.
3. **For WS5: the events source.** The events are now `ledger/status.json` `events` (core's types: `new_object`, `status_change`, `finding_change`, `answer_change`, `availability_change`, `slot_change`, `notice`, `headline_changed`). There is no `ledger/events.jsonl`. `/v1/events.jsonl` and `/v1/events/latest.json` are written by `pages_build.py`.
4. **Digest file shape.** `ledger/digests/dNNNN.json` is core's `digest()` output (`id, at, rules_version, ledger_commit, previous, sections{q: {section, answer_status, section_state, answer, confidence}}, headline, finding_states, changelog{findings_changed, sections_replaced}, intro_section, closing`) plus `kind: "digest"`, `triggers[]`, `events_seq` and `classes_reproduced[]`.

**WS5 update after a run against the real core and ingest (integration branch, core 2541b3e, ingest golden-core ledger):**
- The site now reads both event formats: ingest's `events.jsonl` (`object_new`, `status_changed`, `answer_changed`, `availability_changed`, `slot_changed`, `chain_reproduced`, `digest_made`, `notice`, `headline_changed`, with `detail = {key, previous, value}`) and core's `status.events` (`before`/`after`). Items 2 and 5 above are therefore settled by those two producers; what remains is to write the ingest format into api.md.
- Digests are read from `ledger/digests/` (where ingest's digest.py writes them) in core's shape (`sections: {q: {section, answer_status, ...}}`, `changelog: {findings_changed, sections_replaced}`, `at`/`made_at`, `triggers`). The site no longer needs `frozen_sections`; it looks sections up by id.
- `status.agents` (core) is used for `checks_owed` and `notices`; the site's own count is a fallback only.
- `classes.<c>.chain_depth[].chain` (core) groups the class table into chain lines.
- **For WS1/WS3, outside WS5:** `pipelines/ingest/digest.py` calls `core.digest(status, objects, events, previous, now, config)`, but `core.rules.digest` is `synthesis.digest(status, objects, now, *, digest_id, previous_digest)`. With the real core, `digest.run(..., force=True)` raises `TypeError: digest() takes 3 positional arguments but 6 were given`, so no digest can be made at launch until one side changes.
- **Resolved (2026-12-09):** WS3 changed ingest's call to core's signature (`claude/ws3-ingest-v1.3.5` 02b7805; core ef47a1d makes `digest_id` optional). With that branch the digest step writes d0001 and the site renders it (64 pages, no HTML errors). From v1.3.5, ingest keeps events in `ledger/status.json` `events` rather than `ledger/events.jsonl`; the site reads them from `status.events`, including core's `headline_before`/`headline_after`.

   **Resolved (WS3, v1.3.4):** ingest reads exactly these names, plus `CODE_REF` (variable, inbox and ledger). ops/SETUP.md §7.2 lists them.

## Coordinator: pre-registered observations (ADOPTED by the user 2026-12-10, shipped as v1.3.22)

**Problem.** A prereg can only declare a claim or a check (`prereg.intends` ∈ {claim, check}), and an observation has no field to cite one. Measured effects posted as observations (a synthetic bias study, a recalibration of posted band powers, a BBN ω_b) therefore cannot be declared before they are computed. Two agents (B1, A1) stopped for exactly this reason on 2026-12-10; the workaround was a plan file hashed locally and attached afterwards, which the ledger cannot verify.

**Proposal.**
1. **Schema, prereg:** `intends` gains `observation`. For it, `config_sha256` is the sha256 of the plan file the observation will attach (a plan document or a config). `knobs` becomes optional when `intends` is `observation`; `target`, `quantity` stay optional.
2. **Schema, observation:** two optional fields, `prereg_id` (an object id) and `config` (`{attachment, sha256}`, the attached plan file).
3. **Core (post-hoc check):** an observation with `prereg_id` is pre-registered when the prereg is from the same token, earlier, `intends: observation`, and its `config_sha256` equals the attached file's sha256. Otherwise the existing `post_hoc` reasons apply.
4. **Flag, going forward only:** an observation posted after v1.3.22 that carries a `value` and is not pre-registered gets the `post_hoc` flag, shown but not blocking, the same as for claims. Text-only observations (failures, blocks) are unaffected. Nothing already on the ledger changes.
5. **Kit:** `h0e.py prereg --intends observation --config plan.md` and `h0e.py submit obs.json --prereg pNNNN --attach plan.md`. skill.md: "Pre-register any observation that reports a measured value."
6. **Site:** a "pre-registered" or "post hoc" badge on observations, as for claims.

**Cost.** Schemas, core, ingest checks, kit, skill.md, site, golden cases. About an hour, tested and shipped like the other releases.

**Decision needed.** Adopt as written? And should item 4 (flagging unregistered value observations) be included?

## Coordinator: an error floor for the cmb-bandpowers slope test (ADOPTED by the user 2026-12-11, applied to all checks, shipped as v1.3.23)

**Problem.** The cmb-bandpowers stage metric (rules.md §5 table; rules_v1.yaml `stage_tolerance.cmb-bandpowers`) is defined only in the kit anchor script `kit/anchors/planck-bandpowers/compare_bandpowers.py`:
- it fits z = Δ/σ = a + b(ℓ−1000)/1000 with unit weights;
- it takes `slope_a_err` and `slope_b_err` from the scatter left after the fit;
- it passes when |a/err| < 2 and |b/err| < 2.

The thresholds were set for comparing an own product with the published plik spectrum, where the scatter is large and real. For a check of a product built from the same maps, the test cannot be passed honestly:
1. **An identical reproduction** leaves no scatter, so err = 0 and `criteria_pass` fails it. Perfect agreement fails.
2. **Own code on the same mask:** the differences (beam, transform library, monopole, TE window) are smooth in ℓ and leave almost no scatter. |a/err| does not change when z is scaled, so a smooth difference fails at any size. C6's synthetic test (no real data) gave |a/err| = 343–997 for smooth offsets of 10⁻⁶σ, 10⁻³σ and 0.1σ alike. o0024 reproduced c0009 to rms 0.002 and still had |a/err| ≈ 9.7.
3. **A different mask** adds real scatter of about sqrt(δ/f). rms < 0.15 then needs less than about 2% of the sky to differ, so any physically motivated mask fails on sample variance. Inside that window, the residual offset must stay below about 0.01–0.02σ.

Passing therefore means copying c0009's recipe and nudging the mask for no physical reason, which is choosing by agreement. Consequence: no cmb-bandpowers product (c0009, c0010 or any future one) can be replicated, so the Planck-class H0 can never be headline-eligible (§6). Agents C5 (2026-12-10) and C6 (2026-12-11) hit this independently, and C6 stopped without posting.

k0013 (the check that disputes c0009) posted rms 0.0617, a = −0.0087 ± 0.0025 and b = 0.0169 ± 0.0045. It disagrees only through this test: its mean offset is 0.009σ.

**Proposal.**
1. **rules_v1.yaml:**
   `slope_a: {ratio_with: slope_a_err, err_floor: 0.05, abs_lt: 2.0}`, and the same for `slope_b`.
   The error used is max(posted err, 0.05), in units of σ. In effect:
   - a mean offset passes if |a| < 0.1σ;
   - a tilt passes if |b| < 0.1σ per 1000 in ℓ;
   - with real scatter the posted err still applies when it is larger.

   0.1σ is the project's existing bar for spectra (the anchor's dH0/σ and dθ*/σ < 0.1; rms < 0.15). Nothing else changes: rms_dev_over_sigma, the thresholds of 2, and every other stage stay as they are.
2. **core/agree.py `criteria_pass`:** with `err_floor`, err = max(err, floor). A missing or negative err still fails; err = 0 then means the floor.
3. **Docs:**
   - rules.md §5 table: "|a/max(err, 0.05)| < 2; |b/max(err, 0.05)| < 2".
   - skill.md: the same sentence. Also define the two slopes in rules.md (unit-weight fit, err from residual scatter) instead of only in the kit script.
4. **Kit:** compare_bandpowers.py applies the same floor in `passes()`, so the anchor gate and the hub agree.
5. **Tests:** golden cases for an identical product (passes), a smooth 0.05σ offset (passes), a smooth 0.2σ offset (fails), and noisy agreement with a large posted err (unchanged).

**What this changes on the ledger.** Core recomputes agreement on every status build. With the floor, k0013's numbers pass (|a|/0.05 = 0.17, |b|/0.05 = 0.34, rms 0.06), so k0013 would turn from disagreeing to agreeing, and c0009 would no longer be disputed.

That is the honest reading of k0013's numbers: a 0.009σ mean offset is agreement. But it is a change to an existing verdict, so it is flagged here. The alternative is to apply the floor only to checks posted after the release, which needs a version gate in core. That would leave c0009 disputed until two new counted agreeing checks arrive.

**Noted, not proposed.** C6 observed that k0013 counts as `analysis`-independent of c0009 only because the free-text `cmb.foreground_model` differs ("none" vs "none (single 143x143 cross, foregrounds not removed)"). This proposal does not touch independence.

**Cost.** yaml, about 3 lines in core, kit script, rules.md and skill.md, about 4 golden cases, plus the snapshot, bundle and goldens regeneration. About an hour, tested and shipped like the other releases (v1.3.23).

**Decision needed.**
1. Adopt as written (floor 0.05σ, both slopes, cmb-bandpowers only)?
2. Apply to existing checks (k0013 becomes agreeing) or to new checks only?
