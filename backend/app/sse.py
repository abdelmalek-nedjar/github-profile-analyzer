# server-sent event framing for the analysis stream
#
# the vocabulary is the vercel ai sdk's UIMessageChunk union, read from
# ai@7.0.31. the client validates every part with z.strictObject, so one extra
# key kills the stream with a 200 and a blank page -- anything of ours travels
# inside messageMetadata, which is the slot the sdk reserves for it.

from __future__ import annotations

import json
from typing import Any

# one text block per analysis, so a constant is enough to bracket it
TEXT_ID = "analysis"

# without this the sdk will not parse the body at all
HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "x-vercel-ai-ui-message-stream": "v1",
    # nginx and friends will happily buffer a whole stream otherwise
    "X-Accel-Buffering": "no",
}

# the sdk's own writer ends every stream with this
DONE = "data: [DONE]\n\n"


def pack(part: dict[str, Any]) -> str:
    # one json object per event. json.dumps cannot emit a raw newline inside a
    # string, so a single data: line is always safe here.
    return f"data: {json.dumps(part, ensure_ascii=False)}\n\n"


def start(username: str, mode: str) -> str:
    return pack({"type": "start", "messageMetadata": {"username": username, "mode": mode}})


def text_start(text_id: str = TEXT_ID) -> str:
    # a text-delta whose id was never opened is discarded with a console error
    return pack({"type": "text-start", "id": text_id})


def text_delta(delta: str, text_id: str = TEXT_ID) -> str:
    return pack({"type": "text-delta", "id": text_id, "delta": delta})


def text_end(text_id: str = TEXT_ID) -> str:
    return pack({"type": "text-end", "id": text_id})


def tool_call(call_id: str, name: str, arguments: str) -> str:
    return pack({
        "type": "tool-input-available",
        "toolCallId": call_id,
        "toolName": name,
        "input": _decode(arguments),
    })


def tool_result(call_id: str, result: str) -> str:
    # no toolName here: the sdk pairs output to input by toolCallId
    return pack({
        "type": "tool-output-available",
        "toolCallId": call_id,
        "output": result,
    })


def tool_error(call_id: str, message: str) -> str:
    return pack({
        "type": "tool-output-error",
        "toolCallId": call_id,
        "errorText": message,
    })


def finish(**totals: Any) -> str:
    return pack({"type": "finish", "messageMetadata": totals})


def failure(kind: str, message: str) -> str:
    # a failure we recognise is data, not an exception. the stream still ends
    # cleanly, so the client keeps the evidence it already drew and can say
    # which of these happened rather than printing one string for all of them.
    # data-* is the sdk's own slot for app-specific parts and is not strict.
    return pack({"type": "data-failure", "data": {"kind": kind, "message": message}})


def error(message: str) -> str:
    # the stream has already returned 200 by the time anything can fail, so a
    # failure has to travel as a part rather than a status code. this one is for
    # what we did not anticipate -- anything classified goes through failure().
    return pack({"type": "error", "errorText": message})


def _decode(arguments: str) -> Any:
    # the model hands us arguments as a json string; the sdk wants the decoded
    # value. a malformed one still has to reach the client, so fall back to it.
    try:
        return json.loads(arguments)
    except (json.JSONDecodeError, TypeError):
        return arguments
