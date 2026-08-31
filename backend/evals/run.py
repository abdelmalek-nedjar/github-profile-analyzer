# run the golden set and report
#
#     uv run python evals/run.py                      pipeline, 2 runs each
#     uv run python evals/run.py --runs 3 --both      the full sweep
#     uv run python evals/run.py --user karpathy -n 5
#
# fixtures make github free and deterministic. the model is neither, so every
# profile runs more than once and the report is a distribution, not a point.
# a single run told us octocat cited 0 repos; the next said 4.

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.analysis import agent, pipeline
from app.github import client
from evals import checks
from evals.golden import load


@dataclass
class Row:
    username: str
    mode: str
    run: int
    result: checks.Result
    cost: float
    elapsed_ms: float
    error: str = ""


@dataclass
class Group:
    username: str
    mode: str
    rows: list[Row] = field(default_factory=list)

    @property
    def pass_rate(self) -> str:
        passed = sum(1 for r in self.rows if not r.error and r.result.passed)
        return f"{passed}/{len(self.rows)}"

    @property
    def citations(self) -> list[int]:
        return [len(r.result.cited) for r in self.rows if not r.error]

    @property
    def hallucinations(self) -> int:
        return sum(len(r.result.hallucinated) for r in self.rows if not r.error)

    @property
    def cost(self) -> float:
        return sum(r.cost for r in self.rows)

    def spread(self) -> str:
        values = self.citations
        if not values:
            return "-"
        if min(values) == max(values):
            return str(values[0])
        return f"{min(values)}-{max(values)}"

    def every_failure(self) -> list[str]:
        seen: list[str] = []
        for row in self.rows:
            if row.error:
                seen.append(f"ERROR {row.error}")
                continue
            for failure in row.result.failures:
                if failure not in seen:
                    seen.append(failure)
        return seen


async def one_run(entry: dict, mode: str, run: int, repos: list[str],
                  saved: Path | None = None) -> Row:
    started = time.perf_counter()
    try:
        analysis = await (agent if mode == "agent" else pipeline).analyze(entry["username"])
    except Exception as error:
        return Row(entry["username"], mode, run, checks.Result(), 0.0,
                   (time.perf_counter() - started) * 1000, f"{type(error).__name__}: {error}")

    if saved:
        (saved / f"{entry['username']}.{mode}.{run}.md").write_text(
            analysis.markdown, encoding="utf-8"
        )

    return Row(
        username=entry["username"],
        mode=mode,
        run=run,
        result=checks.score(analysis.markdown, repos, entry),
        cost=analysis.cost_usd or 0.0,
        elapsed_ms=(time.perf_counter() - started) * 1000,
    )


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", "-n", type=int, default=2)
    parser.add_argument("--mode", default="pipeline", choices=["pipeline", "agent"])
    parser.add_argument("--both", action="store_true")
    parser.add_argument("--user", action="append", help="limit to these usernames")
    # without this, working out why a check fired means paying to regenerate
    # output you have already generated
    parser.add_argument("--save", metavar="DIR", help="write each analysis to DIR")
    args = parser.parse_args()

    saved = Path(args.save) if args.save else None
    if saved:
        saved.mkdir(parents=True, exist_ok=True)

    entries = load()
    if args.user:
        wanted = set(args.user)
        entries = [e for e in entries if e["username"] in wanted]
        if not entries:
            print(f"no golden entries match {sorted(wanted)}")
            return 2

    modes = ["pipeline", "agent"] if args.both else [args.mode]
    total_runs = len(entries) * len(modes) * args.runs
    print(f"{len(entries)} profiles x {len(modes)} mode(s) x {args.runs} runs "
          f"= {total_runs} analyses (~${total_runs * 0.005:.2f})\n")

    groups: list[Group] = []
    for entry in entries:
        # owned plus pinned: pinned repos are rendered in the evidence and
        # often sit under an org the person founded, so they are citable.
        # every one of tiangolo's pinned repos lives under fastapi/.
        repos = [r.full_name for r in await client.list_repos(entry["username"])]
        repos += [p.full_name for p in await client.get_pinned_repos(entry["username"])]
        for mode in modes:
            group = Group(entry["username"], mode)
            for run in range(1, args.runs + 1):
                print(f"  {entry['username']:22} {mode:9} run {run}/{args.runs}", flush=True)
                group.rows.append(await one_run(entry, mode, run, repos, saved))
            groups.append(group)

    head = (f"{'profile':22} {'slot':17} {'mode':9} {'pass':>6} {'cites':>7} "
            f"{'halluc':>7} {'cover':>6} {'cost':>9}")
    print("\n" + "=" * len(head))
    print(head)
    print("=" * len(head))
    by_name = {e["username"]: e for e in entries}
    for group in groups:
        last = next((r for r in reversed(group.rows) if not r.error), None)
        cover = last.result.coverage_score if last else "-"
        print(f"{group.username[:22]:22} {by_name[group.username]['slot'][:17]:17} "
              f"{group.mode:9} {group.pass_rate:>6} {group.spread():>7} "
              f"{group.hallucinations:>7} {cover:>6} ${group.cost:>8.4f}")

    print("\nfailures")
    clean = True
    for group in groups:
        failures = group.every_failure()
        if failures:
            clean = False
            print(f"  {group.username} ({group.mode})")
            for failure in failures:
                print(f"      {failure}")
    if clean:
        print("  none")

    print("\ntotals")
    for mode in modes:
        subset = [g for g in groups if g.mode == mode]
        cites = [c for g in subset for c in g.citations]
        passed = sum(1 for g in subset for r in g.rows if not r.error and r.result.passed)
        runs = sum(len(g.rows) for g in subset)
        print(f"  {mode:9} {passed}/{runs} runs passed  "
              f"{sum(g.hallucinations for g in subset)} hallucinations  "
              f"median {statistics.median(cites) if cites else 0:.0f} citations  "
              f"${sum(g.cost for g in subset):.4f}")

    await client.aclose()
    return 0 if all(g.hallucinations == 0 for g in groups) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
