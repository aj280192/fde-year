"""The six controls, each tested with a model that misbehaves: no network, no key, no cost."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from agent_loop import Tool, ToolCall
from controls import Limits, LoopDetector, call_key
from fakes import FakeModel, asks, echo_tool, go, outputs, says


def tool(name: str, fn: Callable[..., object]) -> Tool:
    return Tool(name, f"The {name} tool.", {"type": "object", "properties": {}}, fn)


# ---------------------------------------------------------------- 1 · tool-call budget


def test_fifty_calls_in_one_step_only_the_cap_runs() -> None:
    fifty = [ToolCall(f"c{i}", "echo", {"value": str(i)}) for i in range(50)]
    model = FakeModel([asks(*fifty), says("done")])
    result = go("many", [echo_tool()], model, limits=Limits(max_parallel_calls=5))

    sent = outputs(model.seen[1])
    assert len(sent) == 50  # every call_id still gets a result: the API requires it
    assert [sent[f"c{i}"] for i in range(5)] == [f"echo:{i}" for i in range(5)]
    assert all(sent[f"c{i}"].startswith("refused: at most 5") for i in range(5, 50))
    assert result.tool_calls == 5
    assert len(result.refusals) == 45
    assert result.stopped_reason == "answered"


def test_the_run_budget_refuses_calls_once_spent() -> None:
    model = FakeModel(
        [
            asks(
                ToolCall("a", "echo", {"value": "1"}),
                ToolCall("b", "echo", {"value": "2"}),
            ),
            asks(
                ToolCall("c", "echo", {"value": "3"}),
                ToolCall("d", "echo", {"value": "4"}),
            ),
            says("done"),
        ]
    )
    result = go("budget", [echo_tool()], model, limits=Limits(max_tool_calls=3))

    sent = outputs(model.seen[2])
    assert sent["c"] == "echo:3"
    assert sent["d"].startswith("refused: this run's budget of 3")
    assert result.tool_calls == 3


def test_a_per_tool_cap_refuses_only_that_tool() -> None:
    model = FakeModel(
        [
            asks(ToolCall("a", "echo", {"value": "1"})),
            asks(
                ToolCall("b", "echo", {"value": "2"}),
                ToolCall("c", "left", {"value": "3"}),
            ),
            says("done"),
        ]
    )
    limits = Limits(max_calls_per_tool={"echo": 1})
    go("cap", [echo_tool(), echo_tool("left")], model, limits=limits)

    sent = outputs(model.seen[2])
    assert sent["b"].startswith("refused: 'echo' may be called at most 1")
    assert sent["c"] == "left:3"  # another tool keeps its own budget


# ---------------------------------------------------------------- 2 · timeouts


def test_a_slow_plain_tool_is_abandoned_and_reported() -> None:
    def slow() -> str:
        time.sleep(0.3)
        return "too late"

    model = FakeModel([asks(ToolCall("s", "slow", {})), says("it timed out")])
    result = go("slow", [tool("slow", slow)], model, limits=Limits(tool_timeout_s=0.05))

    out = outputs(model.seen[1])["s"]
    assert out.startswith("error: TimeoutError: 'slow' took longer than 0.05 s")
    assert result.stopped_reason == "answered"  # the run carries on


def test_a_slow_async_tool_is_cancelled() -> None:
    finished: list[bool] = []

    async def slow() -> str:
        await asyncio.sleep(5)
        finished.append(True)
        return "too late"

    model = FakeModel([asks(ToolCall("s", "slow", {})), says("it timed out")])
    started = time.monotonic()
    go("slow", [tool("slow", slow)], model, limits=Limits(tool_timeout_s=0.05))

    assert time.monotonic() - started < 1
    assert finished == []  # cancelled, not left running
    assert "took longer than 0.05 s" in outputs(model.seen[1])["s"]


def test_the_run_timeout_stops_a_slow_model() -> None:
    model = FakeModel([says("never seen")], delay_s=5)
    started = time.monotonic()
    result = go("slow model", [], model, limits=Limits(run_timeout_s=0.05))

    assert time.monotonic() - started < 1
    assert result.stopped_reason == "timeout"
    assert result.answer is None
    assert result.steps == 0  # the first model call never returned


# ---------------------------------------------------------------- 3 · token and cost budget


def test_huge_usage_stops_the_run_before_its_tools_run() -> None:
    model = FakeModel(
        [asks(ToolCall("a", "echo", {"value": "1"}), input_tokens=60_000)]
    )
    result = go("big", [echo_tool()], model, limits=Limits(max_tokens=50_000))

    assert result.stopped_reason == "budget"
    assert result.steps == 1
    assert outputs(result.items) == {}  # the tool it asked for didn't run


def test_cost_is_added_up_across_responses() -> None:
    model = FakeModel(
        [
            asks(ToolCall("a", "echo", {"value": "1"}), input_tokens=3_000),
            asks(ToolCall("b", "echo", {"value": "2"}), input_tokens=3_000),
        ]
    )
    limits = Limits(usd_per_m_input=2.0, max_cost_usd=0.01)
    result = go("cost", [echo_tool()], model, limits=limits)

    assert result.stopped_reason == "budget"  # $0.006 after one step, $0.012 after two
    assert result.steps == 2
    assert result.cost_usd == pytest.approx(0.012)


def test_an_answer_is_kept_even_if_it_spent_the_budget() -> None:
    model = FakeModel([says("done", input_tokens=1_000_000)])
    result = go("answer", [], model, limits=Limits(max_tokens=50_000))
    assert (result.stopped_reason, result.answer) == ("answered", "done")


# ---------------------------------------------------------------- 4 · loop detector


def test_the_same_call_three_times_is_a_loop() -> None:
    same = [asks(ToolCall(f"c{i}", "echo", {"value": "x"})) for i in range(1, 4)]
    model = FakeModel(same)
    result = go("repeat", [echo_tool()], model, limits=Limits(stale_steps=10))

    assert result.stopped_reason == "loop"
    assert result.steps == 3
    assert set(outputs(result.items)) == {"c1", "c2"}  # the third call never ran


def test_argument_order_does_not_hide_a_repeat() -> None:
    assert call_key("t", {"a": 1, "b": 2}) == call_key("t", {"b": 2, "a": 1})


def test_two_steps_with_nothing_new_is_a_loop() -> None:
    def nothing(value: str) -> str:
        return "nothing found"

    calls = [asks(ToolCall(f"c{i}", "find", {"value": str(i)})) for i in range(3)]
    model = FakeModel(calls)
    result = go("stuck", [tool("find", nothing)], model)

    assert result.stopped_reason == "loop"
    assert result.steps == 3  # step 1 was new; steps 2 and 3 added nothing


def test_a_new_result_resets_the_count() -> None:
    loops = LoopDetector(repeat_limit=3, stale_steps=2)
    assert loops.no_progress(["a"]) is False  # new
    assert loops.no_progress(["a"]) is False  # stale 1
    assert loops.no_progress(["b"]) is False  # new: back to 0
    assert loops.no_progress(["b"]) is False  # stale 1
    assert loops.no_progress(["a", "b"]) is True  # stale 2


# ---------------------------------------------------------------- 5 · kill switch


def test_the_kill_switch_stops_before_the_first_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_KILL", "1")
    model = FakeModel([says("never seen")])
    result = go("stop", [], model)

    assert result.stopped_reason == "killed"
    assert result.steps == 0
    assert model.seen == []  # the model was never called


def test_zero_means_the_kill_switch_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_KILL", "0")
    assert go("go", [], FakeModel([says("ok")])).stopped_reason == "answered"


def test_a_kill_file_stops_the_run_at_the_next_step(tmp_path: Path) -> None:
    stop = tmp_path / "STOP"

    def operator() -> str:  # stands in for a person creating the file mid-run
        stop.touch()
        return "ok"

    model = FakeModel([asks(ToolCall("o", "operator", {})), says("never seen")])
    result = go(
        "stop", [tool("operator", operator)], model, limits=Limits(kill_file=stop)
    )

    assert result.stopped_reason == "killed"
    assert result.steps == 1
    assert len(model.seen) == 1


# ---------------------------------------------------------------- 6 · one JSON log line per stop


def stop_lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "agent"]


CASES: dict[str, tuple[Callable[[], FakeModel], Limits]] = {
    "answered": (lambda: FakeModel([says("ok")]), Limits()),
    "step_limit": (
        lambda: FakeModel([asks(ToolCall("a", "echo", {"value": "1"}))]),
        Limits(max_steps=1),
    ),
    "budget": (
        lambda: FakeModel(
            [asks(ToolCall("a", "echo", {"value": "1"}), input_tokens=99)]
        ),
        Limits(max_tokens=10),
    ),
    "loop": (
        lambda: FakeModel([asks(ToolCall("a", "echo", {"value": "1"}))]),
        Limits(repeat_limit=1),
    ),
    "timeout": (lambda: FakeModel([says("ok")], delay_s=5), Limits(run_timeout_s=0.05)),
}


@pytest.mark.parametrize("reason", sorted(CASES))
def test_every_stop_logs_exactly_one_json_line(
    reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="agent")
    make_model, limits = CASES[reason]
    result = go("task", [echo_tool()], make_model(), limits=limits)

    lines = stop_lines(caplog)
    assert result.stopped_reason == reason
    assert len(lines) == 1
    assert lines[0]["event"] == "agent_stop"
    assert lines[0]["stopped_reason"] == reason


def test_the_kill_line_says_what_was_in_progress(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="agent")
    stop = tmp_path / "STOP"

    def operator() -> str:
        stop.touch()
        return "ok"

    model = FakeModel([asks(ToolCall("o", "operator", {})), says("never seen")])
    go("stop", [tool("operator", operator)], model, limits=Limits(kill_file=stop))

    (line,) = stop_lines(caplog)
    assert line["stopped_reason"] == "killed"
    assert line["in_progress"] == ["operator"]
    assert line["steps"] == 1


def test_the_log_line_never_holds_the_task_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="agent")
    go("my blood pressure is 150/95", [], FakeModel([says("ok")]))

    (line,) = stop_lines(caplog)
    assert "150/95" not in json.dumps(line)
    assert line["task_chars"] == len("my blood pressure is 150/95")
