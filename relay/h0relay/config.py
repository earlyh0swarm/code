"""Relay configuration from environment variables (documented in relay/README.md)."""

from __future__ import annotations

import dataclasses
import json
import os


@dataclasses.dataclass
class Config:
    keys: dict                      # kid -> secret
    current_kid: str
    inbox_repo: str
    ledger_repo: str
    github_api: str = "https://api.github.com"
    gh_token: str = ""
    gh_app_id: str = ""
    gh_app_private_key: str = ""
    gh_app_installation_id: str = ""
    inbox_branch: str = ""
    ledger_branch: str = ""
    pow_bits: int = 20
    token_max_age_s: int = 0        # 0 = tokens do not expire
    time_budget_s: float = 8.0
    max_body_bytes: int = 3 * 1024 * 1024
    revoked_ttl_s: int = 600
    writes_per_minute: int = 30     # defaults come from core/rules_v1.yaml#limits in from_env
    claims_per_day: int = 20
    rate_status_per_hour: int = 60
    retry_base_s: float = 0.1
    doc_url_base: str = "https://h0-early.invalid/docs/errors"

    @classmethod
    def from_env(cls, env=None) -> "Config":
        env = os.environ if env is None else env
        keys = json.loads(env.get("KEYS") or "{}")
        if not isinstance(keys, dict) or not keys:
            raise RuntimeError("KEYS must be a JSON object {kid: secret} with at least one key")
        for kid, secret in keys.items():
            if not isinstance(secret, str) or len(secret) < 32:
                raise RuntimeError(f"secret for key {kid} must be a string of at least 32 characters")
        current = env.get("KEY_CURRENT") or list(keys)[-1]
        if current not in keys:
            raise RuntimeError("KEY_CURRENT names a kid that is not in KEYS")
        for name in ("INBOX_REPO", "LEDGER_REPO"):
            if "/" not in env.get(name, ""):
                raise RuntimeError(f"{name} must be owner/name")
        if not env.get("GH_TOKEN") and not (env.get("GH_APP_ID") and env.get("GH_APP_PRIVATE_KEY")
                                             and env.get("GH_APP_INSTALLATION_ID")):
            raise RuntimeError("set GH_TOKEN, or GH_APP_ID + GH_APP_PRIVATE_KEY + GH_APP_INSTALLATION_ID")
        from .contracts import rule_numbers
        rules = rule_numbers()
        return cls(
            keys=keys,
            current_kid=current,
            inbox_repo=env["INBOX_REPO"],
            ledger_repo=env["LEDGER_REPO"],
            github_api=env.get("GITHUB_API", cls.github_api),
            gh_token=env.get("GH_TOKEN", ""),
            gh_app_id=env.get("GH_APP_ID", ""),
            gh_app_private_key=env.get("GH_APP_PRIVATE_KEY", ""),
            gh_app_installation_id=env.get("GH_APP_INSTALLATION_ID", ""),
            inbox_branch=env.get("INBOX_BRANCH", ""),
            ledger_branch=env.get("LEDGER_BRANCH", ""),
            pow_bits=int(env.get("POW_BITS", 20)),
            token_max_age_s=int(float(env.get("TOKEN_MAX_AGE_DAYS", 0)) * 86400),
            time_budget_s=float(env.get("TIME_BUDGET_S", 8)),
            writes_per_minute=int(env.get("RATE_WRITES_PER_MINUTE") or rules["writes_per_minute"]),
            claims_per_day=int(env.get("RATE_CLAIMS_PER_DAY") or rules["claims_per_day"]),
            rate_status_per_hour=int(env.get("RATE_STATUS_PER_HOUR", 60)),
            doc_url_base=env.get("DOC_URL_BASE", cls.doc_url_base),
        )
