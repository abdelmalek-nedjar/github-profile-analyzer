# selection parsing and the two-call chain, with github and the model stubbed

import asyncio

import pytest

from app.analysis import pipeline
from app.analysis.llm import Completion
from app.github.client import NotAPerson, UserNotFound
from tests.test_prompts import PROFILE, REPO

VALID = {"u/a", "u/b", "u/c"}


def completion(text, prompt_tokens=10, completion_tokens=5, cost=0.001):
    return Completion(
        text=text,
        model="test/model",
        finish_reason="stop",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost,
        elapsed_ms=1.0,
    )


# --- parsing the selection response ---------------------------------------


def test_plain_json_is_accepted():
    chosen, reason = pipeline._parse_selection(
        '{"repos": ["u/a", "u/b"], "reason": "pinned"}', VALID
    )
    assert chosen == ["u/a", "u/b"]
    assert reason == "pinned"


def test_code_fences_are_stripped():
    text = '```json\n{"repos": ["u/a"], "reason": "x"}\n```'
    assert pipeline._parse_selection(text, VALID)[0] == ["u/a"]


def test_bare_fences_are_stripped():
    text = '```\n{"repos": ["u/b"], "reason": "x"}\n```'
    assert pipeline._parse_selection(text, VALID)[0] == ["u/b"]


def test_invented_repo_names_are_dropped():
    # the whole hallucination defence: nothing reaches the deep fetch unless
    # github actually returned it
    chosen, _ = pipeline._parse_selection(
        '{"repos": ["u/a", "u/does-not-exist"], "reason": "x"}', VALID
    )
    assert chosen == ["u/a"]


def test_prose_instead_of_json_yields_nothing():
    chosen, reason = pipeline._parse_selection("Sure! Here are the repos:", VALID)
    assert chosen == []
    assert "unparseable" in reason


@pytest.mark.parametrize("text", [
    '["u/a"]',
    '{"repos": null}',
    '{"repos": "u/a"}',
    '{"repos": [{"name": "u/a"}]}',
])
def test_json_of_the_wrong_shape_yields_nothing(text):
    # valid json, so the decode error that leads to the fallback never came
    chosen, _ = pipeline._parse_selection(text, VALID)
    assert chosen == []


def test_a_null_reason_becomes_an_empty_one():
    # the response model wants a string and answers 500 without one
    assert pipeline._parse_selection('{"repos": ["u/a"], "reason": null}', VALID) == (["u/a"], "")


def test_selection_is_capped_at_the_limit(monkeypatch):
    monkeypatch.setattr(pipeline.get_settings(), "select_limit", 2, raising=False)
    chosen, _ = pipeline._parse_selection(
        '{"repos": ["u/a", "u/b", "u/c"], "reason": "x"}', VALID
    )
    assert len(chosen) == 2


# --- the fallback ---------------------------------------------------------


def test_fallback_prefers_pinned_then_recency():
    from app.github.models import PinnedRepo

    old = REPO.model_copy(update={"name": "old", "full_name": "u/old",
                                  "pushed_at": REPO.created_at})
    fresh = REPO.model_copy(update={"name": "fresh", "full_name": "u/fresh"})
    pinned_repo = REPO.model_copy(update={"name": "star", "full_name": "u/star",
                                          "pushed_at": REPO.created_at})
    chosen = pipeline._fallback_selection(
        [old, fresh, pinned_repo], [PinnedRepo(name="star", url="https://x")]
    )
    assert chosen[0] == "u/star"


def test_fallback_skips_forks_and_archived():
    forked = REPO.model_copy(update={"full_name": "u/f", "fork": True})
    archived = REPO.model_copy(update={"full_name": "u/a", "archived": True})
    keep = REPO.model_copy(update={"full_name": "u/keep"})
    assert pipeline._fallback_selection([forked, archived, keep], []) == ["u/keep"]


def test_fallback_on_an_empty_account():
    assert pipeline._fallback_selection([], []) == []


# --- the whole chain ------------------------------------------------------


