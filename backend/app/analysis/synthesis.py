# the final "write the analysis" call
#
# isolated because both the pipeline and the phase 3 agent end here, and because
# swapping the model for this one call is a settings change rather than surgery.

from __future__ import annotations

from app.analysis.llm import Completion, complete
from app.analysis.prompts import SYNTHESIS_SYSTEM
from app.config import get_settings


async def write_analysis(username: str, evidence: str) -> Completion:
    messages = [
        {"role": "system", "content": SYNTHESIS_SYSTEM},
        {
            "role": "user",
            "content": f"Analyse the GitHub user `{username}`.\n\n{evidence}",
        },
    ]
    settings = get_settings()
    return await complete(
        messages,
        model=settings.synthesis_model,
        max_tokens=settings.synthesis_max_tokens,
    )
