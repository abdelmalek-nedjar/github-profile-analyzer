# fastapi application
#
# phase 1 exposes only /health. analysis endpoints arrive in phase 2, and cors
# for the next.js dev server in phase 7.

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.github import client


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    get_settings()  # fail fast on missing configuration
    yield
    await client.aclose()


app = FastAPI(title="GitHub Profile Analyzer", version="0.1.0", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
