# the tool-calling loop, with the model and the tools both stubbed

import pytest

from app.analysis import agent
from app.analysis.llm import Completion, ToolCall
from app.github.client import UserNotFound


def completion(text="", tool_calls=(), prompt_tokens=100, completion_tokens=20, cost=0.001):
    return Completion(
        text=text,
        model="test/model",
        finish_reason="tool_calls" if tool_calls else "stop",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost,
        elapsed_ms=1.0,
        tool_calls=list(tool_calls),
    )


def call(name, arguments='{"username": "u"}', id="c1"):
    return ToolCall(id=id, name=name, arguments=arguments)


@pytest.fixture
def scripted(monkeypatch):
    # hand the loop a fixed sequence of model turns
    def script(*turns):
        remaining = list(turns)

        async def fake_complete(messages, **kwargs):
            return remaining.pop(0)

        monkeypatch.setattr(agent, "complete", fake_complete)
        monkeypatch.setattr("app.analysis.synthesis.complete",
                            lambda *a, **k: _async(completion("# Analysis")))
        return remaining

    return script


@pytest.fixture(autouse=True)
def user_exists(monkeypatch):
    # the opening message checks the account is real and carries its pinned
    # repositories, so every other test here needs both without touching github
    async def found(username):
        return object()

    async def nothing_pinned(username):
        return []

    monkeypatch.setattr(agent.client, "get_user_profile", found)
    monkeypatch.setattr(agent.client, "get_pinned_repos", nothing_pinned)


@pytest.fixture(autouse=True)
def stub_tools(monkeypatch):
    async def fake_execute(name, arguments):
        return f"result of {name}"

    monkeypatch.setattr(agent.tools, "execute", fake_execute)


async def test_stops_when_the_model_stops_calling_tools(scripted):
    scripted(completion(text="done here"))
    steps, note, early, completions = await agent.gather("u")
    assert steps == []
    assert note == "done here"
    assert early is False
    assert len(completions) == 1


async def test_executes_a_tool_then_finishes(scripted):
    scripted(
        completion(tool_calls=[call("get_user_profile")]),
        completion(text="found it"),
    )
    steps, note, early, completions = await agent.gather("u")
    assert [s.tool for s in steps] == ["get_user_profile"]
    assert steps[0].result == "result of get_user_profile"
    assert note == "found it"
    assert len(completions) == 2


async def test_handles_several_tool_calls_in_one_turn(scripted):
    scripted(
        completion(tool_calls=[
            call("get_user_profile", id="a"),
            call("list_repos", id="b"),
            call("get_pinned_repos", id="c"),
        ]),
        completion(text="done"),
    )
    steps, _, _, _ = await agent.gather("u")
    assert [s.tool for s in steps] == ["get_user_profile", "list_repos", "get_pinned_repos"]
    assert {s.turn for s in steps} == {1}


async def test_runs_multiple_turns(scripted):
    scripted(
        completion(tool_calls=[call("get_user_profile", id="a")]),
        completion(tool_calls=[call("list_repos", id="b")]),
        completion(tool_calls=[call("get_readme", id="c")]),
        completion(text="done"),
    )
    steps, _, early, completions = await agent.gather("u")
    assert [s.turn for s in steps] == [1, 2, 3]
    assert early is False
    assert len(completions) == 4


async def test_turn_cap_stops_the_loop(scripted, monkeypatch):
    monkeypatch.setattr(agent.get_settings(), "agent_max_turns", 3, raising=False)
    scripted(*[completion(tool_calls=[call("list_repos", id=str(i))]) for i in range(3)])
    steps, note, early, completions = await agent.gather("u")
    assert len(completions) == 3
    assert len(steps) == 3
    assert early is True   # cap hit
    assert note == ""


async def test_hitting_the_cap_still_produces_an_analysis(scripted, monkeypatch):
    # a partial answer beats none: the cap is a cost control, not a failure
    monkeypatch.setattr(agent.get_settings(), "agent_max_turns", 2, raising=False)
    scripted(*[completion(tool_calls=[call("list_repos", id=str(i))]) for i in range(2)])
    run = await agent.analyze("u")
    assert run.markdown == "# Analysis"
    assert run.stopped_early is True


async def test_tool_results_are_fed_back_to_the_model(scripted, monkeypatch):
    seen = []

    async def recording_complete(messages, **kwargs):
        seen.append(list(messages))
        return completion(text="done") if len(seen) > 1 else completion(
            tool_calls=[call("list_repos")]
        )

    monkeypatch.setattr(agent, "complete", recording_complete)
    monkeypatch.setattr("app.analysis.synthesis.complete",
                        lambda *a, **k: _async(completion("# Analysis")))

    await agent.gather("u")
    second_turn = seen[1]
    roles = [m["role"] for m in second_turn]
    assert roles == ["system", "user", "assistant", "tool"]
    assert second_turn[-1]["content"] == "result of list_repos"
    assert second_turn[-1]["tool_call_id"] == "c1"
    assert second_turn[-2]["tool_calls"][0]["function"]["name"] == "list_repos"


