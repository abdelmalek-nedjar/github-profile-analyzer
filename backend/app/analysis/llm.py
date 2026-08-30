# every llm call in the project goes through here
#
# same idea as github/client.py: one place that knows about the provider, so
# nothing upstream does. pipeline.py, agent.py and synthesis.py see Completion
# objects and two exception types, never litellm.

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import litellm
from litellm import acompletion
from litellm.exceptions import RateLimitError

from app.config import get_settings

log = logging.getLogger(__name__)

litellm.suppress_debug_info = True  # it prints a support banner on every error
# litellm logs a line per call at INFO, which would double every entry below
logging.getLogger("LiteLLM").setLevel(logging.WARNING)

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

    try:
        response = await acompletion(
            model=model,
            api_key=_api_key_for(model),
            messages=messages,
            tools=tools,
            max_tokens=max_tokens or settings.llm_max_tokens,
            **optional,
        )
    except RateLimitError as error:
        raise LLMRateLimited(f"{model}: {error}") from error
    except LLMError:
        raise
    except Exception as error:
        raise LLMError(f"{model}: {type(error).__name__}: {error}") from error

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
