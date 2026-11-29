# Week 8 · 23 to 29 November 2026 · Test, ship and review

## Tue 24 and Wed 25 Nov · pytest
### Coverage before, 25 Nov (B1)

`uv run pytest labs/week05 --cov=labs/week05 --cov-report=term-missing -q`: 272 passed in 2.2 s, on
both stores (memory and Postgres). Test files, `conftest.py` and the demo scripts are left out of the
measurement (`[tool.coverage.run] omit` in `pyproject.toml`).

| Area | Statements | Covered | Not covered |
| --- | --- | --- | --- |
| `services.py` | 57 | **100%** | — |
| `domain/` (task, errors, idempotency) | 69 | **100%** | — |
| `repository.py` (protocol and in-memory store) | 40 | **100%** | — |
| `db/` (models, engine, Postgres repository) | 121 | 98% | `db/repository.py` lines 51, 139 |
| `api/` | 269 | 96% | `auth.py` 21, 25–29; `errors.py` 47–48, 162, 215–216; `app.py` 38 |
| `serve.py` | 31 | **0%** | the whole file |
| **Total** | **587** | **93%** | 44 lines, 31 of them in `serve.py` |

**What it means:**
- The service layer and the domain were already at 100%, above the plan's 80% target.
- Without `serve.py`, the rest is at 98% (13 missed lines out of 556).
- **`serve.py` is the gap:** it holds the RAG-to-API conversion that hid Saturday's `sorted()` bug.
- B8 and B9 weren't needed: both idempotency paths were already covered.
- **Truncate, not rollback:** the suite runs in 2.2 s and the slowest fixture setup is 0.04 s, so
  rolling back would gain almost nothing. Recorded in DESIGN.md.

### Coverage after (B12)

`uv run pytest labs/week05 --cov=labs/week05 --cov-report=term-missing -q -rs`: 285 passed in 2.3 s,
none skipped, on both stores.

| Area | Before | After | Change |
| --- | --- | --- | --- |
| `services.py` | 100% | 100% | — |
| `domain/` | 100% | 100% | — |
| `db/repository.py` | 97% | 97% | — |
| `api/auth.py` | 72% | 72% | not tested yet (lines 21, 25–29) |
| `rag_adapter.py` | — | **100%** (8 statements) | new: the conversion moved out of `serve.py` |
| `serve.py` | 0% | 0% | expected: what's left only starts the server and loads the models |
| **Total** | 93% (587 statements) | **93%** (595 statements) | — |
| Application code without `serve.py` | 98% | 98% | — |
| Tests run | 272 | **285** | +13 |

**What changed, and what didn't:**
- The number barely moved, and that's the honest result: coverage was already high. Today's value
  was in *what* got tested. The RAG-to-API conversion that hid Saturday's `sorted()` bug now has its
  own tests, and I watched the first one fail on the broken version.
- The 13 new runs come from the table-driven create-error test and the adapter tests, each on both
  stores where the repository is involved.
- `serve.py` stays at 0% on purpose. Testing it would mean starting the server and loading the
  embedding and reranking models, and that belongs in an end-to-end check, not in unit tests.
- **Lesson from a mistaken run:** in a new terminal without `TEST_DATABASE_URL`, 96 tests were
  silently skipped and the total fell to 86%, with nothing red on screen. A skipped test is not a
  passed test. Run with `-rs`, and make Postgres required in CI (Thursday).

## Wed 25 Nov · Agent loop

### What I built
`labs/week08/agent_loop.py`: `run(task, tools, model, max_steps=8)`, with no framework. Each step sends
the conversation and the tool descriptions to the model. If the model asks for tools, the loop runs
them all at once and sends each result back by its `call_id`; if it answers, the loop returns. At
`max_steps` it stops with `stopped_reason="step_limit"` and no answer, so it can never run forever.
That's control 1 of the 15 agent controls.

