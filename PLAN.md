# GitHub Profile Analyzer — Build Plan

## Product

A web app where a user enters a GitHub username and receives a streamed,
chat-style AI analysis **of the person**, not just a repo list. Output reads
like a Claude/ChatGPT response — free-form markdown, not a rigid card UI.

### Output contract

Written *before* the prompt, because it determines what the tools must return.

| # | Section | Must contain | Fed by |
|---|---|---|---|
| 1 | Role title | One line, e.g. "Backend Engineer" | repos, languages, deps |
| 2 | Primary domain | web / ML / DevOps / mobile / data | topics, deps, READMEs |
| 3 | Languages | Weighted by recency, not raw bytes | `get_repo_languages` + `pushed_at` |
| 4 | Skills | Frameworks & tools, distinct from languages | `get_dependency_files`, topics, READMEs |
| 5 | Level | Label **+ rationale**, never bare | everything, explicitly hedged |
| 6 | Notable projects | 2–3 repos, each with a one-line "why" | pinned, stars, recency |
| 7 | Activity pattern | active / sporadic / dormant | `pushed_at` spread, events |
| 8 | Collaboration | Solo vs. contributions elsewhere | PR search |
| 9 | Trajectory | "shifted from X to Y" | repos ordered by `created_at` |
| 10 | Confidence note | Repo count + date range of evidence | computed server-side |

**Tension to resolve at Phase 2:** a fixed ten-section order makes the output
checkable by the Phase 5 evals, but pulls against the "free-form, not a rigid
card UI" goal — ten mandatory headings can come out feeling like a filled-in
form. Read the first real outputs before deciding. The likely compromise:
sections 5 (level + rationale) and 10 (confidence) stay mandatory because
trust depends on them; the rest become *coverage* the model weaves into prose
in whatever order fits the person.

**Citation rule:** every claim that names a project must use the exact repo
name. This is both the trust mechanism and the hallucination detector — see
Phase 5.

**Caveat chrome:** "based on N public repos; private and work repos are not
visible" is rendered as fixed UI text, *not* left to the model. Free-form
markdown means no schema enforcement, so anything load-bearing for trust must
be structural.

## Architecture

```
Next.js frontend                          [Phase 7 — built last]
  └── useChat() (Vercel AI SDK — UI hooks ONLY, not streamText)
        - renders streamed markdown (typing effect)
        - renders tool-call status ("Fetching repos...")
        - fixed caveat chrome, not model-generated
        - talks to FastAPI over SSE

FastAPI backend                           [Phases 1-6 — built and proven first]
  ├── GitHub client (REST + one GraphQL call for pinned repos)
  │     └── disk cache, keyed by (function, args), TTL 1h
  ├── Two analysis paths behind one interface:
  │     ├── pipeline  — fixed fetch + 2-call chain   (W1-D5 pattern)
  │     └── agent     — hand-rolled tool-calling loop (W2-D4 pattern)
  ├── Shared final synthesis call (swappable model)
  ├── Emits AI-SDK-compatible SSE parts
  └── Eval harness against a golden set of usernames
```

### Decisions (locked)

1. **Tool-calling loop is the target architecture** — mirrors the agentic
   pattern used later in the capstone.
2. **A simpler pipeline is built first anyway**, and kept. It proves the
   prompts, the data shape and the streaming plumbing before any
   non-determinism is introduced, and gives a cost/latency baseline the loop
   can be measured against. Same idea as W8-D4 shipping both planners.
3. **FastAPI backend**, not Next.js-only — keeps the stack Python-consistent
   and the GitHub client + tool loop reusable in the capstone.
4. **Backend is proven standalone** via `curl` and scripts before any
   frontend exists. The AI-SDK wire protocol is then the *only* unknown in
   Phase 7, not one of several.
5. **Vercel AI SDK for UI only** — `useChat` on the frontend; FastAPI
   hand-formats SSE to match the message-parts protocol.
6. **Free-form streamed markdown**, not strict JSON — structure via prompt
   template, with the citation rule verified in code afterwards.
7. **GitHub token stays server-side.** Never reaches the client.
8. **Caching is infrastructure, not polish** — it lands in Phase 1.

