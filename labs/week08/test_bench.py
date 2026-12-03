"""How bench.py judges a run, with scripted models: no server, no key."""

from __future__ import annotations

from agent_loop import Reply, ToolCall
from bench import Score, failed, mean_between, read_metrics, score, summary_row
from chat_model import to_reply
from fakes import FakeModel, asks, go, says
from tools import TOOLS

RIGHT = [
    ToolCall("c1", "calculator", {"a": 17, "b": 23, "op": "multiply"}),
    ToolCall("c2", "lookup", {"key": "capital of France"}),
]


def judge(*replies: Reply) -> Score:
    model = FakeModel(list(replies))
    return score(go("task", TOOLS, model), seconds=1.0)


def test_a_clean_run_scores_clean() -> None:
    s = judge(asks(*RIGHT), says("17 × 23 is 391, and the capital of France is Paris."))
    assert s.correct
    assert (s.malformed, s.wrong_tool, s.bad_args) == (0, 0, 0)
    assert not s.missing
    assert not s.call_as_text
    assert s.calls == [
        'calculator({"a": 17, "b": 23, "op": "multiply"})',
        'lookup({"key": "capital of France"})',
    ]


def test_an_answer_from_memory_is_correct_but_missing_its_calls() -> None:
    s = judge(says("391, and Paris."))
    assert s.correct
    assert s.missing


def test_arguments_that_dont_fit_or_dont_parse_are_malformed() -> None:
    wrong_names = asks(ToolCall("c1", "calculator", {"x": 17, "y": 23}))
    broken_json = to_reply(None, [("c2", "lookup", '{"key": "capital')], 0, 0)
    s = judge(wrong_names, broken_json, says("I couldn't work it out."))
    assert s.malformed == 2
    assert not s.correct


def test_wrong_tools_and_wrong_arguments_are_counted_apart() -> None:
    s = judge(
        asks(
            ToolCall("c1", "flaky", {"value": "17*23"}),
            ToolCall("c2", "calculator", {"a": 17, "b": 23, "op": "add"}),
            ToolCall("c3", "lookup", {"key": "france capital"}),
            ToolCall("c4", "search", {"q": "Paris"}),
        ),
        says("40, and I'm not sure."),
    )
    assert s.wrong_tool == 2  # flaky, and a tool that doesn't exist
    assert s.bad_args == 2  # add instead of multiply; a key with no stored fact
    assert s.missing is False  # both needed tools were called, just badly


def test_numbers_as_strings_still_count_as_17_times_23() -> None:
    s = judge(
        asks(
            ToolCall("c1", "calculator", {"a": "23", "b": "17", "op": "multiply"}),
            RIGHT[1],
        ),
        says("391 and Paris"),
    )
    assert s.bad_args == 0


def test_a_tool_call_written_as_text_is_caught() -> None:
    s = judge(
        says('<tool_call>{"name": "calculator", "arguments": {"a": 17}}</tool_call>')
    )
    assert s.call_as_text
    assert s.missing


def test_a_broken_run_is_a_result() -> None:
    s = failed(RuntimeError("400 tools not supported"), 0.5)
    assert s.stopped_reason == "error: RuntimeError"
    assert not s.correct
    assert s.answer == "400 tools not supported"


METRICS_BEFORE = """# HELP vllm:time_to_first_token_seconds Histogram of time to first token
# TYPE vllm:time_to_first_token_seconds histogram
vllm:time_to_first_token_seconds_sum{model_name="m"} 1.5
vllm:time_to_first_token_seconds_count{model_name="m"} 3
vllm:inter_token_latency_seconds_sum{model_name="m"} 2.0
vllm:inter_token_latency_seconds_count{model_name="m"} 100
"""
METRICS_AFTER = """vllm:time_to_first_token_seconds_sum{model_name="m"} 3.5
vllm:time_to_first_token_seconds_count{model_name="m"} 7
vllm:inter_token_latency_seconds_sum{model_name="m"} 6.0
vllm:inter_token_latency_seconds_count{model_name="m"} 300
"""


def test_metrics_give_the_mean_over_the_runs_only() -> None:
    before, after = read_metrics(METRICS_BEFORE), read_metrics(METRICS_AFTER)
    assert mean_between(before, after, "vllm:time_to_first_token_seconds") == 0.5
    assert (
        mean_between(
            before,
            after,
            "vllm:inter_token_latency_seconds",
            "vllm:time_per_output_token_seconds",
        )
        == 0.02
    )


def test_a_metric_the_server_lacks_gives_none() -> None:
    assert mean_between({}, {}, "vllm:time_to_first_token_seconds") is None


def test_the_summary_row() -> None:
    good = judge(asks(*RIGHT), says("391 and Paris"))
    bad = judge(says("no idea"))
    row = summary_row("fake", [good, bad])
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[0:5] == ["fake", "2", "1/2", "0", "1"]
    assert cells[8] == "answered 2"
    assert cells[-2:] == ["-", "-"]  # no metrics given
