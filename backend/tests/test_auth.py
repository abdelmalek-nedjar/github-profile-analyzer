# the shared secret between the next route and this process

import pytest
from fastapi.testclient import TestClient

from app import ratelimit
from app.analysis import agent
from app.main import app, get_settings

SECRET = "a-long-random-string"


@pytest.fixture
def client(monkeypatch):
    async def quiet(username):
        yield 'data: {"type": "start"}\n\n'

    monkeypatch.setattr(agent, "stream", quiet)
    with TestClient(app) as started:
        yield started


@pytest.fixture
def guarded(monkeypatch):
    monkeypatch.setattr(get_settings(), "internal_api_key", SECRET, raising=False)


def stream(client, key=None):
    return client.post(
        "/analyze/stream",
        json={"username": "octocat"},
        headers={"x-internal-key": key} if key else {},
    )


def test_unset_leaves_the_endpoint_open(client):
    # local development and every other test file: no secret, no header
    assert stream(client).status_code == 200


def test_the_right_key_passes(client, guarded):
    assert stream(client, SECRET).status_code == 200


def test_a_missing_key_is_refused(client, guarded):
    assert stream(client).status_code == 401


def test_a_wrong_key_is_refused(client, guarded):
    assert stream(client, "not-it").status_code == 401


def test_a_non_ascii_key_is_refused_rather_than_crashing(client, guarded):
    # the str form of compare_digest raises TypeError on non-ascii, which would
    # come back as a 500 and tell a guesser their guess was interesting. sent as
    # bytes because httpx will not encode a non-ascii str header -- a raw client
    # has no such scruples, and starlette decodes what arrives as latin-1.
    refused = client.post(
        "/analyze/stream",
        json={"username": "octocat"},
        headers={"x-internal-key": "clé-secrète".encode()},
    )
    assert refused.status_code == 401


def test_the_non_streaming_endpoint_is_guarded_too(client, guarded):
    assert client.post("/analyze", json={"username": "octocat"}).status_code == 401


def test_health_stays_open(client, guarded):
    # the platform polls this to decide whether the container is alive
    assert client.get("/health").status_code == 200


def test_a_refused_caller_does_not_spend_the_allowance(client, guarded, monkeypatch):
    # the secret is checked first on purpose: otherwise anyone who can reach the
    # port could exhaust a real user's hour without ever getting past the door
    monkeypatch.setattr(get_settings(), "rate_limit_per_hour", 1, raising=False)
    ratelimit.reset()

    for _ in range(5):
        assert stream(client, "not-it").status_code == 401
    assert stream(client, SECRET).status_code == 200
