# prompt templates and the evidence rendering they consume

from __future__ import annotations

from datetime import datetime

from app.github.models import ActivityEvent, PinnedRepo, Repo, UserProfile

SELECT_SYSTEM = """\
You are triaging a GitHub profile before a deeper analysis.

You will see a user's profile, their repository list, their pinned repositories \
and their recent public activity. Choose the repositories whose README and \
dependency files would tell you the most about what this person actually builds.

Prefer repositories that are pinned, recently pushed, described, topic-tagged, \
or that look like real projects.
Avoid forks, archived repositories, empty repositories, coursework, and \
config-only repositories such as a profile README.

Reply with JSON and nothing else. No prose, no code fences:
{"repos": ["owner/name", "owner/other"], "reason": "one sentence"}

Choose at most %(limit)d. Fewer is correct when the profile is small.
Use the exact full names you were given.\
"""

SYNTHESIS_SYSTEM = """\
You are describing a software developer to someone deciding whether to work \
with them, using only the public GitHub evidence below.

Write free-form markdown, the way a thoughtful engineer would describe a \
colleague. Not a form. Not a list of headings with one line each.

Cover, in whatever order reads best:
- the role that fits them, in a few words
- their primary domain
- the languages they actually use, weighted toward recent work rather than
  total bytes
- frameworks and tools, which come from dependency files more than from
  language statistics
- two or three notable projects, each with the reason it stands out
- how active they are, and the shape of that activity
- whether they build alone or contribute to other people's repositories
- how their focus has shifted over time, if it has

Two things are required:

1. A level judgement with the reasoning attached. Never state a level bare.
   Say what in the evidence supports it, and what would change your mind.
2. A closing confidence note: how many repositories you saw, the date range of
   the evidence, and that private and employer repositories are invisible here.

Rules:
- Name repositories exactly as they appear in the evidence. Never invent one.
- Do not infer employment, education, age or location beyond what the profile
  literally states.
- Where the evidence is thin, say so plainly instead of padding.\
"""


def _date(value: datetime | None) -> str:
    return value.date().isoformat() if value else "-"


def render_profile(profile: UserProfile) -> str:
    lines = [
        f"login: {profile.login}",
        f"name: {profile.name or '-'}",
        f"bio: {profile.bio or '-'}",
        f"company: {profile.company or '-'}",
        f"location: {profile.location or '-'}",
        f"joined: {_date(profile.created_at)}",
        f"followers: {profile.followers}  following: {profile.following}",
        f"public repos: {profile.public_repos}",
    ]
    return "\n".join(lines)


def render_repos(repos: list[Repo], limit: int) -> str:
    if not repos:
        return "(none)"
    rows = []
    for repo in repos[:limit]:
        flags = " ".join(f for f, on in (("fork", repo.fork), ("archived", repo.archived)) if on)
        parts = [
            repo.full_name,
            repo.language or "-",
            f"{repo.stargazers_count}*",
            f"created {_date(repo.created_at)}",
            f"pushed {_date(repo.pushed_at)}",
        ]
        if repo.topics:
            parts.append("topics: " + ", ".join(repo.topics[:6]))
        if flags:
            parts.append(f"[{flags}]")
        row = " | ".join(parts)
        if repo.description:
            row += f"\n    {repo.description}"
        rows.append(row)
    if len(repos) > limit:
        rows.append(f"... and {len(repos) - limit} more")
    return "\n".join(rows)


def render_pinned(pinned: list[PinnedRepo]) -> str:
    if not pinned:
        return "(none pinned)"
    return "\n".join(
        " | ".join(
            [p.name, p.language or "-", f"{p.stargazer_count}*"]
            + ([", ".join(p.topics[:6])] if p.topics else [])
            + ([p.description] if p.description else [])
        )
        for p in pinned
    )


def render_activity(events: list[ActivityEvent]) -> str:
    if not events:
        return "(no public events in the last ~90 days)"
    counts: dict[str, int] = {}
    for event in events:
        counts[event.type] = counts.get(event.type, 0) + 1
    dates = [e.created_at.date() for e in events]
    summary = ", ".join(f"{k} x{v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
    repos = sorted({e.repo_name for e in events})
    return (
        f"{len(events)} events from {min(dates)} to {max(dates)}\n"
        f"{summary}\n"
        f"repositories touched: {', '.join(repos[:12])}"
    )


def render_languages(languages: dict[str, dict[str, int]]) -> str:
    if not languages:
        return "(not fetched)"
    totals: dict[str, int] = {}
    for breakdown in languages.values():
        for language, count in breakdown.items():
            totals[language] = totals.get(language, 0) + count
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    overall = ", ".join(f"{name} {count // 1000}k" for name, count in ranked[:8])
    per_repo = "\n".join(
        f"{repo}: {', '.join(sorted(breakdown, key=lambda k: -breakdown[k])[:4]) or '-'}"
        for repo, breakdown in languages.items()
    )
    return f"overall by bytes: {overall}\n{per_repo}"


def render_dependencies(dependencies: dict[str, dict[str, str]]) -> str:
    blocks = []
    for repo, files in dependencies.items():
        if not files:
            blocks.append(f"--- {repo}: no dependency files found")
            continue
        for name, body in files.items():
            blocks.append(f"--- {repo}/{name}\n{body}")
    return "\n".join(blocks) if blocks else "(not fetched)"


def render_readmes(readmes: dict[str, str | None]) -> str:
    blocks = []
    for repo, text in readmes.items():
        blocks.append(f"--- {repo}/README\n{text}" if text else f"--- {repo}: no README")
    return "\n".join(blocks) if blocks else "(not fetched)"


def selection_user_prompt(
    profile: UserProfile,
    repos: list[Repo],
    pinned: list[PinnedRepo],
    events: list[ActivityEvent],
    repo_limit: int,
) -> str:
    return "\n\n".join([
        "## Profile\n" + render_profile(profile),
        "## Repositories\n" + render_repos(repos, repo_limit),
        "## Pinned\n" + render_pinned(pinned),
        "## Recent activity\n" + render_activity(events),
    ])


def synthesis_user_prompt(
    profile: UserProfile,
    repos: list[Repo],
    pinned: list[PinnedRepo],
    events: list[ActivityEvent],
    languages: dict[str, dict[str, int]],
    dependencies: dict[str, dict[str, str]],
    readmes: dict[str, str | None],
    repo_limit: int,
) -> str:
    return "\n\n".join([
        "## Profile\n" + render_profile(profile),
        "## Repositories\n" + render_repos(repos, repo_limit),
        "## Pinned\n" + render_pinned(pinned),
        "## Recent activity\n" + render_activity(events),
        "## Languages\n" + render_languages(languages),
        "## Dependency files\n" + render_dependencies(dependencies),
        "## READMEs\n" + render_readmes(readmes),
    ])