### Models

**`gemini-3.1-flash-lite` everywhere**, via the OpenAI-compatible endpoint,
with Groq as fallback. Free-tier friendly, already familiar, and sufficient
for both the orchestration turns and the synthesis.

One design constraint: the **final "write the analysis" call is its own
function**, not buried inside the tool loop. Both paths converge on it. If
Phase 5's scores show the synthesis needs a stronger model, that becomes a
one-line config change rather than surgery — and because it's a plain
single-shot call with no tools, swapping in a different provider's SDK is
trivial.

Rough economics at ~60K accumulated input + ~1.5K output per analysis:
flash-lite is well under a cent; a mid-tier frontier model on the synthesis
call alone would be ~5¢. Revisit with data at Phase 5, not before.

**Caching note:** prompt caching won't help during Phase 6. Caching is
prefix-match, and prompt tuning edits the prefix. The Phase 1 GitHub cache is
what makes iteration cheap; LLM calls are paid in full every time.

## Repository layout

```
github-profile-analyzer/
├── PLAN.md
├── README.md
├── CLAUDE.md                 # agent context — .git/info/exclude, local only
├── .gitignore
├── .env.example              # committed
├── .env                      # gitignored
├── .cache/                   # gitignored
│
├── backend/
│   ├── pyproject.toml
│   ├── uv.lock               # committed — this is an app, not a library
│   ├── app/
│   │   ├── config.py         # Settings, validated at startup
│   │   ├── main.py           # FastAPI app + routes
│   │   ├── sse.py            # AI-SDK part formatting          (Phase 4)
│   │   ├── github/           # ← Act 1, self-contained
│   │   │   ├── client.py     # the 8 fetch functions + domain errors
│   │   │   ├── models.py     # UserProfile, Repo, ...
│   │   │   └── cache.py      # disk cache decorator
│   │   └── analysis/         # ← Act 2, the LLM half
│   │       ├── tools.py      # schemas + dispatch table        (Phase 3)
│   │       ├── pipeline.py   # fixed-fetch two-call chain      (Phase 2)
│   │       ├── agent.py      # tool-calling loop               (Phase 3)
│   │       ├── synthesis.py  # shared final call, swappable model
│   │       └── prompts.py
│   ├── evals/                                                # (Phase 5)
│   │   ├── golden.jsonl      # usernames + expectations
│   │   ├── fixtures/         # frozen API responses — COMMITTED
│   │   ├── checks.py         # sections present, citations valid
│   │   └── run.py
│   ├── scripts/probe.py
│   └── tests/
│
└── frontend/                                                 # (Phase 7)
```

**Monorepo, not two repos.** Deployment independence isn't needed here, and one
`git log` telling the whole story is worth more.

**Three concepts inside `app/`.** `github/` is a directory rather than flat
modules specifically because decision 3 wants it liftable into the capstone —
being a folder you can copy is worth the small ceremony. `analysis/` is the LLM
half. Everything else is three files at the top level.

**`app` is an installed package** (hatchling + `uv sync`), so `from app.github
import client` resolves from anywhere — no `sys.path` juggling in scripts.

**`evals/fixtures/` is committed on purpose**, unlike `.cache/`. Freezing the
golden set's API responses makes Phase 5–6 runs deterministic, offline, and
free — and stops someone's real GitHub activity silently moving your scores
between runs.

## Dependencies

Lower bounds live in `pyproject.toml`; exact versions in `uv.lock`.

**Phase 1 (runtime):** `fastapi`, `uvicorn[standard]`, `httpx`, `pydantic`,
`pydantic-settings`

- **`httpx` over `requests`** — the languages and dependency-file tools fan out
  across ~30 repos, so `AsyncClient` + `asyncio.gather` is the right shape, and
  FastAPI is async anyway.
- **The cache is hand-rolled, not `diskcache`.** About twenty lines: hash the
  function name and args, write JSON, check mtime against the TTL. Owning it
  means the one piece of caching in the project holds no surprises.
