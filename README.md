# RepoLens

Enter a GitHub username, get a reasoned read of the developer — role, skills,
level *with its reasoning*, notable projects and trajectory — streamed as it is
written, every repository cited, and honest about what it cannot see.

**[repolens-rosy.vercel.app](https://repolens-rosy.vercel.app)**

![RepoLens reading a profile](docs/screenshot.png)

The model does not get a repository list and a prompt. It gets a gathering step
that chooses what to fetch, then writes a judgement it has to justify: a level
with its reasoning attached, three or four named projects that must actually
exist, a statement about trajectory, and a closing note saying how much of the
person's work was invisible.

## What is unusual here

- **It is evaluated, not eyeballed.** Ten golden profiles, scored on a contract:
  every named repository must exist, the level must arrive with its reasoning,
  trajectory must be stated even when nothing changed. Both analysis paths score
  20/20 with zero fabricated repository names.
- **The eval fixtures are the production cache pointed somewhere else.** There is
  no fixture machinery. `CACHE_DIR=evals/fixtures` with a long TTL *is* the
  fixture store, so the suite is offline, deterministic and free — 2,383 frozen
  payloads, most of them cached 404s.
- **Two paths were built and measured against each other.** A fixed pipeline and
  a tool-calling agent, sharing one synthesis step so the comparison isolates a
  single variable. The agent costs **~55% more for no measurable gain** — kept
  because it produces tool events worth streaming, not because it reads better.
- **Nine of twelve defects the evals chased were in the checks, not the model.**
  A failing check tells you something is wrong, not *who* is wrong.
- **The wire protocol was verified against the SDK's own schema**, not its docs —
  a captured stream fed to `uiMessageChunkSchema`. The client validates with
  `z.strictObject`, so one extra key silently drops a part behind an HTTP 200 and
  a blank page.

## Known limitations

Stated because the app states its own:

- **A stream cannot change models once it has started.** The provider chain
  falls back freely up to the first token; after that the text is already on
  screen, and a second model would restart the sentence rather than continue it.
- **Groq is not in the fallback chain.** Its free tier allows 8,000 tokens a
  minute counting `max_tokens` as reserved, and synthesis sends ~9,500 prompt
  tokens, so it would be refused before any ceiling applied. The machinery
  supports it; using it needs smaller evidence.
- **Public evidence only.** Private and employer work is invisible, so every read
  understates experience. The UI says so permanently rather than in a dismissible
  notice.
- **Nothing detects a pinned organisation repository being called "theirs"**
  rather than one they founded or contributed to. The prompt asks for the
  distinction; no check enforces it.

## How it works

```
browser → Next.js route (server-side) → FastAPI → GitHub + Gemini
```

The browser never talks to the backend directly. That is what keeps the GitHub
token and the backend address server-side, and why there is no CORS anywhere.
The backend emits the Vercel AI SDK's own stream parts, so the route forwards
bytes rather than translating them.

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
  Dockerfile        the deployed image
frontend/src/app/
  page.tsx          the evidence plate and the reading column
  api/analyze/route.ts   proxies the browser to the backend
```

## Setup

```bash
cp .env.example .env                  # GitHub token and a provider key
cp frontend/.env.example frontend/.env.local
cd backend && uv sync
cd ../frontend && npm install
```

A GitHub personal access token with **no scopes** is enough — it lifts you from
60 requests an hour to 5,000, and the pinned-repository query needs a token at
all. Next reads env files from `frontend/`, not the repo root.

## Run

```bash
cd backend && uv run uvicorn app.main:app --reload    # :8000/health
cd frontend && npm run dev                            # :3000
uv run python scripts/probe.py <username>             # dump github data
uv run python scripts/compare.py                      # pipeline vs agent
```

Run `probe.py` twice on the same username — the second run is near-instant,
served from `.cache/`.

## Evals

```bash
cd backend
CACHE_DIR=evals/fixtures CACHE_TTL_SECONDS=99999999 uv run python -m evals.run \
    --both --runs 2 --save judge
```

Always more than one run. A single run is noise: the same profile scored 0
citations and then 4 on identical code.

## Deploy

Two deployments, one image: the frontend on Vercel, the backend as a container
on Render's free instance.

| Render setting | Value |
|---|---|
| Language | Docker |
| Root Directory | `backend` |
| Dockerfile Path | `./Dockerfile` |
| Health Check Path | `/health` |

Backend environment: `GITHUB_TOKEN`, `GEMINI_API_KEY`, `INTERNAL_API_KEY`, and
optionally `GROQ_API_KEY` as the fallback provider. Frontend: `BACKEND_URL` and
the same `INTERNAL_API_KEY`, neither of them `NEXT_PUBLIC_`.

Do **not** set `CACHE_DIR` — the image points it at a writable path, and an empty
value brings back a `PermissionError` on the first GitHub call. Do **not** set
`PORT` — the platform assigns it and `python -m app` reads it.

A free instance sleeps after 15 minutes idle. A `/health` request every 10
minutes from an external scheduler avoids that, and 750 free instance hours a
month covers a calendar month's 730 — so one always-on service fits and a second
one does not.

```bash
cd backend
docker build -t repolens:local .
docker run --rm -p 8001:8000 --env-file ../.env repolens:local
```

The dependency layer takes about ten minutes the first time, then caches. Two
Windows traps: `-e CACHE_DIR=/tmp/cache` from Git Bash is silently rewritten
into a Windows path, and `curl --retry-connrefused` will not wait for the
container — Docker's port proxy accepts the connection before uvicorn is
listening, so use `--retry-all-errors`.

## Checks

```bash
cd backend && uv run ruff check . && uv run pytest    # 250 tests
cd frontend && npx tsc --noEmit && npm run lint
```

## License

MIT — see [LICENSE](LICENSE).
