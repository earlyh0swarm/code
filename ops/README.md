# ops (WS8)

Operator safety and operations. Python 3.11, standard library only.

| File | What it is |
|---|---|
| `ci.yml` | opsec-lint workflow; deploy to `code/.github/workflows/opsec-lint.yml` |
| `hooks/pre-commit` | local hook: `git config core.hooksPath ops/hooks` |
| `mirror.py` | nightly offline mirror the human runs locally (SETUP §10) |
| `monitor.py` | stuck ingest, rerun failures, volume spikes, product mirror failures, product storage soft limit (200 GB) |
| `monitor.yml` | hourly workflow in the private `inbox` repo; opens, updates and closes one `ops-alert` issue |
| `opsec_allow_hosts.txt` | public data hosts on academic domains that the linter accepts (empty) |
| `opsec_lint.py` | the linter |
| `SETUP.md` | step-by-step anonymous account and repo setup |
| `tests/` | offline tests (`python3.11 -m unittest discover -s ops/tests`) |

## opsec_lint.py

```bash
python3 ops/opsec_lint.py                       # all tracked files
python3 ops/opsec_lint.py --staged              # pre-commit
python3 ops/opsec_lint.py --commits base..head  # plus commit metadata
python3 ops/opsec_lint.py --format github --commits HEAD  # what CI runs
```

Rules: `commit_identity`, `commit_timezone`, `conda_prefix`, `denylist`, `email`, `home_path`, `hostname`, `image_metadata`, `pdf_metadata`. The docstring has the details.

- Denylist is optional and local only: `OPSEC_DENYLIST_FILE` (or `OPSEC_DENYLIST`) in the operator's shell. Never a GitHub secret (it would link the account to the operator) and never in a repo. Without one the rule is off and everything else runs; CI has none. Hits are reported without the matched text.
- Inline suppression: `opsec-lint: allow=<rule>` on the same line. Not available for `denylist`.
- Images: JPEG EXIF/XMP/IPTC/comment, PNG `eXIf`/`tEXt`/`zTXt`/`iTXt`/`tIME`, GIF comments/XMP, WebP EXIF/XMP. Other formats (TIFF, HEIC) are rejected as uncheckable. Matplotlib PNGs carry a `Software` text chunk by default: save with `metadata={"Software": None}`.
- PDFs: `/Author`, `/Creator`, `/Title`, `/Subject`, `/Keywords`, `/CreationDate`, `/ModDate`, XMP, `/PTEX.FileName`, including inside Flate-compressed object streams. `/Producer` is allowed. Text found in those fields is also run through the text rules.

## Open questions

1. **Lint deploy location.** WS8 owns only `ops/`, so `ci.yml` is not yet in `.github/workflows/` of this repo. The coordinator should copy it there (or symlink-free copy at M2).
2. **Action pinning.** Workflows use `@v4`/`@v5` tags; SETUP §7.1 tells the human to replace them with commit SHAs at deploy. SHAs could not be verified offline.
3. **Relay needs two GitHub credentials.** To keep "relay compromise = inbox spam only", the relay needs a write App on `inbox` and a separate read App (or read-only token) on `ledger` for `/v1/status`. WS2's README currently lists `GH_APP_*` or `GH_TOKEN` (one credential). Raised with WS2 via the shared notes.
4. **Ledger content linting.** Agent submissions land in the public ledger. `kit/join.md` and the validator handle contributor hygiene; running opsec-lint on ledger commits as a non-blocking report may be worth adding.
5. **Monitor reads `received_at` from inbox envelopes.** api.md says the relay sets it; if WS2 does not write it into the stored file, `ingest_stuck` falls back to nothing (envelopes without it are ignored for age). **Resolved:** WS2 stores `received_at` (and `token_id`) in every inbox file.
6. **Hostname rule coverage.** Institutional domains outside `.edu`/`.ac.xx`/`.edu.xx` (many European universities) are not caught by any rule CI runs (CI has no denylist, by operator decision). Only an operator's optional local denylist would catch them, so the human must review prose for institutional names before committing.
7. **Products repo not in api.md §1 (v1.2.0).** rules.md §10 introduces the `products` repo (GitHub Releases) and a Hugging Face dataset, but the repository table in api.md §1 still lists four repos. SETUP.md treats `products` as public, Releases only, written by the ingest App. Proposed in `contracts/CHANGES-PROPOSED.md`.
8. **Storage figure is computed from the ledger.** The monitor sums `payload.analysis.products[].size` (bytes) over distinct sha256s of claims whose `mirror.state` is `mirrored` in Pages `status.json`. It does not query GitHub or Hugging Face for actual usage.
