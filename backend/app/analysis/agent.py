# the hand-rolled tool-calling loop
#
# the model chooses what to fetch instead of following pipeline.py's fixed
# order. it gathers evidence only -- synthesis.write_analysis still does the
# writing, so the two paths differ in exactly one thing and can be compared.

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app import sse
from app.analysis import prompts, tools
from app.analysis.llm import Completion, Finished, ToolCall, complete, stream_complete
from app.analysis.synthesis import stream_analysis, write_analysis
from app.config import get_settings
from app.github import client

log = logging.getLogger(__name__)


@dataclass
class Step:
    turn: int
    tool: str
    arguments: str
    result: str

    @property
    def result_chars(self) -> int:
        return len(self.result)


@dataclass
class AgentRun:
    username: str
    markdown: str
    steps: list[Step]
    turns: int
    stopped_early: bool
    closing_note: str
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

    @property
    def tools_called(self) -> list[str]:
        return [step.tool for step in self.steps]


def _assistant_message(completion: Completion) -> dict[str, Any]:
    # rebuilt from our own Completion rather than passing litellm's object
    # through, so this module stays free of provider types
    return {
        "role": "assistant",
        "content": completion.text or None,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in completion.tool_calls
        ],
    }


def _tool_message(call: ToolCall, result: str) -> dict[str, Any]:
    return {
        "role": "tool",
        "tool_call_id": call.id,
        "name": call.name,
        "content": result,
    }


def render_evidence(steps: list[Step], closing_note: str) -> str:
    blocks = []
    for step in steps:
        blocks.append(f"### {step.tool}({step.arguments})\n{step.result}")
    if closing_note:
        blocks.append(f"### What the gathering step concluded\n{closing_note}")
    return "\n\n".join(blocks) if blocks else "(no evidence was gathered)"


async def _opening(username: str) -> list[dict[str, Any]]:
    # the profile fetch is the one call in this module allowed to fail. tools
    # .execute never raises, so without it a typo comes back as a tool result and
    # the model writes confidently about somebody who does not exist -- through
    # three more model calls, since nothing in the loop knows anything is wrong.
    # both fetches are cached, so the agent repeating either costs nothing.
    await client.get_user_profile(username)
    pinned = await client.get_pinned_repos(username)
    return [
        {"role": "system", "content": prompts.AGENT_SYSTEM},
        {"role": "user", "content": prompts.agent_opening(username, pinned)},
    ]


# the turn cap counts calls; this counts seconds, because a slow github makes
# the same eight turns take several times as long and the platform's deadline
# does not grow with them. stopping here leaves time to synthesise what was
# gathered, and a partial answer beats a blank page.
def _out_of_time(started: float, turn: int, username: str) -> bool:
    spent = time.perf_counter() - started
    # never on the first turn: with no evidence at all there is nothing to write
    if turn == 1 or spent <= get_settings().agent_gather_budget_seconds:
        return False
    log.warning("agent spent %.0fs gathering for %s, synthesising at turn %d",
                spent, username, turn)
    return True


async def gather(username: str) -> tuple[list[Step], str, bool, list[Completion]]:
    settings = get_settings()
    started = time.perf_counter()
    messages = await _opening(username)

    steps: list[Step] = []
    completions: list[Completion] = []
    stopped_early = True

    for turn in range(1, settings.agent_max_turns + 1):
        if _out_of_time(started, turn, username):
            return steps, "", stopped_early, completions
        completion = await complete(messages, tools=tools.SCHEMAS)
        completions.append(completion)

        if not completion.tool_calls:
            stopped_early = False
            log.info("agent finished after %d turns, %d tool calls", turn, len(steps))
            return steps, completion.text, stopped_early, completions

        messages.append(_assistant_message(completion))

        results = await asyncio.gather(
            *(tools.execute(call.name, call.arguments) for call in completion.tool_calls)
        )
        for call, result in zip(completion.tool_calls, results, strict=True):
            steps.append(Step(turn, call.name, call.arguments, result))
            messages.append(_tool_message(call, result))

        log.info(
            "turn %d: %s (%d chars back, %d prompt tokens so far)",
            turn,
            ", ".join(call.name for call in completion.tool_calls),
            sum(len(r) for r in results),
            sum(c.prompt_tokens for c in completions),
        )

    # the cap is a cost control, so hitting it means synthesise with what we
    # have rather than fail -- a partial answer beats none
    log.warning("agent hit the %d turn cap for %s", settings.agent_max_turns, username)
    return steps, "", stopped_early, completions


async def analyze(username: str) -> AgentRun:
    started = time.perf_counter()
    steps, closing_note, stopped_early, completions = await gather(username)

    written = await write_analysis(username, render_evidence(steps, closing_note))
    completions.append(written)

    return AgentRun(
        username=username,
        markdown=written.text,
        steps=steps,
        turns=len(completions) - 1,
        stopped_early=stopped_early,
        closing_note=closing_note,
        elapsed_ms=(time.perf_counter() - started) * 1000,
        completions=completions,
    )


async def stream(username: str) -> AsyncIterator[str]:
    settings = get_settings()
    started = time.perf_counter()
    yield sse.start(username, "agent")

    # after start, not before: a failure here travels as a part, and a part needs
    # a message to attach to. pipeline.stream orders it the same way.
    messages = await _opening(username)

    steps: list[Step] = []
    completions: list[Completion] = []
    closing_note = ""

    for turn in range(1, settings.agent_max_turns + 1):
        if _out_of_time(started, turn, username):
            break
        completion = None
        # the gathering turns emit no text-delta: whatever the model writes here
        # is it reasoning aloud, not the analysis
        async for event in stream_complete(messages, tools=tools.SCHEMAS):
            if isinstance(event, Finished):
                completion = event.completion
        completions.append(completion)

        if not completion.tool_calls:
            closing_note = completion.text
            break

        messages.append(_assistant_message(completion))
        for call in completion.tool_calls:
            yield sse.tool_call(call.id, call.name, call.arguments)

        results = await asyncio.gather(
            *(tools.execute(call.name, call.arguments) for call in completion.tool_calls)
        )
        for call, result in zip(completion.tool_calls, results, strict=True):
            steps.append(Step(turn, call.name, call.arguments, result))
            messages.append(_tool_message(call, result))
            if tools.failed(result):
                yield sse.tool_error(call.id, result)
            else:
                yield sse.tool_result(call.id, result)
    else:
        log.warning("agent hit the %d turn cap for %s", settings.agent_max_turns, username)

    yield sse.text_start()
    async for event in stream_analysis(username, render_evidence(steps, closing_note)):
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
        tools_called=[step.tool for step in steps],
    )
