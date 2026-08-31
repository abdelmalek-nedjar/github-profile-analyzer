# the golden set, read from golden.jsonl

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

GOLDEN_PATH = Path(__file__).parent / "golden.jsonl"


def load(path: Path | None = None) -> list[dict[str, Any]]:
    text = (path or GOLDEN_PATH).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def usernames(path: Path | None = None) -> list[str]:
    return [entry["username"] for entry in load(path)]
