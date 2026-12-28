# the /analyze/stream endpoint, driving the real loop with the model stubbed

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from app.analysis import agent, llm, pipeline
from app.github.client import GitHubError, NotAPerson, UserNotFound
from app.main import app


def completion(text="", tool_calls=(), prompt_tokens=100, completion_tokens=20, cost=0.001):
    return llm.Completion(
        text=text,
        model="test/model",
        finish_reason="tool_calls" if tool_calls else "stop",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost,
        elapsed_ms=1.0,
        tool_calls=list(tool_calls),
    )


def call(name, id="c1"):
    return llm.ToolCall(id=id, name=name, arguments='{"username": "u"}')


def events(*items):
    async def gen(*args, **kwargs):
        for item in items:
            yield item

    return gen


@pytest.fixture
def stream_client(monkeypatch):
    # turn 1 asks for a tool, turn 2 stops; then synthesis streams two chunks
    turns = [
        [llm.TextChunk("thinking out loud"),
         llm.Finished(completion(text="thinking out loud",
                                 tool_calls=[call("list_repos")]))],
        [llm.Finished(completion(text="gathered enough"))],
    ]

    async def fake_stream_complete(messages, **kwargs):
        for item in turns.pop(0):
            yield item

    async def fake_synthesis(messages, **kwargs):
        yield llm.TextChunk("Hello ")
        yield llm.TextChunk("world.")
        yield llm.Finished(completion(text="Hello world.", prompt_tokens=500,
                                      completion_tokens=40, cost=0.002))

    async def fake_execute(name, arguments):
        return '[{"name": "repo"}]'

    async def found(username):
        return object()

    async def nothing_pinned(username):
        return []

    monkeypatch.setattr(agent.client, "get_user_profile", found)
    monkeypatch.setattr(agent.client, "get_pinned_repos", nothing_pinned)
    monkeypatch.setattr(agent, "stream_complete", fake_stream_complete)
    monkeypatch.setattr("app.analysis.synthesis.stream_complete", fake_synthesis)
    monkeypatch.setattr(agent.tools, "execute", fake_execute)
    with TestClient(app) as client:
        yield client


def parts(response):
    out = []
    for line in response.text.splitlines():
        # [DONE] is the sdk's sentinel, not a part, and is not json
        if line.startswith("data: ") and line != "data: [DONE]":
            out.append(json.loads(line[6:]))
    return out


