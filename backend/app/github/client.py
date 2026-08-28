"""HTTP access to the GitHub REST and GraphQL APIs.

Only `get_user_profile` is implemented. It establishes the pattern the
remaining seven tools in PLAN.md follow: a cached raw-JSON fetch, then
validation into a model from `models.py`.

Still to build (Phase 1):
    list_repos                 GET  /users/{u}/repos?sort=pushed&per_page=100
    get_repo_languages         GET  /repos/{o}/{r}/languages        -- batched
    get_dependency_files       GET  /repos/{o}/{r}/contents/{path}  -- batched
    get_readme                 GET  /repos/{o}/{r}/readme           -- truncate
    get_pinned_repos           GraphQL pinnedItems
    get_recent_activity        GET  /users/{u}/events/public
    search_user_pull_requests  GET  /search/issues                  -- 30/min
"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import get_settings
from app.github.cache import cached
from app.github.models import UserProfile


class GitHubError(RuntimeError):
    """Any failure talking to GitHub."""


class UserNotFound(GitHubError):
    """The username (or repository) does not exist, or is private."""


class RateLimited(GitHubError):
    """The token's rate limit is exhausted."""


_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    """Module-level client, created on first use.

    Deliberately not passed as an argument -- see the warning in `cache.cached`.
    """
    global _client
    if _client is None:
        settings = get_settings()
        _client = httpx.AsyncClient(
            base_url=settings.github_api_url,
            headers={
                "Authorization": f"Bearer {settings.github_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "github-profile-analyzer",
            },
            timeout=20.0,
        )
    return _client


async def aclose() -> None:
    """Close the shared client. Called from the FastAPI lifespan and scripts."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _raise_for_status(response: httpx.Response, context: str) -> None:
    """Translate GitHub's HTTP errors into domain errors."""
    if response.status_code == 404:
        raise UserNotFound(f"Not found: {context}")
    if (
        response.status_code in (403, 429)
        and response.headers.get("x-ratelimit-remaining") == "0"
    ):
        reset = response.headers.get("x-ratelimit-reset", "unknown")
        raise RateLimited(f"GitHub rate limit exhausted (resets at epoch {reset})")
    response.raise_for_status()


@cached
async def _get_json(path: str, params: dict[str, Any] | None = None) -> Any:
    """Cached GET returning parsed JSON. The single REST entry point."""
    response = await _get_client().get(path, params=params)
    _raise_for_status(response, path)
    return response.json()


async def get_user_profile(username: str) -> UserProfile:
    """Bio, company, follower counts, account age, public repo count."""
    data = await _get_json(f"/users/{username}")
    return UserProfile.model_validate(data)
