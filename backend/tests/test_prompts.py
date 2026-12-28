# evidence rendering -- pure functions, no network and no model

from datetime import datetime

from app.analysis import prompts
from app.github.models import (
    ActivityEvent,
    PinnedRepo,
    PullRequestSummary,
    Repo,
    UserProfile,
)


def utc(text):
    return datetime.fromisoformat(text)


PROFILE = UserProfile(
    login="octocat",
    name=None,
    bio=None,
    blog="",
    followers=12,
    following=3,
    public_repos=2,
    created_at=utc("2024-09-27T16:03:06+00:00"),
    html_url="https://github.com/octocat",
)

REPO = Repo(
    name="ky",
    full_name="sindresorhus/ky",
    description="http client",
    language="TypeScript",
    topics=["fetch", "http"],
    stargazers_count=17049,
    created_at=utc("2018-01-01T00:00:00+00:00"),
    pushed_at=utc("2026-08-01T00:00:00+00:00"),
    html_url="https://github.com/sindresorhus/ky",
)


def test_profile_renders_missing_fields_as_dashes():
    out = prompts.render_profile(PROFILE)
    assert "login: octocat" in out
    assert "name: -" in out
    assert "bio: -" in out
    assert "joined: 2024-09-27" in out


def test_repos_render_description_on_its_own_line():
    out = prompts.render_repos([REPO], limit=10)
    assert "sindresorhus/ky" in out
    assert "TypeScript" in out
    assert "topics: fetch, http" in out
    assert "\n    http client" in out


def test_repos_flag_forks_and_archived():
    forked = REPO.model_copy(update={"full_name": "u/f", "fork": True})
    archived = REPO.model_copy(update={"full_name": "u/a", "archived": True})
    out = prompts.render_repos([forked, archived], limit=10)
    assert "[fork]" in out
    assert "[archived]" in out


def test_repos_report_how_many_were_cut():
    out = prompts.render_repos([REPO] * 50, limit=5)
    assert "... and 45 more" in out


def test_repos_handles_null_pushed_at():
    never = REPO.model_copy(update={"pushed_at": None})
    assert "pushed -" in prompts.render_repos([never], limit=5)


def test_the_repo_index_drops_descriptions_before_repositories():
    repos = [REPO.model_copy(update={"full_name": f"u/{i}"}) for i in range(3)]
    out = prompts.render_repo_index(repos, budget=250)
    assert all(f"u/{i} |" in out for i in range(3))
    assert out.count("http client") == 1
    # a repository with its description cut must not read as one without any
    assert "2 descriptions left out" in out


def test_the_repo_index_keeps_every_description_that_fits():
    forked = REPO.model_copy(update={"full_name": "u/f", "fork": True})
    out = prompts.render_repo_index([REPO, forked], budget=5_000)
    assert out.startswith("2 repositories listed")
    assert out.count("http client") == 2
    assert "topics: fetch, http" in out
    assert "[fork]" in out
    assert "left out" not in out


def test_empty_sections_say_so_rather_than_going_blank():
    # a blank section reads to the model as missing data, not as absent data
    assert prompts.render_repos([], limit=5) == "(none)"
    assert prompts.render_pinned([]) == "(none pinned)"
    assert "no public events" in prompts.render_activity([])
    assert prompts.render_languages({}) == "(not fetched)"
    assert prompts.render_dependencies({}) == "(not fetched)"
    assert prompts.render_readmes({}) == "(not fetched)"


def test_activity_summarises_instead_of_listing():
    events = [
        ActivityEvent.model_validate(
            {"type": t, "repo": {"name": r}, "created_at": d}
        )
        for t, r, d in [
            ("PushEvent", "u/a", "2026-08-01T00:00:00Z"),
            ("PushEvent", "u/a", "2026-08-02T00:00:00Z"),
            ("IssuesEvent", "u/b", "2026-08-03T00:00:00Z"),
        ]
    ]
    out = prompts.render_activity(events)
    assert "3 events from 2026-08-01 to 2026-08-03" in out
    assert "PushEvent x2" in out
    assert "u/a, u/b" in out


