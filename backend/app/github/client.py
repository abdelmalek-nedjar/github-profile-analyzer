# http access to the github rest and graphql apis

from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx
from pydantic import TypeAdapter

from app.config import get_settings
from app.github import dependencies
from app.github.cache import cached
from app.github.models import (
    ActivityEvent,
    PinnedRepo,
    PullRequestSummary,
    Repo,
    UserProfile,
)

DEPENDENCY_FILENAMES = (  # for framework detection
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "go.mod",
    "Cargo.toml",
)

DEPENDENCY_MAX_CHARS = 4_000

# one analysis fans out over repos x 5 dependency filenames plus a readme each.
# uncapped that exhausts httpx's 100 connections at about 17 repos; at 20 it
# survives the pool but github starts answering slowly under the sustained
# burst. capped here rather than per batch so every caller shares the budget.
MAX_IN_FLIGHT = 10
_in_flight = asyncio.Semaphore(MAX_IN_FLIGHT)

_repo_list = TypeAdapter(list[Repo])  # built once, reused


# any failure talking to github
class GitHubError(RuntimeError):
    pass


# the user or repo does not exist, or is private
class UserNotFound(GitHubError):
    pass


# the account exists but belongs to an organisation. a kind of not found because
# there really is no user by that name, so the json endpoint answers 404 as well.
class NotAPerson(UserNotFound):
    pass


# the token's rate limit is exhausted
class RateLimited(GitHubError):
    pass


_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    # module-level, never a function argument -- see cache.cached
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
            timeout=30.0,  # a queued burst can leave github slow to answer
        )
    return _client


async def aclose() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _raise_for_status(response: httpx.Response, context: str) -> None:
    if response.status_code == 404:
        raise UserNotFound(f"Not found: {context}")
    # the secondary limit is a 403 with retry-after, and it arrives while the
    # hourly counter still has allowance left
    spent = response.headers.get("x-ratelimit-remaining") == "0"
    wait = response.headers.get("retry-after")
    if response.status_code == 429 or (response.status_code == 403 and (spent or wait)):
        reset = response.headers.get("x-ratelimit-reset", "unknown")
        when = f"retry after {wait}s" if wait else f"resets at epoch {reset}"
        raise RateLimited(f"GitHub rate limit reached ({when})")
    if not response.is_success:
        raise GitHubError(f"GitHub answered {response.status_code} for {context}")


async def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    async with _in_flight:
        try:
            return await _get_client().request(method, url, **kwargs)
        except httpx.HTTPError as error:
            # a timeout or a refused connection, so there is no status to inspect
            raise GitHubError(f"no answer from GitHub ({type(error).__name__})") from error


@cached
async def _get_json(path: str, params: dict[str, Any] | None = None) -> Any:
    response = await _request("GET", path, params=params)
    _raise_for_status(response, path)
    return response.json()


@cached
async def _get_json_or_none(path: str, params: dict[str, Any] | None = None) -> Any:
    # for paths where a 404 is a normal answer, so the none gets cached too
    response = await _request("GET", path, params=params)
    if response.status_code == 404:
        return None
    _raise_for_status(response, path)
    return response.json()


@cached
async def _graphql(query: str, variables: dict[str, Any]) -> Any:
    response = await _request(
        "POST",
        get_settings().github_graphql_url,
        json={"query": query, "variables": variables},
    )
    _raise_for_status(response, "graphql")
    body = response.json()

    # graphql returns 200 even when the query failed, so check the body
    for error in body.get("errors") or []:
        if error.get("type") == "NOT_FOUND":
            raise UserNotFound(error.get("message", "GraphQL: not found"))
        raise GitHubError(f"GraphQL error: {error.get('message')}")

    return body["data"]


def _decode_content(payload: dict[str, Any]) -> str | None:
    # files over ~1 mb come back with encoding "none" and an empty body
    if payload.get("encoding") != "base64":
        return None
    return base64.b64decode(payload.get("content", "")).decode("utf-8", errors="replace")


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n\n[... truncated]"


# the tools, in order:


async def get_user_profile(username: str) -> UserProfile:
    data = await _get_json(f"/users/{username}")
    if data.get("type") == "Organization":
        raise NotAPerson(f"{username} is an organisation")
    return UserProfile.model_validate(data)


async def list_repos(username: str) -> list[Repo]:
    # type=owner is the github default: repos the user owns, not org ones they
    # only belong to. one page, newest push first -- 100 repos is plenty of
    # signal and keeps this a single request.
    data = await _get_json(
        f"/users/{username}/repos",
        params={
            "type": "owner",
            "sort": "pushed",
            "per_page": get_settings().repos_per_page,
        },
    )
    # forks and archived repos are returned, not filtered: "40 forks, 2
    # originals" is itself a finding. Repo carries both flags for the caller.
    return _repo_list.validate_python(data)


