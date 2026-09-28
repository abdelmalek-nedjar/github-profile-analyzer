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
    # the tests above are about one model's retries, so the chain is off for
    # them. the chain's own tests switch it back on explicitly.
    monkeypatch.setattr(settings, "llm_fallbacks", [], raising=False)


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


# --- the fallback chain ---------------------------------------------------


def chain(monkeypatch, *models):
    monkeypatch.setattr(llm.get_settings(), "llm_fallbacks", list(models), raising=False)


def by_model(monkeypatch, outcomes):
    # outcomes maps a model to an exception or a response; anything unlisted
    # answers normally
    seen = []

    async def fake(**kwargs):
        seen.append(kwargs["model"])
        outcome = outcomes.get(kwargs["model"], response("answered"))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(llm, "acompletion", fake)
    return seen


async def test_a_dead_model_falls_through_to_the_next(monkeypatch):
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "gemini/second")
    seen = by_model(monkeypatch, {primary: unavailable()})

    result = await llm.complete([{"role": "user", "content": "x"}])
    assert result.text == "answered"
    # the primary uses up its four attempts first, then the next one answers
    assert seen == [primary] * 4 + ["gemini/second"]


async def test_the_completion_records_the_model_that_answered(monkeypatch):
    # the caller logs this and prices the call from it, so it has to be the
    # model that really replied and not the one we asked for first
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "gemini/second")
    by_model(monkeypatch, {primary: unavailable()})

    result = await llm.complete([{"role": "user", "content": "x"}])
    assert result.model == "gemini/second"


async def test_a_rate_limit_also_advances_the_chain(monkeypatch):
    # free-tier quotas are counted per model, so the next one may well answer
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "gemini/second")
    seen = by_model(monkeypatch, {primary: RateLimitError("quota", "gemini", "m")})

    result = await llm.complete([{"role": "user", "content": "x"}])
    assert result.model == "gemini/second"
    assert seen.count(primary) == 1  # advanced rather than retried


async def test_an_unconfigured_fallback_is_skipped_not_fatal(monkeypatch):
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "groq/openai/gpt-oss-120b", "gemini/third")
    monkeypatch.setattr(llm.get_settings(), "groq_api_key", None, raising=False)
    seen = by_model(monkeypatch, {primary: unavailable()})

    result = await llm.complete([{"role": "user", "content": "x"}])
    assert result.model == "gemini/third"
    assert "groq/openai/gpt-oss-120b" not in seen


async def test_when_every_model_fails_the_last_error_surfaces(monkeypatch):
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "gemini/second")
    by_model(monkeypatch, {primary: unavailable(), "gemini/second": unavailable()})

    with pytest.raises(llm.LLMError, match="after 4 attempts"):
        await llm.complete([{"role": "user", "content": "x"}])


async def test_a_capped_model_gets_the_smaller_budget(monkeypatch):
    # groq counts max_tokens as reserved against 8,000 a minute, so a fallback
    # onto it cannot carry the committed sizing
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "groq/openai/gpt-oss-120b")
    monkeypatch.setattr(llm.get_settings(), "groq_api_key", "k", raising=False)
    monkeypatch.setattr(llm.get_settings(), "llm_token_caps",
                        {"groq/openai/gpt-oss-120b": 1500}, raising=False)
    sent = []

    async def fake(**kwargs):
        sent.append((kwargs["model"], kwargs["max_tokens"]))
        if kwargs["model"] == primary:
            raise unavailable()
        return response()

    monkeypatch.setattr(llm, "acompletion", fake)
    await llm.complete([{"role": "user", "content": "x"}], max_tokens=4000)

    assert sent[0] == (primary, 4000)
    assert sent[-1] == ("groq/openai/gpt-oss-120b", 1500)


def one_chunk(content, finish="stop", usage=True):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            finish_reason=finish,
            delta=SimpleNamespace(content=content, tool_calls=None))],
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=1) if usage else None,
        _hidden_params={},
    )


