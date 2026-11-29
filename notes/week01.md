# Week 1 notes

## Mon 5 Oct: AI Engineering ch. 1

### The AI engineering stack, and where I stand

| Layer | Built myself | Only used | Never touched |
| --- | --- | --- | --- |
| Application development (prompts, context, evaluation, interface) | Prompt -> Natural-language-to-Splunk query assistant. <br> Evaluation -> 100-query ground-truth benchmark on accuracy, latency and failure rate. | | Context -> RAG, through libraries. Prompt templates others wrote. Guardrails. <br> Evaluation -> An LLM judge validated against my own labels. <br> Interface -> A chat interface in TypeScript. <br> Agents -> Any agent SDK (Claude Agent SDK, LangGraph, ADK). <br> Observability -> Tracing across an agent and its tools. | 
| Model development (training, fine-tuning, datasets, inference optimisation) | Training -> LoRA and QLoRA fine-tuning of LLMs with distributed training. | Inference optimisation -> Quantised model weights published by others. vLLM's batching and caching as defaults. | Inference optimisation -> Measuring a throughput-against-latency curve. Distillation. <br> Model routing -> A model cascade that routes easy requests to a small model. |
| Infrastructure (serving, compute, data, monitoring) | Serving -> vLLM on a Run:ai Kubernetes cluster with H100s. | Compute -> The Kubernetes cluster. | Compute -> Public cloud. <br> Infrastructure as code -> Terraform. <br> Serving -> Autoscaling on queue depth. An inference gateway with fallback. Multi-tenant isolation and quotas. <br> Performance -> Load testing. <br> Monitoring -> OpenTelemetry. <br> Cost -> A cost-per-task model.|

### Few lines
- The concept of compute management is new and I have never given it a thought before.
- Before I would have invested more on model, prompt, context, etc. But the chapter puts more importance on deciding what the success metrics are, and the accuracy the application needs to deliver before it is considered as successful. Expectation and Evaluation before model, prompt, context, etc.
- Before I would concentrate on whether it works, but I would rather focus on is it reliable enough under different scenarios as primary.
- One question I still have: How would you choose the evaluation for an application? 

### Where this applies
Success metrics and accuracy the application needs applies directly to the improvement of the NLP-to-SPL application.

## Tue 6 Oct: Cheet Sheet

### Project Setup Commands
```
uv init # creates a new Python project by generating a standard configuration file and folder structure uv.lock .venv (lazyly created)
uv add --dev ruff pyright pytest # ruff -> linter and code formatter, pyright -> static type checker, pre-commit -> git precommit hooks and pytest -> testing framework [All added as dev packages]
uv run pre-commit install # installs the pre-commit hooks based on the .pre-commit-config.yaml definition
```

## Weekly note: week 1, 5 to 11 October 2026

### Baselines

| Baseline | Result | Note |
| --- | --- | --- |
| CRUD API, 80 minutes, unaided | finished | lookups: pydantic, return status, raise http error and how to start fastAPI server. |
| Coding: Contains Duplicate | finished | My solution was trading space of time complexity. |
| Coding: Valid Anagram | finished | My solution had O(n) space complexity while the actual better solution had O(1) with sort and compare. |
| Design: RAG assistant for 10,000 employees | 2.1 | lowest dimension: evaluation, access and scalability. |

### What I built
In-memory CURD, fde-year repo, installing tools for TypeScript.

### What broke
1. Had to loop for http error and how to return status code.
2. I scored less on evaluation and scable thinking.

### What I would tell a customer
If I am building any RAG or AI powered system, I would first understand the scale, data access rights, and evaluation.

### My three weakest areas

1. Built and shipped LLM or generative AI systems in production
2. Agent development, including tool use
3. RAG, embeddings and vector databases

### By 29 November

By this date, I want to address my weakest areas.

### What is next

I will be learning about production Python.

## Re-scored 29 Nov 2026 · end of Phase 1

Eight weeks later, at the Phase 1 review. Each row of the week 1 stack table moved to the column it
belongs in now, with the evidence. Only work done for this plan counts, and nothing from my employer.

### The AI engineering stack, then and now

