# fastapi application
#
# phase 2 adds POST /analyze?mode=pipeline. the agent mode arrives in phase 3,
# streaming in phase 4, cors for the next.js dev server in phase 7.

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import sse
from app.analysis import agent, pipeline
from app.analysis.llm import LLMError, LLMRateLimited
from app.config import get_settings
from app.github import client
from app.github.client import GitHubError, RateLimited, UserNotFound

# uvicorn configures only its own loggers, so without this the token and cost
# lines from llm.py never reach the console
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s - %(message)s")

log = logging.getLogger(__name__)

# the username is interpolated into request paths, so a slash or a dot segment
# here would reach a different github endpoint entirely. pydantic v2 compiles
# patterns with rust's regex crate, which has no lookahead, so this permits the
# consecutive hyphens github itself rejects -- those just 404 later.
USERNAME = r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    get_settings()  # fail fast on missing configuration
    yield
    await client.aclose()


app = FastAPI(title="GitHub Profile Analyzer", version="0.3.0", lifespan=lifespan)

# modules rather than functions, so the lookup happens per request. both
# expose analyze() returning markdown plus the same token and cost totals;
# what differs is how the evidence was chosen.
MODES = {"pipeline": pipeline, "agent": agent}


class AnalyzeRequest(BaseModel):
    username: str = Field(pattern=USERNAME, examples=["octocat"])


class AnalyzeResponse(BaseModel):
    username: str
    mode: str
    markdown: str
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None
    elapsed_ms: float
    # pipeline only
    selected: list[str] = []
    selection_reason: str = ""
    repo_count: int | None = None
    # agent only
    turns: int | None = None
    tools_called: list[str] = []
    stopped_early: bool | None = None


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/analyze")
async def analyze(
    request: AnalyzeRequest,
    mode: Literal["pipeline", "agent"] = Query("pipeline"),
) -> AnalyzeResponse:
    try:
        result = await MODES[mode].analyze(request.username)
    except UserNotFound as error:
        raise HTTPException(404, str(error)) from error
    except (RateLimited, LLMRateLimited) as error:
        raise HTTPException(429, str(error)) from error
    except (GitHubError, LLMError) as error:
        log.exception("analysis failed for %s", request.username)
        raise HTTPException(502, str(error)) from error

    log.info(
        "analyzed %s via %s in %.0f ms: %d tokens in, %d out, %s",
        result.username,
        mode,
        result.elapsed_ms,
        result.prompt_tokens,
        result.completion_tokens,
        f"${result.cost_usd:.6f}" if result.cost_usd else "cost unknown",
    )

    return AnalyzeResponse(
        username=result.username,
        mode=mode,
        markdown=result.markdown,
        llm_calls=len(result.completions),
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
        elapsed_ms=result.elapsed_ms,
        selected=getattr(result, "selected", []),
        selection_reason=getattr(result, "selection_reason", ""),
        repo_count=getattr(result, "repo_count", None),
        turns=getattr(result, "turns", None),
        tools_called=getattr(result, "tools_called", []),
        stopped_early=getattr(result, "stopped_early", None),
    )


# a stream has already sent 200 and its headers by the time anything can fail,
# so a failure has to travel as a part rather than a status code
async def _guarded(source):
    try:
        async for frame in source:
            yield frame
    except (GitHubError, LLMError) as error:
        log.warning("stream failed: %s", error)
        yield sse.error(str(error))
    except Exception as error:
        log.exception("stream failed unexpectedly")
        yield sse.error(f"{type(error).__name__}: {error}")


@app.post("/analyze/stream")
async def analyze_stream(
    request: AnalyzeRequest,
    mode: Literal["pipeline", "agent"] = Query("agent"),
) -> StreamingResponse:
    return StreamingResponse(
        _guarded(MODES[mode].stream(request.username)),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # nginx and friends will happily buffer a whole stream otherwise
            "X-Accel-Buffering": "no",
        },
    )
