"""Application settings: env vars (pydantic-settings) merged with YAML defaults.

Priority order (highest first):
    1. Environment variables (e.g. OPENAI_API_KEY)
    2. .env file (loaded by pydantic-settings)
    3. config/default.yaml
    4. Hard-coded defaults
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

# ``gateway/app/core/config.py`` → parents[3] is the repo root where
# ``config/default.yaml`` and ``.env`` live.
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def env_override(name: str) -> str | None:
    """Return a non-empty environment value for ``name``, else ``None``.

    Used by the YAML-backed config views (cache / compression) to honour
    the env vars documented in ``.env.example`` — env wins over YAML.
    """
    value = os.environ.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def parse_bool(value: str) -> bool:
    """Parse an env-style boolean (``1``/``true``/``yes``/``on``)."""
    return value.strip().lower() in {"1", "true", "yes", "on"}


def get_config_dir() -> Path:
    """Directory holding ``default.yaml`` and ``pricing.yaml``.

    ``TOKENPILOT_CONFIG_DIR`` overrides the repo-relative default — required
    in the Docker image, where the app is copied to ``/app`` and the
    repo-root-relative path would resolve to ``/config``.
    """
    override = os.environ.get("TOKENPILOT_CONFIG_DIR")
    if override:
        return Path(override)
    return PROJECT_ROOT / "config"


class AppSettings(BaseSettings):
    """Env-driven app settings. Everything here is overridable via env vars."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Core ---
    app_host: str = "0.0.0.0"
    app_port: int = 8080
    log_level: str = "INFO"
    environment: str = "development"

    # --- Database ---
    database_url: str = (
        "postgresql+asyncpg://tokenpilot:tokenpilot@localhost:5432/tokenpilot"
    )
    database_url_sync: str = (
        "postgresql+psycopg2://tokenpilot:tokenpilot@localhost:5432/tokenpilot"
    )
    database_echo: bool = False
    database_pool_size: int = 10

    # --- Provider keys (never committed) ---
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    google_api_key: str | None = None
    groq_api_key: str | None = None
    deepseek_api_key: str | None = None
    together_api_key: str | None = None
    ollama_api_base: str = "http://localhost:11434"

    # --- LiteLLM tuning ---
    litellm_drop_params: bool = True
    litellm_request_timeout: int = 60

    # --- Streaming ---
    stream_chunk_timeout_seconds: int = 30
    stream_executor_max_workers: int = 8


class Settings:
    """Composite settings. Cached via get_settings()."""

    def __init__(
        self,
        app_settings: AppSettings,
        yaml_data: dict[str, Any],
        yaml_path: Path,
    ) -> None:
        self.app = app_settings
        self.yaml = yaml_data
        self.yaml_path = yaml_path

    # --- Convenience accessors used by the rest of the app ---
    @property
    def providers(self) -> dict[str, Any]:
        return self.yaml.get("providers", {})

    @property
    def fallback_order(self) -> list[str]:
        return self.yaml.get("fallback", {}).get("order", [])

    @property
    def features(self) -> dict[str, bool]:
        return self.yaml.get("features", {})


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached composite Settings instance."""
    app_settings = AppSettings()
    yaml_path = get_config_dir() / "default.yaml"
    yaml_data: dict[str, Any] = {}
    if yaml_path.exists():
        with yaml_path.open("rb") as fh:
            yaml_data = yaml.safe_load(fh) or {}
    return Settings(app_settings=app_settings, yaml_data=yaml_data, yaml_path=yaml_path)


def reload_settings() -> Settings:
    """Clear the cache and reload. Useful in tests.

    Also clears the caches derived from settings (cache / router /
    compression config views and the pricing table) so nothing serves a
    stale snapshot after a reload.
    """
    get_settings.cache_clear()
    # Local imports avoid a circular dependency: these modules import
    # ``get_settings`` from here at module level.
    from app.core.cache_config import get_cache_config
    from app.core.compression_config import get_compression_config
    from app.core.pricing import load_pricing
    from app.core.router_config import get_router_config

    get_cache_config.cache_clear()
    get_compression_config.cache_clear()
    get_router_config.cache_clear()
    load_pricing.cache_clear()
    return get_settings()
