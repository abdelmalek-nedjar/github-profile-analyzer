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

# our own route sends this, one address and nothing else
CLIENT_HEADER = "x-client-ip"

_seen: dict[str, deque[float]] = defaultdict(deque)


def caller(request: Request) -> str:
    # x-forwarded-for cannot answer this question, which is why we do not read
    # it. deployed there are two proxies: vercel puts the browser's address in
    # the header, then render's proxy appends the address it saw -- vercel's. no
    # position in that list means "the visitor", and the tail is the same string
    # for everyone on earth, so a per-caller cap quietly becomes a global one.
    #
    # trusting a header is sound here only because auth.require has already run:
    # whatever set this held the shared secret. that ordering is the whole
    # argument, and it is why the check sits before the cap in main.py.
    forwarded = request.headers.get(CLIENT_HEADER, "").strip()
    if forwarded:
        return forwarded

    # nobody told us who is calling, so fall back to the socket peer. in local
    # development that is the browser and the cap works per machine; reached
    # directly it is whoever connected.
    return request.client.host if request.client else "unknown"


def check(request: Request, limit: int, now: float | None = None) -> float | None:
    # returns the stamp it recorded, so a read that fails can hand it back
    if limit <= 0:
        return None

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
    return now


def refund(request: Request, stamp: float | None) -> None:
    # a read that failed produced nothing, so it should not cost a slot. without
    # this a flaky provider quietly eats the whole allowance -- and a provider
    # being flaky is exactly when someone needs to try again.
    #
    # by stamp rather than by popping the newest: requests overlap, and the last
    # entry may well belong to somebody else's read.
    if stamp is None:
        return
    hits = _seen.get(caller(request))
    if hits is None:
        return
    try:
        hits.remove(stamp)
    except ValueError:
        pass  # already aged out of the window


def reset() -> None:
    # tests share a process, so one test's requests would otherwise count
    # against the next one's
    _seen.clear()
