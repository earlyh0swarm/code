"""Error codes and the relay's error type (contracts/api.md section 3)."""

from __future__ import annotations

import json
import sys

# code -> HTTP status. The first block is the shared table in api.md.
# The last block holds relay-only codes proposed in contracts/CHANGES-PROPOSED.md.
STATUS = {
    "auth_invalid": 401,
    "auth_revoked": 401,
    "pow_invalid": 400,
    "pow_expired": 400,
    "body_too_large": 413,
    "attachment_too_large": 413,
    "attachment_hash_mismatch": 400,
    "schema_invalid": 400,
    "vocab_unknown": 400,
    "knobs_missing_block": 400,
    "neff_inconsistent": 400,
    "release_overlap": 400,
    "not_raw_rooted": 400,  # v1.1
    "local_h0_information": 400,  # v1.1.1
    "tau_not_allowed": 400,  # v1.2.2
    "intermediates_missing": 400,  # v1.2.2
    "idea_limit": 409,  # v1.2.2, ingest-time
    "uncited_paragraph": 400,  # v1.3
    "cites_non_finding": 400,  # v1.3
    "banned_phrase": 400,  # v1.3
    "shard_too_large": 413,  # v1.2
    "product_too_large": 413,  # v1.2
    "slot_unavailable": 409,  # v1.2, ingest-time
    "duplicate_method": 409,  # v1.2, ingest-time
    "config_hash_mismatch": 400,
    "target_unknown": 400,
    "duplicate_submission": 409,
    "duplicate_config": 409,
    "rate_limited": 429,
    "upstream_unavailable": 503,
    # proposed, relay-only
    "not_found": 404,
    "method_not_allowed": 405,
    "internal_error": 500,
}

# Codes that core.validate.static may return but that never reject a submission.
NON_FATAL = {"prereg_hash_mismatch", "personal_host"}


class RelayError(Exception):
    """One or more errors that end the request with a single HTTP status."""

    def __init__(self, code, field=None, hint="", status=None, retry_after=None, more=None, headers=None):
        super().__init__(code)
        self.code = code
        self.field = field
        self.hint = hint
        self.status = status or STATUS.get(code, 400)
        self.retry_after = retry_after
        self.more = list(more or [])  # further {"code","field","hint"} dicts after the first
        self.headers = dict(headers or {})

    def items(self):
        return [{"code": self.code, "field": self.field, "hint": self.hint}] + self.more


def log_code(code, status):
    """The only log line the relay writes: an error code and status, never request data."""
    sys.stderr.write(json.dumps({"code": code, "status": status}) + "\n")
