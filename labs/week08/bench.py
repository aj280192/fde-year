"""Run the three-tool task N times on one backend, and count how the model goes wrong.

    uv run python labs/week08/bench.py --label hosted --api responses
    uv run python labs/week08/bench.py --label vllm-metal --api chat \\
        --base-url http://localhost:8000/v1 --model mlx-community/Qwen3.8-27B-8bit --metrics

Each run is one line in results/<label>.jsonl; the summary is one row appended to results/summary.md.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import time
import urllib.request
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from agent_loop import Model, OpenAIModel, RunResult, as_dict, parse_arguments, run
from controls import Limits
from tools import TOOLS

TASK = "What is 17 times 23, and what is the capital of France?"
NEEDED = ("calculator", "lookup")
CALL_AS_TEXT = re.compile(r"<tool_call|<function=|\"arguments\"\s*:")
RESULTS = Path(__file__).parent / "results"


@dataclass(frozen=True)
class Score:
    """One run, judged. Every count is of tool calls, except the booleans, which are of the run."""

    correct: bool  # the answer holds 391 and Paris
    stopped_reason: str
    steps: int
    tool_calls: int  # calls the model made, including refused ones
    malformed: (
        int  # arguments that weren't a JSON object, or didn't fit the tool's parameters
    )
    wrong_tool: int  # a tool the task doesn't need (flaky), or one that doesn't exist
    bad_args: int  # the right tool, the wrong arguments (not 17 × 23; a key with no stored fact)
    missing: bool  # calculator or lookup was never called
    call_as_text: bool  # the answer holds a tool call written as text: the server's parser missed it
    input_tokens: int
    output_tokens: int
    seconds: float
    answer: str | None = None
    calls: list[str] = field(default_factory=list[str])  # "name(arguments)", in order


def _is_17_times_23(args: dict[str, Any]) -> bool:
    try:
        pair = sorted([float(args["a"]), float(args["b"])])
    except (KeyError, TypeError, ValueError):
        return False
    return args.get("op") == "multiply" and pair == [17.0, 23.0]


def score(result: RunResult, seconds: float) -> Score:
    ds = [as_dict(i) for i in result.items]
    calls = [d for d in ds if d.get("type") == "function_call"]
    outputs = {
        d["call_id"]: str(d["output"])
        for d in ds
        if d.get("type") == "function_call_output"
    }
    malformed = wrong_tool = bad_args = 0
    for c in calls:
        args = parse_arguments(c["arguments"])
        out = outputs.get(c["call_id"], "")
        if (
            "__invalid_json__" in args
            or "__not_an_object__" in args
            or out.startswith("error: TypeError")
        ):
            malformed += 1
        elif c["name"] not in NEEDED:
            wrong_tool += 1
        elif (
            c["name"] == "calculator"
            and not _is_17_times_23(args)
            or c["name"] == "lookup"
            and out.startswith("no fact stored")
        ):
            bad_args += 1
    answer = result.answer or ""
    return Score(
        correct="391" in answer and "paris" in answer.lower(),
        stopped_reason=result.stopped_reason,
        steps=result.steps,
        tool_calls=len(calls),
        malformed=malformed,
        wrong_tool=wrong_tool,
        bad_args=bad_args,
        missing=not set(NEEDED) <= {c["name"] for c in calls},
        call_as_text=bool(CALL_AS_TEXT.search(answer)),
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        seconds=round(seconds, 2),
        answer=result.answer,
        calls=[f"{c['name']}({c['arguments']})" for c in calls],
    )


def failed(exc: Exception, seconds: float) -> Score:
    """A run the server broke (an HTTP error, a refused request): counted, not crashed on."""
    return Score(
        correct=False,
        stopped_reason=f"error: {type(exc).__name__}",
        steps=0,
        tool_calls=0,
        malformed=0,
        wrong_tool=0,
        bad_args=0,
        missing=True,
        call_as_text=False,
        input_tokens=0,
        output_tokens=0,
        seconds=round(seconds, 2),
        answer=str(exc)[:300],
    )


# ---------------------------------------------------------------- vLLM's own latency numbers


def read_metrics(text: str) -> dict[str, float]:
    """Sum each metric over its label sets, from Prometheus text such as vLLM's /metrics."""
    totals: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        name_and_labels, _, value = line.rpartition(" ")
        name = name_and_labels.split("{", 1)[0]
        try:
            totals[name] = totals.get(name, 0.0) + float(value)
        except ValueError:
            continue
    return totals


def mean_between(
    before: dict[str, float], after: dict[str, float], *names: str
) -> float | None:
    """The mean of a histogram over the runs: Δsum / Δcount, from the first name the server exposes."""
    for name in names:
        count = after.get(f"{name}_count", 0.0) - before.get(f"{name}_count", 0.0)
        if count > 0:
            return (
                after.get(f"{name}_sum", 0.0) - before.get(f"{name}_sum", 0.0)
            ) / count
    return None


def fetch_metrics(base_url: str) -> dict[str, float]:
    root = base_url.rstrip("/").removesuffix("/v1")
    with urllib.request.urlopen(f"{root}/metrics", timeout=5) as r:
        return read_metrics(r.read().decode())


# ---------------------------------------------------------------- the summary


