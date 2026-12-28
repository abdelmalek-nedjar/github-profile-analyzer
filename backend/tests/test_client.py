# response parsing and error translation, off fixed payloads -- no network

import base64
import json

import httpx
import pytest

from app.config import Settings
from app.github import client
from app.github.client import GitHubError, NotAPerson, RateLimited, UserNotFound


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    # tests must pass on a fresh clone with no .env
    fake = Settings(github_token="test-token")
    monkeypatch.setattr(client, "get_settings", lambda: fake)
    return fake


def response(status, headers=None):
    return httpx.Response(
        status,
        headers=headers or {},
        request=httpx.Request("GET", "https://api.github.com/x"),
    )


def b64(text):
    return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}


# --- error translation ----------------------------------------------------


def test_404_becomes_user_not_found():
    with pytest.raises(UserNotFound, match="/users/ghost"):
        client._raise_for_status(response(404), "/users/ghost")


def test_exhausted_403_becomes_rate_limited():
    with pytest.raises(RateLimited):
        client._raise_for_status(
            response(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "123"}),
            "/x",
        )


def test_429_with_remaining_zero_becomes_rate_limited():
    with pytest.raises(RateLimited):
        client._raise_for_status(response(429, {"x-ratelimit-remaining": "0"}), "/x")


def test_403_that_is_not_a_rate_limit_does_not_claim_to_be_one():
    with pytest.raises(GitHubError) as caught:
        client._raise_for_status(response(403, {"x-ratelimit-remaining": "42"}), "/x")
    assert not isinstance(caught.value, RateLimited)


def test_a_secondary_limit_is_a_rate_limit_too():
    # github sends this one with allowance still left on the hourly counter
    with pytest.raises(RateLimited):
        client._raise_for_status(
            response(403, {"retry-after": "60", "x-ratelimit-remaining": "42"}), "/x"
        )


@pytest.mark.parametrize("status", [401, 500, 502])
def test_any_other_refusal_is_a_github_error(status):
    # httpx's own error is not one of ours, so it used to reach the page raw
    with pytest.raises(GitHubError, match=str(status)):
        client._raise_for_status(response(status), "/x")


@pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), httpx.ConnectError("refused")])
async def test_no_answer_at_all_is_a_github_error(monkeypatch, error):
    def handler(request):
        raise error

    fake = httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(client, "_get_client", lambda: fake)
    with pytest.raises(GitHubError, match=type(error).__name__):
        await client._get_json.__wrapped__("/x")
    with pytest.raises(GitHubError):
        await client._get_json_or_none.__wrapped__("/x")
    with pytest.raises(GitHubError):
        await client._graphql.__wrapped__("query", {})


def test_200_raises_nothing():
    client._raise_for_status(response(200), "/x")


def test_domain_errors_share_a_base():
    assert issubclass(UserNotFound, GitHubError)
    assert issubclass(RateLimited, GitHubError)


# --- content decoding -----------------------------------------------------


def test_decode_base64_content():
    assert client._decode_content(b64("hello")) == "hello"


def test_decode_rejects_non_base64_encoding():
    # files over ~1 mb come back as encoding "none" with an empty body
    assert client._decode_content({"encoding": "none", "content": ""}) is None


def test_decode_survives_invalid_utf8():
    payload = {"encoding": "base64", "content": base64.b64encode(b"\xff\xfe ok").decode()}
    assert "ok" in client._decode_content(payload)


def test_truncate_leaves_short_text_alone():
    assert client._truncate("abc", 10) == "abc"


def test_truncate_marks_long_text():
    out = client._truncate("x" * 100, 10)
    assert out.startswith("x" * 10)
    assert out.endswith("[... truncated]")


# --- parsing --------------------------------------------------------------

REPO_PAYLOAD = {
    "name": "ky",
    "full_name": "sindresorhus/ky",
    "description": "http client",
    "language": "TypeScript",
    "topics": ["fetch", "http"],
    "stargazers_count": 17049,
    "forks_count": 500,
    "fork": False,
    "archived": False,
    "created_at": "2018-01-01T00:00:00Z",
    "pushed_at": "2026-08-01T00:00:00Z",
    "html_url": "https://github.com/sindresorhus/ky",
}


async def test_get_user_profile_parses(monkeypatch):
    payload = {
        "login": "octocat",
        "name": None,
        "bio": None,
        "blog": "",  # github sends "" rather than null here
        "followers": 3,
        "following": 0,
        "public_repos": 2,
        "created_at": "2011-01-25T18:44:36Z",
        "updated_at": "2026-01-01T00:00:00Z",
        "html_url": "https://github.com/octocat",
    }
    monkeypatch.setattr(client, "_get_json", _returning(payload))
    profile = await client.get_user_profile("octocat")
    assert profile.login == "octocat"
    assert profile.name is None
    assert profile.blog == ""
    assert profile.created_at.year == 2011