Three toy tools in `tools.py`: `calculator` (four operations, never `eval`), `lookup` (a small dict of
facts) and `flaky` (fails half the time). A tool that fails, an unknown tool name and wrong arguments
all come back to the model as error text; the loop never crashes on them.

### The design choice that mattered
The loop doesn't call the OpenAI SDK. It depends on a small `Model` protocol of my own (`complete(items,
tools) -> Reply`). `OpenAIModel` adapts the real API to it, and `FakeModel` returns scripted replies for
tests. Same idea as the repository in *Architecture Patterns* ch. 2 and 3: the tests need no network
and no key, and changing provider means writing one adapter, not touching the loop.

### What changed while building it
- **Chat Completions → Responses API.** My first plan used Chat Completions. OpenAI's function-calling
  guide now leads with the Responses API, and its newest models need it for tool calling.
- **The tool schema is flat:** `{"type": "function", "name", "description", "parameters", "strict"}`,
  not the nested `"function": {...}` shape. My first version was wrong here, and the API told me.
- **The model's own output goes back unchanged, before the results.** The API needs its
  `function_call` items, and any reasoning items, back before it accepts the `function_call_output`
  items. So `Reply` carries the raw `output_items`, and the loop replays them without looking inside.
- **`strict: true`** makes the model's arguments follow the schema exactly, which needs every
  property in `required` and `additionalProperties: false`.

### Tests (no network, no key)
`env -u AGENT_API_KEY uv run pytest labs/week08`: 6 passed.
- answers on step 2 after one tool call, and sends its own call back first
- the step limit stops a model that never answers, after exactly `max_steps` model calls
- two tool calls in one reply, both results matched by `call_id`
- a failing tool, an unknown tool and wrong arguments each come back as error text

### The real model (C9)
Model: gpt-6-luna (small, on a personal key with a spending limit)

| Task | Steps | What happened | Tokens in / out |
| --- | --- | --- | --- |
| "What is 17 times 23, and what is the capital of France?" | 2 | **Parallel calls:** `calculator` and `lookup` requested in **one** reply, run together, both results sent back by `call_id`; then the answer "17 × 23 = 391, and the capital of France is Paris." | 426 / 77 |
| "Use the flaky tool to echo hello, retrying if it fails." (run 1) | 2 | `flaky` succeeded first time; answered "hello" | 380 / 23 |
| The same task (run 2) | 3 | `flaky` failed with `TimeoutError`; the error came back **as text**, the model **retried** on its own with a new call, the retry succeeded, then it answered | 628 / 41 |

**What I learned from the runs:**
- **The model chose parallel calls by itself** when the two questions didn't depend on each other.
  One step instead of two saves a full model round trip.
- **Returning errors as text works:** the loop didn't crash, and the model read the error and retried,
  because the tool's description said retrying may help. The description is part of the interface.
- **Every step resends the whole conversation,** so cost grows with steps: one extra step (the retry)
  took input from 380 to 628 tokens, about 65 percent more for the same task. That's why the token
  budget (control 3) is next week's work, and why the step limit also caps cost.
- **The final answer to the flaky task was just "hello":** correct, but it didn't say it had needed a
  retry. For an operations agent I'd want the answer to mention what failed along the way; that's a
  prompt or a trace question for Phase 2.
  
### What the step limit protects against
A model that keeps calling tools without converging, for example retrying a broken tool forever,
would cost money and time with no answer. The limit caps the number of model calls, so the worst case
is known in advance, and the result says plainly that it stopped because of the limit rather than
pretending to have answered.

## Thu 26 Nov · Container and pipeline

### The app, made ready for a container
- **Postgres when `DATABASE_URL` is set**, memory otherwise. Before this, `serve.py` always used the
  in-memory store, so every restart lost every task. A task now survives a restart, locally and in
  the container.
- **`GET /healthz`** (renamed `/health` on 29 Nov, see Saturday): no key, not in the schema, and it doesn't check the database. A liveness check
  that failed whenever Postgres was slow would make the platform restart a healthy container;
  checking dependencies is a readiness check, for later.
- **Dependency groups:** `sentence-transformers` (and with it PyTorch), Streamlit, the OpenAI SDK and
  openpyxl moved out of the core dependencies into `rag`, `demo`, `agent` and `data` groups. My
  machine still installs everything by default; the image installs only the core. It works because
  `serve.py` imports the RAG packages only when `HEALTH_RAG_DATABASE_URL` is set.

### The image
- Multi-stage: uv builds the environment in the first stage, and only `.venv` and `labs/week05` reach
  the second. uv is pinned to a version, never `latest`.
- `import torch` fails inside it, which proves PyTorch stayed out. (The size wasn't recorded.)
- Runs as a user called `app`, not root: someone who breaks into the app isn't root in the container.
- Listens on `0.0.0.0:8080`. `127.0.0.1` inside a container is reachable only from inside it; 8080
  is Cloud Run's default.
- No secrets in the image: the key hash and the database URL are given when the container starts.
- `.dockerignore` keeps `.env`, `.venv`, `.git`, notes and the booklet data out of the build.

### The pipeline
Four jobs on every pull request and every push to `main`: `lint`, `typecheck`, `test` (on a real
Postgres service, with `-rs` to show nothing was skipped) and `build`, which waits for the other three.
Actions are pinned to commit hashes, and the workflow can only read the repository.

| Run | What | Result | Time |
| --- | --- | --- | --- |
| 1 | first pull request | failed | 2m 18s |
| 2 | first fix | failed | 1m 19s |
| 3 | second fix | passed | 1m 55s |
| 5 | merge to `main` | passed | 2m 25s |

**Failed in CI, passed locally:** pyright couldn't find the week 2 `toolkit` package, and ruff sorted
its imports differently. On my laptop it resolved because it was installed in my local environment;
CI starts from a clean checkout. The fix was to tell both tools where it lives
(`labs/week02/toolkit/src` in pyright's `extraPaths` and ruff's `src`). That's the point of CI: it
catches what only works on my machine.

### The rule for `main`
`main` takes changes only through a pull request with all four checks green, and the rule applies to
me too. Every change now goes branch → pull request → green checks → squash merge.

### Next
- Wed 2 Dec: the other controls on this loop: a tool-call budget, a token budget, loop detection and
  an approval gate for risky tools.
- A Chat Completions adapter, so the same loop runs on a local Qwen through Ollama or vLLM.

## Fri 27 Nov · Reps and *AI Engineering* ch. 5

- **Reps:** Invert Binary Tree (LC 226) and Maximum Depth of Binary Tree (LC 104), both solved aided
  in 10 minutes each, O(n) time and O(h) space. What I needed to look up: how recursion on a tree
  works and the binary tree basics. Trees are new; they come back in the Friday reps.
- **The two redos (LC 3 and LC 1280) weren't done.** Moved to Fri 4 Dec.
- **Reading:** *AI Engineering* ch. 5, prompt engineering, written up in
  `notes/reading/ai-engineering-ch05.md`, with my own `rag.py` prompt mapped to the chapter. The
  finding that matters for next week: the RAG prompt doesn't mark the retrieved paragraphs as
  untrusted data, and the agent loop sends tool results straight back to the model. Indirect prompt
  injection is the attack to design against on Wed 2 Dec.

## Sat 28 and Sun 29 Nov · Deploy to Google Cloud

### What's running
- **Cloud Run** service `api` in `asia-southeast1`, from 0 to 2 instances. The maximum is the real cost
  cap; the budget alert only notifies.
- **Cloud SQL Postgres 17**, the same major version as my local container: the smallest shared-core
  tier, one zone, no backups. Fine for a demo, not for production. Migrations run from my laptop
  through the Cloud SQL Auth Proxy.
- **Secret Manager** holds the API key hash and the database URL, which Cloud Run passes in as
  environment variables at start. The deployed service has its own key, not my local one.
- **A service account** that can do two things only: connect to Cloud SQL, and read those two secrets.
- **The checks from outside all passed:** `/health` answers without a key, a request without a key gets
  401, a task is created and read back, `/v1/ask` answers 501 (the RAG isn't in this image, by design),
  and a task survives a new revision, so it really is in Cloud SQL.
- The full setup, and how to shut it down, is in `labs/week05/DEPLOY.md`; the five decisions behind
  the service are in `labs/week05/DECISIONS.md`, and its README now explains it with two diagrams.

### Two things that worked locally and failed in the cloud
1. **`--mount option requires BuildKit`.** `gcloud run deploy --source .` builds with Cloud Build's
   default builder, which is Docker's legacy builder. My laptop and GitHub Actions use BuildKit, so the
   Dockerfile's cache and bind mounts worked there and nowhere else. Fix: a plain `COPY` of
   `pyproject.toml` and `uv.lock` before `uv sync`, proven with `DOCKER_BUILDKIT=0 docker build`, which
   uses the same builder as the cloud. **Lesson:** test the build with the builder production uses.
2. **`/healthz` returned Google's own HTML 404.** Cloud Run reserves some paths ending in `z`, and
   recommends avoiding all of them, so the request never reached my container. The clue was the page
   itself: my API's errors are JSON in one shape, and this was Google's "That's an error" page.
   Renamed to `/health`. **Lesson:** when an error doesn't look like your own error, it didn't come
   from your code.

### What I'd change for production
Automated backups and a regional database; a readiness check that does test the database, beside the
liveness check that doesn't; migrations run by the pipeline instead of by hand; `min-instances 1` if
cold starts matter; and the deploy run from CI after the checks pass, instead of from my laptop.

## Sun 29 Nov · Gate 1

| Gate 1 item | Evidence | Result |
| --- | --- | --- |
| The service is live at a URL | the checks from outside, above | **pass** |
| The pipeline is green | the latest run on `main`; the README badge | **pass** |
| The README explains the design | `labs/week05/README.md`: what it is, two diagrams, how to run and deploy it, five decisions | **pass** |
| The agent loop is tested with a fake model | `env -u AGENT_API_KEY uv run pytest labs/week08`: 6 passed, no key, no network | **pass** |

**Gate 1 is met. Phase 2 starts on Mon 30 Nov.**

---

## Weekly note: week 8, 23 to 29 November 2026

### What I built
- **Tests that measure something:** coverage before and after (93% total, the services and the domain
  at 100%), a table-driven test for every create error, and a test for the RAG-to-API conversion that
  hid last week's `sorted()` bug, which I watched fail on the broken version first.
- **An agent loop with no framework,** tested with a fake model and run against a real one: parallel
  tool calls, errors returned as text, and a step limit.
- **A container and a pipeline:** a multi-stage image with only the API's dependencies and a non-root
  user; four CI jobs on every pull request, with tests on a real Postgres; `main` protected.
- **A deployed service** on Cloud Run, Cloud SQL and Secret Manager, with its README, five decisions and
  a deploy-and-shutdown guide.
- **Two reading notes:** *Architecture Patterns* ch. 1 to 4 compared with my own design, and
  *AI Engineering* ch. 5 with my RAG prompt as the worked example.

### What broke
- **pyright strict and untyped items:** the agent loop's messages were `Any`, and fourteen errors came
  from one cause. Fixed by typing them once, at the border, with one helper.
- **CI found what only worked on my machine:** the week 2 toolkit resolved locally because it was
  installed in my environment, and not in a clean checkout.
- **My local `main` diverged from GitHub's** after I committed on `main` before branching. Since then,
  every change starts with a branch, and `git pull` only fast-forwards.
- **The cloud:** BuildKit-only Dockerfile features, and a reserved URL path. Both above.

### What I'd tell a customer
The task API is live on Google Cloud: it accepts long-running agent work, keeps every task safe in a
managed Postgres, and only answers callers with a valid key. It's a demo deployment, built to cost
almost nothing when idle; before real use it needs backups, monitoring, and a worker that actually runs
the tasks.

### What's next
Phase 2, agents and MCP. Week 9: the controls layer on this week's loop, the same loop on an open model,
and the start of Capstone 1, an operations agent on a local Kubernetes cluster.

---

## Phase 1 review · weeks 1 to 8

### Gate 1
Met: all four items pass (above).

### Where I stand against week 1
Re-scored in `notes/week01.md` under "Re-scored 29 Nov 2026". 9 of the 16 items I had never touched are
now built, in full or in part. Of my three weakest areas, RAG is no longer a weakness; production AI
systems and agents moved from "never" to "built and measured", but not yet to "run for someone else".

### The market
Ten Singapore postings read on 29 Nov 2026, against the 13 read on 19 Nov:

| Requirement | 19 Nov (of 13) | 29 Nov (of 10) |
| --- | --- | --- |
| Agents | 13 | 8 |
| RAG | 12 | 8 |
| Python | 10 | not countable* |
| Evaluation | 6 | 4 |
| Monitoring, observability | 6 | 3 |
| Docker, Kubernetes, CI, cloud | 6 | 6 |
| Fine-tuning | 5 | 2 |
| Guardrails, governance | 4 | 3 |
| TypeScript | 3 (as an option) | 0 |
| **New:** inference and serving | — | 3 |
| **New:** MCP | — | 1 |
| **New:** customer-facing, forward deployed | — | 2 |

\* Most of today's postings were read through job-board summaries that cut the requirements list, so
Python appears in only one of the texts I could read. It isn't evidence that Python matters less.

**What it means:**
- **Nothing moved enough to change the plan.** Agents and RAG still lead, cloud and deployment held at
  six, and no posting asked for TypeScript, which supports dropping it on 19 Nov.
- **Evaluation and governance keep appearing in the senior roles**, one of them built entirely around
  evaluating tool-using agents against AI governance frameworks. That's Phase 3, and I have the least
  evidence for it today.
- **The two FDE postings ask for 7 or more years and presales or customer advisory work,** on top of
  the engineering. The engineering evidence is now growing; the customer-facing evidence is Phase 5's
  job.

The ten postings, with links, are saved in my private folder.

### Open items: decisions
| Item | Decision |
| --- | --- |
| The 90-second recording (week 7) | **dropped**: the demo page and `demo_outputs.md` show the same thing; a video can be made when an application asks for one |
| The non-engineer test (week 7) | **dropped** at the review, to start week 9 clear; the Capstone 4 customer work in Phase 5 tests the same skill properly |
| The colleague's reply to the API quick-start guide | **dropped**: not waiting on it; the guide was rewritten with real responses on 23 Nov regardless |
| The partial index `ix_tasks_active` as an Alembic migration | **moved to week 27**, the data-at-scale session, where migrations and indexes are the topic |
| Marking the RAG's sources as untrusted data in its prompt | **moved to Wed 2 Dec**, beside the agent's injection defence |
| The LC 3 and LC 1280 redos | **moved to Fri 4 Dec** |
| The read-then-write race (DESIGN.md row 6) | **planned for Phase 2**, before a worker exists; it's in the design log |
| An idempotency key and a back-link for `:retry` | **dropped for now**; recorded in DESIGN.md as a known limit |
| Citation precision and the prompt change from the ch. 5 note | **moved to Phase 3**, with the RAG evaluation |

### One change for Phase 2
Commit and push every day, through a pull request. This week, several days' work arrived on GitHub at
once, my local `main` diverged, and plans had to be made from memory instead of from what was really
on GitHub.