- **`pydantic-settings`, not bare `os.getenv`.** One typed `Settings` class that
  fails loudly at startup on a missing key, rather than passing `None` into a
  client and getting a confusing 401 later — the exact bug the course notes
  catalogue three times in Week 1.

**Phase 2 (LLM client) — still open.** Two candidates:

| | For | Against |
|---|---|---|
| `openai` SDK at Gemini's `base_url` | Thinnest possible layer; nothing between you and the fragmented tool-call deltas, which is the riskiest unknown in Phase 4 | Compute cost yourself from `usage` (two lines of multiplication) |
| `litellm` | `response._hidden_params["response_cost"]` free, feeding Phase 3's comparison; what the course used from W5-D5 on | An extra abstraction sitting on top of the thing most likely to break |

**Dev:** `pytest`, `pytest-asyncio`, `ruff`. Tests earn their place in exactly
two spots — the GitHub client's response parsing, and the cache key logic.

## Environment & secrets

`.env.example` is committed with empty values and explanatory comments; `.env`
is gitignored and never leaves the machine.

```
GITHUB_TOKEN=          # classic PAT, NO scopes — enough for public data
GEMINI_API_KEY=
GEMINI_BASE_URL=
GROQ_API_KEY=
GROQ_BASE_URL=
```

`.gitignore` covers: `.venv/`, `__pycache__/`, `.env`, `.cache/`, `node_modules/`,
`.next/`, plus ruff and pytest caches.

`CLAUDE.md` is excluded via `.git/info/exclude`, not `.gitignore` — it is local
to this machine, and the committed ignore file should not advertise it.

**The token never reaches the client** (decision 7). Every GitHub call is
server-side; the frontend only ever talks to FastAPI.

## Code conventions

Discovered while scaffolding — recorded so they don't get re-litigated.

- **The httpx client is module-level, never a function argument.** If it were
  passed into a cached function, its `repr` — which contains a memory address —
  would land in the cache key and *every call would miss*, silently. The
  warning lives in `cache.cached`'s docstring; don't undo it.
- **Only decorate JSON-serializable-argument functions with `@cached`**, for
  the same reason.
- **Domain errors at the HTTP boundary.** `UserNotFound` and `RateLimited`
  translate GitHub's 404 and rate-limited-403 in `client.py`, so nothing
  upstream inspects status codes. Phase 8's error states just catch these.
- **Cache raw JSON, validate after.** `_get_json` is the cached layer; typed
  functions wrap it and call `model_validate`. Models can then change without
  invalidating the cache.
- **No `Settings` field may start with `model_`** — Pydantic reserves that
  namespace and warns. Use `llm_model` / `synthesis_model` in Phase 2.
- **Models carry a deliberate subset of each payload** — only fields the
  analysis actually uses, not whatever GitHub returns.

## GitHub tools

| Tool | Endpoint | Purpose | Cost |
|---|---|---|---|
| `get_user_profile` | `GET /users/{u}` | Bio, company, followers, account age | 1 |
| `list_repos` | `GET /users/{u}/repos?sort=pushed&per_page=100` | Name, description, language, stars, topics, dates, is_fork, archived | 1 |
| `get_repo_languages` | `GET /repos/{o}/{r}/languages` | Byte-weighted breakdown | 1/repo — **batch it** |
| `get_dependency_files` | `GET /repos/{o}/{r}/contents/{path}` | `package.json`, `requirements.txt`, `pyproject.toml`, `go.mod`, `Cargo.toml` — **where framework signal actually lives** | 1–5/repo |
| `get_readme` | `GET /repos/{o}/{r}/readme` | Purpose + documentation habits | 1/repo, base64, **truncate** |
| `get_pinned_repos` | GraphQL `pinnedItems` | What the person chose to showcase | 1, needs auth |
| `get_recent_activity` | `GET /users/{u}/events/public` | Recency signal | 1 |
| `search_user_pull_requests` | `GET /search/issues?q=author:{u}+is:pr` | Collaboration signal | 1, **30/min limit** |

Notes:
- `get_repo_languages` and `get_dependency_files` take a **list** of repos and
  fan out server-side. One model decision, N parallel fetches — otherwise the
  model has to sequence 30 round trips.
