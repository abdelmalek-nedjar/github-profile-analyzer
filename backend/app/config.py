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
    llm_model: str = "gemini/gemini-3.1-flash-lite"
    # kept separate on purpose: if phase 5's evals say the final write-up needs
    # a stronger model, that is this line and nothing else.
    synthesis_model: str = "gemini/gemini-3.1-flash-lite"
    llm_max_tokens: int = 4_000
    # none means send nothing and take the provider default. gemini 3 degrades
    # below 1.0 and is deprecating the parameter; set this only for a provider
    # that needs it.
    llm_temperature: float | None = None

    # transient 503s from gemini are common enough that one untried failure
    # per eval sweep was landing in the scores as a real result. two rather
    # than four because the chain below multiplies this: four models at four
    # attempts is 28-84s of backoff alone, against vercel's 60s ceiling, so a
    # full outage would time out instead of showing the failure message. a
    # second model is a better answer to a 503 than a third attempt anyway.
    llm_max_attempts: int = 2
    llm_retry_base_seconds: float = 2.0

    # tried in order once the primary has used up its attempts. same-provider
    # hops first: "high demand" is reported per model, so another gemini is the
    # cheapest thing that actually fixes the 503 this was built for.
    #
    # the last entry is deliberately not gemini. "reported per model" is true;
    # *caused* per model is not, and the three hops above share one free-tier
    # pool, so a capacity event took all of them together in production. groq is
    # the only other key we hold, and it is reachable only with the evidence cut
    # to fit -- see llm_prompt_caps.
    llm_fallbacks: list[str] = [
        "gemini/gemini-3.5-flash",
        "gemini/gemini-3.7-flash",
        "gemini/gemini-3.8-flash",
        "groq/openai/gpt-oss-120b",
    ]

    # output ceilings for a fallback that cannot take the committed sizing
    llm_token_caps: dict[str, int] = {"groq/openai/gpt-oss-120b": 1_500}

    # prompt ceilings, in characters, for the same models. groq's free tier is
    # 8,000 tokens a minute and counts max_tokens as reserved, while synthesis
    # sends ~9,500 prompt tokens -- so it used to 429 before any output ceiling
    # applied, which is why it sat out of the chain. 20,000 characters is roughly
    # 5,000 tokens, leaving the 1,500 above well inside the minute's budget.
    #
    # characters, not tokens, because the cut happens before a tokeniser is
    # loaded and because being approximate here is cheap: the cost of guessing
    # low is a shorter analysis from a model that only runs when the primary
    # provider is down.
    llm_prompt_caps: dict[str, int] = {"groq/openai/gpt-oss-120b": 20_000}

    # --- pipeline sizing ---
    # dials for how much evidence reaches the model. groq's free tier counts
    # max_tokens against an 8000/minute budget shared by every call, so these
    # have to come down a long way to run there.
    select_limit: int = 10
    repo_render_limit: int = 40
    selection_max_tokens: int = 400
    synthesis_max_tokens: int = 3_000

    # --- agent loop ---
    # every tool result is resent on every later turn, so both of these are
    # really cost controls rather than safety rails
    agent_max_turns: int = 8
    tool_result_max_chars: int = 6_000
    # the one result every other lookup depends on, so it gets more room. a
    # hundred repositories take about 8,500 before any descriptions.
    repo_list_max_chars: int = 10_000

    # wall clock, unlike the turn cap. a slow github makes eight turns take far
    # longer than eight fast ones, and the platform's deadline does not grow to
    # match -- so a slow read used to spend its whole budget gathering and get
    # cut off before synthesis wrote a token, which reaches the browser as a
    # blank page rather than as any failure we could name. checked between
    # turns, so it stops the next turn rather than interrupting one.
    agent_gather_budget_seconds: float = 90.0

    # --- own endpoint ---
    # analyses per caller per hour. guards the provider bill, not availability.
    # 0 disables it, which is what the tests and the eval harness want.
    rate_limit_per_hour: int = 5

    # shared with the next route so only our own frontend can reach the
    # analysis endpoints. unset means open, which is local dev and the tests.
    internal_api_key: str | None = None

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
