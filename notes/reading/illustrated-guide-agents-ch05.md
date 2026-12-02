# An Illustrated Guide to AI Agents · ch. 5 · Tool usage and protocols

Read Mon 30 Nov 2026, week 9, beside my own loop in `labs/week08`.
**Why now:** Wednesday's controls go onto my agent loop, so I want to understand every part of how it
calls tools, and where protocols like MCP take over from hand-written code.

---

## Five lines

1. **A tool is anything the agent can call:** an external API, an internal function, a database query, a
   code interpreter, a retriever, or another agent.
2. **The model never runs a tool.** It chooses one and writes the arguments; the application runs it,
   appends the result to the conversation, and sends it back to the model.
3. **Tools are defined in one of three ways:** trained into the model, described in the prompt in plain
   language, or given as structured schemas through native function calling, which current models from
   OpenAI, Anthropic and Google are trained for.
4. **MCP turns tools into a shared service:** one server can serve its tools to any application that
   speaks the protocol, which cuts the integration work from M × N to M + N.
5. **Skills add the missing *how*:** packaged instructions (and scripts) that give an agent the
   procedures and conventions of the environment it works in, loaded only when they're needed.

---

## How an agent uses a tool, step by step

| Step | What happens | Notes |
| --- | --- | --- |
| **1 · Creating the tool** | write the function or wrap the API: a name, the arguments, and what it returns | the same care as any API: clear names, validated inputs, bounded outputs |
| **2 · Defining it for the model** | three ways: **trained** into the model (it learned the tool during training); **described in the prompt** in natural language; or a **structured schema** (a name, a description and a JSON Schema for the parameters) through native function calling | structured schemas are now the standard across providers, not only OpenAI's |
| **3 · Selecting the tool** | the model reads the user's request and the tools' names, descriptions and parameter schemas, decides whether a tool is needed and which one, and fills in the arguments; it can reason first | the **descriptions** decide the choice, so they deserve as much care as the main prompt. Many tools fill the context and confuse the choice, so fewer tools, or retrieving only the relevant ones, works better |
| **4 · The call's format** | **older approach:** the model writes the call as text in a fixed format that the application parses (the ReAct style). **Native tool calling:** the model is trained with special tokens for tool calls, and the API returns a structured call: a tool name, JSON arguments and a call id | native calling needs no instructions in the prompt about *how* to format a call; the model already knows. It still needs good descriptions of *what* each tool does |
| **5 · Executing** | an intermediate program, the application or orchestrator, validates the arguments, runs the tool, and handles errors | this is where the controls live: permissions, timeouts, budgets, approvals |
| **6 · Returning the result** | the result is appended to the conversation as a tool message linked to the call id, and the model is called again | the loop repeats until the model answers without asking for a tool |

**How a model learns to use tools:**
- **in context:** the descriptions and a few examples in the prompt
- **fine-tuning:** training on examples of correct tool calls
- **reinforcement learning:** rewarding calls that lead to a correct result

---

## MCP, the Model Context Protocol

**The problem it solves:** without a standard, every application writes its own integration for every
tool: **M applications × N tools** integrations. With a shared protocol, each application implements
the client side once, and each tool provider implements a server once: **M + N**.

**The three roles:**

| Role | What it is | Example |
| --- | --- | --- |
| **Host** | the application the user works in, which holds the model and decides what it may use | a chat application, an IDE, my own agent |
| **Client** | a connector inside the host; **one client per server connection**, speaking the protocol to that server | created by the host for each server it connects to |
| **Server** | a program that exposes capabilities and **executes** the tool calls, returning the results | a server wrapping a ticketing system, a database or Kubernetes |

**What a server can offer:**
- **tools:** functions the **model** decides to call
- **resources:** data the **application** can load into the context, such as files or records
- **prompts:** templates the **user** chooses

**How they talk:** JSON-RPC messages, over a local process's standard input and output for a server on
the same machine, or over HTTP for a remote one. At connection, client and server agree which features
each supports.

**What MCP doesn't do:** it standardises *connecting* to tools, not *deciding* whether a call is safe.
Permissions, approvals and budgets still belong to the host, which is where my controls go. A server is
also code from someone else, so it's part of the attack surface (my ch. 5 note on indirect injection).

---

## Skills

A skill gives the agent the context it's missing about **how to work** in a particular environment:
the steps of a procedure, the team's conventions, which commands to use, with scripts or reference files
alongside. Only a short description of each skill sits in the context; the full instructions load when
the agent decides a skill applies, so many skills don't crowd out the context.

**Tools against skills:** a tool gives the agent a new **ability** (it can now read logs). A skill gives
it **know-how** (how this team diagnoses a crash loop, in which order, and what never to touch). My
`AGENTS.md` is a simple form of the same idea for a coding agent.

---

## Where my loop matches the book, and where it differs

| The book | My loop (`labs/week08`) | Better for an operations agent, and why |
| --- | --- | --- |
| tools defined with structured schemas | `Tool.schema()`: the Responses API's flat shape, with `strict: true` | mine, already: `strict` makes the arguments follow the schema exactly |
| the schema written by hand, or built from the function | written by hand in `tools.py` | **the book's project:** it builds the schema from the function's signature, so the schema can't drift from the code (below) |
| the application executes the tool and returns the result | `call_tool` runs it and returns a `function_call_output` with the same `call_id` | the same |
| several calls in one reply | `asyncio.gather` runs them together, results matched by id | the same; mine needs a cap on how many at once (Wednesday) |
| a failing tool | the error goes back to the model as text; the loop never crashes | the same; worth adding *which* errors are worth a retry |
| tools shared across applications through MCP | not yet: my tools live inside the loop | **MCP**, from week 11: the ops agent's tools (logs, pods, deployments) belong in servers that other clients can reuse |
| skills for environment know-how | `AGENTS.md`, for my coding agent only | **skills**, for Capstone 1: a runbook for each fault type is exactly a skill |

## From the book's code: building the schema with `inspect`

The book's project builds each tool's schema from the Python function itself, using the `inspect`
module: the function's name becomes the tool's name, its docstring the description, and each parameter's
name, type hint and default value become the JSON Schema properties and the `required` list. If the
function follows a standard shape (type hints on every parameter, a docstring), the schema is generated,
not written.

**Why it's better than writing it by hand:** the schema can never disagree with the function, which is
the "Lesson" kind of bug I've already met. **Its limits:** plain `inspect` handles simple types well,
but needs extra work for optional values, fixed choices (`Literal` or an `Enum`, which become `enum`),
nested objects, and descriptions of each argument. **For my loop:** generate the parameters from a small
Pydantic model per tool, whose `model_json_schema()` handles all of those, and set
`additionalProperties: false` and every property in `required`, as `strict` mode needs.

## Questions I still have

1. With MCP, where should my controls sit: in the host, before each call goes to a server, or in the
   server itself? (Probably both: the host decides whether to call, the server enforces its own limits.)
2. How many tools can one agent take before choosing gets worse, and when should I retrieve tools
   instead of listing them all?

## In an interview, in one sentence each

- **Does the model run the tool?** No: it chooses the tool and writes the arguments; the application
  runs it and sends the result back.
- **What does MCP solve?** It turns M × N custom integrations into M + N, with hosts, clients and servers
  speaking one protocol; it doesn't decide whether a call is safe, which stays with the host.
- **Tools or skills?** A tool gives an agent a new ability; a skill gives it the know-how to use its
  abilities in a particular environment.