# GitHub Profile Analyzer

Enter a GitHub username, get a streamed AI analysis of the person behind the
account -- role, skills, level (with its reasoning), notable projects and
trajectory -- rather than a list of repositories.

Build plan and architecture: **[PLAN.md](PLAN.md)**.

## Status

Phase 1 -- GitHub client. `analysis/` is intentionally empty until the LLM
client framework is chosen.

## Layout

```
backend/
  app/
    config.py       settings, loaded and validated at startup
    main.py         FastAPI app
    github/         REST + GraphQL client, models, disk cache
    analysis/       LLM pipeline and tool loop  (Phase 2+)
  evals/            golden set and scoring      (Phase 5)
  scripts/probe.py  dump everything for a username
frontend/           Next.js                     (Phase 7)
```

## Setup

```bash
cp .env.example .env        # then add your GitHub token
cd backend
uv sync
```

## Run

```bash
cd backend
uv run uvicorn app.main:app --reload     # http://127.0.0.1:8000/health
uv run python scripts/probe.py <username>
```

Run `probe.py` twice on the same username -- the second run should be
near-instant, served from `.cache/`.

## Checks

```bash
cd backend
uv run ruff check .
uv run pytest
```
