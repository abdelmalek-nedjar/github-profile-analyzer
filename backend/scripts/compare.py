# run both analysis modes over the same profiles and tabulate the difference
#
#     uv run python scripts/compare.py [username ...]
#
# phase 3's deliverable. the two modes share a synthesis call and differ only in
# how the evidence was chosen, so everything below is attributable to that.

from __future__ import annotations

import asyncio
import sys
import time

from app.analysis import agent, pipeline
from app.github import client

DEFAULT_USERS = ["Abdelmalek05", "octocat", "sindresorhus"]


async def run(mode: str, username: str) -> dict:
    started = time.perf_counter()
    result = await (agent if mode == "agent" else pipeline).analyze(username)
    repos = await client.list_repos(username)

    cited = sorted({r.name for r in repos if f"`{r.name}`" in result.markdown})
    return {
        "mode": mode,
        "username": username,
        "calls": len(result.completions),
        "prompt": result.prompt_tokens,
        "completion": result.completion_tokens,
        "cost": result.cost_usd or 0.0,
        "wall_ms": (time.perf_counter() - started) * 1000,
        "chars": len(result.markdown),
        "cited": cited,
        "repos": len(repos),
        "detail": (
            f"{getattr(result, 'turns', '-')} turns, "
            f"{len(getattr(result, 'steps', []))} tool calls"
            if mode == "agent"
            else f"{len(result.selected)} repos selected"
        ),
    }


def table(rows: list[dict]) -> None:
    head = f"{'profile':16} {'mode':9} {'calls':>5} {'in':>7} {'out':>6} " \
           f"{'cost':>10} {'wall':>8} {'chars':>6} {'cited':>6}"
    print(head)
    print("-" * len(head))
    for row in rows:
        print(f"{row['username'][:16]:16} {row['mode']:9} {row['calls']:>5} "
              f"{row['prompt']:>7} {row['completion']:>6} ${row['cost']:>9.6f} "
              f"{row['wall_ms']:>7.0f}ms {row['chars']:>6} "
              f"{len(row['cited']):>3}/{row['repos']:<2}")


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    users = sys.argv[1:] or DEFAULT_USERS

    rows = []
    for username in users:
        for mode in ("pipeline", "agent"):
            print(f"running {mode:9} on {username} ...", flush=True)
            rows.append(await run(mode, username))

    print()
    table(rows)

    print("\nwhat each mode did")
    for row in rows:
        print(f"  {row['username'][:16]:16} {row['mode']:9} {row['detail']}")
        print(f"  {'':16} {'':9} cited: {', '.join(row['cited']) or '(none)'}")

    print("\ntotals")
    for mode in ("pipeline", "agent"):
        subset = [r for r in rows if r["mode"] == mode]
        print(f"  {mode:9} {sum(r['calls'] for r in subset):>3} calls  "
              f"{sum(r['prompt'] for r in subset):>7} in  "
              f"{sum(r['completion'] for r in subset):>6} out  "
              f"${sum(r['cost'] for r in subset):.6f}  "
              f"{sum(r['wall_ms'] for r in subset) / 1000:.1f}s")

    await client.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
