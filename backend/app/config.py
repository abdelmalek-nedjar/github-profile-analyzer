"""Application settings.

Everything is read once, typed, and validated at import of `get_settings()`.
A missing GITHUB_TOKEN fails loudly at startup rather than passing `None` into
an HTTP client and failing later with a confusing 401.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed application configuration.

    Note for Phase 2: avoid field names beginning with `model_` -- Pydantic
    reserves that namespace and will warn. Use `llm_model` / `synthesis_model`.
    """

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- GitHub ---
    github_token: str
    github_api_url: str = "https://api.github.com"
    github_graphql_url: str = "https://api.github.com/graphql"

    # --- LLM providers -------------------------------------------------
    # Read here regardless of which client framework is chosen in Phase 2.
    gemini_api_key: str | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # --- Cache ---
    cache_dir: Path = REPO_ROOT / ".cache"
    cache_ttl_seconds: int = 3600

    # --- Fetch limits (see PLAN.md, "GitHub tools") ---
    readme_max_chars: int = 2_000
    repos_per_page: int = 100


@lru_cache
def get_settings() -> Settings:
    """Cached accessor so settings are constructed exactly once."""
    return Settings()
