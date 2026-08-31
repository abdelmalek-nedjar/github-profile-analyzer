# transient provider failures are retried; exhausted quota is not

from types import SimpleNamespace

import pytest
from litellm.exceptions import (
    APIConnectionError,
    InternalServerError,
    RateLimitError,
    ServiceUnavailableError,
    Timeout,
)

from app.analysis import llm


def response(text="ok", tool_calls=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            finish_reason="stop",
            message=SimpleNamespace(content=text, tool_calls=tool_calls),
        )],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2),
        _hidden_params={"response_cost": 0.001},
    )


def unavailable():
    return ServiceUnavailableError("high demand", "gemini", "gemini-3.1-flash-lite")


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    settings = llm.get_settings()
    monkeypatch.setattr(settings, "llm_retry_base_seconds", 0.001, raising=False)
    monkeypatch.setattr(settings, "llm_max_attempts", 4, raising=False)
    monkeypatch.setattr(settings, "gemini_api_key", "test-key", raising=False)


def scripted(monkeypatch, *outcomes):
    calls = []

    async def fake(**kwargs):
        outcome = outcomes[min(len(calls), len(outcomes) - 1)]
        calls.append(kwargs)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(llm, "acompletion", fake)
    return calls


async def test_recovers_after_transient_failures(monkeypatch):
    calls = scripted(monkeypatch, unavailable(), unavailable(), response("recovered"))
    result = await llm.complete([{"role": "user", "content": "x"}])
    assert result.text == "recovered"
    assert len(calls) == 3


async def test_gives_up_after_the_attempt_limit(monkeypatch):
    calls = scripted(monkeypatch, unavailable())
    with pytest.raises(llm.LLMError, match="after 4 attempts"):
        await llm.complete([{"role": "user", "content": "x"}])
    assert len(calls) == 4


async def test_a_rate_limit_is_not_retried(monkeypatch):
    # retrying an exhausted quota just burns the clock
    calls = scripted(monkeypatch, RateLimitError("quota", "gemini", "m"))
    with pytest.raises(llm.LLMRateLimited):
        await llm.complete([{"role": "user", "content": "x"}])
    assert len(calls) == 1


@pytest.mark.parametrize("error", [
    ServiceUnavailableError("busy", "gemini", "m"),
    InternalServerError("boom", "gemini", "m"),
    APIConnectionError("dropped", "gemini", "m"),
    Timeout("slow", "gemini", "m"),
])
async def test_every_transient_class_is_retried(monkeypatch, error):
    calls = scripted(monkeypatch, error, response())
    await llm.complete([{"role": "user", "content": "x"}])
    assert len(calls) == 2


async def test_an_unknown_error_is_not_retried(monkeypatch):
    calls = scripted(monkeypatch, ValueError("something else"))
    with pytest.raises(llm.LLMError, match="ValueError"):
        await llm.complete([{"role": "user", "content": "x"}])
    assert len(calls) == 1


async def test_a_missing_api_key_fails_without_calling_the_provider(monkeypatch):
    calls = scripted(monkeypatch, response())
    monkeypatch.setattr(llm.get_settings(), "groq_api_key", None, raising=False)
    with pytest.raises(llm.LLMError, match="GROQ_API_KEY"):
        await llm.complete([{"role": "user", "content": "x"}], model="groq/whatever")
    assert calls == []


async def test_the_stream_setup_call_is_retried(monkeypatch):
    # only setup: once chunks are out, a retry would replay text already seen
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            raise unavailable()

        async def chunks():
            yield SimpleNamespace(
                choices=[SimpleNamespace(
                    finish_reason=None,
                    delta=SimpleNamespace(content="hi", tool_calls=None))],
                usage=None, _hidden_params={},
            )
            yield SimpleNamespace(
                choices=[SimpleNamespace(
                    finish_reason="stop",
                    delta=SimpleNamespace(content=None, tool_calls=None))],
                usage=SimpleNamespace(prompt_tokens=5, completion_tokens=1),
                _hidden_params={},
            )

        return chunks()

    monkeypatch.setattr(llm, "acompletion", fake)
    events = [e async for e in llm.stream_complete([{"role": "user", "content": "x"}])]
    assert len(calls) == 3
    assert isinstance(events[0], llm.TextChunk)
    assert events[0].text == "hi"
    assert isinstance(events[-1], llm.Finished)