def test_content_type_is_event_stream(stream_client):
    r = stream_client.post("/analyze/stream?mode=agent", json={"username": "octocat"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")


def test_buffering_is_disabled(stream_client):
    # without this a proxy delivers the whole stream at once and it looks broken
    r = stream_client.post("/analyze/stream?mode=agent", json={"username": "octocat"})
    assert r.headers["x-accel-buffering"] == "no"
    assert r.headers["cache-control"] == "no-cache"


def test_parts_arrive_in_the_order_the_plan_requires(stream_client):
    r = stream_client.post("/analyze/stream?mode=agent", json={"username": "octocat"})
    kinds = [p["type"] for p in parts(r)]
    assert kinds[0] == "start"
    assert kinds[-1] == "finish"
    assert kinds.index("tool-input-available") < kinds.index("tool-output-available")
    assert kinds.index("tool-output-available") < kinds.index("text-start")
    # the sdk discards a delta whose id was never opened
    assert kinds.index("text-start") < kinds.index("text-delta")
    assert kinds.index("text-delta") < kinds.index("text-end")


def test_the_stream_ends_with_the_sdk_sentinel(stream_client):
    r = stream_client.post("/analyze/stream?mode=agent", json={"username": "octocat"})
    lines = [line for line in r.text.splitlines() if line.startswith("data: ")]
    assert lines[-1] == "data: [DONE]"


def test_gathering_turns_emit_no_text_delta(stream_client):
    # turn 1's model text was "thinking out loud" -- reasoning, not the analysis
    r = stream_client.post("/analyze/stream?mode=agent", json={"username": "octocat"})
    deltas = [p["delta"] for p in parts(r) if p["type"] == "text-delta"]
    assert "".join(deltas) == "Hello world."
    assert "thinking out loud" not in "".join(deltas)


def test_tool_call_and_result_share_an_id(stream_client):
    found = parts(stream_client.post("/analyze/stream?mode=agent",
                                     json={"username": "octocat"}))
    call_part = next(p for p in found if p["type"] == "tool-input-available")
    result_part = next(p for p in found if p["type"] == "tool-output-available")
    assert call_part["toolCallId"] == result_part["toolCallId"] == "c1"
    assert call_part["toolName"] == "list_repos"
    # the output part carries no name, so the id is the only pairing there is
    assert "toolName" not in result_part


def test_finish_carries_the_totals(stream_client):
    finish = parts(stream_client.post("/analyze/stream?mode=agent",
                                      json={"username": "octocat"}))[-1]
    totals = finish["messageMetadata"]
    assert totals["llm_calls"] == 3          # two gathering turns plus synthesis
    assert totals["prompt_tokens"] == 700    # 100 + 100 + 500
    assert totals["tools_called"] == ["list_repos"]


def test_mode_defaults_to_agent(stream_client):
    found = parts(stream_client.post("/analyze/stream", json={"username": "octocat"}))
    assert found[0]["messageMetadata"]["mode"] == "agent"


def test_unknown_mode_is_rejected(stream_client):
    r = stream_client.post("/analyze/stream?mode=wat", json={"username": "octocat"})
    assert r.status_code == 422


def test_bad_username_is_rejected_before_the_stream_opens(stream_client):
    r = stream_client.post("/analyze/stream", json={"username": "has/slash"})
    assert r.status_code == 422
    assert not r.text.startswith("data:")


def test_a_failure_mid_stream_becomes_a_failure_part(monkeypatch):
    # 200 and the headers are already sent, so there is no status code left to
    # use. a failure we recognise travels as data so the page can name it and
    # keep the evidence it has already drawn.
    async def exploding(username):
        yield 'data: {"type": "start"}\n\n'
        raise UserNotFound("Not found: /users/ghost")

    monkeypatch.setattr(agent, "stream", exploding)
    with TestClient(app) as client:
        r = client.post("/analyze/stream?mode=agent", json={"username": "ghost"})
    assert r.status_code == 200
    last = parts(r)[-1]
    assert last["type"] == "data-failure"
    assert last["data"]["kind"] == "user-not-found"
    assert "ghost" in last["data"]["message"]


@pytest.mark.parametrize("error, kind", [
    (GitHubError("GitHub answered 502"), "github-unavailable"),
    (NotAPerson("vercel is an organisation"), "organisation"),
])
def test_github_failures_are_named(monkeypatch, error, kind):
    async def exploding(username):
        yield 'data: {"type": "start"}\n\n'
        raise error

    monkeypatch.setattr(agent, "stream", exploding)
    with TestClient(app) as client:
        r = client.post("/analyze/stream?mode=agent", json={"username": "vercel"})
    assert parts(r)[-1]["data"]["kind"] == kind


def test_a_failed_lookup_is_marked_as_one(stream_client, monkeypatch):
    # the page has a colour for this and was never told to use it
    async def failing(name, arguments):
        return json.dumps({"error": "GitHubError: GitHub answered 502"})

    monkeypatch.setattr(agent.tools, "execute", failing)
    found = parts(stream_client.post("/analyze/stream?mode=agent",
                                     json={"username": "octocat"}))
    kinds = [p["type"] for p in found]
    assert "tool-output-error" in kinds
    assert "tool-output-available" not in kinds
    assert kinds[-1] == "finish"  # a dead lookup still does not end the read


async def test_a_visitor_leaving_closes_the_stream_quietly():
    async def source():
        yield "one"
        yield "two"

    stream = main._guarded(source(), None, None)
    assert await anext(stream) == "one"
    await stream.aclose()  # a yield on the way out raises RuntimeError here


def test_pipeline_mode_streams_too(monkeypatch):
    async def fake_pipeline_stream(username):
        yield '{"x": 1}'

    monkeypatch.setattr(pipeline, "stream", fake_pipeline_stream)
    with TestClient(app) as client:
        r = client.post("/analyze/stream?mode=pipeline", json={"username": "octocat"})
    assert r.status_code == 200


def test_a_missing_user_in_agent_mode_is_a_named_failure(stream_client, monkeypatch):
    # this used to be the known gap: agent mode swallowed the 404 and wrote
    # about somebody who does not exist, for three more model calls
    async def missing(username):
        raise UserNotFound("Not found: /users/ghost")

    monkeypatch.setattr(agent.client, "get_user_profile", missing)
    response = stream_client.post("/analyze/stream?mode=agent", json={"username": "ghost"})

    sent = parts(response)
    assert sent[0]["type"] == "start"  # the message opened, so the part has a home
    assert sent[-1]["type"] == "data-failure"
    assert sent[-1]["data"]["kind"] == "user-not-found"
    assert not any(part["type"] == "text-delta" for part in sent)
