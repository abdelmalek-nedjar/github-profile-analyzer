# every llm call in the project goes through here
#
# same idea as github/client.py: one place that knows about the provider, so
# nothing upstream does. pipeline.py, agent.py and synthesis.py see Completion
# objects and two exception types, never litellm.

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import litellm
from litellm import acompletion, cost_per_token
from litellm.exceptions import (
    APIConnectionError,
    InternalServerError,
    RateLimitError,
    ServiceUnavailableError,
    Timeout,
)

from app.config import get_settings

log = logging.getLogger(__name__)

litellm.suppress_debug_info = True  # it prints a support banner on every error
# litellm logs a line per call at INFO, which would double every entry below
logging.getLogger("LiteLLM").setLevel(logging.WARNING)

# the provider is briefly unwell, not the request. a rate limit is excluded:
# retrying an exhausted quota just burns the clock.
_RETRYABLE = (ServiceUnavailableError, InternalServerError, APIConnectionError, Timeout)

_PROVIDER_KEYS = {
    "groq": "groq_api_key",
    "gemini": "gemini_api_key",
}


# any failure talking to a model provider
class LLMError(RuntimeError):
    pass


# quota or rate limit -- retrying immediately will not help
class LLMRateLimited(LLMError):
    pass


# normalised here so nothing above this module handles a litellm object
@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class Completion:
    text: str
    model: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None
    elapsed_ms: float
    tool_calls: list[ToolCall] = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def _api_key_for(model: str) -> str:
    provider = model.split("/", 1)[0]
    attribute = _PROVIDER_KEYS.get(provider)
    if attribute is None:
        raise LLMError(f"unknown provider {provider!r} in model {model!r}")
    key = getattr(get_settings(), attribute)
    if not key:
        raise LLMError(f"{attribute.upper()} is not set, needed for {model!r}")
    return key


def _chain(model: str) -> list[str]:
    # the requested model first, then the configured fallbacks, no repeats
    chain = [model]
    for name in get_settings().llm_fallbacks:
        if name not in chain:
            chain.append(name)
    return chain


def _capped(model: str, max_tokens: int) -> int:
    ceiling = get_settings().llm_token_caps.get(model)
    return min(max_tokens, ceiling) if ceiling else max_tokens


# said in the prompt rather than only logged: the model is about to be asked to
# judge coverage, and evidence that stops mid-sentence would otherwise read as
# all there was
_CUT = "\n\n[evidence truncated to fit this model's budget]"
# below this there is not enough left to analyse, and a stub answer from a
# fallback is worse than the failure message the caller would have shown
_FLOOR = 4_000


def _fit(messages: list[dict[str, Any]], model: str) -> list[dict[str, Any]]:
    # a fallback on another provider will not always take what the primary was
    # sent. only the longest message is cut -- the rest are the system contract
    # and the tool-call bookkeeping, and shortening those changes the shape of
    # the conversation rather than the amount of evidence in it.
    cap = get_settings().llm_prompt_caps.get(model)
    if not cap:
        return messages

    sizes = [len(str(message.get("content") or "")) for message in messages]
    if sum(sizes) <= cap:
        return messages

    at = sizes.index(max(sizes))
    room = cap - (sum(sizes) - sizes[at]) - len(_CUT)
    if room < _FLOOR:
        log.warning("%s: prompt cap leaves %d chars for evidence, sending as is",
                    model, room)
        return messages

    log.info("evidence cut from %d to %d chars for %s", sizes[at], room, model)
    trimmed = list(messages)
    trimmed[at] = {**trimmed[at], "content": str(trimmed[at]["content"])[:room] + _CUT}
    return trimmed


