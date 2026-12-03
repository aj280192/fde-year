"""A minimal agent loop: model, tools, and the controls in controls.py. No framework."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

from controls import (
    Limits,
    LoopDetector,
    ToolBudget,
    call_key,
    cost_usd,
    kill_requested,
    log_stop,
    over_budget,
)

Item = Any  # one Responses API input item: a message dict, a function_call_output dict, or a model output item


def as_dict(item: Item) -> dict[str, Any]:
    """One item as a typed dict: our own dicts as they are, SDK output items via model_dump()."""
    if isinstance(item, dict):
        return cast(dict[str, Any], item)
    return cast(dict[str, Any], item.model_dump())


@dataclass(frozen=True)
class ToolCall:
    id: str  # the model's call_id; results must quote it back
    name: str
    arguments: dict[str, Any]  # already parsed from the model's JSON string


@dataclass(frozen=True)
class Reply:
    text: str | None
    tool_calls: list[ToolCall] = field(default_factory=list[ToolCall])
    output_items: list[Item] = field(
        default_factory=list[Item]
    )  # the model's raw output, sent back as-is
    input_tokens: int = 0
    output_tokens: int = 0


class Model(Protocol):
    async def complete(
        self, items: list[Item], tools: list[dict[str, Any]]
    ) -> Reply: ...


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema for the arguments
    fn: Callable[..., Any]

    def schema(self) -> dict[str, Any]:
        """The Responses API's flat tool definition."""
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "strict": True,
        }


StopReason = Literal["answered", "step_limit", "budget", "loop", "killed", "timeout"]


@dataclass
class RunResult:
    answer: str | None
    stopped_reason: StopReason
    steps: int
    items: list[Item]  # the whole conversation, as sent to the model
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0  # calls that ran; refused calls are not counted
    refusals: list[str] = field(default_factory=list[str])
    cost_usd: float = 0.0


async def _invoke(tool: Tool, arguments: dict[str, Any]) -> Any:
    """An async tool is awaited, so a timeout really cancels it; a plain function runs in a thread."""
    if inspect.iscoroutinefunction(tool.fn):
        return await tool.fn(**arguments)
    return await asyncio.to_thread(tool.fn, **arguments)


async def call_tool(
    tools: dict[str, Tool], call: ToolCall, timeout_s: float = 10.0
) -> str:
    """Run one tool call and return its result as text. Never raises: errors become text for the model."""
    tool = tools.get(call.name)
    if tool is None:
        return (
            f"error: no tool named {call.name!r}. Available: {', '.join(sorted(tools))}"
        )
    deadline = asyncio.timeout(timeout_s)
    try:
        async with deadline:
            result = await _invoke(tool, call.arguments)
    except Exception as exc:  # noqa: BLE001  tool boundary: every failure goes back to the model as text
        if isinstance(exc, TimeoutError) and deadline.expired():
            # A thread can't be killed: a plain function keeps running in the background, unheard.
            return f"error: TimeoutError: {call.name!r} took longer than {timeout_s:g} s and was abandoned"
        return f"error: {type(exc).__name__}: {exc}"
    return json.dumps(result) if not isinstance(result, str) else result


SYSTEM = (
    "You are a careful assistant. Use the tools when they help. "
    "When you have the answer, reply in one or two sentences without calling a tool."
)


@dataclass
class _State:
    """What a run has done so far: kept outside the steps, so a timeout can still report it."""

    items: list[Item]
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    # The last step's tool calls, for the stop log.
    in_progress: list[str] = field(default_factory=list[str])


async def run(
    task: str,
    tools: list[Tool],
    model: Model,
    max_steps: int = 8,
    limits: Limits | None = None,
) -> RunResult:
    """Run the agent until it answers or a control stops it. limits, when given, replaces max_steps."""
    limits = limits or Limits(max_steps=max_steps)
    state = _State(
        items=[
            {"role": "developer", "content": SYSTEM},
            {"role": "user", "content": task},
        ]
    )

    budget = ToolBudget(limits)
    deadline = asyncio.timeout(limits.run_timeout_s)
    try:
        async with deadline:
            answer, reason = await _steps(state, tools, model, limits, budget)
    except TimeoutError:
        if not deadline.expired():
            raise  # a TimeoutError that isn't ours: let it through
        answer, reason = None, "timeout"

    return _finish(state, budget, limits, answer, reason, task_chars=len(task))