async def test_totals_add_up_across_every_call(scripted):
    scripted(
        completion(tool_calls=[call("list_repos")], prompt_tokens=100,
                   completion_tokens=10, cost=0.001),
        completion(text="done", prompt_tokens=500, completion_tokens=50, cost=0.002),
    )
    run = await agent.analyze("u")
    # two gather calls plus the synthesis call
    assert len(run.completions) == 3
    assert run.prompt_tokens == 700       # 100 + 500 + 100 from synthesis stub
    assert run.tools_called == ["list_repos"]
    assert run.turns == 2


def test_evidence_renders_every_step():
    steps = [
        agent.Step(1, "get_user_profile", '{"username": "u"}', '{"login": "u"}'),
        agent.Step(2, "get_readme", '{"full_name": "u/a"}', "# hello"),
    ]
    out = agent.render_evidence(steps, "found plenty")
    assert '### get_user_profile({"username": "u"})' in out
    assert "# hello" in out
    assert "found plenty" in out


def test_evidence_says_so_when_nothing_was_gathered():
    assert agent.render_evidence([], "") == "(no evidence was gathered)"


def _async(value):
    async def coro():
        return value

    return coro()


async def test_a_missing_user_fails_before_any_model_call(monkeypatch):
    # tools.execute never raises, so without the check up front a typo comes back
    # as a tool result and the model spends three more calls writing about nobody
    async def missing(username):
        raise UserNotFound("Not found: /users/ghost")

    monkeypatch.setattr(agent.client, "get_user_profile", missing)

    asked = []

    async def counting_complete(messages, **kwargs):
        asked.append(messages)
        return completion(text="should never be reached")

    monkeypatch.setattr(agent, "complete", counting_complete)

    with pytest.raises(UserNotFound):
        await agent.analyze("ghost")
    assert asked == []


# --- the pinned repositories reach the model ------------------------------


class Pin:
    full_name = "octocat/CVision"
    language = "JavaScript"
    stargazer_count = 3
    topics: list[str] = []
    description = "an intelligent web application"


async def opening_message(monkeypatch):
    seen = []

    async def recording(messages, **kwargs):
        seen.append(messages)
        return completion(text="done")

    monkeypatch.setattr(agent, "complete", recording)
    monkeypatch.setattr("app.analysis.synthesis.complete",
                        lambda *a, **k: _async(completion("# Analysis")))
    await agent.analyze("octocat")
    return seen[0][1]["content"]


async def test_pinned_repositories_are_handed_over_not_left_to_a_tool_call(monkeypatch):
    # the agent chooses its own tools and sometimes never asks for pinned, and
    # then it reads whatever sits at the top of a list sorted by date
    async def pinned(username):
        return [Pin()]

    monkeypatch.setattr(agent.client, "get_pinned_repos", pinned)

    opening = await opening_message(monkeypatch)
    assert "octocat/CVision" in opening
    assert "pinned these themselves" in opening


async def test_an_unpinned_profile_gets_the_plain_request(monkeypatch):
    opening = await opening_message(monkeypatch)
    assert opening == "Gather evidence about the GitHub user `octocat`."


# --- the wall-clock budget ------------------------------------------------


async def test_a_slow_gather_stops_in_time_to_synthesise(scripted, monkeypatch):
    # the turn cap counts calls, not seconds. a slow github makes eight turns
    # take far longer than eight fast ones, and the deadline does not grow with
    # them -- so this stops gathering while there is still time to write.
    monkeypatch.setattr(agent.get_settings(), "agent_gather_budget_seconds", 0.0,
                        raising=False)
    scripted(*[completion(tool_calls=[call("list_repos", id=str(i))]) for i in range(8)])

    steps, note, early, completions = await agent.gather("u")
    # turn one always runs: with no evidence at all there is nothing to write
    assert len(completions) == 1
    assert [s.tool for s in steps] == ["list_repos"]
    assert early is True
    assert note == ""


async def test_the_budget_still_produces_an_analysis(scripted, monkeypatch):
    monkeypatch.setattr(agent.get_settings(), "agent_gather_budget_seconds", 0.0,
                        raising=False)
    scripted(*[completion(tool_calls=[call("list_repos", id=str(i))]) for i in range(8)])

    run = await agent.analyze("u")
    assert run.markdown == "# Analysis"
    assert run.stopped_early is True


async def test_a_fast_gather_is_untouched(scripted, monkeypatch):
    monkeypatch.setattr(agent.get_settings(), "agent_gather_budget_seconds", 3600.0,
                        raising=False)
    scripted(
        completion(tool_calls=[call("get_user_profile", id="a")]),
        completion(tool_calls=[call("list_repos", id="b")]),
        completion(text="done"),
    )
    steps, note, early, _ = await agent.gather("u")
    assert len(steps) == 2
    assert early is False
    assert note == "done"
