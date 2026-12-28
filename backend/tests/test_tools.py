# tool schemas, dispatch, and the rule that execute never raises

import json

import pytest

from app.analysis import tools
from app.github.client import RateLimited, UserNotFound
from app.github.models import ActivityEvent, PullRequestSummary
from tests.test_prompts import PROFILE, REPO


def test_every_schema_is_shaped_the_way_providers_expect():
    for schema in tools.SCHEMAS:
        assert schema["type"] == "function"
        fn = schema["function"]
        assert fn["name"] and fn["description"]
        assert fn["parameters"]["type"] == "object"
        assert fn["parameters"]["required"]


def test_dispatch_covers_every_schema_and_nothing_else():
    assert set(tools.NAMES) == set(tools.DISPATCH)


def test_all_eight_plan_tools_are_present():
    assert set(tools.NAMES) == {
        "get_user_profile", "list_repos", "get_repo_languages",
        "get_dependency_files", "get_readme", "get_pinned_repos",
        "get_recent_activity", "search_user_pull_requests",
    }


def test_batched_tools_take_a_list():
    for name in ("get_repo_languages", "get_dependency_files"):
        schema = next(s for s in tools.SCHEMAS if s["function"]["name"] == name)
        assert schema["function"]["parameters"]["properties"]["full_names"]["type"] == "array"


def test_descriptions_warn_about_the_expensive_tools():
    by_name = {s["function"]["name"]: s["function"]["description"] for s in tools.SCHEMAS}
    assert "expensive" in by_name["get_readme"].lower()
    assert "rate limited" in by_name["search_user_pull_requests"].lower()


# --- execute -------------------------------------------------------------


