"""Controls around the agent loop: budgets, timeouts, a loop detector, a kill switch and a stop log.

Each control is a small piece that run() consults between steps. None of them calls the model or a tool,
so each can be tested on its own, and the loop itself stays short.
"""

from __future__ import annotations

import json
import logging
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("agent")


@dataclass(frozen=True)
class Limits:
    """Every limit for one run. The defaults suit the toy tools; tighten them per agent."""

    max_steps: int = 8  # model calls per run (control 1, from 25 Nov)
    max_tool_calls: int = 20  # tool calls per run, all tools together
    max_calls_per_tool: dict[str, int] = field(default_factory=dict[str, int])
    default_calls_per_tool: int = 10  # for a tool not named in max_calls_per_tool
    max_parallel_calls: int = 5  # tool calls run in one step; the rest are refused
    run_timeout_s: float = 120.0  # the whole run
    tool_timeout_s: float = 10.0  # one tool call
    max_tokens: int = 50_000  # input + output, summed over the run
    max_cost_usd: float = 0.50
    usd_per_m_input: float = 0.0  # the model's price per million input tokens
    usd_per_m_output: float = 0.0  # and per million output tokens
    repeat_limit: int = 3  # the same call (tool and arguments) this often: a loop
    stale_steps: int = 2  # this many steps in a row with nothing new: a loop
    kill_env: str = "AGENT_KILL"  # set to anything but "" or "0" to stop every run
    kill_file: Path | None = None  # or create this file


# ---------------------------------------------------------------- tool-call budget


@dataclass
class ToolBudget:
    """Counts tool calls; refuses a call when the run or the tool has used its budget."""

    limits: Limits
    total: int = 0
    per_tool: Counter[str] = field(default_factory=Counter[str])
    refusals: list[str] = field(default_factory=list[str])

    def admit(self, name: str) -> str | None:
        """None if the call may run (and counts it), or the refusal text to send back to the model."""
        cap = self.limits.max_calls_per_tool.get(
            name, self.limits.default_calls_per_tool
        )
        if self.total >= self.limits.max_tool_calls:
            reason = f"refused: this run's budget of {self.limits.max_tool_calls} tool calls is spent"
        elif self.per_tool[name] >= cap:
            reason = f"refused: {name!r} may be called at most {cap} times per run"
        else:
            self.total += 1
            self.per_tool[name] += 1
            return None
        self.refusals.append(reason)
        return reason

    def refuse_parallel(self, name: str) -> str:
        """The refusal for a call beyond the per-step cap. It isn't counted against the budget."""
        reason = (
            f"refused: at most {self.limits.max_parallel_calls} tool calls per step; "
            f"ask for {name!r} again in the next step if you still need it"
        )
        self.refusals.append(reason)
        return reason


# ---------------------------------------------------------------- token and cost budget


def cost_usd(limits: Limits, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens * limits.usd_per_m_input + output_tokens * limits.usd_per_m_output
    ) / 1_000_000


def over_budget(limits: Limits, input_tokens: int, output_tokens: int) -> bool:
    return (
        input_tokens + output_tokens > limits.max_tokens
        or cost_usd(limits, input_tokens, output_tokens) > limits.max_cost_usd
    )


# ---------------------------------------------------------------- loop detector


def call_key(name: str, arguments: dict[str, Any]) -> str:
    """The same call written the same way, whatever order the model put the arguments in."""
    return f"{name}:{json.dumps(arguments, sort_keys=True)}"


@dataclass
class LoopDetector:
    repeat_limit: int
    stale_steps: int
    calls: Counter[str] = field(default_factory=Counter[str])
    results: set[str] = field(default_factory=set[str])
    stale: int = 0

    def repeated(self, keys: list[str]) -> str | None:
        """Record the step's calls; return the first one seen repeat_limit times, or None."""
        for key in keys:
            self.calls[key] += 1
            if self.calls[key] >= self.repeat_limit:
                return key
        return None

    def no_progress(self, step_results: list[str]) -> bool:
        """Record the step's results; True once stale_steps steps in a row brought nothing new."""
        new = [r for r in step_results if r not in self.results]
        self.results.update(step_results)
        self.stale = 0 if new else self.stale + 1
        return self.stale >= self.stale_steps


# ---------------------------------------------------------------- kill switch


def kill_requested(limits: Limits) -> bool:
    """Checked before every step, so an operator can stop every running agent at once."""
    if os.environ.get(limits.kill_env, "") not in ("", "0"):
        return True
    return limits.kill_file is not None and limits.kill_file.exists()


# ---------------------------------------------------------------- one log line per stop


def log_stop(**fields: Any) -> str:
    """One JSON line for every stop, whatever the reason. Never the task or tool contents: they may hold personal data."""
    line = json.dumps({"event": "agent_stop", **fields}, sort_keys=True)
    log.info(line)
    return line
