# Weeks 8 and 9 · a minimal agent loop, its controls, and two backends

Built Wed 25 Nov (week 8). The controls were added Wed 2 Dec, and a Chat Completions adapter and a
benchmark Thu 3 Dec (week 9), on the same loop rather than a copy.

`run(task, tools, model, limits=Limits())` asks the model, runs the tools it requests (several at once),
sends each result back by call id, and stops when the model answers or a control stops it. Tool errors are
returned to the model as text, never raised.

| Control | Setting in `Limits` | What happens | `stopped_reason` |
| --- | --- | --- | --- |
| Step limit | `max_steps` | stops after that many model calls | `step_limit` |
| Tool-call budget | `max_tool_calls`, `max_calls_per_tool`, `max_parallel_calls` | the call is refused; the refusal goes back to the model as the tool's result | (the run carries on) |
| Timeouts | `tool_timeout_s`, `run_timeout_s` | a slow tool becomes an error result; a slow run stops | `timeout` |
| Token and cost budget | `max_tokens`, `max_cost_usd`, `usd_per_m_input`, `usd_per_m_output` | stops before running the tools of the reply that went over | `budget` |
| Loop detector | `repeat_limit`, `stale_steps` | stops on the same call repeated, or on steps that bring nothing new | `loop` |
| Kill switch | `kill_env` (`AGENT_KILL`), `kill_file` | checked before every step | `killed` |

Every stop writes one JSON line to the `agent` logger: the reason, steps, tool calls, refusals, tokens,
cost, the tool calls in progress, and the task's length (never its text).

The loop depends on a small `Model` protocol. `OpenAIModel` adapts the OpenAI Responses API (hosted, or
any server with a working `/v1/responses`, through `AGENT_BASE_URL`); `ChatModel` adapts Chat
Completions, for vLLM and Ollama. The tests use `FakeModel` from `fakes.py`, with scripted replies and no
network.

    set -a; source .env; set +a                          # AGENT_API_KEY, AGENT_MODEL
    uv run python labs/week08/agent_loop.py "What is 17 times 23?"
    AGENT_KILL=1 uv run python labs/week08/agent_loop.py  # stops before the first model call
    uv run pytest labs/week08                             # no key needed

    # the three-tool task 20 times on one backend; results in labs/week08/results/
    uv run python labs/week08/bench.py --label hosted --api responses --usd-in 0.10 --usd-out 0.50
    uv run python labs/week08/bench.py --label vllm-chat --api chat \
        --base-url http://localhost:8000/v1 --model mlx-community/Qwen3.8-27B-8bit --metrics

| File | What it holds |
| --- | --- |
| `agent_loop.py` | the loop, `call_tool`, the `Model` protocol and the OpenAI adapter |
| `controls.py` | `Limits` and the pieces the loop consults: `ToolBudget`, `over_budget`, `LoopDetector`, `kill_requested`, `log_stop` |
| `tools.py` | three toy tools: `calculator`, `lookup`, `flaky` |
| `chat_model.py` | `ChatModel`, and the translations between the loop's items and chat messages |
| `bench.py` | runs the task N times on one backend; counts malformed arguments, missing calls, wrong tools |
| `results/` | one `.jsonl` per backend (a line per run) and `summary.md` (a row per backend) |
| `fakes.py` | `FakeModel` and the helpers the tests share |
| `test_agent_loop.py` | the loop itself (6 tests) |
| `test_controls.py` | one or more tests per control, each with a model that misbehaves (23 tests) |
| `test_chat_model.py` | the adapter's translations, with no server (7 tests) |
| `test_bench.py` | how a run is judged, with scripted models (10 tests) |
