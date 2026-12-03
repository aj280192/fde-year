"""Scripted models and small tools for the loop's tests: no network, no key, no cost."""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

from agent_loop import Item, Reply, RunResult, Tool, ToolCall, as_dict, run
from controls import Limits


def asks(*calls: ToolCall, input_tokens: int = 0, output_tokens: int = 0) -> Reply:
    """A scripted reply that requests tools, with output items shaped like the Responses API's."""
    items = [
        {
            "type": "function_call",
            "call_id": c.id,
            "name": c.name,
            "arguments": json.dumps(c.arguments),
        }
        for c in calls
    ]
    return Reply(
        text=None,
        tool_calls=list(calls),
        output_items=items,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def says(text: str, input_tokens: int = 0, output_tokens: int = 0) -> Reply:
    """A scripted final answer."""
    return Reply(
        text=text,
        output_items=[{"role": "assistant", "content": text}],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


class FakeModel:
    """Returns scripted replies in order, and records what it was sent each time."""

    def __init__(self, replies: list[Reply], delay_s: float = 0.0) -> None:
        self._replies = list(replies)
        self._delay_s = delay_s  # a slow model, for the run timeout
        self.seen: list[list[Item]] = []

    async def complete(self, items: list[Item], tools: list[dict[str, Any]]) -> Reply:
        self.seen.append(
            copy.deepcopy(items)
        )  # a copy: the loop keeps appending to the list
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        if not self._replies:
            raise AssertionError("FakeModel ran out of scripted replies")
        return self._replies.pop(0)


def echo_tool(name: str = "echo") -> Tool:
    def echo(value: str) -> str:
        return f"{name}:{value}"

    return Tool(
        name,
        "Echo the value.",
        {"type": "object", "properties": {"value": {"type": "string"}}},
        echo,
    )


def go(
    task: str,
    tools: list[Tool],
    model: FakeModel,
    max_steps: int = 8,
    limits: Limits | None = None,
) -> RunResult:
    return asyncio.run(run(task, tools, model, max_steps, limits))


def outputs(items: list[Item]) -> dict[str, str]:
    """call_id → output, for every tool result in the conversation."""
    ds = [as_dict(i) for i in items]
    return {
        d["call_id"]: d["output"] for d in ds if d.get("type") == "function_call_output"
    }


def calls_sent_back(items: list[Item]) -> list[str]:
    """The call_ids of the model's own function_call items, as the loop sent them back."""
    ds = [as_dict(i) for i in items]
    return [d["call_id"] for d in ds if d.get("type") == "function_call"]
