# prompt templates and the evidence rendering they consume

from __future__ import annotations

from datetime import datetime

from app.github.models import (
    ActivityEvent,
    PinnedRepo,
    PullRequestSummary,
    Repo,
    UserProfile,
)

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

AGENT_SYSTEM = """\
You are gathering evidence about a GitHub user. Another call writes the \
analysis; your job is only to collect what it will need.

It has to be able to describe the person's role, primary domain, the languages \
they actually use, the frameworks and tools they reach for, two or three \
notable projects, how active they are, whether they collaborate, and how their \
focus has shifted.

Work efficiently. Every result you fetch is resent to you on every later turn, \
so wasted calls cost you context you will want later.

- Start with the profile and the repository list. Every other tool needs the
  owner/name strings that list_repos returns.
- get_repo_languages and get_dependency_files take several repositories at
  once. Use one call with many repositories, never many calls with one.
- You may call several tools in the same turn.
- READMEs are the expensive one. Fetch them only for repositories you expect
  the analysis to name.
- Skip forks and archived repositories unless the person has almost nothing
  else.

Do not stop before you have all of these:
- the profile and the repository list
- languages for the repositories that are not forks
- dependency files for the repositories you expect to be named
- READMEs for the three or four strongest repositories, so the analysis has
  more than two projects to choose between, and the pinned ones are named
  first unless the evidence says otherwise
- the recent activity

The analysis cannot claim a framework that no dependency file showed, so \
skipping that call does not save work, it produces a wrong answer.

Once you have those, stop. Reply with a short plain-text note on what you \
found and what you could not establish. Do not write the analysis itself.\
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
- three or four notable projects, each with the reason it stands out. start
  from the pinned list -- pinning is the person's own statement about which of
  their work matters most, so those are the first candidates. fewer than three
  only when the profile genuinely has no third worth naming, and name more
  when someone has built a great deal worth naming
- how active they are, and the shape of that activity
- whether they build alone or contribute to other people's repositories
- how their focus has changed over time

Three things are required:

1. A level judgement with the reasoning attached. Never state a level bare.
   Say what in the evidence supports it, and what would change your mind.
2. A closing confidence note. Give two figures, not one: how many public
   repositories the account has, and how many of them you actually read in
   detail. "19 repositories observed" when five were read is a claim of
   coverage you did not have. Write them as numbers -- "a significant portion
   of his public footprint" is not a number. Then the date range of the
   evidence, and the fact that private and employer repositories are invisible
   here.
3. A statement about trajectory. Compare the early repositories against the
   recent ones and say what changed. If nothing meaningful changed, say that
   in as many words -- a steady focus is a finding. What is not acceptable is
   silence, which reads as though you never looked. Do not manufacture a shift
   the dates do not support.

Rules:
- Every repository you name must appear, spelled exactly that way, in the
  Repositories or Pinned lists above. Find it there before you write it.
  The trap is not a name you made up. It is a real repository you remember
  from somewhere else and attribute to this person because it sounds like
  theirs. If it is not in the lists above, leave it out however sure you are.
- Pinned entries are written owner/name and the owner is not always this
  person. Someone can pin anyone's repository. Check the owner before you
  call a pinned repository theirs, and if it is someone else's, say they
  pinned or contributed to it rather than that they built it.
- You are not obliged to agree with the pinned list. If the evidence puts
  something else ahead of one of their pinned repositories, name that instead
  and say in a clause why the pinned one did not make the cut -- thinner than
  the others, no readme to judge it by, overlaps work already covered. What is
  not acceptable is dropping it in silence: they chose it deliberately, so the
  reader is owed the reason it was passed over.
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


def _repo_facts(repo: Repo) -> list[str]:
    return [
        repo.full_name,
        repo.language or "-",
        f"{repo.stargazers_count}*",
        f"created {_date(repo.created_at)}",
        f"pushed {_date(repo.pushed_at)}",
    ]


def _repo_flags(repo: Repo) -> str:
    return " ".join(f for f, on in (("fork", repo.fork), ("archived", repo.archived)) if on)


def render_repos(repos: list[Repo], limit: int) -> str:
    if not repos:
        return "(none)"
    rows = []
    for repo in repos[:limit]:
        flags = _repo_flags(repo)
        parts = _repo_facts(repo)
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


def render_repo_index(repos: list[Repo], budget: int) -> str:
    # every repository gets its facts before any gets its description, so what a
    # long list loses is prose rather than repositories
    if not repos:
        return "(none)"
    rows = []
    for repo in repos:
        flags = _repo_flags(repo)
        rows.append(" | ".join(_repo_facts(repo) + ([f"[{flags}]"] if flags else [])))

    spare = budget - sum(len(row) + 1 for row in rows)
    left_out = 0
    for at, repo in enumerate(repos):
        about = repo.description or ""
        if repo.topics:
            about += f" (topics: {', '.join(repo.topics[:6])})"
        if not about:
            continue
        line = f"\n    {about.strip()}"
        if len(line) > spare:
            left_out += 1
            continue
        rows[at] += line
        spare -= len(line)

    if left_out:
        rows.append(f"({left_out} descriptions left out to save room)")
    return "\n".join([f"{len(repos)} repositories listed, newest push first", *rows])


def render_pinned(pinned: list[PinnedRepo]) -> str:
    if not pinned:
        return "(none pinned)"
    return "\n".join(
        " | ".join(
            [p.full_name, p.language or "-", f"{p.stargazer_count}*"]
            + ([", ".join(p.topics[:6])] if p.topics else [])
            + ([p.description] if p.description else [])
        )
        for p in pinned
    )


def agent_opening(username: str, pinned: list[PinnedRepo]) -> str:
    # pinned repositories are handed over rather than left to a tool call. the
    # agent picks its own tools and sometimes never asks for them, and then it
    # reads whatever sits at the top of a list sorted by date -- so the analysis
    # misses the work the person themselves put first.
    ask = f"Gather evidence about the GitHub user `{username}`."
    if not pinned:
        return ask
    return (
        f"{ask}\n\nThey pinned these themselves. Pinning is the one thing on a "
        "profile the person chose deliberately, so read it as their own claim "
        "about what matters, and get READMEs for these before anything picked by "
        "date. A pinned repository can belong to somebody else -- check the owner "
        "before crediting it to them.\n"
        f"{render_pinned(pinned)}"
    )


def render_activity(events: list[ActivityEvent]) -> str:
    if not events:
        return "(no public events in the last ~90 days)"
    counts: dict[str, int] = {}
    for event in events:
        counts[event.type] = counts.get(event.type, 0) + 1
    dates = [e.created_at.date() for e in events]
    summary = ", ".join(f"{k} x{v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
    touched: dict[str, int] = {}
    for event in events:
        touched[event.repo_name] = touched.get(event.repo_name, 0) + 1
    # busiest first, so the ones left unnamed are the ones that matter least
    repos = sorted(touched, key=lambda name: (-touched[name], name))
    more = f" and {len(repos) - 12} more" if len(repos) > 12 else ""
    return (
        f"{len(events)} events from {min(dates)} to {max(dates)}\n"
        f"{summary}\n"
        f"repositories touched: {', '.join(repos[:12])}{more}"
    )


def render_pull_requests(pulls: list[PullRequestSummary]) -> str:
    if not pulls:
        return "(no public pull requests found)"
    rows = [
        " | ".join([
            pull.repo,
            "merged" if pull.merged else pull.state,
            _date(pull.created_at),
            pull.title if len(pull.title) <= 100 else pull.title[:99] + "…",
        ])
        for pull in pulls
    ]
    return "\n".join([f"the {len(pulls)} most recently updated pull requests", *rows])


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
