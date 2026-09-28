# the cap on our own endpoint, and the classified failure parts

import pytest
from fastapi.testclient import TestClient

from app import ratelimit
from app.analysis import agent
from app.analysis.llm import LLMError, LLMRateLimited
from app.github.client import RateLimited, UserNotFound
from app.main import app, get_settings


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(get_settings(), "rate_limit_per_hour", 3, raising=False)


@pytest.fixture
def client(monkeypatch):
    async def quiet(username):
        yield 'data: {"type": "start"}\n\n'

    monkeypatch.setattr(agent, "stream", quiet)
    with TestClient(app) as started:
        yield started


def post(client, ip="10.0.0.1"):
    return client.post(
        "/analyze/stream?mode=agent",
        json={"username": "octocat"},
        headers={"x-client-ip": ip},
    )


def test_the_limit_lets_the_allowance_through_then_refuses(client):
    for _ in range(3):
        assert post(client).status_code == 200
    refused = post(client)
    assert refused.status_code == 429
    assert "3 analyses an hour" in refused.json()["detail"]


def test_a_refusal_says_when_to_come_back(client):
    for _ in range(3):
        post(client)
    assert int(post(client).headers["retry-after"]) > 0


def test_callers_are_counted_apart(client):
    for _ in range(3):
        post(client, ip="10.0.0.1")
    assert post(client, ip="10.0.0.1").status_code == 429
    assert post(client, ip="10.0.0.2").status_code == 200


def test_the_window_slides(client, monkeypatch):
    for _ in range(3):
        post(client)
    assert post(client).status_code == 429
    # an hour later the first three have aged out. an offset from the real clock
    # rather than a fixed number, because the recorded hits are real monotonic
    # readings and a small absolute value reads as the distant past.
    real = ratelimit.time.monotonic
    monkeypatch.setattr(ratelimit.time, "monotonic",
                        lambda: real() + ratelimit.WINDOW_SECONDS + 1)
    assert post(client).status_code == 200


def test_zero_disables_it(client, monkeypatch):
    # the eval harness runs forty analyses in a row and must not be capped
    monkeypatch.setattr(get_settings(), "rate_limit_per_hour", 0, raising=False)
    for _ in range(6):
        assert post(client).status_code == 200


def test_the_stream_is_refused_before_it_opens(client):
    # once 200 and the headers are out there is no status code left to refuse
    for _ in range(3):
        post(client)
    refused = post(client)
    assert refused.status_code == 429
    assert not refused.text.startswith("data:")


def test_x_forwarded_for_is_ignored(client):
    # deployed there are two proxies, so no position in that list is the
    # visitor. the cap reads a single-value header of our own instead, and
    # sending the old one must not buy a fresh allowance.
    for _ in range(3):
        assert post(client, ip="10.0.0.1").status_code == 200
    forged = client.post(
        "/analyze/stream?mode=agent",
        json={"username": "octocat"},
        headers={"x-client-ip": "10.0.0.1", "x-forwarded-for": "1.2.3.4"},
    )
    assert forged.status_code == 429


def test_the_socket_address_is_used_when_nothing_is_forwarded(client):
    for _ in range(3):
        assert client.post("/analyze/stream", json={"username": "octocat"}).status_code == 200
    assert client.post("/analyze/stream", json={"username": "octocat"}).status_code == 429


# --- classified failures --------------------------------------------------


@pytest.mark.parametrize("error,kind", [
    (UserNotFound("Not found: /users/ghost"), "user-not-found"),
    (RateLimited("github rate limit reached"), "github-rate-limited"),
    (LLMRateLimited("quota exhausted"), "quota-exhausted"),
    (LLMError("gave up after 4 attempts"), "model-unavailable"),
])
def test_a_known_failure_arrives_as_data_not_as_an_error(monkeypatch, error, kind):
    import json

    async def exploding(username):
        yield 'data: {"type": "start"}\n\n'
        raise error

    monkeypatch.setattr(agent, "stream", exploding)
    monkeypatch.setattr(get_settings(), "rate_limit_per_hour", 0, raising=False)
    with TestClient(app) as client:
        response = client.post("/analyze/stream?mode=agent", json={"username": "x"})

    parts = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    failure = parts[-1]
    assert failure["type"] == "data-failure"
    assert failure["data"]["kind"] == kind
    # the stream still finishes cleanly, so the client keeps its evidence
    assert response.text.rstrip().endswith("data: [DONE]")
    assert not any(part["type"] == "error" for part in parts)


def test_an_unexpected_exception_still_uses_the_error_part(monkeypatch):
    import json

    async def exploding(username):
        yield 'data: {"type": "start"}\n\n'
        raise ValueError("something we did not plan for")

    monkeypatch.setattr(agent, "stream", exploding)
    monkeypatch.setattr(get_settings(), "rate_limit_per_hour", 0, raising=False)
    with TestClient(app) as client:
        response = client.post("/analyze/stream?mode=agent", json={"username": "x"})

    kinds = [
        json.loads(line[6:])["type"]
        for line in response.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    assert "error" in kinds
    assert "data-failure" not in kinds


# --- a failed read costs nothing ------------------------------------------


@pytest.fixture
def broken(monkeypatch):
    async def exploding(username):
        yield 'data: {"type": "start"}\n\n'
        raise LLMError("gave up after 4 attempts")

    monkeypatch.setattr(agent, "stream", exploding)
    with TestClient(app) as started:
        yield started


def test_a_failed_stream_does_not_spend_the_allowance(broken):
    # the provider being flaky is exactly when someone retries, so charging for
    # a read that produced nothing empties the hour on failures alone
    for _ in range(5):
        assert post(broken).status_code == 200
    assert "data-failure" in post(broken).text


def test_a_failed_analysis_does_not_spend_the_allowance(client, monkeypatch):
    async def exploding(username):
        raise LLMError("gave up after 4 attempts")

    monkeypatch.setattr(agent, "analyze", exploding)
    for _ in range(5):
        assert client.post("/analyze?mode=agent", json={"username": "octocat"},
                           headers={"x-client-ip": "10.0.0.9"}).status_code == 502

    # the allowance is untouched, so a working read still goes through
    assert post(client, ip="10.0.0.9").status_code == 200


def test_refunding_something_never_recorded_is_harmless(client):
    request = type("R", (), {"headers": {"x-client-ip": "10.0.0.1"}, "client": None})()
    ratelimit.refund(request, None)
    ratelimit.refund(request, 12345.0)
