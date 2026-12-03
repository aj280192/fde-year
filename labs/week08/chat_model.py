"""Adapts any OpenAI-compatible Chat Completions server (vLLM, Ollama) to the loop's Model protocol.

The loop keeps its conversation in the Responses API's shape. This adapter translates that shape to
chat messages on the way out, and the server's reply back on the way in, so the loop and its controls
don't change when the backend does.
"""

from __future__ import annotations

from typing import Any

from agent_loop import Item, Reply, ToolCall, as_dict, parse_arguments


def to_chat_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Responses API's flat tool definition, nested the way Chat Completions wants it."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
                "strict": t.get("strict", False),
            },
        }
        for t in tools
    ]


def to_messages(items: list[Item]) -> list[dict[str, Any]]:
    """The loop's items as chat messages.

    - the developer instructions become a system message (open models' chat templates know "system")
    - function_call items become tool_calls on one assistant message, joined to any text just before them
    - function_call_output items become tool messages, linked by tool_call_id
    """
    messages: list[dict[str, Any]] = []
    for item in items:
        d = as_dict(item)
        if d.get("type") == "function_call":
            call = {
                "id": d["call_id"],
                "type": "function",
                "function": {"name": d["name"], "arguments": d["arguments"]},
            }
            last = messages[-1] if messages else None
            if last is not None and last["role"] == "assistant":
                last.setdefault("tool_calls", []).append(call)
            else:
                messages.append(
                    {"role": "assistant", "content": None, "tool_calls": [call]}
                )
        elif d.get("type") == "function_call_output":
            messages.append(
                {"role": "tool", "tool_call_id": d["call_id"], "content": d["output"]}
            )
        else:
            role = "system" if d["role"] == "developer" else d["role"]
            messages.append({"role": role, "content": d["content"]})
    return messages


def to_reply(
    content: str | None,
    calls: list[tuple[str, str, str]],
    input_tokens: int,
    output_tokens: int,
) -> Reply:
    """A chat reply as the loop's Reply. calls: (id, name, raw JSON arguments), in order.

    The output items are written in the Responses API's shape, so to_messages can send them back.
    """
    items: list[Item] = []
    if content:
        items.append({"role": "assistant", "content": content})
    items += [
        {"type": "function_call", "call_id": i, "name": n, "arguments": a}
        for i, n, a in calls
    ]
    return Reply(
        text=None if calls else (content or None),
        tool_calls=[ToolCall(i, n, parse_arguments(a)) for i, n, a in calls],
        output_items=items,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


class ChatModel:
    """The Model protocol over Chat Completions, for servers without a working Responses API."""

    def __init__(self, model: str, base_url: str, api_key: str = "local") -> None:
        from openai import AsyncOpenAI  # imported here so the tests never need it

        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        self._model = model

    async def complete(self, items: list[Item], tools: list[dict[str, Any]]) -> Reply:
        r = await self._client.chat.completions.create(
            model=self._model,
            messages=to_messages(items),  # pyright: ignore[reportArgumentType]  plain dicts
            tools=to_chat_tools(tools),  # pyright: ignore[reportArgumentType]
        )
        message = r.choices[0].message
        calls = [
            (tc.id, tc.function.name, tc.function.arguments)
            for tc in message.tool_calls or []
            if tc.type == "function"
        ]
        usage = r.usage
        return to_reply(
            message.content,
            calls,
            usage.prompt_tokens if usage else 0,
            usage.completion_tokens if usage else 0,
        )
