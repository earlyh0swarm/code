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