| Item (week 1 column) | Now | Evidence |
| --- | --- | --- |
| Context: RAG, only through libraries (never touched) | **Built myself** | the health RAG from scratch: keyword, vector and hybrid search in Postgres, a cross-encoder reranker, Recall@5 and MRR on a labelled set with a held-out split (`capstones/05-health-rag`) |
| Prompt templates others wrote (never touched) | **Built myself** | the RAG prompt in `rag.py`: sources with ids, rules after the sources, an exact abstain sentence; mapped to the chapter in my *AI Engineering* ch. 5 note |
| Guardrails (never touched) | **Built myself, in part** | an abstain rule before the model is called and citation checks after it, both in code; layered guardrails studied, not yet built for an agent |
| Evaluation: an LLM judge validated against my labels (never touched) | Still to do | week 21 |
| Interface: a chat interface in TypeScript (never touched) | **Built myself, in Python** | a Streamlit demo page with sources, a calm abstain message and plain error messages; TypeScript was dropped from the plan on 19 Nov |
| Agents: any agent SDK (never touched) | **Built myself, without an SDK** | an agent loop with parallel tool calls, errors returned as text and a step limit, tested with a fake model (`labs/week08`); SDKs in weeks 15 and 16 |
| Observability: tracing across an agent and its tools (never touched) | Still to do | the `runs` and `tool_calls` tables exist but nothing writes them yet; Phase 3 |
| Inference: a throughput-against-latency curve; distillation (never touched) | Still to do | weeks 30 and 31 |
| Model routing: a cascade (never touched) | Still to do | Phase 4 |
| Compute: public cloud (never touched) | **Built myself** | the task API on Google Cloud Run with Cloud SQL, Secret Manager and a least-privilege service account (`labs/week05/DEPLOY.md`) |
| Infrastructure as code: Terraform (never touched) | Still to do | week 31 |
| Serving: multi-tenant isolation and quotas (never touched) | **Built myself, in part** | per-key ownership and read and write scopes in the task API, another key's task answering 404; quotas still to do (week 29) |
| Serving: autoscaling on queue depth; an inference gateway with fallback (never touched) | Still to do | week 30 |
| Performance: load testing (never touched) | Still to do | week 32 |
| Monitoring: OpenTelemetry (never touched) | Still to do | Phase 3 |
| Cost: a cost-per-task model (never touched) | **Started** | token counts summed per run in the agent loop; the cost model is week 31 |

**New since week 1, not in the table then:** production Python (a packaged toolkit, pyright strict
everywhere), API design (202 and polling, idempotent create, cursor paging, one error shape), Postgres
in depth (a million-row index lab, `FOR UPDATE` and `SKIP LOCKED`), testing (one suite run on memory
and Postgres, coverage measured), a multi-stage container, and CI with branch protection.

**Moved:** 9 of the 16 items I had never touched are now built, in full or in part. The 7 left are
evaluation with a judge, tracing, inference measurement, routing, Terraform, load testing and
monitoring, and each has a week in the plan.

### My three weakest areas, on the date I set for them

| Week 1 weakest area | What moved | What's still missing |
| --- | --- | --- |
| 1. Built and shipped LLM or generative AI systems in production | the health RAG answers behind an API with checked citations and an abstain rule; the task API is deployed on Google Cloud with CI in front of it | real users and monitoring: the RAG runs locally only, and the deployed service has no traffic beyond my own checks |
| 2. Agent development, including tool use | an agent loop of my own, with parallel tools, errors as text and a step limit, tested without a network; the layered-guardrails and controls reading done | the controls layer (Wed 2 Dec), MCP servers, and an agent doing a real task (Capstone 1, weeks 9 to 18) |
| 3. RAG, embeddings and vector databases | measured retrieval across five methods, chunking experiments, a reranker, and a demo with failure types; hybrid beat vector alone by 5.8 points of Recall@5 | judging the generated answers, not only the retrieval; citation precision; a vector index at a scale where it matters |

**Verdict:** area 3 is no longer a weakness. Areas 1 and 2 moved from "never" to "built and
measured", but not yet to "run for someone else", which is what Phase 2 and Capstone 1 are for.

### Baselines
Not repeated yet. The design baseline (2.1, weakest on evaluation, access and scale) is repeated in
week 16 and week 26, against the same prompt.