# tiny disk cache for github responses
#
# keyed by (function qualname, arguments), stored as json under
# settings.cache_dir, expired against settings.cache_ttl_seconds.
#
# hand-rolled and dependency-free on purpose -- it is about twenty lines, and
# owning it means the one piece of caching in the project holds no surprises.

from __future__ import annotations

import functools
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)

# tells "no cache entry" apart from "a cached none". a 404 is a real answer for
# dependency files and readmes, so none has to be storable.
_MISS = object()


def _key(name: str, args: tuple, kwargs: dict) -> str:
    payload = json.dumps(
        {"fn": name, "args": args, "kwargs": sorted(kwargs.items())},
        default=str,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def _path_for(key: str) -> Path:
    # deliberately no mkdir: a read does not need the directory to exist, and
    # creating it here ran on every lookup. in a container cache_dir defaults to
    # a path under / that a non-root user cannot create, so this turned the
    # first github call of every analysis into a PermissionError.
    return get_settings().cache_dir / f"{key}.json"


def _read(key: str) -> Any:
    path = _path_for(key)
    if not path.exists():
        return _MISS
    if time.time() - path.stat().st_mtime > get_settings().cache_ttl_seconds:
        return _MISS
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return _MISS  # a corrupt entry is a miss, not a crash


def _write(key: str, value: Any) -> None:
    # the cache is an optimisation, so failing to store must not lose the answer
    # we already paid for. a read-only or full filesystem is an ordinary
    # deployment condition, not a reason to fail the request.
    path = _path_for(key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
    except OSError as error:
        # noisy on purpose: if this fires every call, every analysis is
        # refetching github and the deployment is misconfigured
        log.warning("cache write failed for %s: %s", path, error)


def cached(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    # only decorate functions whose arguments are json-serializable. passing
    # something like an httpx.AsyncClient would put its repr -- which includes a
    # memory address -- into the key, and every call would miss. that is why the
    # http client in client.py is module-level rather than a parameter.
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        key = _key(fn.__qualname__, args, kwargs)
        hit = _read(key)
        if hit is not _MISS:
            return hit
        value = await fn(*args, **kwargs)
        _write(key, value)
        return value

    return wrapper


def clear() -> int:
    # returns how many files were removed
    cache_dir = get_settings().cache_dir
    if not cache_dir.exists():
        return 0
    removed = 0
    for path in cache_dir.glob("*.json"):
        path.unlink()
        removed += 1
    return removed
