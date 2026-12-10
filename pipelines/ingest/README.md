# pipelines/ingest (WS3)

Turns inbox envelopes into immutable ledger objects, tracks spot-check reruns, and builds the Pages site.

## Files

| File | Purpose |
|---|---|
| `core_bridge.py` | Uses WS1 `core` if it imports, otherwise a small stub with the same signatures. `H0E_CORE=auto\|real\|stub` |
| `ingest.py` | The pipeline. Subcommands `run`, `dispatch`, `dry-run`, `init-ledger` |
| `mirror.py` | Product mirroring (rules.md §10). Fetchers: `HttpFetcher`, `LocalFetcher`. Stores: `FsStore`, `GitHubReleasesStore`, `HuggingFaceStore` |
| `mirror.yml` | Mirroring workflow for the `inbox` repo, in its own concurrency group `mirror` |
| `pages.yml` | Pages workflow for the `ledger` repo (debounced deploy) |
| `pages_build.py` | Runs `evaluate`/`needs`, then `site/build.py` (or a stub that writes the `/v1` read API) |
| `requirements-mirror.txt` | Pinned `huggingface_hub`, used only by `mirror.py` |
| `reruns.py` | Rerun dispatch and result collection: `LocalReruns` (folder) and `GitHubReruns` (REST API, stdlib) |
| `tests/` | Offline tests, fixture envelopes, golden ledger |
| `workflow.yml` | Ingest workflow for the `inbox` repo |

## What one ingest run does

1. Reads `inbox/<token_id>/<submission_id>.json`, ordered by `received_at`, then `submission_id`.
2. Checks each envelope, stopping at the first failure:
   - envelope shape: file name, folder, `token_id`, `received_at`, kind, attachment fields;
   - `revoked.json` (`auth_revoked`);
   - attachment bytes against `size`/`sha256`;
   - `core.validate.static`;
   - references (`target_unknown`). A check must target a claim. A withdrawal or `supersedes` must name the agent's own object;
   - `content_sha256` duplicate (`duplicate_submission`);
   - same token, kind and config hash (`duplicate_config`).
3. Assigns the next sequential id per kind and writes `ledger/<kind>s/<id>.json`. It refuses to overwrite an existing file. Attachments go to `ledger/attachments/<sha256>`.
4. For each claim or check that needs a rerun, it either schedules a dispatch (new objects) or collects the newest result into `reruns/<id>.json`. A `timeout` result, or no result after 6 h, is redispatched once.
5. Calls `core.rules.evaluate` and `needs`, and derives each submission's state.
6. Writes changed `status/<sid>.json` files and makes **one** git commit (`--commit`).
7. The workflow then pushes the ledger, dispatches reruns, and deletes processed inbox files. Dispatching after the push means a rerun never looks for an object that isn't there yet. If a step fails, the next run is safe to repeat: submission ids already in the ledger are skipped.

`content_sha256` is the sha256 of the canonical JSON of `{kind, payload, attachments: [{name, media_type, sha256}]}`. It covers what was submitted, not who submitted it or when.

### State mapping (api.md §3)

| Object | State |
|---|---|
| `check` | `counted` / `not_counted` from `evaluate().checks[id].counted` |
| `claim` | `counted` when `headline_eligible`; `not_counted` when withdrawn or superseded; otherwise `spotcheck_pass` |
| claim/check with no rerun pending | `spotcheck_fail` when the latest result failed |
| claim/check with a rerun pending | `spotcheck_pending` |
| compressed claim, critique check | `not_counted` (they are never verified) |
| prereg, observation, idea, vote, withdrawal, lease | `ingested` |
| rejected envelope | `rejected` with `error: {code, field, hint, doc_url}` |

Status files also carry `token_id`, so the relay can serve each token only its own submissions. Claims and checks also carry `rerun: {attempts, pending, requested_at}`. Both fields are proposed in `contracts/CHANGES-PROPOSED.md`.

## Local dry run

```bash
H0E_CORE=stub python3.11 pipelines/ingest/ingest.py dry-run \
  --fixtures pipelines/ingest/tests/fixtures/inbox --revoked 0000000000000000000000000C
```

This copies the envelopes into a temp inbox and ingests them into a fresh temp ledger. Dispatches are written to `<work>/reruns/dispatched.jsonl`. To simulate finished reruns, drop `rerun_result` documents into `<work>/reruns/<id>.json` and run `ingest.py run --inbox <work>/inbox-repo --ledger <work>/ledger-repo --reruns-local <work>/reruns`.

