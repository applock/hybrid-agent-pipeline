# Planning Model Decision Log — phi-4-reasoning → qwen2.5-coder:14b

**Date:** 2026-07-27 | **Hardware:** Apple M4 Pro, 48 GB RAM

---

## Summary

We initially selected `phi-4-reasoning` (14B) as `planning-llm` based on benchmark analysis.
After hands-on testing on the actual hardware, we switched to `qwen2.5-coder:14b` (Ollama).
This document captures the reasoning, test results, and decision.

---

## Why We Chose phi-4-reasoning Initially

From `LLM-COMPARISON-2026-07-26.md` (Role 2 analysis):

- **256K context window** — ideal for reading large Java files during feasibility scanning
- **Chain-of-thought reasoning** — expected to produce more structured decomposition of
  Jira tickets and better JUnit 5 test designs
- **HumanEval 82.6** — highest among sub-14GB models at the time of benchmarking
- **Tight schema adherence** — Microsoft's synthetic data training was designed to produce
  precise, well-structured outputs matching a given JSON schema

---

## What Actually Happened in Practice

**Test:** Started phi-4-reasoning via `mlx_lm.server` on port 13001. Sent a simple JSON
extraction request via LiteLLM proxy.

**Result at default max_tokens (~231 prompt tokens, default output budget):**
```
content: ''
finish_reason: length
total_tokens: 281
```

**Result at max_tokens=1000:**
```
content: ''
finish_reason: length
total_tokens: 1238
```

**Result at max_tokens=4096:**
```
content: ''
finish_reason: length
total_tokens: 4334
```

**Result at max_tokens=4096 with `/no_think` system message:**
```
content: ''
finish_reason: length
total_tokens: 428
```
(still empty — thinking could not be suppressed via MLX server)

### Root Cause

phi-4-reasoning is a **thinking model** — before producing any output, it generates an
internal chain-of-thought (`<think>...</think>`) that can be hundreds to thousands of tokens.
The MLX server counts these reasoning tokens against `max_tokens`. On the M4 Pro:

- A simple "extract JSON from this text" prompt → ~3,000–4,000 thinking tokens
- The model never reaches the actual answer within typical token budgets
- Even at 4,096 tokens, `content` was empty — all tokens consumed by thinking
- `/no_think` system message did not suppress the thinking chain via the MLX OpenAI-compat API

**This is a known limitation of thinking models via OpenAI-compat servers:** the thinking
tokens are not separated from output tokens the way they are in the native Anthropic or
Mistral APIs. There is no `thinking_budget` parameter available via the OpenAI endpoint.

---

## Why qwen2.5-coder:14b Is the Right Choice

| Property | phi-4-reasoning (what we tried) | qwen2.5-coder:14b (what we use) |
|---|---|---|
| Thinking chain | Always on, ~3K–4K tokens minimum | None — direct answer |
| JSON output latency | 30+ seconds (often never arrives) | 2–4 seconds |
| Context window | 256K | 128K |
| HumanEval | 82.6 | 89.6 |
| LiveCodeBench | Not published for 14B | 23.4 |
| Inference | MLX (Metal GPU) | Ollama (CPU+GPU) |
| Reliability for JSON | ❌ Empty responses locally | ✅ Consistent, well-formed JSON |

For the pipeline's `planning-llm` role (Jira parsing, task decomposition, JUnit test writing,
feasibility analysis), **throughput and reliable structured output matter more than depth of
reasoning.** The tasks are well-defined with clear schemas — there is no benefit from deep
chain-of-thought that would justify the latency.

---

## When phi-4-reasoning IS the Right Choice

phi-4-reasoning excels when:
- **Reasoning depth matters more than speed** — complex architecture decisions, ambiguous
  requirements with many unstated constraints
- **Used via a native API** (not OpenAI-compat) that separates thinking tokens from output tokens
- **Run on a machine with more RAM headroom** that can afford 8K+ token thinking passes
- **Batch/async tasks** where latency is not a constraint

It remains available as an alternative in `config/litellm.yaml` (commented out) for when
these conditions are met.

---

## Decision

**`planning-llm` = `qwen2.5-coder:14b` via Ollama**

Rationale:
1. Produces reliable JSON in 2–4 seconds — essential for the pipeline's synchronous flow
2. HumanEval 89.6 > phi-4-reasoning 82.6 — better raw coding accuracy
3. 128K context is sufficient for all current pipeline tasks
4. Already available via Ollama (same engine as devstral fallback)
5. No MLX server needed for planning-llm — simplifies the stack (one fewer background process)

---

## Updated Stack (post-decision)

| Alias | Model | Engine | Port | RAM |
|---|---|---|---|---|
| `planning-llm` | qwen2.5-coder:14b | Ollama | 11434 | ~8.5 GB |
| `coding-llm` | Devstral-Small-2507 | MLX LM | 13002 | ~13 GB |
| `expert-llm` | Claude Sonnet via hai | Remote | 6655 | 0 GB local |

**Total local RAM:** ~21.5 GB alongside ~35 GB daily apps = within 48 GB headroom.

---

## Sources

- Live testing on Apple M4 Pro 48 GB, 2026-07-27
- `LLM-COMPARISON-2026-07-26.md` — original benchmark analysis
- phi-4-reasoning model card: https://huggingface.co/microsoft/phi-4-reasoning
- Qwen2.5-Coder model card: https://huggingface.co/Qwen/Qwen2.5-Coder-14B-Instruct