async def _call_with_retries(model: str, description: str, **kwargs):
    settings = get_settings()
    for attempt in range(1, settings.llm_max_attempts + 1):
        try:
            return await acompletion(model=model, api_key=_api_key_for(model), **kwargs)
        except RateLimitError as error:
            raise LLMRateLimited(f"{model}: {error}") from error
        except _RETRYABLE as error:
            if attempt == settings.llm_max_attempts:
                raise LLMError(
                    f"{model}: {type(error).__name__} after "
                    f"{settings.llm_max_attempts} attempts: {error}"
                ) from error
            # jittered so a batch of parallel calls does not retry in lockstep
            delay = settings.llm_retry_base_seconds * 2 ** (attempt - 1)
            delay *= 0.5 + random.random()
            log.warning(
                "%s %s: %s, retrying in %.1fs (attempt %d/%d)",
                model, description, type(error).__name__, delay,
                attempt, settings.llm_max_attempts,
            )
            await asyncio.sleep(delay)
        except LLMError:
            raise
        except Exception as error:
            raise LLMError(f"{model}: {type(error).__name__}: {error}") from error


async def _call_with_chain(model: str, description: str, *, max_tokens: int, **kwargs):
    # two levels: _call_with_retries rides out a model being briefly unwell,
    # this moves on when it is not brief. a rate limit advances too -- free-tier
    # quotas are counted per model, so the next one may well answer.
    #
    # returns the model that actually answered, because the caller records it
    # and computes a price from it.
    chain = _chain(model)
    last: LLMError | None = None

    for position, candidate in enumerate(chain, start=1):
        try:
            response = await _call_with_retries(
                candidate,
                description,
                max_tokens=_capped(candidate, max_tokens),
                **{**kwargs, "messages": _fit(kwargs["messages"], candidate)},
            )
            if position > 1:
                log.info("%s answered after %d model(s) failed", candidate, position - 1)
            return candidate, response
        except LLMError as error:
            # a missing provider key lands here too, which is what we want: an
            # unconfigured fallback is skipped rather than fatal
            last = error
            if position < len(chain):
                log.warning("%s failed (%s), falling back to %s",
                            candidate, type(error).__name__, chain[position])

    raise last


