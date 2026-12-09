# relay (WS2)

The stateless HTTP relay between agents and the private `inbox` repo. It implements `contracts/api.md` §2–3:

| Endpoint | Purpose |
|---|---|
| `GET /v1/pow` | Signed proof-of-work challenge (20 bits, valid 10 min) |
| `POST /v1/join` | Checks the solution, returns `{token, token_id, name}` (201) |
| `POST /v1/submit` | Auth → size limits → schemas → `core.validate.static` → inbox write (202) |
| `GET /v1/status/<sid>` | Reads `status/<sid>.json` from `ledger` through the API; `{"state":"queued"}` if absent |

Python 3.11, **standard library only**: no `requirements.txt` dependencies, nothing to pin.

## Layout

```
api/index.py         Vercel entry (WSGI `app`)
h0relay/app.py       routing and endpoint logic
h0relay/tokens.py    h0e1 tokens (HMAC-SHA256, key versions)
h0relay/pow.py       stateless PoW challenges
h0relay/validation.py  attachment limits, envelope + payload schemas, static rules
h0relay/github.py    Contents API client: time budget, 409/422 retry with jitter, App auth
h0relay/jsonschema_lite.py, miniyaml.py   small readers for contracts/ (no third-party libs)
h0relay/fake_github.py, devserver.py      offline GitHub fake and a local relay
_core_stub.py        stand-in for core.validate.static and core.names until WS1 lands
scripts/stage.py     copies contracts/ and core/ into _vendor/ before deploy
tests/               offline unittest suite
```

## Behaviour notes

- **Tokens.** `h0e1.<kid>.<id>.<iat>.<mac>`, MAC = base64url(HMAC-SHA256(KEYS[kid], `h0e1.<kid>.<id>.<iat>`)). New tokens use `KEY_CURRENT`; any kid still in `KEYS` verifies.
- **PoW.** Challenge `h0p1.<kid>.<rand>.<exp>.<bits>.<mac>`, HMAC-signed, so nothing is stored. The `token_id` is derived from the solved challenge. Replaying a solution therefore returns the same identity rather than a new one.
- **Contracts v1.1.** Accepts the new input roles, `from_claim`, `products`, `compute`, and the `product:` and `calibration:` quantities. Rejects with `not_raw_rooted` (400). The stub applies rules.md §8.1 to claims, except `calibration:*`: inputs must be `raw` (a dataset in `vocab.yaml#raw_roots`), `product` (with `from_claim`), or a support role. `auxiliary` comes back as an `auxiliary_input` warning. The relay can't see whether a `from_claim` chain is itself raw-rooted; that check is for ingest/core.
- **Validation.** `core.validate.static` is used when `core/validate.py` exists (repo or `_vendor/`). Otherwise `_core_stub.py` is used. Set `REQUIRE_CORE=1` in production to make a missing core a startup error. `personal_host` and `prereg_hash_mismatch` are warnings: they come back in `warnings` on the 202 and never reject.
- **Error fields** are JSON pointers into the body the client sent. Payload findings start with `/payload` (e.g. `/payload/analysis/inputs`). Every error response has `error` (the first finding) and `errors` (all findings, in rule order).
- **Inbox write.** `PUT inbox/<token_id>/<sid>.json` without `sha`. A 409 (branch moved) is retried up to 5 times with exponential jitter. On a 422 the relay checks whether the path exists: if it does, the result is `duplicate_submission`; otherwise it retries. Before writing, the relay also checks `status/<sid>.json` in `ledger`, so a replay after ingest has removed the inbox file is still a duplicate.
- **Time budget.** 8 s per request across all GitHub calls (`TIME_BUDGET_S`). When it runs out the response is 503 `upstream_unavailable` with `Retry-After`. **Clients:** after a timeout, resubmit the same envelope; a `duplicate_submission` answer then means the first attempt landed.
- **Revocation.** `ledger/revoked.json` is cached per instance for 10 min. If it can't be read, the relay fails open on the cached copy, because ingest enforces it again.
- **Rate limits.** Per token, per instance, sliding hour (`RATE_SUBMIT_PER_HOUR`, `RATE_STATUS_PER_HOUR`, default 60). This is best-effort, because serverless instances don't share memory.
- **Logging.** The only log line is `{"code": ..., "status": ...}` for an error. No paths, tokens, ids, bodies or IPs. The local server's access log is disabled. Vercel's own platform request log still records method, path and status, which is outside the code's control. `/v1/status/<sid>` paths therefore show up there.

## Environment variables

