# application settings, read once and validated by get_settings()
# a missing GITHUB_TOKEN fails loudly here rather than passing none into an http
# client and failing later with a confusing 401.

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # no field may start with model_ -- pydantic reserves that namespace and
    # will warn. use llm_model / synthesis_model in phase 2.
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- github ---
    github_token: str
    github_api_url: str = "https://api.github.com"
    github_graphql_url: str = "https://api.github.com/graphql"

    # --- llm providers ---
    # read here whichever client framework phase 2 settles on
    gemini_api_key: str | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # --- llm ---
    # litellm routes on the model prefix, so "groq/..." vs "gemini/..." picks
    # the provider too. swapping both is one change here.
    llm_model: str = "groq/qwen/qwen3.8-27b"
    # kept separate on purpose: if phase 5's evals say the final write-up needs
    # a stronger model, that is this line and nothing else.
    synthesis_model: str = "groq/qwen/qwen3.8-27b"
    llm_max_tokens: int = 4_000
    # 0.3 suits qwen. gemini 3 warns that anything under 1.0 degrades its
    # reasoning, and is deprecating the parameter -- raise this when switching.
    llm_temperature: float = 0.3

    # --- cache ---
    cache_dir: Path = REPO_ROOT / ".cache"
    cache_ttl_seconds: int = 3600

    # --- fetch limits (see PLAN.md, "GitHub tools") ---
    readme_max_chars: int = 2_000
    repos_per_page: int = 100


@lru_cache
def get_settings() -> Settings:
    # cached so settings are constructed exactly once
    return Settings()