- READMEs are truncated server-side (~2,000 chars) before entering the
  messages list. Every tool result is resent on every subsequent turn.
- Events API covers only ~90 days / 300 events. **Trajectory must come from
  repo `created_at` / `pushed_at`, not from events.**
- `search_user_pull_requests` is the rate-limit bottleneck and the least
  reliable signal. Make it optional, call it last, and verify the endpoint
  still works as expected before building it.

**Excluded:** `stats/commit_activity` (async, returns 202 on first call),
code search (expensive, noisy).

## Branching & workflow

**One branch per phase**, not per act. The acts are strictly sequential, so
act-sized branches would have to be stacked — and Act 2 alone is five phases,
which is most of the project. A branch that long is a fork, and `main` would
sit at "no AI yet" for weeks.

```
main
 ├── phase-1-github-client
 ├── phase-2-pipeline
 ├── phase-3-tool-loop
 ├── phase-4-streaming
 ├── phase-5-evals
 ├── phase-6-prompt
 ├── phase-7-frontend
 └── phase-8-polish
```

Each phase's **"done when" is the merge gate** — already written below. `main`
therefore always holds the last thing that worked, and is demoable at any
point.

### The loop, per phase

```bash
git checkout main && git pull
git checkout -b phase-N-slug
# ... work, committing freely as you go ...
git push -u origin phase-N-slug
# open PR, paste the "done when" evidence, merge, delete branch
git checkout main && git pull
```

**Branch naming:** `phase-N-slug`, matching the phase list below exactly. The
number keeps them ordered in the branch list; the slug says what it is without
opening it.

