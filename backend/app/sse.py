# server-sent event framing for the analysis stream
#
# part names follow the vercel ai sdk's vocabulary so phase 7 can consume them.
# the exact wire encoding for a pinned sdk version is still an open item -- this
# is the only file that changes when it is settled.

from __future__ import annotations

import json
from typing import Any


def pack(part: dict[str, Any]) -> str:
    # one json object per event. json.dumps cannot emit a raw newline inside a
    # string, so a single data: line is always safe here.
    return f"data: {json.dumps(part, ensure_ascii=False)}\n\n"


def start(username: str, mode: str) -> str:
    return pack({"type": "start", "username": username, "mode": mode})


def tool_call(call_id: str, name: str, arguments: str) -> str:
    return pack({
        "type": "tool-call",
        "toolCallId": call_id,
        "toolName": name,
        "args": arguments,
    })


def tool_result(call_id: str, name: str, result: str) -> str:
    return pack({
        "type": "tool-result",
        "toolCallId": call_id,
        "toolName": name,
        "result": result,
    })


def text_delta(delta: str) -> str:
    return pack({"type": "text-delta", "delta": delta})


def finish(**totals: Any) -> str:
    return pack({"type": "finish", **totals})


def error(message: str) -> str:
    # the stream has already returned 200 by the time anything can fail, so a
    # failure has to travel as a part rather than a status code
    return pack({"type": "error", "message": message})
