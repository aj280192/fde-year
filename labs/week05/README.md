# Agent task API

[![CI](https://github.com/aj280192/fde-year/actions/workflows/ci.yml/badge.svg)](https://github.com/aj280192/fde-year/actions/workflows/ci.yml)

An HTTP API for long-running AI agent work. A client gives the API a piece of work, such as *"diagnose
why the payments pods are crash-looping"*, and gets a task id back at once. The work runs in the
background; the client checks on it, cancels it, or retries it if it failed. Nothing is lost if the
client's connection drops. When the health RAG is configured, the same API also answers questions
from six public health guideline booklets, with citations, or says it can't find the answer.

Built in weeks 4 and 5 and deployed in week 8. It ran on **Google Cloud Run** (`asia-southeast1`), with
tasks stored in **Cloud SQL Postgres 17**, from 28 to 29 November 2026; the project was then deleted to
stop costs, and [DEPLOY.md](DEPLOY.md) recreates it. Every change passes lint, type-checking, tests on a
real Postgres and an image build in [CI](../../.github/workflows/ci.yml) before it reaches `main`.

- Design, in full: [DESIGN.md](DESIGN.md)
- Five decisions, in short: [DECISIONS.md](DECISIONS.md)
- Deploying to Google Cloud, and shutting it down: [DEPLOY.md](DEPLOY.md)
- A quick-start guide for API users: [notes/week04.md](../../notes/week04.md)

---

## The API at a glance

| Route | What it does | Key scope | Success |
| --- | --- | --- | --- |
| `POST /v1/tasks` | create a task; optional `Idempotency-Key` header | write | 202 |
| `GET /v1/tasks/{id}` | get one task | read | 200 |
| `GET /v1/tasks` | list your tasks, newest first, page by page | read | 200 |
| `POST /v1/tasks/{id}:cancel` | stop a task; cancelling twice is safe | write | 200 |
| `POST /v1/tasks/{id}:retry` | re-run a failed task, as a new task | write | 202 |
| `GET /v1/tasks/{id}/events` | the task's event stream (501 until there's a worker) | read | 200 |
| `POST /v1/ask` | answer from the health booklets as server-sent events (501 when the RAG isn't configured) | read | 200 |
| `GET /health` | liveness: no key needed, not in the schema | none | 200 |

Every request except `/health` sends `X-API-Key`. Every error has one JSON shape, with a stable
`reason` such as `TASK_NOT_FOUND` (DESIGN.md, section 8).

---

## Architecture

```mermaid
flowchart LR
    client["Client<br/>curl, the Streamlit page, a bot"] -->|"HTTPS + X-API-Key"| run

    subgraph gcp["Google Cloud, asia-southeast1"]
        run["Cloud Run: api<br/>FastAPI container<br/>0 to 2 instances"]
        sql[("Cloud SQL<br/>Postgres 17")]
        sm["Secret Manager<br/>key hash, database URL"]
        run -->|"Unix socket"| sql
        sm -.->|"environment variables at start"| run
    end

    gh["GitHub Actions<br/>lint, types, tests on Postgres, build"] -.->|"green checks gate main"| repo["main branch"]
    repo -.->|"gcloud run deploy --source ."| run
```

**Inside the container,** four layers, each depending only on the ones below it:

```mermaid
flowchart TB
    api["api/<br/>routes, API keys and scopes, one error shape, page tokens"]
    svc["services.py<br/>one function per use case: create, get, cancel, retry, list"]
    dom["domain/<br/>Task, its six states and allowed moves, idempotency rules"]
    port["repository.py<br/>TaskRepository protocol, in-memory store"]
    pg["db/<br/>Postgres store, SQLAlchemy models, Alembic migrations"]

    api --> svc
    svc --> dom
    svc --> port
    pg -.->|"implements"| port
```

- **`domain/`** holds the rules and knows nothing about HTTP or databases.
- **`services.py`** runs each use case: fetch, check against the current state, call the domain rule,
  save.
- **`api/`** turns HTTP into service calls, and domain errors into HTTP errors.
- **`db/`** is one implementation of the repository protocol; the in-memory store is the other, and
  the same tests run on both.

---

## Run it

### Postgres, the first time
One container named `pg` serves every database in the repository: `tasks` for the API, `tasks_test` for
the tests, and `health_rag` for the capstone. The image includes pgvector, which the health RAG needs.
```bash
docker run -d --name pg \
  -e POSTGRES_PASSWORD=dev \
  -p 5432:5432 \
  -v fde-pg:/var/lib/postgresql/data \
  pgvector/pgvector:pg17
docker exec pg psql -U postgres -c "CREATE DATABASE tasks;"
docker exec pg psql -U postgres -c "CREATE DATABASE tasks_test;"
```
- `-v fde-pg:...` keeps the data in a named Docker volume, so it survives the container being removed.
- `dev` is a local-only password; never use it anywhere else.
- After a restart of your machine, `docker start pg` is all it needs.
- The `tasks` schema comes from Alembic (below); `tasks_test`'s tables are created by the tests
  themselves (`conftest.py`).

### Locally
```bash
docker start pg                         # Postgres 17 with pgvector, container name "pg"
export DATABASE_URL=postgresql+psycopg://postgres:dev@localhost:5432/tasks
(cd labs/week05 && uv run alembic upgrade head)

(cd labs/week05 && uv run python -m api.auth)   # once: prints a new key and its hash
TASKS_API_KEY_HASH=<the hash> uv run python labs/week05/serve.py
```
The API is then at `http://localhost:8000`, with interactive docs at `/docs`. Without `DATABASE_URL`,
tasks are kept in memory and lost on restart.

### In Docker
```bash
docker build -t task-api:local .        # from the repository root
docker run --rm -p 8080:8080 \
  -e TASKS_API_KEY_HASH=<the hash> \
  -e DATABASE_URL=postgresql+psycopg://postgres:dev@host.docker.internal:5432/tasks \
  task-api:local
curl -s localhost:8080/health
```
The image holds only the API's dependencies and runs as a non-root user. `host.docker.internal` is how
a container reaches Postgres on the host on Docker Desktop.

### Tests
```bash
export TEST_DATABASE_URL=postgresql+psycopg://postgres:dev@localhost:5432/tasks_test
uv run pytest labs/week05 -q            # every repository and service test runs on memory and Postgres
uv run pytest labs/week05 --cov=labs/week05 --cov-report=term-missing -q
```

### On Google Cloud Run
**[DEPLOY.md](DEPLOY.md)** has every step: the project, billing and a budget alert; a Cloud SQL Postgres
17 instance and its database; migrations through the Cloud SQL Auth Proxy; a new API key; two secrets in
Secret Manager; a service account that can only connect to the database and read those secrets; the
deploy; checks; deploying a change and rotating the key; troubleshooting; and **shutting it all down**
(pause, remove, or delete the project).

The deploy itself, from the repository root once that setup exists:
```bash
gcloud run deploy api \
  --source . \
  --region asia-southeast1 \
  --service-account "$SA_EMAIL" \
  --add-cloudsql-instances "$CONN" \
  --set-secrets "TASKS_API_KEY_HASH=tasks-api-key-hash:latest,DATABASE_URL=database-url:latest" \
  --port 8080 --cpu 1 --memory 512Mi \
  --min-instances 0 --max-instances 2 \
  --allow-unauthenticated
```
`--allow-unauthenticated` lets requests reach the service; the API itself still refuses every route
except `/health` without a valid key. `--max-instances 2` caps the cost. Cloud SQL charges every hour it
runs, so stop or delete it when you're done (DEPLOY.md, "Shutting it down").

---

## Five decisions

1. **A task is an asynchronous resource:** create returns 202 at once and the client polls, because
   agent work takes minutes and connections drop.
2. **`failed` is final; a retry is a new task,** so a task's history is never rewritten and an action
   is never repeated without the client choosing to.
3. **Storage behind a protocol, with one test suite run on memory and Postgres,** so the fake is proven
   to behave like the real store.
4. **Hashed API keys with read and write scopes; another key's task is 404, not 403,** so a task's
   existence never leaks.
5. **Cloud Run, Cloud SQL and Secret Manager, with cost capped by design:** 0 to 2 instances, no
   secrets in the image, a least-privilege service account; a cold start and no database backups are
   the accepted trade-offs for a demo.

Each in full, with alternatives and consequences: [DECISIONS.md](DECISIONS.md).

---

## Schema

```mermaid
erDiagram
    tenants ||--o{ tasks : owns
    tenants ||--o{ idempotency_keys : owns
    tasks ||--o{ idempotency_keys : "created by"
    tasks ||--o{ runs : "attempted by"
    runs ||--o{ tool_calls : makes
```

## Asking questions (`POST /v1/ask`, added 14 Nov)

`POST /v1/ask` answers a question from the health booklets in `capstones/05-health-rag`: an `answer`
event, a `citations` event and a `sources` event, or an `abstain` event with the reason and the
`sources` it searched, then `done`. The whole answer is checked before any of it is sent (DESIGN.md,
section 14, row 19). It needs the capstone's database and Ollama, so it runs locally only; the deployed
image doesn't include the RAG and answers 501.

    export HEALTH_RAG_DATABASE_URL=postgresql://postgres:dev@localhost:5432/health_rag
    TASKS_API_KEY_HASH=<hash> uv run python labs/week05/serve.py
    curl -sN -X POST localhost:8000/v1/ask -H "X-API-Key: <key>" -H "Content-Type: application/json" \
      -d '{"question": "How should specimens be collected for suspected anthrax?"}'

The Streamlit demo page for it is `capstones/05-health-rag/demo_page.py`.

## A lost update, then prevented with `FOR UPDATE`

A user cancels a running task (session A) while a worker marks it succeeded (session B). Both read
the state first, as `services.cancel_task` does.

| | Without a lock | With `SELECT … FOR UPDATE` |
| --- | --- | --- |
| A reads | `running` | `running`, and locks the row |
| B reads | `running` | **waits** for A's lock (about 1 s in the demo) |
| A writes `cancelled`, commits | ✓ | ✓, and the lock is released |
| B | writes `succeeded` on stale information, commits | its read returns `cancelled`; `cancelled → succeeded` is illegal, so it refuses |
| **Final state** | **`succeeded`: the cancel is lost, and the task made an illegal move** | **`cancelled`: correct** |

**What this means:** `FOR UPDATE` locks the row from the read until the commit, so a second
transaction's read waits and then sees the new value. The lock only helps if the read, the check
and the write are **one transaction**. In the API today they aren't: the service reads and checks
(`get_task`, `task.cancel`), and `save` writes, in separate transactions. Locking inside `save`
alone would not prevent this. The fix to choose (DESIGN.md section 14, row 6):

- a conditional update: `UPDATE tasks SET … WHERE id = :id AND state = :expected`, where zero rows
  updated means someone else changed the task first (compare-and-set; holds no lock between calls)
- or a unit of work that keeps one transaction across the whole service call (*Architecture
  Patterns* ch. 6)

## Claiming a task: `FOR UPDATE SKIP LOCKED`

`claim.sql` is the query a worker runs to take one queued task. In `claim_demo.py`, two workers
claim at the same moment, without committing: worker 1 gets `t_q1`, worker 2 **skips the locked
row** and gets `t_q2`, and neither waits. After both commit, `t_q1` and `t_q2` are `running` and
`t_q3` is still `queued`. Without `SKIP LOCKED`, worker 2 would wait for worker 1 to finish;
without `FOR UPDATE`, both could take `t_q1`.

```bash
export TEST_DATABASE_URL=postgresql+psycopg://postgres:dev@localhost:5432/tasks_test
cd labs/week05
uv run python race_demo.py
uv run python claim_demo.py
```

Both use the **test** database only: `claim_demo.py` empties it first.

## Results

### One million tasks, two slow queries

1,000,000 tasks across 50 tenants (20,000 each; 90% finished, 10% active), after `VACUUM ANALYZE`.
Postgres 17 in Docker. Times are Execution Time from `EXPLAIN (ANALYZE, BUFFERS)`.

| Query | Before | After | Faster | Pages read | Index | Plan before → after |
| --- | --- | --- | --- | --- | --- | --- |
| A tenant's newest 20 tasks (the list endpoint) | 28.2 ms | 0.12 ms | 235× | 13,157 → 25 | `(tenant_id, created_at, id)` | Parallel Seq Scan + top-N heapsort → `Index Scan Backward`, no sort |
| Active tasks by state, one tenant | 28.6 ms | 0.69 ms | 42× | 13,141 → 5 | partial: `(tenant_id, state) WHERE state IN ('queued', 'running', 'waiting_for_input')` | Parallel Seq Scan + sort → `Index Only Scan`, 0 heap fetches |

Index sizes: the partial index is **744 kB**; the full composite index is **55 MB**, 74 times larger.

**What I noticed:**
- Before the indexes, both queries read the whole table (about 13,000 pages) to return 20 rows or 3 counts.
  Every page was already in memory (`shared hit`, no `read`), so 28 ms is the *best* case;
  reading from disk would be far slower.
- The planner's estimates were close (about 20,300 rows estimated for tenant_07, 20,000 actual),
  because `ANALYZE` had run. Bad estimates weren't the problem; the missing index was.
- The partial index holds only active tasks, about 10% of rows, so it's tiny, and it answers the count
  from the index alone. `Heap Fetches: 0` means `VACUUM` had marked the pages all-visible, so the table
  was never touched.
- The composite index is the one the initial migration already creates. This lab is the evidence for it.
  The partial index isn't in a migration yet: that's a second Alembic revision (follow-up).