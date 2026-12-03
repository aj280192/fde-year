"""The agent loop, tested with scripted replies: no network, no key, no cost."""

import logging

from agent_loop import Tool, ToolCall
from fakes import FakeModel, asks, calls_sent_back, echo_tool, go, outputs, says

logging.basicConfig(level=logging.INFO)


def test_answers_on_step_2_after_one_tool_call() -> None:
    model = FakeModel(
        [
            asks(ToolCall("call_1", "echo", {"value": "hi"})),
            says("The echo said hi."),
        ]
    )
    result = go("say hi", [echo_tool()], model)

    assert result.stopped_reason == "answered"
    assert result.answer == "The echo said hi."
    assert result.steps == 2
    assert calls_sent_back(model.seen[1]) == ["call_1"]  # its own call went back first
    assert outputs(model.seen[1]) == {
        "call_1": "echo:hi"
    }  # then the result, by its call_id


def test_step_limit_stops_a_model_that_never_answers() -> None:
    # Different arguments each time, so the loop detector (Wed 2 Dec) doesn't stop it first.
    always_calls = [
        asks(ToolCall(f"c{i}", "echo", {"value": f"x{i}"})) for i in range(20)
    ]
    model = FakeModel(always_calls)
    result = go("loop forever", [echo_tool()], model, max_steps=3)

    assert result.stopped_reason == "step_limit"
    assert result.answer is None
    assert result.steps == 3
    assert len(model.seen) == 3  # never more model calls than max_steps


def test_two_tool_calls_in_one_reply_both_answered_by_id() -> None:
    model = FakeModel(
        [
            asks(
                ToolCall("a", "left", {"value": "1"}),
                ToolCall("b", "right", {"value": "2"}),
            ),
            says("done"),
        ]
    )
    result = go("both", [echo_tool("left"), echo_tool("right")], model)

    assert result.answer == "done"
    assert outputs(model.seen[1]) == {"a": "left:1", "b": "right:2"}


def broken_tool() -> Tool:
    def fail(value: str) -> str:
        raise TimeoutError("upstream timed out")

    return Tool("broken", "Always fails.", {"type": "object", "properties": {}}, fail)


def test_a_failing_tool_is_reported_to_the_model_not_raised() -> None:
    model = FakeModel(
        [
            asks(ToolCall("x", "broken", {"value": "v"})),
            says("The tool failed, so I can't answer."),
        ]
    )
    result = go("try it", [broken_tool()], model)

    assert result.stopped_reason == "answered"
    assert outputs(model.seen[1])["x"].startswith("error: TimeoutError")


def test_an_unknown_tool_name_is_reported_to_the_model() -> None:
    model = FakeModel([asks(ToolCall("u", "no_such_tool", {})), says("ok")])
    go("try it", [echo_tool()], model)
    assert "no tool named 'no_such_tool'" in outputs(model.seen[1])["u"]


def test_wrong_arguments_are_reported_to_the_model() -> None:
    model = FakeModel([asks(ToolCall("w", "echo", {"wrong": "field"})), says("ok")])
    go("try it", [echo_tool()], model)
    assert outputs(model.seen[1])["w"].startswith("error: TypeError")
