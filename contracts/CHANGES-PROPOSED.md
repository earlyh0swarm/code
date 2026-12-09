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