async def get_repo_languages(full_name: str) -> dict[str, int]:
    # raw dict, no model -- the keys are data, not a schema
    return await _get_json(f"/repos/{full_name}/languages")


async def get_repo_languages_batch(
    full_names: list[str],
) -> dict[str, dict[str, int]]:
    results = await asyncio.gather(
        *(get_repo_languages(name) for name in full_names),
        return_exceptions=True,
    )

    languages: dict[str, dict[str, int]] = {}
    for name, result in zip(full_names, results, strict=True):
        # one dead repo is skipped, but a rate limit would break every one of
        # them and a half-empty result looks like someone who writes no code
        if isinstance(result, RateLimited):
            raise result
        if isinstance(result, BaseException):
            continue
        languages[name] = result
    return languages


async def get_dependency_files(full_names: list[str]) -> dict[str, dict[str, str]]:
    # flat list of every repo/filename pair, so this is one gather and not a
    # gather per repo
    pairs = [(repo, name) for repo in full_names for name in DEPENDENCY_FILENAMES]
    results = await asyncio.gather(
        *(
            _get_json_or_none(f"/repos/{repo}/contents/{name}")
            for repo, name in pairs
        ),
        return_exceptions=True,
    )

    # every repo we could read gets an entry, empty if it has no such files.
    # an empty dict says "checked, found nothing"; a missing key says nothing.
    found: dict[str, dict[str, str]] = {repo: {} for repo in full_names}
    unread: set[str] = set()
    for (repo, name), result in zip(pairs, results, strict=True):
        if isinstance(result, RateLimited):
            raise result
        if isinstance(result, BaseException):
            unread.add(repo)
            continue
        if result is None:
            continue
        text = _decode_content(result)
        if text is not None:
            # names first, then the cut: half a json file does not parse
            body = dependencies.summarise(name, text) or text
            found[repo][name] = _truncate(body, DEPENDENCY_MAX_CHARS)
    # so a repo we failed to read goes missing rather than claiming to be empty
    return {repo: files for repo, files in found.items() if files or repo not in unread}


async def get_readme(full_name: str) -> str | None:
    # truncated after the cache, not before, so changing readme_max_chars in
    # phase 6 rereads from disk instead of refetching
    payload = await _get_json_or_none(f"/repos/{full_name}/readme")
    if payload is None:
        return None
    text = _decode_content(payload)
    if text is None:
        return None
    return _truncate(text, get_settings().readme_max_chars)


_PINNED_QUERY = """
query($login: String!) {
  user(login: $login) {
    pinnedItems(first: 6, types: REPOSITORY) {
      nodes {
        ... on Repository {
          name
          description
          url
          stargazerCount
          primaryLanguage { name }
          repositoryTopics(first: 10) { nodes { topic { name } } }
        }
      }
    }
  }
}
"""


async def get_pinned_repos(username: str) -> list[PinnedRepo]:
    data = await _graphql(_PINNED_QUERY, {"login": username})

    user = data.get("user")
    if user is None:
        raise UserNotFound(f"Not found: {username}")

    # flattened by hand, not with AliasPath: primaryLanguage is null for a repo
    # with no detected language
    pinned = []
    for node in user["pinnedItems"]["nodes"] or []:
        topic_nodes = (node.get("repositoryTopics") or {}).get("nodes") or []
        pinned.append(
            PinnedRepo(
                name=node["name"],
                description=node.get("description"),
                url=node["url"],
                stargazer_count=node.get("stargazerCount", 0),
                language=(node.get("primaryLanguage") or {}).get("name"),
                topics=[t["topic"]["name"] for t in topic_nodes],
            )
        )
    return pinned


async def get_recent_activity(username: str) -> list[ActivityEvent]:
    # only ~300 events over ~90 days, so this is recency only. trajectory comes
    # from repo created_at / pushed_at instead.
    data = await _get_json(
        f"/users/{username}/events/public",
        params={"per_page": 100},
    )
    return [ActivityEvent.model_validate(event) for event in data]


async def search_user_pull_requests(
    username: str,
    limit: int = 30,
) -> list[PullRequestSummary]:
    # 30 requests/minute, separate from the 5000/hour budget -- the bottleneck
    # of the whole tool set, so call it last and treat it as optional
    data = await _get_json(
        "/search/issues",
        params={
            "q": f"author:{username} is:pr",
            "sort": "updated",
            "per_page": min(limit, 100),
        },
    )

    return [
        PullRequestSummary(
            title=item["title"],
            # "https://api.github.com/repos/owner/name" -> "owner/name"
            repo=item["repository_url"].rsplit("/repos/", 1)[-1],
            state=item["state"],
            merged=(item.get("pull_request") or {}).get("merged_at") is not None,
            created_at=item["created_at"],
            html_url=item["html_url"],
        )
        for item in data.get("items", [])
    ]