async def test_an_organisation_is_not_reported_as_missing(monkeypatch):
    # rest finds it, then the graphql user query says no such login
    payload = {"login": "vercel", "type": "Organization"}
    monkeypatch.setattr(client, "_get_json", _returning(payload))
    with pytest.raises(NotAPerson, match="vercel"):
        await client.get_user_profile("vercel")


async def test_list_repos_parses_an_array(monkeypatch):
    monkeypatch.setattr(client, "_get_json", _returning([REPO_PAYLOAD, REPO_PAYLOAD]))
    repos = await client.list_repos("sindresorhus")
    assert len(repos) == 2
    assert repos[0].full_name == "sindresorhus/ky"
    assert repos[0].topics == ["fetch", "http"]


async def test_list_repos_keeps_forks_and_archived(monkeypatch):
    # the tool does not filter -- "lots of forks, few originals" is a finding
    forked = REPO_PAYLOAD | {"name": "f", "full_name": "u/f", "fork": True}
    archived = REPO_PAYLOAD | {"name": "a", "full_name": "u/a", "archived": True}
    monkeypatch.setattr(client, "_get_json", _returning([REPO_PAYLOAD, forked, archived]))
    repos = await client.list_repos("u")
    assert len(repos) == 3
    assert [r.fork for r in repos] == [False, True, False]


async def test_list_repos_handles_null_pushed_at(monkeypatch):
    empty = REPO_PAYLOAD | {"pushed_at": None}
    monkeypatch.setattr(client, "_get_json", _returning([empty]))
    assert (await client.list_repos("u"))[0].pushed_at is None


async def test_recent_activity_flattens_nested_repo_name(monkeypatch):
    payload = [
        {"type": "PushEvent",
         "repo": {"id": 1, "name": "u/r", "url": "..."},
         "created_at": "2026-08-27T10:00:00Z"},
    ]
    monkeypatch.setattr(client, "_get_json", _returning(payload))
    events = await client.get_recent_activity("u")
    assert events[0].repo_name == "u/r"  # AliasPath("repo", "name")
    assert events[0].type == "PushEvent"


async def test_pull_requests_slice_repo_out_of_the_api_url(monkeypatch):
    payload = {"items": [
        {"title": "Fix retries",
         "repository_url": "https://api.github.com/repos/sindresorhus/got",
         "state": "closed",
         "pull_request": {"merged_at": "2026-01-02T00:00:00Z"},
         "created_at": "2026-01-01T00:00:00Z",
         "html_url": "https://github.com/sindresorhus/got/pull/1"},
        {"title": "Open one",
         "repository_url": "https://api.github.com/repos/pallets/flask",
         "state": "open",
         "pull_request": {"merged_at": None},
         "created_at": "2026-01-01T00:00:00Z",
         "html_url": "https://github.com/pallets/flask/pull/2"},
    ]}
    monkeypatch.setattr(client, "_get_json", _returning(payload))
    prs = await client.search_user_pull_requests("u")
    assert [p.repo for p in prs] == ["sindresorhus/got", "pallets/flask"]
    assert [p.merged for p in prs] == [True, False]


async def test_pull_requests_empty_result(monkeypatch):
    monkeypatch.setattr(client, "_get_json", _returning({"total_count": 0, "items": []}))
    assert await client.search_user_pull_requests("u") == []


# --- graphql --------------------------------------------------------------


async def test_pinned_repos_flatten_nullable_language(monkeypatch):
    data = {"user": {"pinnedItems": {"nodes": [
        {"name": "awesome", "description": "a list", "url": "https://x",
         "stargazerCount": 500846, "primaryLanguage": None,
         "repositoryTopics": {"nodes": [{"topic": {"name": "awesome"}}]}},
        {"name": "ky", "description": None, "url": "https://y",
         "stargazerCount": 17049, "primaryLanguage": {"name": "TypeScript"},
         "repositoryTopics": {"nodes": []}},
    ]}}}
    monkeypatch.setattr(client, "_graphql", _returning(data))
    pinned = await client.get_pinned_repos("u")
    assert pinned[0].language is None  # this is why AliasPath was not used
    assert pinned[0].topics == ["awesome"]
    assert pinned[1].language == "TypeScript"


async def test_pinned_repos_handles_nobody_pinned(monkeypatch):
    monkeypatch.setattr(
        client, "_graphql", _returning({"user": {"pinnedItems": {"nodes": []}}})
    )
    assert await client.get_pinned_repos("u") == []