@pytest.fixture
def stubbed(monkeypatch):
    repos = [REPO.model_copy(update={"full_name": f"u/r{i}", "name": f"r{i}"})
             for i in range(3)]

    async def fetch_fixed(username):
        return PROFILE, repos, [], []

    monkeypatch.setattr(pipeline, "_fetch_fixed", fetch_fixed)
    monkeypatch.setattr(pipeline.client, "get_repo_languages_batch",
                        _returning({"u/r0": {"Python": 1}}))
    monkeypatch.setattr(pipeline.client, "get_dependency_files",
                        _returning({"u/r0": {"go.mod": "module x"}}))
    monkeypatch.setattr(pipeline.client, "get_readme", _returning("# readme"))
    return repos


async def test_an_organisation_is_named_before_its_pins_are_asked_for(monkeypatch):
    # asked together, whichever failed first decided what the person was told
    async def organisation(username):
        await asyncio.sleep(0.01)
        raise NotAPerson("vercel is an organisation")

    async def no_such_user(username):
        raise UserNotFound("no such login")

    monkeypatch.setattr(pipeline.client, "get_pinned_repos", no_such_user)
    monkeypatch.setattr(pipeline.client, "list_repos", _returning([]))
    monkeypatch.setattr(pipeline.client, "get_recent_activity", _returning([]))
    monkeypatch.setattr(pipeline.client, "get_user_profile", organisation)
    with pytest.raises(NotAPerson):
        await pipeline._fetch_fixed("vercel")


async def test_analyze_runs_both_calls_and_totals_them(stubbed, monkeypatch):
    calls = []

    async def fake_complete(messages, **kwargs):
        calls.append(messages)
        if len(calls) == 1:
            return completion('{"repos": ["u/r0"], "reason": "the only real one"}',
                              prompt_tokens=100, completion_tokens=20, cost=0.001)
        return completion("# Analysis\n\nSome markdown.",
                          prompt_tokens=900, completion_tokens=300, cost=0.004)

    monkeypatch.setattr(pipeline, "complete", fake_complete)
    monkeypatch.setattr("app.analysis.synthesis.complete", fake_complete)

    result = await pipeline.analyze("octocat")

    assert len(calls) == 2
    assert result.markdown == "# Analysis\n\nSome markdown."
    assert result.selected == ["u/r0"]
    assert result.selection_reason == "the only real one"
    assert result.repo_count == 3
    assert result.prompt_tokens == 1000
    assert result.completion_tokens == 320
    assert result.cost_usd == pytest.approx(0.005)
    assert result.elapsed_ms > 0


async def test_analyze_falls_back_when_selection_is_unusable(stubbed, monkeypatch):
    async def fake_complete(messages, **kwargs):
        if any("triaging" in m["content"] for m in messages if m["role"] == "system"):
            return completion("I'm not sure which repos to pick!")
        return completion("# Analysis")

    monkeypatch.setattr(pipeline, "complete", fake_complete)
    monkeypatch.setattr("app.analysis.synthesis.complete", fake_complete)

    result = await pipeline.analyze("octocat")
    assert result.selected  # the fallback filled it
    assert "fell back" in result.selection_reason


async def test_synthesis_sees_the_deep_fetch(stubbed, monkeypatch):
    seen = {}

    async def fake_complete(messages, **kwargs):
        system = next(m["content"] for m in messages if m["role"] == "system")
        if "triaging" in system:
            return completion('{"repos": ["u/r0"], "reason": "x"}')
        seen["evidence"] = next(m["content"] for m in messages if m["role"] == "user")
        return completion("# Analysis")

    monkeypatch.setattr(pipeline, "complete", fake_complete)
    monkeypatch.setattr("app.analysis.synthesis.complete", fake_complete)

    await pipeline.analyze("octocat")
    assert "module x" in seen["evidence"]
    assert "# readme" in seen["evidence"]
    assert "octocat" in seen["evidence"]


def _returning(value):
    async def fake(*args, **kwargs):
        return value

    return fake