async def test_pydantic_results_become_json(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_user_profile", _returning(PROFILE))
    out = json.loads(await tools.execute("get_user_profile", '{"username": "octocat"}'))
    assert out["login"] == "octocat"


async def test_lists_of_models_become_json(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_pinned_repos", _returning([REPO, REPO]))
    out = json.loads(await tools.execute("get_pinned_repos", '{"username": "u"}'))
    assert len(out) == 2
    assert out[0]["full_name"] == "sindresorhus/ky"


async def test_every_repository_reaches_the_model(monkeypatch):
    # as json the cap kept 14 of sindresorhus's 100, and the list is newest push
    # first, so what vanished was the older work trajectory is read from
    repos = [
        REPO.model_copy(update={"full_name": f"u/repo-{i:03}", "description": "x" * 120})
        for i in range(100)
    ]
    monkeypatch.setitem(tools.DISPATCH, "list_repos", _returning(repos))
    out = await tools.execute("list_repos", '{"username": "u"}')
    assert [r.full_name for r in repos if r.full_name not in out] == []


async def test_recent_activity_covers_every_event(monkeypatch):
    # as json the cap kept the newest half, so a busy month looked like a busy week
    events = [
        ActivityEvent.model_validate({
            "type": "PushEvent",
            "repo": {"name": "someone/a-fairly-long-repository-name"},
            "created_at": f"2026-{month:02}-{day:02}T00:00:00Z",
        })
        for month in (8, 7, 6, 5) for day in range(25, 0, -1)
    ]
    monkeypatch.setitem(tools.DISPATCH, "get_recent_activity", _returning(events))
    out = await tools.execute("get_recent_activity", '{"username": "u"}')
    assert "100 events from 2026-05-01 to 2026-08-25" in out


async def test_every_pull_request_reaches_the_model(monkeypatch):
    found = [
        PullRequestSummary(
            title=f"Fix number {i:02} in a title of an ordinary sort of length",
            repo="an-organisation/a-repository-name", state="closed", merged=True,
            created_at="2026-01-01T00:00:00Z",
            html_url=f"https://github.com/an-organisation/a-repository-name/pull/{i}",
        )
        for i in range(30)
    ]
    monkeypatch.setitem(tools.DISPATCH, "search_user_pull_requests", _returning(found))
    out = await tools.execute("search_user_pull_requests", '{"username": "u"}')
    assert [i for i in range(30) if f"Fix number {i:02}" not in out] == []


async def test_languages_reach_the_model_for_a_hundred_repositories(monkeypatch):
    names = [f"someone/repository-number-{i:03}" for i in range(100)]
    found = {n: {"TypeScript": 120_000, "JavaScript": 9_000, "HTML": 100} for n in names}
    monkeypatch.setitem(tools.DISPATCH, "get_repo_languages", _returning(found))
    out = await tools.execute("get_repo_languages", json.dumps({"full_names": names}))
    assert [n for n in names if f"{n}: TypeScript" not in out] == []


async def test_languages_still_name_a_repository_that_failed(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_repo_languages",
                        _returning({"u/a": {"Python": 5_000}}))
    out = await tools.execute("get_repo_languages", '{"full_names": ["u/a", "u/b"]}')
    assert out.startswith("lookup failed: u/b\n")
    assert "u/a: Python" in out


async def test_a_partly_failed_lookup_names_what_is_missing(monkeypatch):
    # shown one repository of two, a model reads the other as having nothing
    monkeypatch.setitem(tools.DISPATCH, "get_dependency_files",
                        _returning({"u/a": {"go.mod": "module a"}}))
    out = json.loads(await tools.execute("get_dependency_files",
                                         '{"full_names": ["u/a", "u/b"]}'))
    assert out["lookup failed"] == ["u/b"]
    assert out["u/a"] == {"go.mod": "module a"}


async def test_a_wholly_failed_lookup_is_an_error(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_repo_languages", _returning({}))
    out = json.loads(await tools.execute("get_repo_languages", '{"full_names": ["u/a"]}'))
    assert "u/a" in out["error"]


async def test_plain_dicts_pass_through(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_dependency_files",
                        _returning({"u/a": {"go.mod": "x"}}))
    out = json.loads(await tools.execute("get_dependency_files", '{"full_names": ["u/a"]}'))
    assert out == {"u/a": {"go.mod": "x"}}


async def test_none_result_is_json_null(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_readme", _returning(None))
    assert await tools.execute("get_readme", '{"full_name": "u/a"}') == "null"


# every one of these must come back as a readable result, never an exception --
# a dead tool call should not end the analysis
async def test_unknown_tool_name():
    out = json.loads(await tools.execute("no_such_tool", "{}"))
    assert "no such tool" in out["error"]


async def test_malformed_arguments():
    out = json.loads(await tools.execute("get_user_profile", "{not json"))
    assert "not valid json" in out["error"]


async def test_wrong_argument_names(monkeypatch):
    async def strict(username):
        return PROFILE

    monkeypatch.setitem(tools.DISPATCH, "get_user_profile", strict)
    out = json.loads(await tools.execute("get_user_profile", '{"user": "octocat"}'))
    assert "wrong arguments" in out["error"]


async def test_github_failure_becomes_a_result(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_user_profile", _raising(UserNotFound("gone")))
    out = json.loads(await tools.execute("get_user_profile", '{"username": "ghost"}'))
    assert out["error"] == "UserNotFound: gone"


async def test_rate_limit_becomes_a_result_too(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "list_repos", _raising(RateLimited("exhausted")))
    out = json.loads(await tools.execute("list_repos", '{"username": "u"}'))
    assert "RateLimited" in out["error"]


async def test_a_failed_result_can_be_told_from_a_readme_that_mentions_one(monkeypatch):
    monkeypatch.setitem(tools.DISPATCH, "get_readme", _raising(RateLimited("exhausted")))
    assert tools.failed(await tools.execute("get_readme", '{"full_name": "u/a"}'))
    monkeypatch.setitem(tools.DISPATCH, "get_readme", _returning('{"error": "an example"}'))
    assert not tools.failed(await tools.execute("get_readme", '{"full_name": "u/a"}'))


async def test_empty_arguments_are_treated_as_no_arguments(monkeypatch):
    async def strict(username):
        return PROFILE

    monkeypatch.setitem(tools.DISPATCH, "get_user_profile", strict)
    out = json.loads(await tools.execute("get_user_profile", ""))
    assert "wrong arguments" in out["error"]  # username is required


async def test_results_are_truncated(monkeypatch):
    monkeypatch.setattr(tools.get_settings(), "tool_result_max_chars", 200, raising=False)
    monkeypatch.setitem(tools.DISPATCH, "get_readme", _returning("x" * 9_000))
    out = await tools.execute("get_readme", '{"full_name": "u/a"}')
    assert len(out) < 300
    assert out.endswith("...[truncated]")


@pytest.mark.parametrize("name", tools.NAMES)
def test_every_dispatch_target_is_callable(name):
    assert callable(tools.DISPATCH[name])


def _returning(value):
    async def fake(**kwargs):
        return value

    return fake


def _raising(error):
    async def fake(**kwargs):
        raise error

    return fake
