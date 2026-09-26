# the port the container listens on

from app.__main__ import port


def test_the_default_matches_local_development(monkeypatch):
    monkeypatch.delenv("PORT", raising=False)
    assert port() == 8000


def test_the_host_assigned_port_wins(monkeypatch):
    # hugging face spaces uses 7860, render injects its own
    monkeypatch.setenv("PORT", "7860")
    assert port() == 7860
