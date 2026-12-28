# the github client, described to a model, plus the dispatch that runs it
#
# descriptions are written for a reader who cannot see the code: they say what
# the tool costs and when not to call it, because that is what the model gets
# wrong.

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel

from app.analysis import prompts
from app.config import get_settings
from app.github import client
from app.github.client import GitHubError

log = logging.getLogger(__name__)

_USERNAME = {
    "type": "object",
    "properties": {"username": {"type": "string", "description": "GitHub login"}},
    "required": ["username"],
}

_FULL_NAMES = {
    "type": "object",
    "properties": {
        "full_names": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Repositories as owner/name, from list_repos",
        }
    },
    "required": ["full_names"],
}


def _tool(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


SCHEMAS = [
    _tool(
        "get_user_profile",
        "Bio, company, location, follower counts, account age and public repo "
        "count. Start here.",
        _USERNAME,
    ),
    _tool(
        "list_repos",
        "Every repository the user owns, newest push first, with language, "
        "stars, topics, description, creation and push dates, and whether each "
        "is a fork or archived. Call this second: every other tool needs the "
        "owner/name strings it returns.",
        _USERNAME,
    ),
    _tool(
        "get_repo_languages",
        "Byte counts per language for several repositories at once. Pass every "
        "repository you care about in one call rather than one per call. Skip "
        "forks: their bytes are the original author's work.",
        _FULL_NAMES,
    ),
    _tool(
        "get_dependency_files",
        "The libraries named in package.json, requirements.txt, pyproject.toml, "
        "go.mod and Cargo.toml, for several repositories at once. This is where "
        "framework and tool "
        "evidence actually lives; language statistics alone cannot tell you "
        "whether Python means Django or PyTorch.",
        _FULL_NAMES,
    ),
    _tool(
        "get_readme",
        "One repository's README, truncated. Expensive: the text stays in the "
        "conversation for every later turn. Fetch only repositories you intend "
        "to write about.",
        {
            "type": "object",
            "properties": {
                "full_name": {"type": "string", "description": "owner/name"}
            },
            "required": ["full_name"],
        },
    ),
    _tool(
        "get_pinned_repos",
        "The repositories the user chose to pin to their profile. The strongest "
        "signal of what they think their best work is.",
        _USERNAME,
    ),
    _tool(
        "get_recent_activity",
        "Public events from roughly the last 90 days. A recency signal only -- "
        "an empty result means quiet for three months, not never active. Do not "
        "use it to judge trajectory; repository creation and push dates cover a "
        "far longer period.",
        _USERNAME,
    ),
    _tool(
        "search_user_pull_requests",
        "Pull requests the user opened anywhere, including other people's "
        "repositories. The only collaboration evidence available. Rate limited "
        "to 30 requests per minute, so call it once at most.",
        _USERNAME,
    ),
]

DISPATCH = {
    "get_user_profile": client.get_user_profile,
    "list_repos": client.list_repos,
    "get_repo_languages": client.get_repo_languages_batch,
    "get_dependency_files": client.get_dependency_files,
    "get_readme": client.get_readme,
    "get_pinned_repos": client.get_pinned_repos,
    "get_recent_activity": client.get_recent_activity,
    "search_user_pull_requests": client.search_user_pull_requests,
}

NAMES = [schema["function"]["name"] for schema in SCHEMAS]


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


_UNREAD = "lookup failed"


# the batch lookups leave out what they could not read. a model shown two
# repositories of three takes the third as empty, so the gap is said outright --
# and said first, because the end of a long result is what gets cut.
def _name_the_gaps(asked: list[str], found: dict[str, Any]) -> dict[str, Any]:
    unread = [name for name in asked if name not in found]
    if not unread:
        return found
    if not found:
        raise GitHubError(f"could not read {', '.join(unread)}")
    return {_UNREAD: unread} | found


def _render_languages(found: dict[str, Any]) -> str:
    unread = found.pop(_UNREAD, [])
    text = prompts.render_languages(found)
    return f"{_UNREAD}: {', '.join(unread)}\n{text}" if unread else text


# results that can run long are written as text. field names are most of their
# json, and at that length the cap in execute dropped the end without saying what
# was in it -- 86 of one person's 100 repositories.
_RENDERERS = {
    "list_repos": lambda repos: prompts.render_repo_index(
        repos, get_settings().repo_list_max_chars
    ),
    "get_repo_languages": _render_languages,
    "get_recent_activity": prompts.render_activity,
    "search_user_pull_requests": prompts.render_pull_requests,
}


def failed(result: str) -> bool:
    # every failure below is this one shape. a readme quoting the same text is a
    # json string, so it opens with a quote mark instead.
    return result.startswith('{"error": ')


async def execute(name: str, arguments: str) -> str:
    # anything that goes wrong becomes a result the model can read and react to,
    # never an exception -- a dead tool call should not end the analysis
    if name not in DISPATCH:
        return json.dumps({"error": f"no such tool: {name}"})

    try:
        parsed = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return json.dumps({"error": "arguments were not valid json"})

    try:
        result = await DISPATCH[name](**parsed)
        if "full_names" in parsed:
            result = _name_the_gaps(parsed["full_names"], result)
    except TypeError as error:
        return json.dumps({"error": f"wrong arguments for {name}: {error}"})
    except Exception as error:
        log.warning("tool %s failed: %s", name, error)
        return json.dumps({"error": f"{type(error).__name__}: {error}"})

    if name in _RENDERERS:
        return _RENDERERS[name](result)

    text = json.dumps(_plain(result), ensure_ascii=False)
    limit = get_settings().tool_result_max_chars
    if len(text) > limit:
        text = text[:limit] + " ...[truncated]"
    return text
