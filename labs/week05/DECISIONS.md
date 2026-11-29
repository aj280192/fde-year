# Agent task API · five decisions

The short version of the choices behind this service: what I chose, what I rejected, and what it costs.
The full reasoning, and every smaller decision, is in [DESIGN.md](DESIGN.md), section 14.

---

## 1 · A task is an asynchronous resource

**Context:** an agent can take minutes to finish a piece of work, may pause to ask the user a question,
and may be cancelled. Over that time, the client's connection can drop.

**Decision:** `POST /v1/tasks` returns **202 Accepted** at once, with the task's id and state `queued`.
The work runs in the background; the client checks on it with `GET /v1/tasks/{id}` and can stop it
with `POST /v1/tasks/{id}:cancel`. A task moves through six states, with the allowed moves written down
as a table and enforced by `can_transition`.

**Alternatives:** a synchronous `POST` that holds the connection until the agent finishes, which fails
on any timeout or dropped connection and leaves the client unsure whether the work happened; or a
webhook, which needs the client to run a public endpoint.

**Consequences:** clients must poll (the events stream exists as a route but answers 501 until there's
a worker). In return, nothing is lost when a connection drops, and every task has a durable record a
client can come back to.

---

## 2 · `failed` is final; a retry is a new task

**Context:** a failed task may already have acted in the world, for example restarted a pod, before it
failed. Moving it back to `queued` would rewrite its history and could repeat an unsafe action without
anyone deciding to.

**Decision:** `failed`, `succeeded` and `cancelled` are terminal: nothing leaves them.
`POST /v1/tasks/{id}:retry` creates a **new** queued task with the same input and owner, and leaves the
failed one unchanged. Only a failed task can be retried (otherwise 409 `TASK_NOT_FAILED`), and the
server never retries on its own.

**Alternatives:** setting the failed task back to `queued` with an attempts counter, which breaks the
state machine and needs a schema change; or automatic retries on the server.

**Consequences:** the record of what happened is never overwritten, and the client chooses whether to
retry. Not yet built: an idempotency key for retry (calling it twice makes two tasks) and a link from
the new task back to the failed one.

---

## 3 · Storage behind a protocol, with one test suite for every implementation

**Context:** the API started with dicts in memory and needed Postgres without rewriting the routes or
the rules, and with tests that stay fast.

**Decision:** the services depend on a `TaskRepository` protocol with six methods, each needed by a
service. There are two implementations, in memory and Postgres, and the `repo` fixture runs **every**
repository and service test on **both**. The domain (`domain/`) imports nothing from the API or the
database, and an architecture test enforces it.

**Alternatives:** routes calling SQLAlchemy directly (every route changes when storage changes, and
every test needs a database); or mocks of the database (the tests then check calls, not behaviour,
and can't prove the real store behaves like the fake).

**Consequences:** swapping storage was one new file, and the in-memory store is **proven** to behave
like Postgres. The cost: each repository method commits its own transaction, so a read in the service
and the write in `save` aren't atomic. That's the cancel-against-success race in DESIGN.md (row 6),
to fix with a conditional update or a unit of work before a worker exists.

---

## 4 · Hashed API keys with scopes, and someone else's task is "not found"

**Context:** the API is on the internet, so every call must say who is calling, and one client must
never see, or even learn of, another's tasks.

**Decision:** keys are `sk_` plus 32 random bytes, and only their **SHA-256 hash** is stored. Each key
has scopes: `tasks:read` (get, list, events, ask) and `tasks:write` (create, cancel, retry). Ownership
is checked in the repository, and another key's task answers **404**, not 403.

**Alternatives:** bcrypt or another slow hash (designed for weak human passwords; a 256-bit random key
can't be guessed, so a fast hash is right); 403 for another owner's task (confirms the id exists, which
leaks information); OAuth (more than a single-team service needs today).

**Consequences:** a copy of the stored hashes can't call the API, and a leaked read-only key can't
start or stop work. Not yet built: adding or revoking keys while the service runs (keys are passed in
at start-up).

---

## 5 · Cloud Run, Cloud SQL and Secret Manager, with cost capped by design

**Context:** the service needed to be live on the internet for a demo, cheaply, with no secrets in
the image or the repository.

**Decision:**
- **Cloud Run** runs the container, scaling from **0 to 2 instances**. The maximum is the real cost
  cap; a budget alert only notifies.
- **Cloud SQL Postgres 17**, the same major version as the local container, on the smallest
  shared-core tier, in one zone, **without backups**.
- **Secret Manager** holds the key hash and the database URL; Cloud Run passes them in as
  environment variables at start.
- A **service account** that can do only two things: connect to Cloud SQL, and read those two secrets.
- The image is built from a multi-stage Dockerfile that installs only the API's dependencies (no
  PyTorch, no Streamlit), runs as a non-root user, and uses no BuildKit-only features, because Cloud
  Build's default builder doesn't support them.
- Migrations run **by hand** through the Cloud SQL Auth Proxy, not when a container starts.

**Alternatives:** a VM (pays while idle, and I'd patch it); GKE (far more to run than one service
needs); secrets as plain environment variables in the deploy command (they end up in shell history and
the service's configuration).

**Consequences:** it costs almost nothing when idle, and nothing secret is in git or the image. The
trade-offs are explicit: a cold start of a few seconds after idle; a database with no backups and no
standby, fine for a demo, not for production; and migrations as a manual step. **Two lessons from the
deploy:** Cloud Run reserves URL paths ending in `z`, so the health route is `/health`, not `/healthz`;
and a Dockerfile must be tested with the builder production uses.