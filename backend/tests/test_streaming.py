# the tool-call delta accumulator and the sse framing, off fixed chunk sequences

import json
from types import SimpleNamespace

import pytest

from app import sse
from app.analysis import llm


def delta(content=None, tool_calls=None):
    return SimpleNamespace(content=content, tool_calls=tool_calls)


def call(index, id=None, name=None, arguments=None):
    return SimpleNamespace(
        index=index, id=id, function=SimpleNamespace(name=name, arguments=arguments)
    )


# --- the accumulator ------------------------------------------------------


def merge(*deltas):
    parts: dict[int, dict[str, str]] = {}
    for d in deltas:
        llm._merge_tool_call_delta(parts, d)
    return parts


def test_a_whole_tool_call_in_one_chunk():
    # what gemini and groq actually send today
    parts = merge(delta(tool_calls=[
        call(0, id="c1", name="list_repos", arguments='{"username": "octocat"}')
    ]))
    assert parts == {0: {"id": "c1", "name": "list_repos",
                         "arguments": '{"username": "octocat"}'}}


def test_arguments_split_across_five_chunks():
    # the openai contract allows this even though neither provider does it
    parts = merge(
        delta(tool_calls=[call(0, id="c1", name="get_user_profile", arguments="")]),
        delta(tool_calls=[call(0, arguments='{"user')]),
        delta(tool_calls=[call(0, arguments='name": ')]),
        delta(tool_calls=[call(0, arguments='"octo')]),
        delta(tool_calls=[call(0, arguments='cat"}')]),
    )
    assert parts[0]["arguments"] == '{"username": "octocat"}'
    assert json.loads(parts[0]["arguments"]) == {"username": "octocat"}


def test_two_calls_are_kept_apart_by_index():
    parts = merge(
        delta(tool_calls=[call(0, id="a", name="get_user_profile", arguments='{"u')]),
        delta(tool_calls=[call(1, id="b", name="list_repos", arguments='{"v')]),
        delta(tool_calls=[call(0, arguments='":1}')]),
        delta(tool_calls=[call(1, arguments='":2}')]),
    )
    assert parts[0]["name"] == "get_user_profile"
    assert parts[0]["arguments"] == '{"u":1}'
    assert parts[1]["name"] == "list_repos"
    assert parts[1]["arguments"] == '{"v":2}'


def test_id_and_name_are_not_overwritten_by_later_empty_fragments():
    parts = merge(
        delta(tool_calls=[call(0, id="c1", name="list_repos", arguments="{")]),
        delta(tool_calls=[call(0, id=None, name=None, arguments="}")]),
    )
    assert parts[0]["id"] == "c1"
    assert parts[0]["name"] == "list_repos"


def test_a_missing_index_is_treated_as_zero():
    d = SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id="c1", function=SimpleNamespace(name="x", arguments="{}"))
    ])
    assert merge(d)[0]["name"] == "x"


def test_a_delta_with_no_function_is_skipped():
    d = delta(tool_calls=[SimpleNamespace(index=0, id="c1", function=None)])
    assert merge(d) == {0: {"id": "c1", "name": "", "arguments": ""}}


def test_no_tool_calls_leaves_the_accumulator_empty():
    assert merge(delta(content="hello")) == {}


# --- sse framing ----------------------------------------------------------


def parse(frame):
    assert frame.startswith("data: ")
    assert frame.endswith("\n\n")
    return json.loads(frame[len("data: "):])


FRAMES = [
    sse.start("octocat", "agent"),
    sse.text_start(),
    sse.text_delta("hi"),
    sse.text_end(),
    sse.tool_call("c1", "list_repos", "{}"),
    sse.tool_result("c1", "[]"),
    sse.tool_error("c1", "GitHubError: 502"),
    sse.finish(prompt_tokens=1, cost_usd=0.001, tools_called=["list_repos"]),
    sse.error("boom"),
]


def test_every_frame_is_one_json_object_terminated_by_a_blank_line():
    for frame in FRAMES:
        assert frame.count("\n\n") == 1
        parse(frame)


