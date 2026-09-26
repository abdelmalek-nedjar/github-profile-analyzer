# GitHub Profile Analyzer

Enter a GitHub username, get a streamed AI analysis of the person behind the
account -- role, skills, level (with its reasoning), notable projects and
trajectory -- rather than a list of repositories.

Build plan and architecture: **[PLAN.md](PLAN.md)**.

## Status

Finished and deployed. Nine phases across four acts: the GitHub client and its
cache, two analysis paths (a fixed pipeline and a tool-calling agent), streaming,
an eval harness over ten golden profiles, prompt iteration, the frontend, polish,
and the deploy.

Both paths score 20/20 on the golden set with no fabricated repository names.
Every analysis names real repositories, gives its reasoning for the level it
assigns, states something about trajectory, and says how much it could not see.

## Layout

```
backend/
  app/
    config.py       settings, loaded and validated at startup
    main.py         FastAPI: /health, /analyze, /analyze/stream
    auth.py         the shared secret with the frontend
    ratelimit.py    per-caller cap on analyses
    sse.py          ai sdk UIMessageChunk framing
    __main__.py     container entry point -- python -m app
    github/         REST + GraphQL client, models, disk cache
    analysis/       llm, prompts, pipeline, tools, agent, synthesis
  evals/            golden set, fixtures, checks, harness
  scripts/          probe.py, compare.py
  Dockerfile        the deployed image
frontend/src/app/
  page.tsx          the evidence plate and the reading column
  globals.css       design tokens and the .reading scope
  api/analyze/route.ts   proxies the browser to the backend
```

## Setup

```bash
cp .env.example .env                  # GitHub token and a provider key
cp frontend/.env.example frontend/.env.local
cd backend && uv sync
cd ../frontend && npm install
```

Next reads env files from `frontend/`, not from the repo root. The backend's
keys stay in `../.env` and never come near the browser.

## Run

```bash
cd backend && uv run uvicorn app.main:app --reload    # :8000/health
cd frontend && npm run dev                            # :3000, needs the backend
uv run python scripts/probe.py <username>             # dump github data
uv run python scripts/compare.py                      # pipeline vs agent
```

Run `probe.py` twice on the same username -- the second run should be
near-instant, served from `.cache/`.

## Deploy

Two deployments, one image. The browser only ever talks to Next, which is what
keeps the GitHub token and the backend address server-side, and why there is no
CORS anywhere in this project.

**Backend -- Render, Docker, free instance:**

| Setting | Value |
|---|---|
| Language | Docker |
| Root Directory | `backend` |
| Dockerfile Path | `./Dockerfile` |
| Health Check Path | `/health` |

Environment: `GITHUB_TOKEN`, `GEMINI_API_KEY`, `INTERNAL_API_KEY`, and
optionally `GROQ_API_KEY` as the fallback provider.

Do **not** set `CACHE_DIR` -- the image points it at a writable path, and an
empty value brings back a `PermissionError` on the first GitHub call. Do **not**
set `PORT` -- the platform assigns it and `python -m app` reads it.

**Frontend -- Vercel**, root directory `frontend`, with `BACKEND_URL` and the
same `INTERNAL_API_KEY`. Neither may become `NEXT_PUBLIC_`: the secret is what
stops anyone bypassing the frontend and spending the provider budget.

**Keep it warm.** A free instance sleeps after 15 minutes idle and takes about a
minute to wake. A `/health` request every 10 minutes from any external scheduler
avoids that, and 750 free instance hours a month covers a calendar month's 730 --
so one always-on service fits and a second one does not.

Build the image locally the same way the platform does:

```bash
cd backend
docker build -t profile-analyzer:local .
docker run --rm -p 8001:8000 --env-file ../.env profile-analyzer:local
```

The dependency layer takes about ten minutes the first time and is cached after.
Two Windows traps: passing `-e CACHE_DIR=/tmp/cache` from Git Bash silently
rewrites it into a Windows path, and `curl --retry-connrefused` will not wait for
the container, because Docker's port proxy accepts the connection before uvicorn
is listening -- use `--retry-all-errors`.

## Checks

```bash
cd backend && uv run ruff check . && uv run pytest    # 237 tests
cd frontend && npx tsc --noEmit && npm run lint
```