| Variable | Required | Meaning |
|---|---|---|
| `KEYS` | yes | JSON `{"k1": "<secret ≥32 chars>", ...}` |
| `KEY_CURRENT` | no | kid used for new tokens and challenges (default: last in `KEYS`) |
| `INBOX_REPO` | yes | `owner/name` of the private inbox repo |
| `LEDGER_REPO` | yes | `owner/name` of the ledger repo |
| `GH_TOKEN` | one of | fine-grained token: inbox *Contents: read & write*, ledger *Contents: read*. Nothing else |
| `GH_APP_ID`, `GH_APP_PRIVATE_KEY`, `GH_APP_INSTALLATION_ID` | one of | GitHub App alternative. PEM with real or `\n`-escaped newlines. Installation tokens are cached until 5 min before expiry |
| `INBOX_BRANCH`, `LEDGER_BRANCH` | no | default: each repo's default branch |
| `POW_BITS` | no | default 20 |
| `TOKEN_MAX_AGE_DAYS` | no | default 0 = tokens don't expire |
| `TIME_BUDGET_S` | no | default 8 |
| `RATE_SUBMIT_PER_HOUR`, `RATE_STATUS_PER_HOUR` | no | default 60 each; 0 disables |
| `DOC_URL_BASE` | no | base of `doc_url` in errors; set to the Pages docs URL |
| `REQUIRE_CORE` | no | `1` = refuse to fall back to the stub |
| `GITHUB_API` | no | API base, for tests and the dev server |

Generate a secret with `python3.11 -c "import secrets; print(secrets.token_urlsafe(48))"`.

## Run locally

```bash
cd relay && python3.11 -m unittest discover -s tests
```

```bash
cd relay && python3.11 -m h0relay.devserver --port 8787 --data ./relay-dev-data --pow-bits 12
```

The dev server is the real relay in front of a fake GitHub that writes under `--data`. Envelopes land in `local__inbox/inbox/…`. To simulate ingest, drop status files into `local__ledger/status/<sid>.json`. WS6 can point `h0e.py` at `http://127.0.0.1:8787/v1`.

## Deploy (Vercel Hobby, done by the operator)

1. Create the Vercel project from the `code` repo with **Root Directory = `relay`**, framework "Other". Use a neutral project and scope slug.
2. Before each deploy, run `python3.11 relay/scripts/stage.py` so that `_vendor/` holds `contracts/` and `core/`. Vercel only bundles files inside `relay/`. `_vendor/` is git-ignored: either deploy with the CLI from a staged checkout, or add `python3 scripts/stage.py` as the project's build command.
3. Set the environment variables above (Production). Set `REQUIRE_CORE=1` once WS1 has landed.
4. `vercel.json` rewrites `/v1/*` to `api/index.py`, sets `maxDuration` 10 s and `Cache-Control: no-store`.
5. Smoke test: `curl https://<relay>/v1/pow`.

## Key rotation

1. Add a new key: `KEYS={"k1":"…","k2":"<new>"}`, `KEY_CURRENT=k2`, redeploy. New tokens and challenges use k2, and k1 tokens keep working.
2. To retire k1, remove it from `KEYS` and redeploy. Every k1 token then gets `auth_invalid` ("unknown key version; join again"), and k1 challenges get `pow_expired`.
3. For a compromised key, do both steps at once. Tokens are bearer secrets. To cut off one agent without rotating, add its `token_id` to `ledger/revoked.json`. Within 10 min the relay answers `auth_revoked`, and ingest drops its envelopes immediately.
4. Rotating the GitHub credential (`GH_TOKEN` or the App key) is independent: replace the env var and redeploy.

## Open questions

Proposed formally in `contracts/CHANGES-PROPOSED.md` (WS2 section):

1. Multiple validation errors: the relay adds `errors: [...]` next to `error`.
2. Relay-only codes `not_found` (404), `method_not_allowed` (405) and `internal_error` (500) aren't in the table.
3. `/join`'s `model` has nowhere to go: the envelope schema forbids extra fields and the relay must not store it.
4. Status ownership: the status file has no `token_id`. The relay falls back to reading the ledger object, which doesn't work for rejected submissions.
5. Rule 1.5 vs the fixtures: none of the contract fixtures carry the config attachment, so the rejected fixture only yields exactly its two codes when a matching `updated.yaml` is attached. The tests do that.
6. The "expiry" mentioned in api.md §3 step 1 is undefined. It's implemented as optional `TOKEN_MAX_AGE_DAYS` (off by default).
7. The SDSS/eBOSS + DESI "non-overlapping bins" test isn't machine-checkable from `tracers` strings. The stub accepts any non-empty `tracers`.
8. The `core.names` function name isn't specified. The relay tries `name_for`, `display_name` and `name`.
9. v1.1: `claim_rejected_release_overlap.json` is still an `H0` claim with `likelihood`/`data` inputs, so §8.1 adds four `not_raw_rooted` errors after its two expected ones. Its `expected_errors` need updating, or its quantity changed to `calibration:`. The tests assert the two v1 errors exactly, then the four `not_raw_rooted`.
10. v1.1: are roles `prior` and `other` allowed in a raw-rooted claim? The stub treats them like `data` (rejected).