def summary_row(
    label: str,
    scores: list[Score],
    ttft: float | None = None,
    itl: float | None = None,
) -> str:
    """One markdown table row; the header is SUMMARY_HEADER."""
    n = len(scores)
    total_s = sum(s.seconds for s in scores)
    reasons = Counter(s.stopped_reason for s in scores)
    out_tokens = sum(s.output_tokens for s in scores)
    cells = [
        label,
        str(n),
        f"{sum(s.correct for s in scores)}/{n}",
        str(sum(s.malformed for s in scores)),
        str(sum(s.missing for s in scores)),
        str(sum(s.wrong_tool for s in scores)),
        str(sum(s.bad_args for s in scores)),
        str(sum(s.call_as_text for s in scores)),
        ", ".join(f"{r} {c}" for r, c in sorted(reasons.items())),
        f"{statistics.median(s.steps for s in scores):g}",
        f"{statistics.median(s.seconds for s in scores):.1f}",
        f"{statistics.mean(s.input_tokens for s in scores):.0f} / {statistics.mean(s.output_tokens for s in scores):.0f}",
        f"{out_tokens / total_s:.1f}" if total_s else "-",
        f"{n / (total_s / 60):.1f}" if total_s else "-",
        f"{ttft * 1000:.0f}" if ttft is not None else "-",
        f"{itl * 1000:.0f}" if itl is not None else "-",
    ]
    return "| " + " | ".join(cells) + " |"


SUMMARY_HEADER = (
    "| Backend | Runs | Correct | Malformed calls | Runs missing a call | Wrong-tool calls "
    "| Bad-argument calls | Calls as text | Stop reasons | Median steps | Median s "
    "| Mean tokens in / out | Output tokens/s | Runs/min | TTFT ms | ITL ms |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
)


# ---------------------------------------------------------------- running it


async def bench(model: Model, runs: int, limits: Limits, log: Path) -> list[Score]:
    scores: list[Score] = []
    with log.open("a") as f:
        for i in range(1, runs + 1):
            started = time.monotonic()
            try:
                result = await run(TASK, TOOLS, model, limits=limits)
                s = score(result, time.monotonic() - started)
            except Exception as exc:  # noqa: BLE001  one broken run is a result, not a crash
                s = failed(exc, time.monotonic() - started)
            scores.append(s)
            f.write(json.dumps({"run": i, **asdict(s)}) + "\n")
            f.flush()
            mark = "ok " if s.correct else "BAD"
            print(
                f"{i:>3} {mark} {s.stopped_reason:<10} {s.steps} steps {s.seconds:>6.1f} s  {' '.join(s.calls)}"
            )
    return scores


def _model(args: argparse.Namespace) -> Model:
    if args.api == "chat":
        from chat_model import ChatModel

        return ChatModel(args.model, args.base_url, args.api_key)
    return OpenAIModel(args.model, args.api_key, args.base_url)


def main() -> None:
    p = argparse.ArgumentParser(
        description="Run the three-tool task N times on one backend."
    )
    p.add_argument("--label", required=True, help="the backend's name in the results")
    p.add_argument("--api", choices=["responses", "chat"], default="responses")
    p.add_argument("--model", default=os.environ.get("AGENT_MODEL"))
    p.add_argument("--base-url", default=os.environ.get("AGENT_BASE_URL"))
    p.add_argument("--api-key", default=os.environ.get("AGENT_API_KEY", "local"))
    p.add_argument("--runs", type=int, default=20)
    p.add_argument("--run-timeout", type=float, default=600, help="seconds per run")
    p.add_argument(
        "--usd-in", type=float, default=0.0, help="USD per million input tokens"
    )
    p.add_argument(
        "--usd-out", type=float, default=0.0, help="USD per million output tokens"
    )
    p.add_argument(
        "--metrics", action="store_true", help="read vLLM's /metrics before and after"
    )
    args = p.parse_args()
    if not args.model:
        p.error("--model, or AGENT_MODEL, is required")
    if args.api == "chat" and not args.base_url:
        p.error("--base-url is required with --api chat")

    limits = Limits(
        run_timeout_s=args.run_timeout,
        usd_per_m_input=args.usd_in,
        usd_per_m_output=args.usd_out,
    )
    RESULTS.mkdir(exist_ok=True)
    log = RESULTS / f"{args.label}.jsonl"
    log.unlink(missing_ok=True)  # one file per backend: a rerun replaces it

    before = fetch_metrics(args.base_url) if args.metrics else {}
    scores = asyncio.run(bench(_model(args), args.runs, limits, log))
    after = fetch_metrics(args.base_url) if args.metrics else {}
    ttft = mean_between(before, after, "vllm:time_to_first_token_seconds")
    itl = mean_between(
        before,
        after,
        "vllm:inter_token_latency_seconds",
        "vllm:time_per_output_token_seconds",
    )

    row = summary_row(args.label, scores, ttft, itl)
    summary = RESULTS / "summary.md"
    if not summary.exists():
        summary.write_text(SUMMARY_HEADER + "\n")
    with summary.open("a") as f:
        f.write(row + "\n")
    cost = (
        sum(
            s.input_tokens * args.usd_in + s.output_tokens * args.usd_out
            for s in scores
        )
        / 1_000_000
    )
    print(f"\n{SUMMARY_HEADER}\n{row}")
    print(
        f"\n{args.label}: {args.model} via {args.api}, {datetime.now().astimezone():%Y-%m-%d %H:%M}; cost ${cost:.4f}"
    )


if __name__ == "__main__":
    main()
