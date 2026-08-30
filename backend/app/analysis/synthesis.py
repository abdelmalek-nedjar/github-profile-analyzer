# the final "write the analysis" call
#
# isolated because both the pipeline and the agent end here, and because
# swapping the model for this one call is a settings change rather than surgery.

from __future__ import annotations

from collections.abc import AsyncIterator

from app.analysis.llm import Completion, StreamEvent, complete, stream_complete
from app.analysis.prompts import SYNTHESIS_SYSTEM
from app.config import get_settings


def _messages(username: str, evidence: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYNTHESIS_SYSTEM},
        {
            "role": "user",
            "content": f"Analyse the GitHub user `{username}`.\n\n{evidence}",
        },
    ]


async def write_analysis(username: str, evidence: str) -> Completion:
    settings = get_settings()
    return await complete(
        _messages(username, evidence),
        model=settings.synthesis_model,
        max_tokens=settings.synthesis_max_tokens,
    )


# both modes converge here, so making this streamable gives both of them
# text-delta without either knowing how the evidence was gathered
async def stream_analysis(username: str, evidence: str) -> AsyncIterator[StreamEvent]:
    settings = get_settings()
    async for event in stream_complete(
        _messages(username, evidence),
        model=settings.synthesis_model,
        max_tokens=settings.synthesis_max_tokens,
    ):
        yield event
