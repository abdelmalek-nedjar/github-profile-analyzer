# a per-caller cap on analyses
#
# this guards the provider bill, not availability. one analysis is four model
# calls and about a cent, so an open endpoint is somebody else spending your
# credits. in-memory on purpose: a dict outlives nothing, which is the right
# durability for a single-process demo and needs no infrastructure.

from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

WINDOW_SECONDS = 3600

_seen: dict[str, deque[float]] = defaultdict(deque)


def caller(request: Request) -> str:
    # every browser request reaches us through the next route, so the socket
    # address is that server and not the person.
    #
    # the last entry, not the first: a proxy appends what it saw, so the tail is
    # the one value the caller could not choose. taking the head would let
    # anyone send x-forwarded-for: whatever and collect a fresh allowance every
    # time. someone reaching this process directly still controls the whole
    # header, which is why the cap is a bill guard and not a security control.
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def check(request: Request, limit: int, now: float | None = None) -> None:
    if limit <= 0:
        return

    now = time.monotonic() if now is None else now
    hits = _seen[caller(request)]
    while hits and now - hits[0] >= WINDOW_SECONDS:
        hits.popleft()

    if len(hits) >= limit:
        retry_after = int(WINDOW_SECONDS - (now - hits[0])) + 1
        raise HTTPException(
            429,
            f"{limit} analyses an hour is the limit. Try again in "
            f"{retry_after // 60 + 1} minutes.",
            headers={"Retry-After": str(retry_after)},
        )

    hits.append(now)


def reset() -> None:
    # tests share a process, so one test's requests would otherwise count
    # against the next one's
    _seen.clear()
