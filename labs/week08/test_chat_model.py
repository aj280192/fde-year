"""The Chat Completions adapter's translations, with no server."""

from __future__ import annotations

import json

from agent_loop import Item, ToolCall
from chat_model import to_chat_tools, to_messages, to_reply
from fakes import FakeModel, echo_tool, go, says
from tools import TOOLS


def test_tools_are_nested_under_function() -> None:
    (calc,) = to_chat_tools([TOOLS[0].schema()])
    assert calc["type"] == "function"
    assert calc["function"]["name"] == "calculator"
    assert calc["function"]["parameters"]["required"] == ["a", "b", "op"]
    assert calc["function"]["strict"] is True


def test_a_whole_conversation_becomes_chat_messages() -> None:
    items: list[Item] = [
        {"role": "developer", "content": "be careful"},
        {"role": "user", "content": "17 times 23?"},
        {"role": "assistant", "content": "Let me work it out."},
        {
            "type": "function_call",
            "call_id": "c1",
            "name": "calculator",
            "arguments": '{"a": 17}',
        },
        {
            "type": "function_call",
            "call_id": "c2",
            "name": "lookup",
            "arguments": '{"key": "k"}',
        },
        {"type": "function_call_output", "call_id": "c1", "output": "391"},
        {"type": "function_call_output", "call_id": "c2", "output": "Paris"},
        {"role": "assistant", "content": "391, and Paris."},
    ]
    m = to_messages(items)

    assert [x["role"] for x in m] == [
        "system",
        "user",
        "assistant",
        "tool",
        "tool",
        "assistant",
    ]
    assert (
        m[2]["content"] == "Let me work it out."
    )  # text and calls share one assistant message
    assert [c["id"] for c in m[2]["tool_calls"]] == ["c1", "c2"]
    assert m[2]["tool_calls"][0]["function"] == {
        "name": "calculator",
        "arguments": '{"a": 17}',
    }
    assert m[3] == {"role": "tool", "tool_call_id": "c1", "content": "391"}


def test_calls_without_text_get_their_own_assistant_message() -> None:
    items: list[Item] = [
        {"role": "user", "content": "q"},
        {"type": "function_call", "call_id": "c1", "name": "lookup", "arguments": "{}"},
    ]
    m = to_messages(items)
    assert m[1] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "lookup", "arguments": "{}"},
            }
        ],
    }


def test_a_reply_with_calls_parses_their_arguments() -> None:
    r = to_reply(
        None, [("c1", "calculator", '{"a": 17, "b": 23, "op": "multiply"}')], 50, 9
    )

    assert r.text is None
    assert r.tool_calls == [
        ToolCall("c1", "calculator", {"a": 17, "b": 23, "op": "multiply"})
    ]
    assert r.output_items == [
        {
            "type": "function_call",
            "call_id": "c1",
            "name": "calculator",
            "arguments": '{"a": 17, "b": 23, "op": "multiply"}',
        }
    ]
    assert (r.input_tokens, r.output_tokens) == (50, 9)


def test_broken_json_arguments_are_kept_for_the_tool_to_reject() -> None:
    r = to_reply(None, [("c1", "lookup", '{"key": "capital')], 0, 0)
    assert r.tool_calls[0].arguments == {"__invalid_json__": '{"key": "capital'}


def test_a_reply_with_only_text_is_the_answer() -> None:
    r = to_reply("391, and Paris.", [], 0, 0)
    assert r.text == "391, and Paris."
    assert r.output_items == [{"role": "assistant", "content": "391, and Paris."}]


def test_replies_from_to_reply_drive_the_loop() -> None:
    """The adapter's own output items go round the loop and come back as valid chat messages."""
    first = to_reply(None, [("c1", "echo", json.dumps({"value": "x"}))], 0, 0)
    model = FakeModel([first, says("done")])
    result = go("echo x", [echo_tool()], model)

    m = to_messages(model.seen[1])
    assert result.answer == "done"
    assert [x["role"] for x in m] == ["system", "user", "assistant", "tool"]
    assert m[3]["content"] == "echo:x"
