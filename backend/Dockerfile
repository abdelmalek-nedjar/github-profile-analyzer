# the backend image
#
# build context is backend/, so every path below is relative to it. only app/
# and the lockfile go in -- tests, scripts and the eval fixtures are excluded by
# .dockerignore and have no job in production.

FROM python:3.12-slim-bookworm AS builder

# the same uv that resolved uv.lock. both stages start from the same python
# image on purpose: a virtualenv records the interpreter that built it, so
# assembling one against a different python leaves a venv that cannot start.
COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

WORKDIR /app

# dependencies before source, as a layer of their own. litellm and its tree are
# the slow part of this build and only need redoing when uv.lock changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY app ./app
RUN uv sync --frozen --no-dev


FROM python:3.12-slim-bookworm

# uid 1000 because that is what hugging face spaces runs containers as, and
# because a process that never writes outside /tmp has no use for root
RUN useradd --create-home --uid 1000 analyzer

WORKDIR /app
COPY --from=builder --chown=analyzer:analyzer /app /app

ENV PATH="/app/.venv/bin:$PATH"
# so log lines appear as they happen rather than when a buffer fills
ENV PYTHONUNBUFFERED=1
# the default resolves to / in here, which uid 1000 cannot write to. ephemeral
# either way: the filesystem does not survive a restart, so this caches within
# a run and buys nothing across one.
ENV CACHE_DIR=/tmp/cache

USER analyzer
EXPOSE 8000

# startup is about six seconds, five of which are importing litellm. the
# generous start-period is headroom for slower free-tier hardware, not for this
# machine -- a probe that fires while the process is still booting gets the
# container killed for being merely slow.
HEALTHCHECK --interval=30s --timeout=3s --start-period=60s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health')"

# exec form and python -m app rather than a uvicorn command line: $PORT is read
# in python, and uvicorn receives SIGTERM itself instead of a shell swallowing
# it and the runtime killing us mid-stream.
CMD ["python", "-m", "app"]
