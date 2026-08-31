# fetch every golden profile once and leave it on disk as fixtures
#
#     CACHE_DIR=evals/fixtures CACHE_TTL_SECONDS=99999999 \
#         uv run python evals/freeze.py
#
# no new machinery: the phase 1 disk cache already stores raw github payloads
# keyed by function and arguments, so pointing it at evals/fixtures with a very
# long ttl turns it into the fixture store. every eval run afterwards is offline
# and free.
#
# it fetches a superset of what any one analysis needs, because which repos get
# a readme depends on what the model chose that run.

from __future__ import annotations

import argparse
import asyncio
import sys
import time

from app.config import get_settings
from app.github import client
from evals.golden import load

BATCH = 6


async def freeze(username: str) -> dict[str, int]:
    profile, repos, pinned, events = await asyncio.gather(
        client.get_user_profile(username),
        client.list_repos(username),
        client.get_pinned_repos(username),
        client.get_recent_activity(username),
    )
    try:
        prs = await client.search_user_pull_requests(username)
    except Exception as error:  # the search endpoint is the flaky one
        print(f"    pull requests unavailable: {error}")
        prs = []

    targets = [r.full_name for r in repos if not r.fork][
        : get_settings().repo_render_limit
    ]

    languages = await client.get_repo_languages_batch(targets)

    # in batches: the whole set at once is hundreds of requests and github
    # answers slowly under that kind of burst
    readmes = 0
    deps = 0
    for start in range(0, len(targets), BATCH):
        window = targets[start : start + BATCH]
        found, texts = await asyncio.gather(
            client.get_dependency_files(window),
            asyncio.gather(*(client.get_readme(name) for name in window)),
        )
        deps += sum(1 for v in found.values() if v)
        readmes += sum(1 for t in texts if t)

    return {
        "repos": len(repos),
        "targets": len(targets),
        "pinned": len(pinned),
        "events": len(events),
        "prs": len(prs),
        "languages": len(languages),
        "deps": deps,
        "readmes": readmes,
        "profile": 1 if profile else 0,
    }


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", action="append", help="refreeze only these")
    args = parser.parse_args()

    settings = get_settings()
    print(f"cache dir: {settings.cache_dir}")
    print(f"ttl:       {settings.cache_ttl_seconds}s")
    if settings.cache_ttl_seconds < 86_400:
        print("\nrefusing to freeze into a short-lived cache. set CACHE_TTL_SECONDS "
              "high, or the fixtures expire and the evals hit the network.")
        return 2

    entries = load()
    if args.user:
        entries = [e for e in entries if e["username"] in set(args.user)]

    rows = []
    for entry in entries:
        print(f"\n{entry['username']} ({entry['slot']})")
        started = time.perf_counter()
        try:
            counts = await freeze(entry["username"])
        except Exception as error:
            print(f"    FAILED: {type(error).__name__}: {error}")
            continue
        counts["username"] = entry["username"]
        counts["seconds"] = time.perf_counter() - started
        rows.append(counts)
        print(f"    {counts['repos']} repos, {counts['targets']} deep-fetched, "
              f"{counts['readmes']} readmes, {counts['deps']} with deps, "
              f"{counts['prs']} prs  ({counts['seconds']:.0f}s)")

    print(f"\nfroze {len(rows)} profiles into {settings.cache_dir}")
    files = list(settings.cache_dir.glob("*.json"))
    size = sum(f.stat().st_size for f in files) / 1_000_000
    print(f"{len(files)} files, {size:.1f} MB")

    await client.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