async def test_graphql_not_found_error_becomes_user_not_found(monkeypatch):
    # graphql answers 200 even when the query failed, so the body is checked
    def handler(request):
        return httpx.Response(
            200,
            json={"data": {"user": None},
                  "errors": [{"type": "NOT_FOUND", "message": "Could not resolve"}]},
        )

    fake = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(client, "_get_client", lambda: fake)
    with pytest.raises(UserNotFound, match="Could not resolve"):
        await client._graphql.__wrapped__("query", {"login": "ghost"})


# --- batching -------------------------------------------------------------


async def test_languages_batch_drops_failures_but_keeps_the_rest(monkeypatch):
    async def fake(full_name):
        if full_name == "u/bad":
            raise UserNotFound("gone")
        return {"Python": 1}

    monkeypatch.setattr(client, "get_repo_languages", fake)
    out = await client.get_repo_languages_batch(["u/a", "u/bad", "u/b"])
    assert set(out) == {"u/a", "u/b"}


async def test_languages_batch_reraises_rate_limited(monkeypatch):
    async def fake(full_name):
        raise RateLimited("exhausted")

    monkeypatch.setattr(client, "get_repo_languages", fake)
    with pytest.raises(RateLimited):
        await client.get_repo_languages_batch(["u/a"])


async def test_dependency_files_only_keeps_what_exists(monkeypatch):
    async def fake(path):
        if path.endswith("pyproject.toml"):
            return b64("[project]\ndependencies = ['httpx>=0.27']")
        return None  # the other four filenames 404

    monkeypatch.setattr(client, "_get_json_or_none", fake)
    out = await client.get_dependency_files(["u/a", "u/b"])
    assert set(out) == {"u/a", "u/b"}  # every repo gets an entry
    assert list(out["u/a"]) == ["pyproject.toml"]
    assert out["u/a"]["pyproject.toml"] == "dependencies: httpx"


async def test_dependency_files_reports_empty_repos_explicitly(monkeypatch):
    monkeypatch.setattr(client, "_get_json_or_none", _returning(None))
    out = await client.get_dependency_files(["u/a"])
    assert out == {"u/a": {}}  # "checked, found nothing", not silence


async def test_dependency_files_leave_out_a_repo_that_could_not_be_read(monkeypatch):
    # an empty entry means "checked, found nothing", which a failed lookup is not
    async def fake(path):
        if path.startswith("/repos/u/down/"):
            raise GitHubError("502")
        return None

    monkeypatch.setattr(client, "_get_json_or_none", fake)
    assert await client.get_dependency_files(["u/a", "u/down"]) == {"u/a": {}}


async def test_dependency_files_keep_what_was_read_beside_a_failure(monkeypatch):
    async def fake(path):
        if path.endswith("go.mod"):
            raise GitHubError("502")
        found = path.endswith("package.json")
        return b64('{"dependencies": {"react": "18"}}') if found else None

    monkeypatch.setattr(client, "_get_json_or_none", fake)
    out = await client.get_dependency_files(["u/a"])
    assert out == {"u/a": {"package.json": "dependencies: react"}}


async def test_dependencies_are_read_before_anything_is_cut(monkeypatch):
    # package.json keeps them near the end, which is the part a cut removes
    text = json.dumps({"description": "x" * 9_000, "dependencies": {"react": "18"}})

    async def fake(path):
        return b64(text) if path.endswith("package.json") else None

    monkeypatch.setattr(client, "_get_json_or_none", fake)
    out = await client.get_dependency_files(["u/a"])
    assert out["u/a"]["package.json"] == "dependencies: react"


async def test_a_dependency_file_we_cannot_parse_is_shown_cut(monkeypatch):
    async def fake(path):
        return b64("x" * 99_999) if path.endswith("package.json") else None

    monkeypatch.setattr(client, "_get_json_or_none", fake)
    out = await client.get_dependency_files(["u/a"])
    body = out["u/a"]["package.json"]
    assert len(body) < client.DEPENDENCY_MAX_CHARS + 50
    assert body.endswith("[... truncated]")


async def test_readme_is_none_when_absent(monkeypatch):
    monkeypatch.setattr(client, "_get_json_or_none", _returning(None))
    assert await client.get_readme("u/a") is None


async def test_readme_is_truncated(monkeypatch):
    monkeypatch.setattr(client, "_get_json_or_none", _returning(b64("y" * 50_000)))
    text = await client.get_readme("u/a")
    assert text.endswith("[... truncated]")


# --- helpers --------------------------------------------------------------


def _returning(value):
    async def fake(*args, **kwargs):
        return value

    return fake
