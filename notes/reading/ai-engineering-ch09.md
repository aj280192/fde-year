# AI Engineering · ch. 9 · Inference optimisation

Chip Huyen, *AI Engineering* (O'Reilly, 2025). Read Mon 30 Nov 2026, week 9, against my vLLM work.
**Why now:** Thursday I run my agent loop on an open model with vllm-metal, and Phase 4 (weeks 30 and
31) measures inference properly. This note says which metrics I already measure, and which techniques I
use only as defaults.

---

## Five lines

1. **Inference has its own metrics:** how fast the first token comes (TTFT), how fast each token after
   it comes (TPOT), the total, how much work the system does per second (throughput), how much of that
   meets the target (goodput), and how well the hardware is used (MFU and MBU).
2. **Generation has two phases with different limits:** prefill reads the whole prompt at once and is
   limited by **compute**; decoding writes one token at a time and is limited by **memory bandwidth**.
3. **Optimisation happens at three levels:** the **model** (make it smaller or decode faster), the
   **hardware** (faster chips, more memory and bandwidth), and the **service** (how requests are
   batched, cached and spread across machines).
4. **The KV cache is the central object:** it makes decoding fast, and it's also what fills GPU memory,
   so much of the chapter is about making it smaller or managing it better.
5. **Every technique is a trade-off between latency, throughput and cost,** so the first step is to
   write down which one matters for this workload.

---

## The metrics

| Metric | What it measures | What it tells me | At work |
| --- | --- | --- | --- |
| **Time to first token (TTFT)** | from sending the request to receiving the first output token | mostly **prefill** time, plus any time waiting in a queue. High TTFT points to long prompts, a busy server, or too little compute | **measured** |
| **Time per output token (TPOT)** | the average time between output tokens after the first; also called inter-token latency | **decode** speed, which is limited by memory bandwidth and by how many requests share the batch | **measured** |
| **Total latency** | the whole request: **TTFT + TPOT × (output tokens − 1)** | what a user waiting for the full answer experiences; long outputs make TPOT dominate | **measured** |
| **Throughput** | how much work the system finishes per second, in **output tokens per second** or **requests per second** | capacity, and through it cost: more throughput per GPU means a lower cost per token | not measured |
| **Goodput** | the requests per second that **meet the service-level objective**, for example TTFT under 200 ms *and* TPOT under 100 ms | the useful part of throughput; high throughput with poor goodput means the system is busy but users are unhappy | not measured |
| **MFU** (model FLOP/s utilisation) | the FLOP/s the model actually achieves, as a share of the chip's peak FLOP/s | how well **prefill** uses the compute | not measured |
| **MBU** (model bandwidth utilisation) | the memory bandwidth actually used, as a share of the chip's peak bandwidth | how well **decoding** uses the memory bandwidth | not measured |

**A trap the chapter points out:** "GPU utilisation" as reported by `nvidia-smi` only says the GPU was
*busy* during the sampling period, not how *efficiently* it worked. A GPU can show 100% while achieving a
small fraction of its peak. MFU and MBU are the honest measures.

**Why TTFT and TPOT are reported separately:** they're limited by different things (compute against
memory bandwidth), they're fixed by different techniques, and different products care about different
ones: a chat interface lives on TTFT, a long-document generator on TPOT.

---

## Why decoding is slow

- **Prefill:** the model processes all the prompt's tokens in parallel. Lots of arithmetic per byte of
  weights read, so it's **compute-bound**.
- **Decode:** one new token per step, and every step must read all the model's weights and the whole KV
  cache from memory. Little arithmetic per byte read, so it's **memory-bandwidth-bound**.
- **So:** the two phases want different hardware and different settings, which is the reason for
  separating them (below). And the autoregressive loop, one token at a time, is the bottleneck that
  several model-level techniques attack.

---

## Optimising at three levels

### 1 · The model

| Technique | What it does | The trade-off |
| --- | --- | --- |
| **Quantisation** | stores weights (and sometimes activations or the KV cache) in fewer bits, for example 8 or 4 instead of 16; smaller memory footprint, less data to move, faster decoding | some quality loss, which must be measured on my own tasks, not assumed |
| **Pruning** | removes parameters that matter little, either whole structures (heads, layers) or individual weights set to zero (a **sparse** model) | unstructured sparsity only speeds things up on hardware and kernels that exploit it; otherwise it saves little |
| **Distillation** | trains a smaller **student** model to copy a larger **teacher**'s behaviour | needs training data and compute; the student is good on what it was taught, weaker elsewhere |

**Attacking the one-token-at-a-time bottleneck:**

| Technique | How it works | When it helps |
| --- | --- | --- |
| **Speculative decoding** | a small, fast **draft** model proposes several tokens; the large **target** model checks them all in **one** parallel pass and keeps the ones it agrees with. The output is the same as the target model alone would produce | when the draft model guesses right often, for example predictable text |
| **Inference with reference** | instead of a draft model, copies spans straight from the **input** as the guess, and the model verifies them | when the output repeats the input: RAG answers quoting sources, code edits, document rewriting |
| **Parallel decoding** | the model predicts several future tokens at once, for example with extra prediction heads added to the model (Medusa) or with lookahead decoding, then verifies them | needs a model trained or adapted for it |

### 2 · The attention mechanism and the KV cache

