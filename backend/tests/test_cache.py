# cache key logic, ttl, and the miss-vs-cached-none distinction

import json
import os
import time

import pytest

from app.config import Settings
from app.github import cache


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    # never touch the real .cache dir
    settings = Settings(github_token="test-token", cache_dir=tmp_path)
    monkeypatch.setattr(cache, "get_settings", lambda: settings)
    return settings


# --- keys -----------------------------------------------------------------


def test_key_is_stable():
    assert cache._key("fn", ("a", 1), {}) == cache._key("fn", ("a", 1), {})


def test_key_changes_with_args():
    assert cache._key("fn", ("a",), {}) != cache._key("fn", ("b",), {})


def test_key_changes_with_function_name():
    assert cache._key("one", ("a",), {}) != cache._key("two", ("a",), {})


def test_key_ignores_kwarg_order():
    assert cache._key("fn", (), {"x": 1, "y": 2}) == cache._key("fn", (), {"y": 2, "x": 1})


def test_key_separates_args_from_kwargs():
    assert cache._key("fn", ("a",), {}) != cache._key("fn", (), {"path": "a"})


# --- hit / miss -----------------------------------------------------------


async def test_second_call_does_not_run_the_function():
    calls = []

    @cache.cached
    async def fetch(path):
        calls.append(path)
        return {"path": path}

    assert await fetch("/users/x") == {"path": "/users/x"}
    assert await fetch("/users/x") == {"path": "/users/x"}
    assert calls == ["/users/x"]  # ran once


async def test_different_args_are_separate_entries():
    calls = []

    @cache.cached
    async def fetch(path):
        calls.append(path)
        return path

    await fetch("/a")
    await fetch("/b")
    await fetch("/a")
    assert calls == ["/a", "/b"]


async def test_none_is_cached_not_treated_as_a_miss():
    # this is why cache._MISS exists: a 404 is a real answer for dependency
    # files, and refetching every absent go.mod would defeat the cache
    calls = []

    @cache.cached
    async def missing(path):
        calls.append(path)
        return None

    assert await missing("/repos/x/contents/go.mod") is None
    assert await missing("/repos/x/contents/go.mod") is None
    assert calls == ["/repos/x/contents/go.mod"]  # ran once, not twice


def test_read_returns_miss_sentinel_when_absent():
    assert cache._read("no-such-key") is cache._MISS


def test_read_returns_none_when_none_was_cached():
    cache._write("k", None)
    assert cache._read("k") is None
    assert cache._read("k") is not cache._MISS


# --- expiry and corruption ------------------------------------------------


async def test_entry_expires_after_ttl(isolated_cache, monkeypatch):
    calls = []

    @cache.cached
    async def fetch(path):
        calls.append(path)
        return path

    await fetch("/a")
    path = cache._path_for(cache._key(fetch.__wrapped__.__qualname__, ("/a",), {}))
    stale = time.time() - isolated_cache.cache_ttl_seconds - 10
    os.utime(path, (stale, stale))

    await fetch("/a")
    assert calls == ["/a", "/a"]  # refetched


def test_corrupt_entry_is_a_miss_not_a_crash():
    cache._write("k", {"ok": True})
    cache._path_for("k").write_text("{not json", encoding="utf-8")
    assert cache._read("k") is cache._MISS


def test_clear_removes_entries():
    cache._write("a", 1)
    cache._write("b", 2)
    assert cache.clear() == 2
    assert cache._read("a") is cache._MISS


def test_written_file_is_json(isolated_cache):
    cache._write("k", {"a": [1, 2]})
    text = cache._path_for("k").read_text(encoding="utf-8")
    assert json.loads(text) == {"a": [1, 2]}
