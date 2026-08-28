"""Dump everything the GitHub client can fetch for a username.

    uv run python scripts/probe.py <username>

Run it twice on the same username: the second run should be near-instant,
served from the disk cache. That is half of Phase 1's "done when".
"""

from __future__ import annotations

import asyncio
import sys
import time

from app.github import client
from app.github.client import GitHubError


async def probe(username: str) -> None:
    started = time.perf_counter()
    profile = await client.get_user_profile(username)
    elapsed_ms = (time.perf_counter() - started) * 1000

    print(profile.model_dump_json(indent=2))
    print(f"\nget_user_profile: {elapsed_ms:.0f} ms")

    # TODO Phase 1: repos, pinned, languages, dependency files, READMEs,
    # recent activity, pull requests -- each printed with its own timing.


async def main() -> int:
    if len(sys.argv) < 2:
        print("usage: probe.py <username>", file=sys.stderr)
        return 2
    try:
        await probe(sys.argv[1])
        return 0
    except GitHubError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
