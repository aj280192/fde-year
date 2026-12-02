# ReAct · Yao et al., 2022

Shunyu Yao et al., *ReAct: Synergizing Reasoning and Acting in Language Models* (2022; ICLR 2023).
[arXiv:2210.03629](https://arxiv.org/abs/2210.03629). Read Tue 1 Dec 2026, week 9. The first of the 14
papers in the plan's reading list.

---

## Five lines

1. **The claim:** interleaving reasoning and acting works better than either alone. A model that writes
   a thought, takes an action, reads the observation and thinks again beats standard prompting,
   reasoning only (chain of thought) and acting only, because reasoning plans and interprets the actions,
   and actions ground the reasoning in real information.
2. **The method, in one sentence:** a prompt with one or two worked examples teaches the model to repeat
   a **thought → action → observation** loop: it reasons about what to do, calls a tool, reads the real
   result, reasons about the new state, and either loops again or finishes with an answer.
3. **One number from the results:** on the two decision-making benchmarks, ALFWorld and WebShop, ReAct
   outperforms imitation and reinforcement learning methods by an absolute success rate of 34% and 10%
   respectively, prompted with only one or two in-context examples.
4. **A limit:** ReAct can get stuck **repeating the same thought and action**, and an **uninformative
   search result** can derail its reasoning. On the question-answering task (HotpotQA), ReAct alone was
   not the best: combining it with chain-of-thought self-consistency did better than either.
5. **What it changes in my loop:** keep the model's reasoning **in the trace**, so I can see how it
   reasoned over each observation (transparency, Anthropic's second principle); and the repetition
   failure is exactly what Wednesday's **loop detector** is for.

---

## What the paper showed, in more detail

**Why each half fails on its own:**
- **Reasoning only** (chain of thought): the model reasons from its own knowledge, with no way to check
  it, so it **hallucinates** facts and its errors carry through the chain.
- **Acting only:** the model takes actions without reasoning over what it observes, so it can't plan,
  track progress or notice it's on the wrong path. The observations don't guide the trajectory.
- **ReAct:** the reasoning decides the next action and interprets each observation; the actions bring in
  real information that keeps the reasoning honest.

**How it was tested:**

| Task type | Benchmarks | Actions available | Thoughts |
| --- | --- | --- | --- |
| Knowledge-heavy reasoning | HotpotQA (multi-hop questions), FEVER (fact checking) | a simple Wikipedia API: `search[entity]`, `lookup[string]`, `finish[answer]` | a thought before every action |
| Decision making | ALFWorld (a text-based household game), WebShop (shopping on a simulated website) | the environment's own actions | sparse: the model decides when to think |

**The prompt, not training:** ReAct needs no fine-tuning; human-written example trajectories in the
prompt are enough. The authors also showed that fine-tuning a smaller model on ReAct trajectories works
well, which points to where the field went next.

---

## ReAct against native function calling

| | ReAct (2022) | Native function calling (my loop) |
| --- | --- | --- |
| How the model asks for a tool | writes the action as **plain text** in a fixed format, such as `search[Apple Remote]` | returns a **structured** call: a tool name, JSON arguments and a call id |
| Who teaches the format | the few-shot examples in the prompt | the model's training: no format instructions needed in the prompt |
| How the arguments are checked | the application parses the text and hopes it's well-formed | the API returns JSON, and with `strict: true` the arguments must match my schema |
| Where the reasoning goes | **visible** in the text, as a "Thought:" line before each action | **inside** the model, or in reasoning items I pass back but can't read in full; only the call is visible |
| How the result comes back | appended as an "Observation:" line in the same text | a `function_call_output` item, linked to the call by `call_id` |
| Several actions at once | one action per step | several calls in one reply, run together |
| A malformed action | a parsing failure the application must handle | rare with `strict`; my loop returns any failure to the model as text |
| What the developer writes | the prompt with examples, and a parser | tool schemas and the loop; the provider handles the format |

**Where ReAct stops:** its *mechanics*, the text format and the parser, have been replaced. Models are
now trained for tool calls, return them as structured data, and can make several at once, so there's no
need to teach a format in the prompt or to parse free text. The few-shot examples, the brittle parsing
and the one-action-per-step limit are gone.

**What ReAct still gives me:** the *idea*, which every agent loop still follows: think, act, observe the
real result, think again, and stop when the task is done. And its failure modes are still mine: an agent
that repeats itself, or is misled by a poor observation, needs a loop detector, a step limit and good
tool outputs, whatever format the calls take.

**One thing native calling lost:** the visible "Thought:" line. With reasoning models, the reasoning is
hidden or summarised, so the trace shows *what* the model did but not always *why*. If transparency
matters, as it does for an operations agent explaining a diagnosis, I can ask the model to state a short
reason with each call, or keep the reasoning summary the API returns, and store it in the trace.

---

## Questions I still have

1. How much does a visible thought before each call still improve tool choice for a reasoning model
   that already reasons internally? Worth measuring on my own tasks in Phase 3.
2. The paper's decision-making tasks used sparse thoughts. When should my agent reason before every call,
   and when is that just cost?

## In an interview, in one sentence each

- **What is ReAct?** A loop of thought, action and observation, so the model's reasoning is grounded in
  real tool results and its actions are guided by reasoning; it beat reasoning alone and acting alone.
- **Is ReAct still how agents work?** The idea is; the mechanics aren't: native function calling
  replaced the text format and the parser, but the think-act-observe loop and its failure modes remain.