async def test_a_stream_falls_back_when_setup_fails(monkeypatch):
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "gemini/second")
    seen = []

    async def fake(**kwargs):
        seen.append(kwargs["model"])
        if kwargs["model"] == primary:
            raise unavailable()

        async def chunks():
            yield one_chunk("hi")

        return chunks()

    monkeypatch.setattr(llm, "acompletion", fake)
    events = [e async for e in llm.stream_complete([{"role": "user", "content": "x"}])]

    assert events[0].text == "hi"
    assert events[-1].completion.model == "gemini/second"


async def test_a_stream_does_not_fall_back_once_text_is_out(monkeypatch):
    # the text is already on somebody's screen, so a second model would start
    # the sentence again rather than continue it
    primary = llm.get_settings().llm_model
    chain(monkeypatch, "gemini/second")
    seen = []

    async def fake(**kwargs):
        seen.append(kwargs["model"])

        async def chunks():
            yield one_chunk("par", finish=None, usage=False)
            raise unavailable()

        return chunks()

    monkeypatch.setattr(llm, "acompletion", fake)
    got = []
    with pytest.raises(llm.LLMError):
        async for event in llm.stream_complete([{"role": "user", "content": "x"}]):
            got.append(event)

    assert [e.text for e in got] == ["par"]
    assert seen == [primary]  # never reached the second model


# --- the prompt cap -------------------------------------------------------


def capped(monkeypatch, model, chars):
    monkeypatch.setattr(llm.get_settings(), "llm_prompt_caps", {model: chars},
                        raising=False)


async def test_a_fallback_with_a_prompt_cap_gets_the_evidence_cut(monkeypatch):
    # groq is refused on prompt size before max_tokens is even counted, so the
    # output ceiling alone was never enough to reach it
    primary = llm.get_settings().llm_model
    groq = "groq/openai/gpt-oss-120b"
    chain(monkeypatch, groq)
    capped(monkeypatch, groq, 6_000)
    monkeypatch.setattr(llm.get_settings(), "groq_api_key", "k", raising=False)

    sent = []

    async def fake(**kwargs):
        sent.append((kwargs["model"], kwargs["messages"]))
        if kwargs["model"] == primary:
            raise unavailable()
        return response()

    monkeypatch.setattr(llm, "acompletion", fake)
    await llm.complete([
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "e" * 20_000},
    ])

    # the primary is retried before the chain moves on, so pick by model
    first = next(m for model, m in sent if model == primary)
    assert len(first[1]["content"]) == 20_000            # primary got all of it
    cut = next(m for model, m in sent if model == groq)[1]["content"]
    assert len(cut) < 6_000
    assert cut.endswith(llm._CUT)                        # and the model is told


async def test_the_primary_is_never_cut(monkeypatch):
    capped(monkeypatch, llm.get_settings().llm_model, 100)
    sent = []

    async def fake(**kwargs):
        sent.append(kwargs["messages"])
        return response()

    monkeypatch.setattr(llm, "acompletion", fake)
    # a cap on the model actually being called still applies -- what must not
    # happen is one model's cap reaching another's call
    await llm.complete([{"role": "user", "content": "e" * 20_000}])
    assert len(sent[0][0]["content"]) == 20_000   # under the floor, sent as is


async def test_the_system_message_survives_the_cut(monkeypatch):
    # only the longest message is trimmed: shortening the contract or the
    # tool-call bookkeeping changes the shape of the conversation instead
    groq = "groq/openai/gpt-oss-120b"
    chain(monkeypatch, groq)
    capped(monkeypatch, groq, 10_000)
    monkeypatch.setattr(llm.get_settings(), "groq_api_key", "k", raising=False)
    primary = llm.get_settings().llm_model
    sent = []

    async def fake(**kwargs):
        sent.append((kwargs["model"], kwargs["messages"]))
        if kwargs["model"] == primary:
            raise unavailable()
        return response()

    monkeypatch.setattr(llm, "acompletion", fake)
    await llm.complete([
        {"role": "system", "content": "the contract"},
        {"role": "user", "content": "e" * 40_000},
    ])

    landed = next(m for model, m in sent if model == groq)
    assert landed[0]["content"] == "the contract"
    assert sum(len(m["content"]) for m in landed) <= 10_000
