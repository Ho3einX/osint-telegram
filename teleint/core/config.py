"""Runtime configuration loaded from environment variables (and GitHub Secrets mapped to them)."""

from __future__ import annotations

import os
from datetime import date

from pydantic import BaseModel, Field

from teleint.security.secrets import SecretStore


def _env_bool(env: dict[str, str], name: str, default: bool = False) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(env: dict[str, str], name: str, default: float) -> float:
    try:
        return float(env.get(name, default))
    except (TypeError, ValueError):
        return default


class HttpSettings(BaseModel):
    timeout: float = 20.0
    max_concurrency: int = 8
    retries: int = 4
    user_agent: str = "TELEINT/0.1 (+https://github.com/Ho3einX/osint-telegram; public-data OSINT)"


class Settings(BaseModel):
    database_url: str = "sqlite:///teleint.sqlite"
    redis_url: str | None = None
    cache_backend: str = "sqlite"
    cache_ttl: float = 3600.0
    retention_days: int = 30
    monitor_ttl_days: int = 30
    output_dir: str = "reports"
    http: HttpSettings = Field(default_factory=HttpSettings)
    module_timeout: float = 180.0
    funstat_base_url: str = "https://funstatbot.info"
    funstat_rate_per_sec: float = 2.0
    funstat_sensitive: bool = False
    funstat_max_cost: float = 25.0
    google_cse_sunset: date = date(2027, 1, 1)
    sherlock_manifest_url: str = (
        "https://raw.githubusercontent.com/sherlock-project/sherlock/master/sherlock_project/resources/data.json"
    )
    wmn_manifest_url: str = "https://raw.githubusercontent.com/WebBreacher/WhatsMyName/main/wmn-data.json"
    site_check_concurrency: int = 16
    secrets: SecretStore = Field(default_factory=SecretStore)

    model_config = {"arbitrary_types_allowed": True}

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ) if env is None else env
        secrets = SecretStore.from_env(env)
        http = HttpSettings(
            timeout=_env_float(env, "TELEINT_HTTP_TIMEOUT", 20.0),
            max_concurrency=int(_env_float(env, "TELEINT_MAX_CONCURRENCY", 8)),
            retries=int(_env_float(env, "TELEINT_HTTP_RETRIES", 4)),
        )
        return cls(
            database_url=secrets.get("TELEINT_DATABASE_URL") or "sqlite:///teleint.sqlite",
            redis_url=secrets.get("TELEINT_REDIS_URL"),
            cache_backend=env.get("TELEINT_CACHE_BACKEND", "redis" if secrets.has("TELEINT_REDIS_URL") else "sqlite"),
            cache_ttl=_env_float(env, "TELEINT_CACHE_TTL", 3600.0),
            retention_days=int(_env_float(env, "TELEINT_RETENTION_DAYS", 30)),
            monitor_ttl_days=int(_env_float(env, "TELEINT_MONITOR_TTL_DAYS", 30)),
            output_dir=env.get("TELEINT_OUTPUT_DIR", "reports"),
            http=http,
            module_timeout=_env_float(env, "TELEINT_MODULE_TIMEOUT", 180.0),
            funstat_base_url=env.get("TELEINT_FUNSTAT_BASE_URL", "https://funstatbot.info"),
            funstat_rate_per_sec=_env_float(env, "TELEINT_FUNSTAT_RATE", 2.0),
            funstat_sensitive=_env_bool(env, "TELEINT_FUNSTAT_SENSITIVE"),
            funstat_max_cost=_env_float(env, "TELEINT_FUNSTAT_MAX_COST", 25.0),
            secrets=secrets,
        )
