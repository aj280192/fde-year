# Deploying the task API to Google Cloud, and shutting it down

How to run this API on **Google Cloud Run** with a managed **Cloud SQL Postgres** database, its secrets in
**Secret Manager**, and its cost capped. Then how to pause it, remove it, or delete everything.

It was deployed this way from 28 to 29 November 2026, then the project was deleted to stop costs. Every
command below is what that deployment used, with the two problems it hit fixed in the code
(see [Lessons from the first deploy](#lessons-from-the-first-deploy)).

**What you'll end up with:**
```text
Client ──HTTPS + X-API-Key──► Cloud Run "api" (0 to 2 containers)
                                  │  Unix socket
                                  ▼
                              Cloud SQL "tasks-pg" (Postgres 17)
Secret Manager ── key hash, database URL ──► Cloud Run, as environment variables at start
```

**Time:** about an hour the first time, most of it waiting for Cloud SQL and the first build.
**Cost:** Cloud SQL charges **every hour the instance exists**, used or not. Cloud Run at zero instances
costs nothing. Check current prices for the Cloud SQL tier below before you start, and follow
[Shutting it down](#shutting-it-down) when you're finished.

---

## Contents
1. [Before you start](#1--before-you-start)
2. [The project, billing and a budget alert](#2--the-project-billing-and-a-budget-alert)
3. [The database: Cloud SQL Postgres](#3--the-database-cloud-sql-postgres)
4. [Migrations, through the Cloud SQL Auth Proxy](#4--migrations-through-the-cloud-sql-auth-proxy)
5. [An API key, the secrets, and a service account](#5--an-api-key-the-secrets-and-a-service-account)
6. [Deploy to Cloud Run](#6--deploy-to-cloud-run)
7. [Check it works](#7--check-it-works)
8. [Deploying a change](#8--deploying-a-change)
9. [Troubleshooting](#9--troubleshooting)
10. [Shutting it down](#shutting-it-down)

---

## 1 · Before you start

**Tools on your machine:**
```bash
gcloud --version                 # Google Cloud CLI: https://cloud.google.com/sdk/docs/install
brew install cloud-sql-proxy     # for running migrations against Cloud SQL
uv --version                     # to run Alembic and generate the API key
```

**A Google account and a card that are yours,** not an employer's.

**Names used throughout.** Set them once per terminal session; choose your own project id:
```bash
export PROJECT_ID=fde-year-<something-unique>   # lowercase letters, digits, hyphens; unique across Google Cloud
export REGION=asia-southeast1                   # Singapore
export INSTANCE=tasks-pg                        # the Cloud SQL instance
export SA=task-api                              # the service account Cloud Run runs as
```

**The rules this setup follows:**
- **A budget alert before anything that costs money.** It only notifies you; it doesn't stop spending.
  The real caps are the smallest database tier, a maximum of two containers, and shutting down.
- **No secret in shell history, git or the image.** Secrets are typed at a hidden prompt (`read -s`) and
  piped into Secret Manager. The raw API key lives in your password manager.
- **Least privilege:** the service runs as its own service account, which can connect to the database
  and read two secrets, nothing else.

---

## 2 · The project, billing and a budget alert

### 2.1 · Sign in and create the project
```bash
gcloud auth login
gcloud projects create "$PROJECT_ID" --name="fde-year"
gcloud config set project "$PROJECT_ID"
gcloud config set run/region "$REGION"
```
A project of its own keeps everything for this service in one place, with one bill, and lets you delete
all of it with one command.

### 2.2 · Link a billing account
```bash
gcloud billing accounts list                    # copy the ACCOUNT_ID
export BILLING=<ACCOUNT_ID>
gcloud billing projects link "$PROJECT_ID" --billing-account="$BILLING"
gcloud billing projects describe "$PROJECT_ID"  # billingEnabled: true
```
No billing account yet? Create one in the console under **Billing**, then come back.

### 2.3 · A budget alert, first
Console: **Billing → Budgets & alerts → Create budget**. Scope it to this project, set a small monthly
amount, and add alert thresholds at 25%, 50%, 90% and 100% of actual spend, emailed to you.

Or from the command line (in your billing account's currency):
```bash
gcloud billing budgets create \
  --billing-account="$BILLING" \
  --display-name="fde-year monthly" \
  --budget-amount=20USD \
  --filter-projects="projects/$PROJECT_ID" \
  --threshold-rule=percent=0.25 --threshold-rule=percent=0.5 \
  --threshold-rule=percent=0.9 --threshold-rule=percent=1.0
```

### 2.4 · Turn on the APIs
```bash
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  sqladmin.googleapis.com
```
| API | Used for |
| --- | --- |
| Cloud Run | running the container |
| Cloud Build | building the image from the repository's `Dockerfile` |
| Artifact Registry | storing the built images |
| Secret Manager | the API key hash and the database URL |
| Cloud SQL Admin | the managed Postgres |

---

## 3 · The database: Cloud SQL Postgres

### 3.1 · Create the instance
```bash
gcloud sql instances create "$INSTANCE" \
  --database-version=POSTGRES_17 \
  --edition=enterprise \
  --tier=db-f1-micro \
  --region="$REGION" \
  --storage-size=10 \
  --storage-auto-increase \
  --availability-type=zonal \
  --no-backup
gcloud sql instances list            # wait for RUNNABLE; it takes several minutes
```
| Flag | Why |
| --- | --- |
| `POSTGRES_17` | the same major version as the local `pgvector/pgvector:pg17` container and CI, so the tests that pass locally describe this database too |
| `--edition=enterprise --tier=db-f1-micro` | the smallest shared-core machine: enough for a demo, not for production load |
| `--storage-size=10 --storage-auto-increase` | the minimum disk, growing only if needed |
| `--availability-type=zonal` | one zone, no standby copy; production would use `regional` |
| `--no-backup` | nothing here is precious; **production needs automated backups** |

The task API doesn't use pgvector, so plain Cloud SQL Postgres is enough.

### 3.2 · The database and its password
```bash
gcloud sql databases create tasks --instance="$INSTANCE"
gcloud sql users set-password postgres --instance="$INSTANCE" --prompt-for-password
```
Generate a long random password in your password manager and keep it there. Never reuse the local `dev`
password.

### 3.3 · The connection name
```bash
export CONN=$(gcloud sql instances describe "$INSTANCE" --format='value(connectionName)')
echo "$CONN"          # <project id>:asia-southeast1:tasks-pg
```
Cloud Run and the Auth Proxy both find the database by this name.

---

## 4 · Migrations, through the Cloud SQL Auth Proxy

**Why the proxy:** the database accepts no plain password-only connections from the internet. The proxy
opens an encrypted tunnel authenticated with your Google login.

**Why from your laptop, not from the container:** migrations are a one-off admin step. If every container
ran them on start, two starting together could race to change the schema.

### 4.1 · Start the proxy (terminal 1)
```bash
gcloud auth application-default login
cloud-sql-proxy "$CONN" --port 5433
```
Port **5433**, so it doesn't clash with a local Postgres on 5432. Leave it running.

### 4.2 · Run the migrations (terminal 2)
```bash
cd labs/week05                                  # where alembic.ini lives
read -s PGPASS                                  # the password from 3.2; hidden, not saved in history
export DATABASE_URL="postgresql+psycopg://postgres:${PGPASS}@localhost:5433/tasks"
uv run alembic upgrade head
uv run alembic current                          # the newest revision id
unset DATABASE_URL PGPASS
cd -
```
Then stop the proxy in terminal 1 with Ctrl+C. You need it again only for future migrations.

---

## 5 · An API key, the secrets, and a service account

### 5.1 · A new API key for the deployed service
```bash
(cd labs/week05 && uv run python -m api.auth)
```
It prints a raw key (`sk_...`) and its SHA-256 hash.
- The **raw key** goes in your password manager, labelled "task API, Cloud Run". Use a new one, never a
  key from local development.
- Only the **hash** goes to Google (5.2). The service stores hashes, never keys.

### 5.2 · Store two secrets
```bash
read -s HASH                                    # paste the hash from 5.1
printf %s "$HASH" | gcloud secrets create tasks-api-key-hash --data-file=-
unset HASH

read -s PGPASS                                  # the database password from 3.2
printf %s "postgresql+psycopg://postgres:${PGPASS}@/tasks?host=/cloudsql/${CONN}" \
  | gcloud secrets create database-url --data-file=-
unset PGPASS

gcloud secrets list
```
**The database URL in the cloud:** Cloud Run mounts a **Unix socket** for the database at
`/cloudsql/<connection name>`. There's no host and no port: `@/tasks` means "no host", and
`?host=/cloudsql/...` tells psycopg which socket directory to use.

**Why `printf %s` into `--data-file=-`:** the value goes in through a pipe with no trailing newline, and
never appears as a command-line argument.

### 5.3 · A service account that can do two things
```bash
gcloud iam service-accounts create "$SA" --display-name="Task API on Cloud Run"
export SA_EMAIL="$SA@$PROJECT_ID.iam.gserviceaccount.com"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$SA_EMAIL" --role="roles/cloudsql.client"

for s in tasks-api-key-hash database-url; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:$SA_EMAIL" --role="roles/secretmanager.secretAccessor"
done
```
Without this, Cloud Run would run as the project's default service account, which can do far more.
Secret access is granted **per secret**, so this account can't read secrets added later.

---

## 6 · Deploy to Cloud Run

From the **repository root**, on an up-to-date `main`:
```bash
git switch main && git pull
gcloud run deploy api \
  --source . \
  --region "$REGION" \
  --service-account "$SA_EMAIL" \
  --add-cloudsql-instances "$CONN" \
  --set-secrets "TASKS_API_KEY_HASH=tasks-api-key-hash:latest,DATABASE_URL=database-url:latest" \
  --port 8080 \
  --cpu 1 --memory 512Mi \
  --min-instances 0 --max-instances 2 \
  --allow-unauthenticated
```
| Flag | What it does |
| --- | --- |
| `--source .` | Cloud Build builds the repository's `Dockerfile` in Google's cloud, for `linux/amd64`, and stores the image in Artifact Registry. The first time, it asks to create a repository: answer yes |
| `--service-account` | the least-privilege identity from 5.3 |
| `--add-cloudsql-instances` | mounts the database socket at `/cloudsql/...` |
| `--set-secrets` | turns the two secrets into the environment variables `serve.py` reads; nothing secret is in the image or this command |
| `--port 8080` | the port the container listens on |
| `--min-instances 0` | nothing runs, or costs, while idle; the first request after idle has a cold start of a few seconds |
| `--max-instances 2` | **the real cost cap**: never more than two containers, whatever the traffic |
| `--allow-unauthenticated` | Google lets requests through; **the API itself** checks `X-API-Key` on every route except `/health` |

The first deploy takes several minutes and ends with the **service URL**:
```bash
export URL=$(gcloud run services describe api --region "$REGION" --format='value(status.url)')
echo "$URL"
```

**Optional, a startup probe on `/health`:** console → **Cloud Run → api → Edit and deploy new revision
→ Container → Health checks** → add an HTTP startup probe on path `/health`, port 8080. Traffic then
waits until the app actually answers, not just until the port opens.

---

## 7 · Check it works

```bash
read -s KEY                                     # the raw key from 5.1
curl -s "$URL/health"
curl -s -o /dev/null -w "%{http_code}\n" "$URL/v1/tasks"
curl -s -X POST "$URL/v1/tasks" -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" -d '{"input": "hello from Cloud Run"}'
export ID=<the id from that answer>
curl -s "$URL/v1/tasks/$ID" -H "X-API-Key: $KEY"
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$URL/v1/ask" -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" -d '{"question": "x"}'
```
| Call | Expect | Why |
| --- | --- | --- |
| `/health` | `{"status":"ok"}` | liveness, no key |
| `/v1/tasks` without a key | `401` | the API's own auth, on the internet |
| create | `202` and a task | written to Cloud SQL |
| get | the same task | read back from Cloud SQL |
| `/v1/ask` | `501` | the health RAG isn't in this image, by design: its packages are in a dependency group the image doesn't install |

**Tasks survive a restart:** deploy a new revision, then read the task again.
```bash
gcloud run services update api --region "$REGION" --update-labels=check=restart
curl -s "$URL/v1/tasks/$ID" -H "X-API-Key: $KEY"
unset KEY
```

**Logs and metrics:**
```bash
gcloud run services logs read api --region "$REGION" --limit 20
```
Console → **Cloud Run → api → Metrics** for requests, latency and instance count. Check no key or
password appears in the logs.

---

## 8 · Deploying a change

1. Merge the change to `main` through a pull request with green checks.
2. If it adds a migration, run it first: section 4, with the proxy.
3. Redeploy with the same command as section 6. Cloud Run starts the new revision, moves traffic to it,
   and keeps the old one to roll back to:
   ```bash
   gcloud run revisions list --service api --region "$REGION"
   gcloud run services update-traffic api --region "$REGION" --to-revisions <old revision>=100
   ```

**Rotating the API key:** generate a new one (5.1), add it as a new version of the secret, and redeploy so
the service reads `latest`:
```bash
read -s HASH
printf %s "$HASH" | gcloud secrets versions add tasks-api-key-hash --data-file=-
unset HASH
```
Then run the section 6 command again. The old key stops working once the new revision serves all
traffic.

---

## 9 · Troubleshooting

| What you see | Cause | Fix |
| --- | --- | --- |
| Build fails with `--mount option requires BuildKit` | Cloud Build's default builder doesn't use BuildKit | the `Dockerfile` uses plain `COPY` for this reason; check it hasn't gained `RUN --mount` again. Test with `DOCKER_BUILDKIT=0 docker build .` |
| `/healthz` returns **Google's HTML** 404 page | Cloud Run reserves some paths ending in `z` | the route is `/health`; avoid paths ending in `z` |
| "Container failed to start and listen on the port" | the app crashed on start, usually a missing environment variable | `gcloud run services logs read api --region "$REGION" --limit 50` |
| Permission denied reading a secret | the service account lacks access to that secret | rerun the loop in 5.3 |
| Database connection errors | a wrong socket URL, or the `cloudsql.client` role missing, or the instance stopped | check 5.2's URL, 5.3's first binding, and `gcloud sql instances describe "$INSTANCE" --format='value(state)'` |
| `relation "tasks" does not exist` | migrations not run against Cloud SQL | section 4 |
| `401` with the right key | the secret holds the raw key instead of its hash, or a trailing newline | recreate the secret version with `printf %s` and the **hash** |
| A slow first request | a cold start from zero instances | expected; `--min-instances 1` removes it, at the cost of one container always running |

---

## Shutting it down

**Do any final checks or demos first:** every option below breaks the live URL.

| Option | Stops costing | Keeps | Undo |
| --- | --- | --- | --- |
| [A · Pause](#a--pause) | Cloud SQL compute | everything, including the data | one command |
| [B · Remove what costs](#b--remove-what-costs-keep-the-project) | almost everything | the project, billing link and budget | redeploy, sections 3 to 7 |
| [C · Delete the project](#c--delete-the-project) | everything | nothing | restorable for about 30 days, then permanent |

What costs money while idle:

| Resource | Idle cost |
| --- | --- |
| Cloud SQL instance, running | **yes, every hour** |
| Cloud SQL storage | a little, even when stopped |
| Cloud Run at `--min-instances 0` | none |
| Artifact Registry images | a little, per GB stored |
| Cloud Storage bucket of uploaded sources | a little |
| Secret Manager | very little |
| Cloud Build | none when not building |

### A · Pause
```bash
gcloud config set project "$PROJECT_ID"
gcloud sql instances patch "$INSTANCE" --activation-policy=NEVER
gcloud sql instances describe "$INSTANCE" --format='value(state,settings.activationPolicy)'   # STOPPED NEVER
```
While paused, `/health` still answers but every task route fails. To resume:
`gcloud sql instances patch "$INSTANCE" --activation-policy=ALWAYS`.

### B · Remove what costs, keep the project
**This deletes the database and its data permanently.**
```bash
gcloud config set project "$PROJECT_ID"

gcloud run services delete api --region "$REGION"                      # the URL stops working
gcloud sql instances delete "$INSTANCE"                                # compute, storage and data
gcloud artifacts repositories delete cloud-run-source-deploy --location "$REGION"   # built images

gcloud storage buckets list --format='value(name)'                     # find the sources bucket
gcloud storage rm --recursive gs://<the bucket created by --source deploys>

gcloud secrets delete tasks-api-key-hash
gcloud secrets delete database-url
gcloud iam service-accounts delete "$SA@$PROJECT_ID.iam.gserviceaccount.com"
```
Each `delete` asks for confirmation; read the name before answering. If you're unsure which bucket the
deploys created, leave it: it holds only a few small zip files.

### C · Delete the project
```bash
gcloud projects delete "$PROJECT_ID"
gcloud projects describe "$PROJECT_ID" --format='value(lifecycleState)'   # DELETE_REQUESTED
```
Every resource in it shuts down and billing stops. It can be restored with
`gcloud projects undelete "$PROJECT_ID"` for about 30 days, after which it's deleted for good, and the
project id can't be used again.

This is what was done on 29 November 2026.

### Check it's really off
```bash
gcloud run services list --region "$REGION"
gcloud sql instances list
gcloud artifacts repositories list --location "$REGION"
gcloud secrets list
gcloud storage buckets list --format='value(name)'
```
| After | You should see |
| --- | --- |
| A, pause | `api` listed; `tasks-pg` `STOPPED` |
| B, remove | every list empty, apart from any bucket you chose to keep |
| C, delete project | the commands fail, because the project is gone |

Then:
- **Billing → Reports**, filtered to the project, over the next two days: no new charges after the
  shutdown (apart from a little Cloud SQL storage after a pause). Usage can take up to a day to appear.
- **The budget alert** belongs to the billing account, not the project, so it survives option C. Keep it
  as a safety net, or delete it under **Billing → Budgets & alerts** if you won't use Google Cloud again.

### Tidy your machine
```bash
gcloud config unset project
gcloud config unset run/region
gcloud auth application-default revoke       # the credentials the Auth Proxy used
```

---

## Lessons from the first deploy

Both passed every local and CI check, and failed only in the cloud:

1. **Cloud Build's default builder doesn't support BuildKit.** The first `Dockerfile` used
   `RUN --mount=...` for uv's cache, which BuildKit supports and the legacy builder doesn't. The build
   failed with `--mount option requires BuildKit`. Fixed by copying `pyproject.toml` and `uv.lock`
   instead, and proven with `DOCKER_BUILDKIT=0 docker build`, the same builder the cloud uses.
2. **Cloud Run reserves some paths ending in `z`.** `/healthz` was answered by Google's front end with
   its own HTML 404 before reaching the app. The clue was the HTML page instead of the API's JSON error
   shape. The route is now `/health`.