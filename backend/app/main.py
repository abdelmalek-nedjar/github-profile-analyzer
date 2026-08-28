"""FastAPI application.

Phase 1 exposes only `/health`. Analysis endpoints arrive in Phase 2, and CORS
for the Next.js dev server in Phase 7.
"""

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
