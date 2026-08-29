# dump everything the github client can fetch for a username
#
#     uv run python scripts/probe.py <username>
#
# run it twice on the same username: the second run should be near-instant,
# served from the disk cache. that is half of phase 1's "done when".

from __future__ import annotations

import asyncio
import sys
import time

from app.github import client
from app.github.client import GitHubError

TOP_N = 10  # repos to fan out over for languages, deps and readmes


class Timer:
    def __init__(self) -> None:
        self.rows: list[tuple[str, float]] = []

    async def run(self, label, coro):
        started = time.perf_counter()
        result = await coro
        self.rows.append((label, (time.perf_counter() - started) * 1000))
        return result

    def total(self) -> float:
        return sum(ms for _, ms in self.rows)


def head(title: str) -> None:
    print(f"\n{'=' * 66}\n{title}\n{'=' * 66}")


async def probe(username: str) -> None:
    t = Timer()

    head("profile")
    profile = await t.run("get_user_profile", client.get_user_profile(username))
    print(profile.model_dump_json(indent=2))

    head("repos")
    repos = await t.run("list_repos", client.list_repos(username))
    print(f"{len(repos)} repos  "
          f"({sum(r.fork for r in repos)} forks, "
          f"{sum(r.archived for r in repos)} archived)")
    for r in repos:
        print(f"  {r.name[:34]:34} {str(r.language)[:16]:16} "
              f"{r.stargazers_count:>5}*  pushed {r.pushed_at.date() if r.pushed_at else '-'}")

    # everything below fans out over repos, so a bare account stops here
    owned = [r.full_name for r in repos if not r.fork and not r.archived][:TOP_N]
    if not owned:
        print("\nno owned repos -- nothing to fan out over")

    head("pinned")
    pinned = await t.run("get_pinned_repos", client.get_pinned_repos(username))
    print(f"{len(pinned)} pinned")
    for p in pinned:
        print(f"  {p.name[:30]:30} {str(p.language)[:14]:14} "
              f"{p.stargazer_count:>6}*  {p.topics[:3]}")

    if owned:
        head(f"languages  (top {len(owned)} repos)")
        langs = await t.run("get_repo_languages_batch",
                            client.get_repo_languages_batch(owned))
        print(f"{len(langs)}/{len(owned)} repos answered")
        totals: dict[str, int] = {}
        for repo, breakdown in langs.items():
            print(f"  {repo.split('/')[-1][:30]:30} {list(breakdown)[:4]}")
            for lang, count in breakdown.items():
                totals[lang] = totals.get(lang, 0) + count
        ranked = sorted(totals.items(), key=lambda kv: -kv[1])
        print(f"\n  by bytes: {[lang for lang, _ in ranked[:6]]}")

        head(f"dependency files  ({len(owned)} repos x "
             f"{len(client.DEPENDENCY_FILENAMES)} filenames)")
        deps = await t.run("get_dependency_files",
                           client.get_dependency_files(owned))
        found = {k: v for k, v in deps.items() if v}
        print(f"{len(found)}/{len(deps)} repos have at least one\n")
        for repo, files in found.items():
            for name, body in files.items():
                first = body.strip().splitlines()[0][:40] if body.strip() else ""
                print(f"  {repo.split('/')[-1][:28]:28} {name:17} "
                      f"{len(body):>6} chars  {first}")

        head("readmes")
        readmes = await t.run(
            f"get_readme x{len(owned)}",
            asyncio.gather(*(client.get_readme(r) for r in owned)),
        )
        for repo, text in zip(owned, readmes, strict=True):
            if text is None:
                print(f"  {repo.split('/')[-1][:30]:30}     none")
            else:
                print(f"  {repo.split('/')[-1][:30]:30} {len(text):>5} chars"
                      f"{'  [truncated]' if text.endswith('[... truncated]') else ''}")

    head("recent activity")
    events = await t.run("get_recent_activity", client.get_recent_activity(username))
    print(f"{len(events)} events (api covers ~90 days / 300 events)")
    kinds: dict[str, int] = {}
    for e in events:
        kinds[e.type] = kinds.get(e.type, 0) + 1
    print(f"  by type: {dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}")
    if events:
        dates = [e.created_at.date() for e in events]
        print(f"  range:   {min(dates)} -> {max(dates)}")

    head("pull requests")
    prs = await t.run("search_user_pull_requests",
                      client.search_user_pull_requests(username))
    own = {r.full_name for r in repos}
    elsewhere = [p for p in prs if p.repo not in own]
    print(f"{len(prs)} prs, {len(elsewhere)} of them outside their own repos")
    for p in prs[:10]:
        where = " " if p.repo in own else "*"
        print(f" {where}[{p.state:6} merged={str(p.merged):5}] "
              f"{p.repo[:34]:34} {p.title[:34]}")

    head("timings")
    for label, ms in t.rows:
        print(f"  {label:28} {ms:>8.0f} ms")
    print(f"  {'total':28} {t.total():>8.0f} ms")


async def main() -> int:
    # windows consoles default to cp1252 and readmes are full of emoji
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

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