def test_activity_names_the_busiest_repositories_and_counts_the_rest():
    names = [f"u/quiet-{i:02}" for i in range(14)] + ["u/zebra", "u/zebra"]
    events = [
        ActivityEvent.model_validate(
            {"type": "PushEvent", "repo": {"name": n}, "created_at": "2026-08-01T00:00:00Z"}
        )
        for n in names
    ]
    out = prompts.render_activity(events)
    assert "repositories touched: u/zebra, " in out
    assert out.endswith("and 3 more")


def test_pull_requests_say_where_they_went_and_how_they_ended():
    def pull(title, state, merged):
        return PullRequestSummary(
            title=title, repo="pallets/flask", state=state, merged=merged,
            created_at="2026-01-02T00:00:00Z", html_url="https://x",
        )

    out = prompts.render_pull_requests([
        pull("Fix retries", "closed", True),
        pull("Try a thing", "closed", False),
        pull("z" * 200, "open", False),
    ])
    assert "pallets/flask | merged | 2026-01-02 | Fix retries" in out
    assert "pallets/flask | closed | 2026-01-02 | Try a thing" in out
    assert "| open |" in out
    assert "z" * 101 not in out  # one long title must not crowd out the rest


def test_no_pull_requests_is_said_rather_than_left_blank():
    assert prompts.render_pull_requests([]) == "(no public pull requests found)"


def test_languages_rank_by_total_bytes_across_repos():
    out = prompts.render_languages({
        "u/a": {"Python": 90_000, "HTML": 1_000},
        "u/b": {"Python": 50_000, "Rust": 60_000},
    })
    assert out.startswith("overall by bytes: Python 140k, Rust 60k")


def test_dependencies_state_absence_explicitly():
    out = prompts.render_dependencies({"u/a": {"go.mod": "module x"}, "u/b": {}})
    assert "--- u/a/go.mod\nmodule x" in out
    assert "--- u/b: no dependency files found" in out


def test_readmes_state_absence_explicitly():
    out = prompts.render_readmes({"u/a": "# hello", "u/b": None})
    assert "--- u/a/README\n# hello" in out
    assert "--- u/b: no README" in out


def test_selection_prompt_carries_the_limit():
    assert "Choose at most 4." in prompts.SELECT_SYSTEM % {"limit": 4}


def test_synthesis_prompt_states_the_three_hard_requirements():
    assert "Never state a level bare" in prompts.SYNTHESIS_SYSTEM
    assert "spelled exactly that way" in prompts.SYNTHESIS_SYSTEM
    assert "private and employer repositories are invisible" in prompts.SYNTHESIS_SYSTEM
    # trajectory went missing on four runs while it read "if it has"
    assert "A statement about trajectory" in prompts.SYNTHESIS_SYSTEM
    assert "a steady focus is a finding" in prompts.SYNTHESIS_SYSTEM


def test_synthesis_prompt_includes_every_section():
    body = prompts.synthesis_user_prompt(
        PROFILE, [REPO], [], [], {"u/a": {"Python": 1}}, {"u/a": {}}, {"u/a": None},
        repo_limit=10,
    )
    for heading in ("## Profile", "## Repositories", "## Pinned", "## Recent activity",
                    "## Languages", "## Dependency files", "## READMEs"):
        assert heading in body


def test_selection_prompt_omits_the_expensive_sections():
    # selection decides what to fetch, so it must not already contain it
    body = prompts.selection_user_prompt(PROFILE, [REPO], [], [], repo_limit=10)
    assert "## Dependency files" not in body
    assert "## READMEs" not in body


def test_pinned_renders_null_language():
    pinned = PinnedRepo(name="awesome", url="https://x", stargazer_count=5, language=None)
    assert "awesome | -" in prompts.render_pinned([pinned])


def test_pinned_shows_the_owner():
    # you can pin anyone's repo. rendering the bare name credited
    # smol-ai/developer to swyxio, and the eval called it a hallucination.
    theirs = PinnedRepo(name="ai-notes", url="https://github.com/swyxio/ai-notes")
    someone_elses = PinnedRepo(name="developer", url="https://github.com/smol-ai/developer")
    body = prompts.render_pinned([theirs, someone_elses])
    assert "swyxio/ai-notes" in body
    assert "smol-ai/developer" in body