async def _steps(
    state: _State, tools: list[Tool], model: Model, limits: Limits, budget: ToolBudget
) -> tuple[str | None, StopReason]:
    by_name = {t.name: t for t in tools}
    schemas = [t.schema() for t in tools]
    loops = LoopDetector(limits.repeat_limit, limits.stale_steps)

    while state.steps < limits.max_steps:
        if kill_requested(limits):  # checked before every step, including the first
            return None, "killed"

        reply = await model.complete(state.items, schemas)
        state.steps += 1
        state.input_tokens += reply.input_tokens
        state.output_tokens += reply.output_tokens
        state.items += (
            reply.output_items
        )  # the model's own turn: function calls and reasoning, unchanged

        # An answer: done, even if it used the last of the budget.
        if not reply.tool_calls:
            state.in_progress = []
            return reply.text, "answered"

        state.in_progress = [c.name for c in reply.tool_calls]
        if over_budget(limits, state.input_tokens, state.output_tokens):
            return None, "budget"  # the tools it asked for don't run
        if loops.repeated([call_key(c.name, c.arguments) for c in reply.tool_calls]):
            return None, "loop"

        results = await _run_calls(by_name, reply.tool_calls, limits, budget)
        for call, result in zip(reply.tool_calls, results, strict=True):
            state.items.append(
                {"type": "function_call_output", "call_id": call.id, "output": result}
            )
        if loops.no_progress(results):
            return None, "loop"

    return None, "step_limit"


async def _run_calls(
    by_name: dict[str, Tool], calls: list[ToolCall], limits: Limits, budget: ToolBudget
) -> list[str]:
    """One result per call, in order: the API needs a function_call_output for every call_id, refused or not."""
    # None: run it; text: the refusal to send instead
    planned: list[str | None] = []  # None: run it; text: the refusal to send instead
    for i, call in enumerate(calls):
        if i >= limits.max_parallel_calls:
            planned.append(budget.refuse_parallel(call.name))
        else:
            planned.append(budget.admit(call.name))

    to_run = [c for c, p in zip(calls, planned, strict=True) if p is None]
    ran = iter(
        await asyncio.gather(
            *(call_tool(by_name, c, limits.tool_timeout_s) for c in to_run)
        )
    )
    return [p if p is not None else next(ran) for p in planned]


def _finish(
    state: _State,
    budget: ToolBudget,
    limits: Limits,
    answer: str | None,
    reason: StopReason,
    *,
    task_chars: int,
) -> RunResult:
    cost = cost_usd(limits, state.input_tokens, state.output_tokens)
    log_stop(
        stopped_reason=reason,
        steps=state.steps,
        tool_calls=budget.total,
        refusals=len(budget.refusals),
        input_tokens=state.input_tokens,
        output_tokens=state.output_tokens,
        cost_usd=round(cost, 6),
        in_progress=state.in_progress,
        task_chars=task_chars,
    )
    return RunResult(
        answer,
        reason,
        state.steps,
        state.items,
        state.input_tokens,
        state.output_tokens,
        tool_calls=budget.total,
        refusals=list(budget.refusals),
        cost_usd=cost,
    )


class OpenAIModel:
    """Adapts the OpenAI Responses API to the Model protocol."""

    def __init__(self, model: str, api_key: str, base_url: str | None = None) -> None:
        from openai import AsyncOpenAI  # imported here so the tests never need it

        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url or None)
        self._model = model

    async def complete(self, items: list[Item], tools: list[dict[str, Any]]) -> Reply:
        r = await self._client.responses.create(
            model=self._model,
            input=items,  # pyright: ignore[reportArgumentType]  plain dicts and output items
            tools=tools,  # pyright: ignore[reportArgumentType]
        )
        calls = [
            ToolCall(id=o.call_id, name=o.name, arguments=_parse_arguments(o.arguments))
            for o in r.output
            if o.type == "function_call"
        ]
        usage = r.usage
        return Reply(
            text=r.output_text or None,
            tool_calls=calls,
            output_items=list(r.output),
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
        )


def _parse_arguments(raw: str | None) -> dict[str, Any]:
    """The model sends arguments as a JSON string, and sometimes gets it wrong."""
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {
            "__invalid_json__": raw
        }  # the tool call then fails with a TypeError, returned as text
    if not isinstance(parsed, dict):
        return {"__not_an_object__": parsed}
    return cast(dict[str, Any], parsed)


async def _main(task: str) -> None:
    import logging
    import os

    from tools import TOOLS

    model = OpenAIModel(
        os.environ["AGENT_MODEL"],
        os.environ["AGENT_API_KEY"],
        os.environ.get("AGENT_BASE_URL"),
    )

    logging.basicConfig(level=logging.INFO, format="%(message)s")  # the stop line
    result = await run(task, TOOLS, model, limits=Limits())

    for item in result.items[1:]:  # skip the instructions
        d = as_dict(item)
        kind = d.get("type")
        if kind == "function_call":
            print(f"call   {d['name']}({d['arguments']})  id={d['call_id']}")
        elif kind == "function_call_output":
            print(f"result {d['output']}  id={d['call_id']}")
        elif "role" in d and d["role"] != "assistant":
            print(f"text   {d['content']}")
    print(f"\nanswer: {result.answer}")
    print(
        f"{result.stopped_reason} after {result.steps} steps; "
        f"tokens in {result.input_tokens}, out {result.output_tokens}; "
        f"{result.tool_calls} tool calls, {len(result.refusals)} refused"
    )


if __name__ == "__main__":
    import sys

    asyncio.run(
        _main(
            " ".join(sys.argv[1:])
            or "What is 17 times 23, and what is the capital of France?"
        )
    )
