# the fixed-fetch two-call chain
#
# fetch what is cheap, ask the model which repos are worth a deep fetch, fetch
# those, then write the analysis. no tool calling -- that is phase 3's agent.

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from app import sse
from app.analysis import prompts
from app.analysis.llm import Completion, Finished, complete
from app.analysis.synthesis import stream_analysis, write_analysis
from app.config import get_settings
from app.github import client
from app.github.models import ActivityEvent, PinnedRepo, Repo, UserProfile

log = logging.getLogger(__name__)

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


@dataclass
class Analysis:
    username: str
    markdown: str
    selected: list[str]
    selection_reason: str
    repo_count: int
    elapsed_ms: float
    completions: list[Completion] = field(default_factory=list)

    @property
    def prompt_tokens(self) -> int:
        return sum(c.prompt_tokens for c in self.completions)

    @property
    def completion_tokens(self) -> int:
        return sum(c.completion_tokens for c in self.completions)

    @property
    def cost_usd(self) -> float | None:
        costs = [c.cost_usd for c in self.completions if c.cost_usd is not None]
        return sum(costs) if costs else None


async def _fetch_fixed(
    username: str,
) -> tuple[UserProfile, list[Repo], list[PinnedRepo], list[ActivityEvent]]:
    # first and alone: it is what tells a typo from an organisation, and in one
    # gather the pinned query could fail sooner and blur the two
    profile = await client.get_user_profile(username)
    repos, pinned, events = await asyncio.gather(
        client.list_repos(username),
        client.get_pinned_repos(username),
        client.get_recent_activity(username),
    )
    return profile, repos, pinned, events


def _parse_selection(text: str, valid: set[str]) -> tuple[list[str], str]:
    try:
        payload = json.loads(_FENCE.sub("", text.strip()))
    except json.JSONDecodeError:
        log.warning("selection call did not return json: %r", text[:200])
        return [], "unparseable selection response"

    # valid json is not yet the shape we asked for: a bare list, a null and a list
    # of objects all parse
    repos = payload.get("repos") if isinstance(payload, dict) else None
    if not isinstance(repos, list):
        log.warning("selection call returned the wrong shape: %r", text[:200])
        return [], "unparseable selection response"

    chosen = [name for name in repos if isinstance(name, str) and name in valid]
    dropped = len(repos) - len(chosen)
    if dropped:
        log.warning("selection named %d repos that do not exist", dropped)
    return chosen[: get_settings().select_limit], str(payload.get("reason") or "")


def _fallback_selection(repos: list[Repo], pinned: list[PinnedRepo]) -> list[str]:
    pinned_names = {p.name for p in pinned}
    ranked = sorted(
        (r for r in repos if not r.fork and not r.archived),
        key=lambda r: (r.name in pinned_names, r.pushed_at or r.created_at),
        reverse=True,
    )
    return [r.full_name for r in ranked[: get_settings().select_limit]]


async def _select_repos(
    profile: UserProfile,
    repos: list[Repo],
    pinned: list[PinnedRepo],
    events: list[ActivityEvent],
) -> tuple[list[str], str, Completion]:
    settings = get_settings()
    messages = [
        {"role": "system",
         "content": prompts.SELECT_SYSTEM % {"limit": settings.select_limit}},
        {
            "role": "user",
            "content": prompts.selection_user_prompt(
                profile, repos, pinned, events, settings.repo_render_limit
            ),
        },
    ]
    completion = await complete(messages, max_tokens=settings.selection_max_tokens)
    selected, reason = _parse_selection(completion.text, {r.full_name for r in repos})

    if not selected:
        selected = _fallback_selection(repos, pinned)
        reason = "fell back to pinned and most recently pushed"
    return selected, reason, completion


async def analyze(username: str) -> Analysis:
    started = time.perf_counter()

    profile, repos, pinned, events = await _fetch_fixed(username)
    selected, reason, selection = await _select_repos(profile, repos, pinned, events)
    log.info("selected %d repos for %s: %s", len(selected), username, selected)

    # languages cover every repo shown, not just the selected ones: weighting
    # them by recency is impossible from a sample chosen for being interesting.
    # forks are excluded because their bytes are someone else's work.
    language_targets = [
        r.full_name for r in repos if not r.fork
    ][: get_settings().repo_render_limit]

    languages, dependencies, readme_texts = await asyncio.gather(
        client.get_repo_languages_batch(language_targets),
        client.get_dependency_files(selected),
        asyncio.gather(*(client.get_readme(name) for name in selected)),
    )
    readmes = dict(zip(selected, readme_texts, strict=True))

    evidence = prompts.synthesis_user_prompt(
        profile, repos, pinned, events, languages, dependencies, readmes,
        get_settings().repo_render_limit,
    )
    written = await write_analysis(username, evidence)

    return Analysis(
        username=username,
        markdown=written.text,
        selected=selected,
        selection_reason=reason,
        repo_count=len(repos),
        elapsed_ms=(time.perf_counter() - started) * 1000,
        completions=[selection, written],
    )


async def _deep_fetch(repos, selected):
    language_targets = [r.full_name for r in repos if not r.fork][
        : get_settings().repo_render_limit
    ]
    languages, dependencies, readme_texts = await asyncio.gather(
        client.get_repo_languages_batch(language_targets),
        client.get_dependency_files(selected),
        asyncio.gather(*(client.get_readme(name) for name in selected)),
    )
    return languages, dependencies, dict(zip(selected, readme_texts, strict=True))


async def stream(username: str) -> AsyncIterator[str]:
    yield sse.start(username, "pipeline")
    completions: list[Completion] = []

    # the fetches are not model-chosen here, but they are the same work the
    # agent announces, so the client can render one kind of event either way
    yield sse.tool_call("fixed-fetch", "fetch_profile_and_repos", f'{{"username": "{username}"}}')
    profile, repos, pinned, events = await _fetch_fixed(username)
    yield sse.tool_result(
        "fixed-fetch",
        f"{len(repos)} repos, {len(pinned)} pinned, {len(events)} events",
    )

    selected, reason, selection = await _select_repos(profile, repos, pinned, events)
    completions.append(selection)
    yield sse.tool_call("selection", "select_repos", json.dumps({"reason": reason}))

    languages, dependencies, readmes = await _deep_fetch(repos, selected)
    yield sse.tool_result("selection", json.dumps(selected))

    evidence = prompts.synthesis_user_prompt(
        profile, repos, pinned, events, languages, dependencies, readmes,
        get_settings().repo_render_limit,
    )
    yield sse.text_start()
    async for event in stream_analysis(username, evidence):
        if isinstance(event, Finished):
            completions.append(event.completion)
        else:
            yield sse.text_delta(event.text)
    yield sse.text_end()

    yield sse.finish(
        llm_calls=len(completions),
        prompt_tokens=sum(c.prompt_tokens for c in completions),
        completion_tokens=sum(c.completion_tokens for c in completions),
        cost_usd=sum(c.cost_usd or 0.0 for c in completions) or None,
        selected=selected,
        repo_count=len(repos),
    )