- **The KV cache:** during decoding, the keys and values of every earlier token are kept, so they aren't
  recomputed at each step. It's what makes decoding fast, and it grows with **batch size × sequence
  length × layers**, so long contexts and big batches run out of GPU memory because of it.
- **Managing the cache:** **PagedAttention** (the idea behind vLLM) stores the KV cache in fixed-size
  blocks, like virtual memory pages, which avoids wasted, fragmented memory and lets requests share
  blocks for a common prefix. The cache can also be **quantised**.
- **Changing the attention design** to need less cache:
  - **local or windowed attention:** each token attends only to a nearby window
  - **multi-query attention:** all attention heads share one set of keys and values; **grouped-query
    attention** is the middle ground, with heads sharing keys and values in groups
  - **cross-layer attention:** neighbouring layers share keys and values
- **Kernels:** hand-written GPU code for the hot operations. The techniques the chapter names:
  vectorisation, parallelisation, loop tiling, and **operator fusion** (several operations in one kernel,
  so intermediate results don't go back to memory). **FlashAttention** is the best-known fused attention
  kernel. Compilers (for example `torch.compile`) do some of this automatically.

### 3 · The hardware
Inference is shaped by an accelerator's **compute** (FLOP/s), its **memory size** (what fits: weights
plus KV cache), its **memory bandwidth** (how fast decoding can go), and its **power**. Knowing which one
binds a workload says what to buy or rent: decode-heavy work wants bandwidth, prefill-heavy work wants
compute.

### 4 · The service

| Technique | What it does | The trade-off |
| --- | --- | --- |
| **Static batching** | waits until a batch is full, then runs it | the first request waits for the last one to arrive |
| **Dynamic batching** | runs a batch when it's full **or** a time window has passed | caps the wait, at the cost of sometimes running partly empty batches |
| **Continuous (in-flight) batching** | a finished request leaves the batch at once and a waiting one takes its place, step by step | the default in vLLM; much better throughput, because short requests don't wait for long ones |
| **Separating prefill from decode** | runs prefill and decoding on different instances, each sized for its own limit, and passes the KV cache between them | better goodput at scale, at the cost of moving the cache between machines |
| **Prompt caching** | keeps the KV cache of a prompt prefix that repeats, such as a system prompt, a long document or the conversation so far, and reuses it | lower TTFT and cost for repeated prefixes; uses memory to store them |
| **Replica parallelism** | more copies of the whole model, each serving its own requests | simple, more throughput; needs the model to fit on one replica's hardware |
| **Tensor parallelism** | splits each layer's matrices across GPUs, which work on the same operation together | lets a big model fit and lowers latency; needs fast links between GPUs |
| **Pipeline parallelism** | splits the model's layers into stages on different GPUs | lets a big model fit; adds latency per request, so better for throughput than for latency |
| **Context and sequence parallelism** | split a very long input across GPUs | for very long contexts |

Tensor and pipeline parallelism are both forms of **model parallelism**: the model itself is split.

---

## What I don't yet apply on my vLLM platform

- **Throughput and goodput are not measured.** I measure latency per request, but not how many requests
  per second meet a target, so I can't say how close the platform is to capacity.
- **MFU and MBU are not measured.** I can't say whether a workload is limited by compute or by
  bandwidth, so I can't say which change would help.
- **No written service-level objective** for TTFT and TPOT, which goodput needs.
- **Batching, PagedAttention and prefix caching are vLLM defaults I've never tuned or measured** on and
  off.
- **Speculative decoding, quantisation of my own models, and separating prefill from decode** are not
  used, and I haven't measured whether my workloads would benefit.

## What I'll measure on Thursday, with vllm-metal

For the agent loop's three-tool task, on vllm-metal and on the hosted model:
- **TTFT and TPOT per step**, because an agent pays TTFT on every step, and the prompt grows each time.
- **Total input and output tokens per run**, already summed by my loop, to see how the conversation's
  growth drives prefill.
- **Throughput:** runs per minute for the 20 runs, as a first, rough capacity number.

## How this changes my plan

- **Agents:** every agent step resends the whole conversation, so **prefill grows with every step** and
  TTFT rises through a run. Prompt caching of the stable prefix (instructions and tool descriptions) is
  the direct fix; worth measuring once the loop runs on vLLM.
- **Phase 4 (weeks 30 and 31):** measure goodput against a written TTFT and TPOT target, and a
  throughput-against-latency curve, rather than latency alone.
- **The health RAG:** its answers quote the sources, which is exactly when **inference with reference**
  helps; a candidate to test if generation speed becomes the problem.

## Questions I still have

1. How do I measure MFU and MBU in practice on vLLM: from its metrics endpoint, or by calculating from
   model size, tokens per second and the chip's specification?
2. When does prompt caching stop paying off for an agent, given that each step adds new tool results
   after the cached prefix?

## In an interview, in one sentence each

- **What's the difference between TTFT and TPOT?** TTFT is the wait for the first token and is mostly
  prefill, limited by compute; TPOT is the time per token after that, limited by memory bandwidth, and
  they're improved by different techniques.
- **Why is throughput not enough?** Because a system can process many requests per second while most of
  them miss the latency target; goodput counts only the requests that meet it.
- **How would you make an LLM service cheaper?** Measure first whether it's limited by compute or
  bandwidth, then continuous batching, prompt caching for repeated prefixes, and quantisation checked
  against my own quality benchmark.