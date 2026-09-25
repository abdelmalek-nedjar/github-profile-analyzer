# the rate limit is production behaviour, not something every test should have
# to fight. tests share one process, so without this the fifth test to touch
# /analyze starts getting 429s for reasons that have nothing to do with it.
# test_ratelimit.py opts back in.

import pytest

from app import ratelimit
from app.main import get_settings


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(get_settings(), "rate_limit_per_hour", 0, raising=False)