async def complete(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> Completion:
    settings = get_settings()
    model = model or settings.llm_model
    temperature = settings.llm_temperature if temperature is None else temperature
    started = time.perf_counter()

    # omitted entirely when unset: gemini 3 deprecates it and wants its own default
    optional = {} if temperature is None else {"temperature": temperature}

    model, response = await _call_with_chain(
        model,
        "completion",
        messages=messages,
        tools=tools,
        max_tokens=max_tokens or settings.llm_max_tokens,
        **optional,
    )

    elapsed_ms = (time.perf_counter() - started) * 1000
    choice = response.choices[0]
    usage = response.usage
    # litellm hides the computed price here rather than on the response itself
    cost = (getattr(response, "_hidden_params", None) or {}).get("response_cost")

    completion = Completion(
        text=choice.message.content or "",
        model=model,
        finish_reason=choice.finish_reason,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        cost_usd=cost,
        elapsed_ms=elapsed_ms,
        tool_calls=[
            ToolCall(id=call.id, name=call.function.name,
                     arguments=call.function.arguments)
            for call in (choice.message.tool_calls or [])
        ],
    )

    log.info(
        "llm %s in=%d out=%d cost=%s %.0f ms finish=%s",
        model,
        completion.prompt_tokens,
        completion.completion_tokens,
        f"${cost:.6f}" if cost is not None else "n/a",
        elapsed_ms,
        completion.finish_reason,
    )
    return completion


# --- streaming ------------------------------------------------------------


@dataclass
class TextChunk:
    text: str


@dataclass
class Finished:
    completion: Completion


StreamEvent = TextChunk | Finished


def _merge_tool_call_delta(parts: dict[int, dict[str, str]], delta: Any) -> None:
    # neither gemini nor groq currently fragments a tool call, but the openai
    # contract allows it: id and name arrive once, arguments accumulate across
    # chunks, and index says which call each fragment belongs to
    for call in delta.tool_calls or []:
        slot = parts.setdefault(
            getattr(call, "index", 0) or 0, {"id": "", "name": "", "arguments": ""}
        )
        if call.id:
            slot["id"] = call.id
        function = getattr(call, "function", None)
        if function is None:
            continue
        if function.name:
            slot["name"] = function.name
        if function.arguments:
            slot["arguments"] += function.arguments


async def _stream_once(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    max_tokens: int,
    temperature: float | None,
) -> AsyncIterator[StreamEvent]:
    optional = {} if temperature is None else {"temperature": temperature}
    started = time.perf_counter()

    # only the setup call is retried here: switching models mid-stream is the
    # caller's decision, because only it knows what has already been sent on
    stream = await _call_with_retries(
        model,
        "stream",
        messages=messages,
        tools=tools,
        max_tokens=max_tokens,
        stream=True,
        stream_options={"include_usage": True},
        **optional,
    )

    text: list[str] = []
    parts: dict[int, dict[str, str]] = {}
    finish_reason = "stop"
    prompt_tokens = completion_tokens = 0
    cost: float | None = None

    try:
        async for chunk in stream:
            usage = getattr(chunk, "usage", None)
            if usage:
                prompt_tokens = usage.prompt_tokens or prompt_tokens
                completion_tokens = usage.completion_tokens or completion_tokens
            cost = (getattr(chunk, "_hidden_params", None) or {}).get("response_cost") or cost

            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            if choice.finish_reason:
                finish_reason = choice.finish_reason

            delta = getattr(choice, "delta", None)
            if delta is None:
                continue
            if delta.content:
                text.append(delta.content)
                yield TextChunk(delta.content)
            if getattr(delta, "tool_calls", None):
                _merge_tool_call_delta(parts, delta)
    except RateLimitError as error:
        raise LLMRateLimited(f"{model}: {error}") from error
    except Exception as error:
        raise LLMError(f"{model}: {type(error).__name__}: {error}") from error

    elapsed_ms = (time.perf_counter() - started) * 1000
    tool_calls = [
        ToolCall(id=slot["id"], name=slot["name"], arguments=slot["arguments"])
        for _, slot in sorted(parts.items())
        if slot["name"]
    ]

    if not prompt_tokens:
        log.warning("%s streamed without usage; token totals will be short", model)

    # streamed chunks carry no _hidden_params, so the price litellm normally
    # hands back has to be computed from the usage totals instead
    if cost is None and prompt_tokens:
        try:
            prompt_cost, completion_cost = cost_per_token(
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            cost = prompt_cost + completion_cost
        except Exception as error:
            log.warning("no price for %s: %s", model, error)

    completion = Completion(
        text="".join(text),
        model=model,
        finish_reason=finish_reason,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost,
        elapsed_ms=elapsed_ms,
        tool_calls=tool_calls,
    )
    log.info(
        "llm %s (stream) in=%d out=%d cost=%s %.0f ms finish=%s calls=%d",
        model, prompt_tokens, completion_tokens,
        f"${cost:.6f}" if cost is not None else "n/a",
        elapsed_ms, finish_reason, len(tool_calls),
    )
    yield Finished(completion)


async def stream_complete(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> AsyncIterator[StreamEvent]:
    settings = get_settings()
    requested = model or settings.llm_model
    budget = max_tokens or settings.llm_max_tokens
    temperature = settings.llm_temperature if temperature is None else temperature

    chain = _chain(requested)
    last: LLMError | None = None

    for position, candidate in enumerate(chain, start=1):
        sent = False
        try:
            async for event in _stream_once(
                candidate,
                _fit(messages, candidate),
                tools,
                _capped(candidate, budget),
                temperature,
            ):
                sent = True
                yield event
            return
        except LLMError as error:
            # the whole reason the fallback lives out here. once a chunk has
            # reached the caller it is on somebody's screen, and a second model
            # would start the sentence again rather than continue it.
            if sent:
                raise
            last = error
            if position < len(chain):
                log.warning("%s stream failed (%s), falling back to %s",
                            candidate, type(error).__name__, chain[position])

    raise last