**Commit freely on the branch, merge (don't squash) into `main`.** Small
commits are the record of how the thing was actually built, which is worth more
on a learning project than a tidy one-commit-per-feature history.

**The PR body carries the evidence, not a description.** Whatever the phase's
"done when" says — paste the actual `probe.py` output, the actual `curl -N`
transcript, the actual eval scores. This is the discipline the whole plan rests
on: a phase is done when you can *show* it's done, not when it feels done. It
also means Phase 3's cost/latency comparison ends up somewhere permanent
instead of scrolling out of a terminal.

**Open a PR even with no reviewer.** The diff view catches leftover debug
prints, commented-out experiments and half-finished ideas that are invisible in
an editor.

### Rules

- **No branch protection, no required checks, no `develop`.** Solo project, no
  CI — ceremony without benefit.
- **Never branch to preserve alternatives.** Phase 3 ends with two working
  approaches; both ship on `main` as two modes behind one interface. An
  alternative parked on a branch rots silently.
- **Never commit `.env`, `.cache/`, or `.venv/`.** All gitignored; check
  `git status` before the first commit on a new machine.
- **`CLAUDE.md` is excluded through `.git/info/exclude`**, which is local to
  this clone and never travels. On a fresh clone the file will not exist and
  nothing will exclude it — re-add the entry before creating it.
- **Do commit `uv.lock`.** This is an application, not a library — reproducible
  installs matter more than dependency flexibility.
- **Tag `main` at each act boundary** — `act-1-data`, `act-2-ai`, `act-3-ui`.

### Agent rule

**Claude does not run git operations unless explicitly asked.** No branching,
committing, pushing, tagging, or merging on its own initiative — not even when
this plan says a branch should exist at that point. The plan describes what
*you* do; it is not standing authorization. Also recorded in `CLAUDE.md`.

## Build phases

Three acts, eight phases. Each phase has a "done when" you can actually check.

> **The rule underneath all of it:** never debug two new things at once.
> Phase 3 adds tool calling to a prompt you already trust. Phase 4 adds
> streaming to a loop you already trust. Phase 7 adds a browser to an API you
> already trust. When something breaks, you always know which layer did it.

### Act 1 — Get the data

#### Phase 1 — GitHub client + cache
Project skeleton (`uv`, FastAPI, `.env`), the 8 client functions returning
Pydantic models, disk cache keyed by `(function, args)` with a 1h TTL, and a
`scripts/probe.py` that dumps everything for a username.

**Token setup, first thing:** a GitHub personal access token with **no scopes
selected** is enough for public data, and takes you from 60 requests/hour
(unauthenticated, per IP) to 5,000/hour. The GraphQL call for pinned repos
requires a token at all — it has no anonymous mode.

**Done when:** probe runs clean for a dense profile, a sparse one (2 repos, no
bio), and a nonexistent user; the second run of each is visibly cache-fast.

### Act 2 — Make the AI work

#### Phase 2 — Pipeline path, non-streaming
Fixed fetch (profile + repos + pinned + events), then the W1-D5 two-call
chain: call 1 picks which repos deserve a README/deps fetch, call 2 writes the
analysis.

**Done when:** `POST /analyze?mode=pipeline` returns full markdown for a
username. Log token counts and wall time.

#### Phase 3 — Agent path, non-streaming
Same tools as JSON schemas, `while finish_reason == "tool_calls"` loop.
Handles multiple tool calls per turn.

**Done when:** `mode=agent` returns comparable output. Record calls made,
tokens and latency **against Phase 2's numbers** — that comparison is a
deliverable, not a side effect.

#### Phase 4 — Streaming + SSE
Convert the loop to stream. Intermediate turns emit `tool-call` /
`tool-result` parts only; **only the final turn emits `text-delta`.**

**Done when:** `curl -N` shows tool events, then incremental text.

#### Phase 5 — Output contract + eval harness
Enforce the contract in the prompt. Extract repo names from the output and
check membership against the real repo list — a hallucinated repo is a hard
fail. Golden set of 8–10 usernames you can personally judge (pick these around
Phase 2, not here): someone you know well, a sparse account, a prolific one,
and ideally someone whose focus visibly shifted so the trajectory claim gets
tested.

**Done when:** the harness runs the set and reports, per profile: sections
present, citations valid, level rationale present.

#### Phase 6 — Prompt iteration
Tune against Phase 5's numbers rather than by eye. Cheap, because Phase 1's
cache means no GitHub calls.

**Done when:** all golden profiles pass the structural checks, and the role /
domain calls look right to you.

### Act 3 — Put a face on it

#### Phase 7 — Next.js frontend
`useChat` wired to the FastAPI SSE endpoint. Tool-status rendering, streamed
markdown, fixed caveat chrome.

**Done when:** typing a username in the browser produces the same output
`curl` already produced.

#### Phase 8 — Polish
Rate limiting on your own endpoint, error states (nonexistent user, GitHub
rate-limited, profile too sparse to analyze), loading and empty states.

## Open items

- [ ] **AI SDK wire protocol** — exact part-type format. It has changed across
      AI SDK major versions, so pin a version and read *that* version's docs
      rather than a blog post. Resolve before Phase 7, not during.
- [ ] **Tool-calling support on both providers** — verify Gemini *and* the
      Groq fallback handle tools before Phase 3. A fallback that can't call
      tools isn't a fallback.
- [ ] **Streaming tool-call deltas** — `delta.tool_calls` arrives fragmented
      and index-keyed; arguments must be accumulated across chunks before
      `json.loads`. Also `delta.content or ''`. Confirm the exact shape on
      Gemini's OpenAI-compatible endpoint in Phase 4.
- [ ] `/search/issues` current status — GitHub has been changing issue search;
      confirm before building that tool in Phase 1.
- [ ] Whether this replaces "Project 1" in the course roadmap or sits beside
      it.

## Known risks

| Risk | Mitigation | Phase |
|---|---|---|
| Context bloat from tool results | Truncate READMEs; batch language/dep calls | 1 |
| Hallucinated repo names | Citation rule + membership check | 5 |
| Confident wrong level judgment | Rationale required + caveat chrome + biased-sample note | 5, 7 |
| GitHub rate limits | Cache; PR search optional and last | 1 |
| AI SDK protocol mismatch | Backend proven by curl first; protocol is the only Phase 7 unknown | 7 |
| Small model fails at tool calling | Verify both providers before building the loop | 3 |

## A note on planning

The output contract is a hypothesis, not a spec. Phase 2 will teach you more
about this product in an hour than another planning pass would — expect the
contract to change once you see what the model actually produces from real
GitHub data.
