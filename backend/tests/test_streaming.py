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


def test_every_frame_is_one_json_object_terminated_by_a_blank_line():
    for frame in (
        sse.start("octocat", "agent"),
        sse.tool_call("c1", "list_repos", "{}"),
        sse.tool_result("c1", "list_repos", "[]"),
        sse.text_delta("hi"),
        sse.finish(cost_usd=0.001),
        sse.error("boom"),
    ):
        assert frame.count("\n\n") == 1
        parse(frame)


def test_part_types():
    assert parse(sse.start("u", "agent"))["type"] == "start"
    assert parse(sse.tool_call("c", "n", "{}"))["type"] == "tool-call"
    assert parse(sse.tool_result("c", "n", "r"))["type"] == "tool-result"
    assert parse(sse.text_delta("x"))["type"] == "text-delta"
    assert parse(sse.finish())["type"] == "finish"
    assert parse(sse.error("x"))["type"] == "error"


def test_tool_call_carries_the_ids_a_client_needs_to_pair_them():
    part = parse(sse.tool_call("call_1", "get_readme", '{"full_name": "u/a"}'))
    assert part["toolCallId"] == "call_1"
    assert part["toolName"] == "get_readme"
    assert part["args"] == '{"full_name": "u/a"}'


def test_result_pairs_with_its_call_by_id():
    assert parse(sse.tool_result("call_1", "n", "[]"))["toolCallId"] == "call_1"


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


def test_finish_passes_totals_through():
    part = parse(sse.finish(prompt_tokens=100, completion_tokens=20, cost_usd=0.001))
    assert part["prompt_tokens"] == 100
    assert part["cost_usd"] == 0.001