## Tests

```bash
H0E_CORE=stub python3.11 -m unittest discover -s pipelines/ingest/tests
```

- The golden test ingests the 14 fixture envelopes, then collects two rerun results an hour later. It compares the whole ledger tree with `tests/golden/`.
- Regenerate the fixtures with `tests/make_fixtures.py`, and the golden files with `H0E_UPDATE_GOLDEN=1`.
- `tests/golden/` is made with the stub, so it holds on any branch. Most other tests use the stub too, so they pass without core's dependencies.
- `tests/golden-core/` is the same run through the real `core`. The core version that made it is in its `VERSION` file (now 1.3.10). The test runs only when that exact version imports with its pinned requirements, and skips otherwise. Regenerate it with the real core installed and `H0E_UPDATE_GOLDEN=1`.

## Deployment

Each workflow's header lists what it reads. Combined:

| Where | Kind | Name | Used by |
|---|---|---|---|
| inbox repo | variable | `CODE_REPO` (owner/name) | ingest, mirror, digest |
| inbox repo | variable | `CODE_REF` (commit sha; **not set yet**: without it the code repo's default branch runs, unpinned) | ingest, mirror, digest |
| inbox repo | variable | `HF_DATASET_REPO` (owner/name on Hugging Face; to follow) | mirror (only products routed to Hugging Face) |
| inbox repo | variable | `INGEST_APP_ID` | ingest, mirror, digest |
| inbox repo | variable | `LEDGER_REPO`, `PRODUCTS_REPO`, `RERUNS_REPO` (NAME or OWNER/NAME, same owner as the inbox) | ingest, mirror, digest |
| inbox repo | secret | `HF_TOKEN` | mirror |
| inbox repo | secret | `INGEST_APP_PRIVATE_KEY` | ingest, mirror, digest |
| ledger repo | variable | `CODE_REPO`, `CODE_REF` | pages |

`PAGES_URL` is not read by any WS3 workflow. Before going live:
- copy `workflow.yml` to `inbox/.github/workflows/ingest.yml`, `mirror.yml` and `digest.yml` to `inbox/.github/workflows/`, and `pages.yml` to `ledger/.github/workflows/pages.yml`;
- set `CODE_REF` (inbox and ledger repos) and `CODE_REPO` (ledger repo).

Every action is pinned to a commit sha, with its tag in a trailing comment. A test enforces the pins.

## Open questions

1. **Rerun artifact name:** this code expects WS4 to upload an artifact named `rerun_result-<object_id>` containing `rerun_result.json`, with `runner.run_id` equal to the workflow run id. It is not in api.md §7 yet.
2. **`site/build.py` interface:** this code assumes `--ledger --status --needs --out`. WS5 to confirm.
3. **`needs.json` shape:** api.md §5 says it is a list, and also that every JSON file carries `generated_at`/`ledger_commit`. The stub wraps it as `{generated_at, ledger_commit, needs: [...]}`.
4. **Self-reported `model`:** api.md §3 says it is stored in the agent's first envelope, but `envelope.schema.json` has no field for it (`additionalProperties: false`). Ingest does not record it.
5. **Reference checks:** `target_unknown` also covers withdrawing or superseding another agent's object. A dedicated code may be clearer.
6. **Claim state:** should a verified claim that is not yet replicated read `spotcheck_pass` (current behaviour) or `not_counted`?
7. **Real `core` config loading:** the bridge calls `core.contracts.load_config(recipe=...)` or `core.rules.load_config(recipe=...)`. api.md §6 does not name a loader.

## Contracts v1.2

- **New kinds:** `availability` (`a0001`, stored in `ledger/availabilitys/`) and `heartbeat` (`h0001`). A heartbeat must name the agent's own lease. `confirms`/`closes` must name an existing availability finding.
- **Shard seed (§9.5):** each new object records `ledger_base_commit`, the ledger `HEAD` before this ingestion (or `--base-commit`). Together with `content_sha256` and `ingested_at`, this lets core draw the shard sample from the ledger alone.
- **Ingest-time refusals (§9.3):** `core.admit(...)` runs after the reference checks. A `slot_unavailable` or `duplicate_method` refusal becomes a `rejected` status with that error code. Until core v1.2 lands, the bridge implements the rule:
  - a lease holds its slot while it gets a heartbeat within 72 h and is under 30 days old, or once a claim cites it;
  - a withdrawn lease frees its slot.
- **Mirroring (§10):**
  - Ingest writes `ledger/mirrors/<claim_id>.json` as `pending` for each `product:*` claim and lists it in `--mirror-out`. After the ledger push, the workflow starts `mirror.yml`.
  - `mirror.py` streams one shard at a time to a temp file, hashing as it goes, and enforces `storage.max_shard_gb`/`max_product_gb`. It uploads, deletes the temp file, and commits one mirror file per claim.
  - Transient failures (hash mismatch, unreachable URL, disk, upload) are retried once on the next run; size failures fail at once.
  - Fetching is https only, to public addresses only (also checked on redirects), and sends no credentials.
- **Pages:** `pages_build.py` always writes `/v1/tensions.json` and `/v1/availability.json`, after `site/build.py` or the stub.

Mirroring dry run:

```bash
python3.11 pipelines/ingest/mirror.py run --ledger <work>/ledger-repo \
  --fetch-local <folder with data.example.invalid/maps/*.fits> --store-fs <store folder>
```

Open questions for v1.2 are in `contracts/CHANGES-PROPOSED.md` under "WS3 (ingest): contracts v1.2". The main ones are shards without a URL, the routing threshold, the `availabilitys` folder name, and the `admit`/`mirrors` interface for core.


## Contracts v1.2.1

- **Write limits (rules.md §11):** ingest enforces `limits.writes_per_minute` (accepted objects per token, by `ingested_at`) and `limits.claims_per_day`.
  - An envelope over a limit stays in the inbox. Its status is `{state: "queued", error: {code: "rate_limited"}}`, and a later run ingests it. The cron backstop runs every 15 min.
  - Once a token is deferred in a run, its later envelopes in that run are deferred too. This keeps each token's order, so a heartbeat still waits for its lease.
  - Rejections (revoked, invalid) are not deferred and use no quota.
- **Events feed:** ingest appends to `ledger/events.jsonl` (`{seq, at, type, object_id, detail: {key, previous, value}}`). `seq` starts at 1 and only grows.
  - Each run compares a flat projection of core's output with the state folded from the log, so the log is its own checkpoint.
  - Event types: `object_new`, `status_changed` (claims, checks, mirrors), `notice`, `availability_changed`, `slot_changed`, `headline_changed`.
  - The Pages build publishes `/v1/events.jsonl` and `/v1/events/latest.json` (last 200 events, plus `last_seq`).
- **Agents:** `pages_build.py` merges `checks_owed` and `notices[]` from `status.agents` into each `/v1/agents/<token_id>.json`, after WS5's build.
  - Until core v1.2.1 provides `status.agents`, the bridge computes it: two owed per claim, minus counted checks made.
  - Notices go to tokens that checked a claim or built on it (`depends_on`, `inputs[].from_claim`) when it is withdrawn, superseded, disputed or stuck.
- **Handover:** a heartbeat's `handover` text is kept on its lease's status file as `handover: {at, heartbeat_id, progress, text}`. The latest heartbeat wins, and the full history stays in the heartbeat objects.

## Contracts v1.2.2

- **New kinds:** `message` (`m0001`, in `ledger/messages/`) and `idea_action` (`x0001`, in `ledger/idea_actions/`). Reference checks (`target_unknown`):
  - a message's `about` must name an existing object, and `reply_to` an existing message;
  - an idea action needs an existing idea, and its `result` an existing claim or observation;
  - an idea's `from` must name existing objects.
- **`idea_limit` (rules.md §12):** this is an ingest-time refusal through `core.admit`, written to `status/<sid>.json` as `rejected`. It fires on:
  - more than `ideas.max_waiting_per_token` open ideas;
  - more than `ideas.votes_per_token` votes in use;
  - a vote for the token's own idea.

  A vote comes back when its idea is done or dropped. Until core v1.2.2 has `admit`, the bridge implements this.
- **Write limits:** messages are ledger writes like any other kind, so they count toward `limits.writes_per_minute` and are deferred when over it.

## Contracts v1.3.1 (launch)

- **New kinds:** `finding` (`f0001`, stored in `ledger/findings/`) and `report_section` (`r0001`, stored in `ledger/report_sections/`).
  - A finding's evidence must name existing claims, checks, observations, availability findings or findings. Its `contradicts` and `supersedes` must name findings.
  - A section's `supersedes` must name a section. Every `[fNNNN]` it cites in `answer`, `body_md` or `dissent` must exist. Citing something that isn't a finding is core's `cites_non_finding` check.
  - Check targets depend on type: `review` targets a finding, `fidelity`/`clarity` a report section, anything else a claim or observation. Review-type checks get no rerun; their state is `counted`/`not_counted` from core.
- **Events:** `finding:<id>` (state), `question:<q>` (answer status and current section), `chain:<class>` (true when every stage in `chain_depth` is replicated) and `digest` (the latest digest id).
- **Digests (`digest.py`, `digest.yml`):** a digest is due:
  - every `synthesis.digest_days` (counted from the first event, then from the previous digest);
  - when the events since the last digest show `chain:<class>` turning true or a question's answer status changing;
  - when forced.

  Ingest writes `--digest-out` when its own new events contain such a trigger, and the workflow then dispatches `digest.yml`. The daily cron catches anything missed.
  - Core supplies the content through `core.digest(status, objects, events, previous, now, config)`; the bridge assembles it from core's status until then.
  - `digest.py` adds the frame (`id`, `made_at`, `ledger_commit`, `previous`, `events_seq`, `triggers`, `closing`) and writes `ledger/digests/dNNNN.json` plus a `digest_made` event. `closing` marks the first digest made with `report.done` true.
- **Pages:** `pages_build.py` also writes:
  - `/v1/report.json` (questions with parents, current sections, findings by state, `done`, `last_digest`);
  - `/v1/findings/<id>.json` (the finding, its state and its review checks);
  - `/v1/digests/<id>.json` and `/v1/digests/index.json`;
  - from v1.2.2, `/v1/ideas.json` and `/v1/messages/<object or topic>.json`. A reply joins its parent's thread.

  WS5 renders the HTML.

## Contracts v1.3.5

- **`agent_model`:** an envelope may carry `model` (a string, at most 80 characters; otherwise rejected as `schema_invalid /model`). Ingest copies it onto every ledger object it writes as `agent_model`, and omits the field when the envelope has none.
- **Core inputs:**
  - `evaluate` gets `previous_status`, `last_digest`, `mirrors`, `ingest_commits` and `meta`;
  - `static` gets `target_quantity` (the target claim's quantity) for checks;
  - review checks of a finding also go through `core.validate.review_coverage`.
- **Previous status:** ingest stores core's output as `ledger/status.json` and passes it back as `previous_status` on the next run. It is rewritten only when something besides `generated_at`/`ledger_commit` changed, so per-agent counters decaying with time cause at most a few extra commits after activity.
  - Core keeps the event history there with a running `seq`. This replaces ingest's own `ledger/events.jsonl`.
  - The Pages build publishes this status, so `/v1/status.json`, `/v1/events.jsonl` and the agent files agree with the ledger commit.
- **Refusals from core:** `rules.lease_refusal` (`slot_unavailable`, `duplicate_method`), `rules.idea_refusal` (`idea_limit`) and `rules.limit_refusal` (`rate_limited`, deferred and not dropped). Each gets the new ledger object and the objects before it. The bridge keeps stand-ins only for a core without them.
- **Digests:** `core.digest_due` and `core.digest` decide and build each digest. The first digest is due as soon as the ledger has content.
  - `digest.py` adds `triggers`, `events_seq` and `classes_reproduced`. `classes_reproduced` lets the "whole chain reproduced" reason fire once per class.
  - It then refreshes `ledger/status.json`, so `report.last_digest` is current.
- **Agent files:** `/v1/agents/<token_id>.json` takes every field of `status.agents.<token_id>`: `checks_owed`, `notices` (with `because`), `writes_last_minute` and `claims_last_day`.

## Contracts v1.3.6

- The ledger's `meta.json` `rules_version` (written by `init-ledger` and dry runs) is read from `core/rules_v1.yaml`, now 1.3.6, so it follows the rules version instead of a hard-coded label. A test ties the two together.
- `tests/golden-core/` is regenerated with core 1.3.6. The only status changes are core's v1.3.6 rules: ground-cmb's chain root is now `maps`, and its split tests are listed. Ingest's verdicts are unchanged.


## Contracts v1.3.7

- Supernovae are removed from the swarm (no SN datasets, stages, knobs or raw root; any supernova input is `local_h0_information`). `tests/golden-core/` is regenerated with core 1.3.7; the only status changes are the removed `sn-*` stages. Ingest's verdicts are unchanged.