def test_part_types():
    assert parse(sse.start("u", "agent"))["type"] == "start"
    assert parse(sse.text_start())["type"] == "text-start"
    assert parse(sse.text_delta("x"))["type"] == "text-delta"
    assert parse(sse.text_end())["type"] == "text-end"
    assert parse(sse.tool_call("c", "n", "{}"))["type"] == "tool-input-available"
    assert parse(sse.tool_result("c", "r"))["type"] == "tool-output-available"
    assert parse(sse.tool_error("c", "r"))["type"] == "tool-output-error"
    assert parse(sse.finish())["type"] == "finish"
    assert parse(sse.error("x"))["type"] == "error"


# every key ai@7.0.31 allows on the parts we send, read off the UIMessageChunk
# union. it validates with z.strictObject, so an extra key is not ignored --
# the part is dropped and the page renders nothing behind a 200.
ALLOWED = {
    "start": {"type", "messageId", "messageMetadata"},
    "text-start": {"type", "id", "providerMetadata"},
    "text-delta": {"type", "id", "delta", "providerMetadata"},
    "text-end": {"type", "id", "providerMetadata"},
    "tool-input-available": {"type", "toolCallId", "toolName", "input", "title",
                             "providerExecuted", "providerMetadata",
                             "toolMetadata", "dynamic"},
    "tool-output-available": {"type", "toolCallId", "output", "preliminary",
                              "providerExecuted", "providerMetadata",
                              "toolMetadata", "dynamic"},
    "tool-output-error": {"type", "toolCallId", "errorText",
                          "providerExecuted", "providerMetadata",
                          "toolMetadata", "dynamic"},
    "finish": {"type", "finishReason", "messageMetadata"},
    "error": {"type", "errorText"},
}


@pytest.mark.parametrize("frame", FRAMES)
def test_no_part_carries_a_key_the_sdk_would_reject(frame):
    part = parse(frame)
    assert set(part) <= ALLOWED[part["type"]]


def test_start_keeps_username_and_mode_out_of_the_top_level():
    part = parse(sse.start("octocat", "agent"))
    assert part["messageMetadata"] == {"username": "octocat", "mode": "agent"}


def test_tool_call_decodes_its_arguments():
    # the model sends a json string; the sdk wants the decoded value
    part = parse(sse.tool_call("call_1", "get_readme", '{"full_name": "u/a"}'))
    assert part["toolCallId"] == "call_1"
    assert part["toolName"] == "get_readme"
    assert part["input"] == {"full_name": "u/a"}


def test_malformed_arguments_still_reach_the_client():
    assert parse(sse.tool_call("c", "n", "{not json"))["input"] == "{not json"


def test_result_pairs_with_its_call_by_id():
    assert parse(sse.tool_result("call_1", "[]"))["toolCallId"] == "call_1"


def test_the_text_parts_share_one_id_so_the_client_can_bracket_them():
    assert parse(sse.text_start())["id"] == parse(sse.text_delta("x"))["id"]
    assert parse(sse.text_end())["id"] == parse(sse.text_delta("x"))["id"]


def test_the_terminator_and_header_the_sdk_looks_for():
    assert sse.DONE == "data: [DONE]\n\n"
    assert sse.HEADERS["x-vercel-ai-ui-message-stream"] == "v1"


@pytest.mark.parametrize("text", [
    "line one\nline two",          # a raw newline would end the frame early
    "trailing\n\n",
    "emoji 👨‍💻 and accents éàî",
    'quotes " and backslash \\',
    "",
])
def test_awkward_text_survives_the_framing(text):
    frame = sse.text_delta(text)
    assert frame.count("\n\n") == 1
    assert parse(frame)["delta"] == text


def test_finish_passes_totals_through_message_metadata():
    # they used to sit at the top level, where strictObject drops the whole part
    part = parse(sse.finish(prompt_tokens=100, completion_tokens=20, cost_usd=0.001))
    assert part["messageMetadata"]["prompt_tokens"] == 100
    assert part["messageMetadata"]["cost_usd"] == 0.001
