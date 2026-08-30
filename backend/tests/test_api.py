# the /analyze endpoint, with the pipeline stubbed -- no network, no model

import pytest
from fastapi.testclient import TestClient

from app.analysis import pipeline
from app.analysis.llm import LLMError, LLMRateLimited
from app.github.client import RateLimited, UserNotFound
from app.main import app

RESULT = pipeline.Analysis(
    username="octocat",
    markdown="# octocat\n\nA developer.",
    selected=["octocat/Hello-World"],
    selection_reason="pinned",
    repo_count=8,
    elapsed_ms=1234.5,
)


@pytest.fixture
def api(monkeypatch):
    async def fake_analyze(username):
        return RESULT.model_copy() if hasattr(RESULT, "model_copy") else RESULT

    monkeypatch.setattr(pipeline, "analyze", fake_analyze)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def failing(monkeypatch):
    def raise_with(error):
        async def fake_analyze(username):
            raise error

        monkeypatch.setattr(pipeline, "analyze", fake_analyze)
        return TestClient(app)

    return raise_with


def test_health(api):
    assert api.get("/health").json() == {"status": "ok"}


def test_analyze_returns_markdown_and_numbers(api):
    body = api.post("/analyze", json={"username": "octocat"}).json()
    assert body["username"] == "octocat"
    assert body["mode"] == "pipeline"
    assert body["markdown"].startswith("# octocat")
    assert body["selected"] == ["octocat/Hello-World"]
    assert body["repo_count"] == 8
    assert body["elapsed_ms"] == 1234.5


def test_mode_defaults_to_pipeline(api):
    assert api.post("/analyze", json={"username": "octocat"}).json()["mode"] == "pipeline"


def test_unknown_mode_is_rejected(api):
    assert api.post("/analyze?mode=wat", json={"username": "octocat"}).status_code == 422


@pytest.mark.parametrize("username", [
    "",
    "-leading-hyphen",
    "trailing-hyphen-",
    "has spaces",
    "has/slash",          # would reach a different github endpoint
    "..",                 # path traversal
    "a" * 40,             # over github's 39 character limit
])
def test_invalid_usernames_are_rejected_before_any_fetch(api, username):
    assert api.post("/analyze", json={"username": username}).status_code == 422


@pytest.mark.parametrize("username", ["octocat", "a", "a-b-c", "A1", "a" * 39])
def test_valid_usernames_are_accepted(api, username):
    assert api.post("/analyze", json={"username": username}).status_code == 200


def test_missing_username_is_rejected(api):
    assert api.post("/analyze", json={}).status_code == 422


def test_unknown_user_is_404(failing):
    client = failing(UserNotFound("Not found: /users/ghost"))
    response = client.post("/analyze", json={"username": "ghost"})
    assert response.status_code == 404
    assert "ghost" in response.json()["detail"]


def test_github_rate_limit_is_429(failing):
    client = failing(RateLimited("exhausted"))
    assert client.post("/analyze", json={"username": "octocat"}).status_code == 429


def test_model_rate_limit_is_also_429(failing):
    client = failing(LLMRateLimited("tpm exceeded"))
    assert client.post("/analyze", json={"username": "octocat"}).status_code == 429


def test_model_failure_is_502(failing):
    client = failing(LLMError("provider exploded"))
    assert client.post("/analyze", json={"username": "octocat"}).status_code == 502


# --- agent mode -----------------------------------------------------------


@pytest.fixture
def agent_api(monkeypatch):
    from app.analysis import agent

    run = agent.AgentRun(
        username="octocat",
        markdown="# octocat via agent",
        steps=[agent.Step(1, "list_repos", "{}", "[]")],
        turns=2,
        stopped_early=False,
        closing_note="done",
        elapsed_ms=999.0,
    )

    async def fake_analyze(username):
        return run

    monkeypatch.setattr(agent, "analyze", fake_analyze)
    with TestClient(app) as client:
        yield client


def test_agent_mode_is_accepted(agent_api):
    body = agent_api.post("/analyze?mode=agent", json={"username": "octocat"}).json()
    assert body["mode"] == "agent"
    assert body["markdown"] == "# octocat via agent"
    assert body["turns"] == 2
    assert body["tools_called"] == ["list_repos"]
    assert body["stopped_early"] is False


def test_agent_mode_leaves_pipeline_fields_empty(agent_api):
    body = agent_api.post("/analyze?mode=agent", json={"username": "octocat"}).json()
    assert body["selected"] == []
    assert body["repo_count"] is None


def test_pipeline_mode_leaves_agent_fields_empty(api):
    body = api.post("/analyze?mode=pipeline", json={"username": "octocat"}).json()
    assert body["turns"] is None
    assert body["tools_called"] == []
